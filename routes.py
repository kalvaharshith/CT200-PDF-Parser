import json
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks
from sqlalchemy.orm import Session
import fitz

from app.database import get_db
from app.config import settings
from app.repository import DocumentRepository
from models.schemas import (
    DocumentResponse, NodeTreeResponse, DocumentTreeResponse,
    SelectionCreate, SelectionResponse, SelectionQAResponse,
    TestCase, TestCaseList, TestCaseGenerationResponse, NodeDiffResponse,
    DocumentDiffResponse
)
from app.local_generator import generate_local_test_cases
from parser.pdf_loader import PDFLoader
from parser.layout_detector import LayoutDetector
from parser.reading_order import ReadingOrderReconstructor
from parser.hierarchy_builder import HierarchyBuilder, TreeNode
from parser.paragraph_assigner import ParagraphAssigner
from parser.table_extractor import TableExtractor
from parser.image_extractor import ImageExtractor
from parser.hashing import ContentHasher
from parser.validator import DocumentValidator

router = APIRouter()
repo = DocumentRepository()

@router.post("/api/documents/ingest", response_model=Dict[str, Any])
def ingest_document(
    filepath: str = Query(..., description="Absolute path to the manual PDF file"),
    version: int = Query(..., description="Document version number (e.g. 1, 2)"),
    document_name: str = Query("CardioTrack CT-200", description="Name of the document"),
    db: Session = Depends(get_db)
):
    """
    Ingests a manual PDF, runs the hierarchical parser pipeline, validates structure, and stores it in the database.
    """
    try:
        # Clean the filepath
        filepath = filepath.strip().strip('"').strip("'")
        print("Received filepath:", repr(filepath))

        # 1. Load PDF Raw Data
        loader = PDFLoader(filepath)
        doc_data = loader.load()

        # 2. Extract Tables
        table_extractor = TableExtractor(filepath)
        tables_by_page = table_extractor.extract_tables_metadata()

        # Gather table bounding boxes to filter raw text blocks in layout detector
        table_bboxes_by_page = {
            page_num: [t["bbox"] for t in page_tables]
            for page_num, page_tables in tables_by_page.items()
        }

        # 3. Detect Layout Blocks
        detector = LayoutDetector()
        layout_blocks = []
        for page in doc_data.pages:
            tb_bboxes = table_bboxes_by_page.get(page.page_number, [])
            page_layout = detector.process_page(page.blocks, tb_bboxes)
            layout_blocks.extend(page_layout)

        # 4. Reconstruct Reading Order
        order_reconstructor = ReadingOrderReconstructor()
        ordered_blocks = order_reconstructor.reconstruct(layout_blocks)

        # 5. Extract Images and Caption Proximity
        fitz_doc = fitz.open(filepath)
        image_extractor = ImageExtractor(filepath, settings.OUTPUT_DIR)
        images_meta = image_extractor.extract_images(fitz_doc, ordered_blocks)
        fitz_doc.close()

        # 6. Build Skeleton Tree
        builder = HierarchyBuilder()
        root_node = builder.build_tree(ordered_blocks)

        # 7. Assign Paragraphs and Tables
        assigner = ParagraphAssigner()
        orphans = assigner.assign(ordered_blocks, root_node, builder.heading_node_map)

        # 8. Enrich nodes with structured lists, tables, figures and calculate hashes
        # Flatten tree to process all nodes
        flat_nodes: List[TreeNode] = []
        def traverse(node: TreeNode):
            flat_nodes.append(node)
            for child in node.children:
                traverse(child)
        traverse(root_node)

        # 8a. Associate figures/images with the closest preceding node
        for img in images_meta:
            best_node = None
            best_page = -1
            best_y = -1.0
            
            for node in flat_nodes:
                if node.page_number < img.page_number:
                    if node.page_number > best_page:
                        best_node = node
                        best_page = node.page_number
                        best_y = node.bbox[1]
                elif node.page_number == img.page_number:
                    img_y = img.bbox[1]
                    node_y = node.bbox[1]
                    if node_y <= img_y:
                        if best_page < img.page_number or node_y > best_y:
                            best_node = node
                            best_page = node.page_number
                            best_y = node_y
            
            if not best_node:
                best_node = root_node
                
            best_node.figures.append({
                "image_idx": img.image_idx,
                "page_number": img.page_number,
                "bbox": list(img.bbox),
                "image_path": img.image_path,
                "caption_text": img.caption_text
            })

        # 8b. Match tables, extract structured lists, set body_text, and calculate hashes
        for node in flat_nodes:
            new_blocks = []
            for b in node.body_blocks:
                if b.block_type == "Table":
                    # Find matching table from pdfplumber using bbox overlap
                    matched_table = None
                    table_bbox = b.bbox
                    p_tables = tables_by_page.get(b.page_number, [])
                    for pt in p_tables:
                        bx0, by0, bx1, by1 = b.bbox
                        tx0, ty0, tx1, ty1 = pt["bbox"]
                        # Intersection check
                        ix0 = max(bx0, tx0)
                        iy0 = max(by0, ty0)
                        ix1 = min(bx1, tx1)
                        iy1 = min(by1, ty1)
                        if ix0 < ix1 and iy0 < iy1:
                            matched_table = pt["content"]
                            table_bbox = pt["bbox"]
                            break
                    
                    if matched_table:
                        # Add structured table data
                        node.tables.append({
                            "bbox": list(table_bbox),
                            "headers": matched_table.get("headers", []),
                            "rows": matched_table.get("rows", []),
                            "page_number": b.page_number
                        })
                        # Preserve backward compatibility text representation
                        b.text = f"[Structured Table Data: {json.dumps(matched_table)}]"
                
                new_blocks.append(b)
            node.body_blocks = new_blocks

            # Extract structured lists
            node.lists = assigner.extract_structured_lists(node.body_blocks)

            # Set body_text and compute content hash
            node.body_text = node.get_body_text()
            node.content_hash = ContentHasher.compute_hash(node.heading, node.get_body_text())

        # 9. Run Hierarchy Diagnostics (Validator)
        validator = DocumentValidator()
        validation_report = validator.validate(root_node, flat_nodes)

        # 10. Persist in SQL DB
        # Check if version exists already
        existing_doc = repo.get_document_by_version(db, document_name, version)
        if existing_doc:
            # Delete old version to allow clean overwrite/re-ingest of same version
            db.delete(existing_doc)
            db.commit()

        db_doc = repo.save_parsed_document(db, document_name, version, root_node, flat_nodes)

        # Prepare summary response
        return {
            "status": "success",
            "document_id": db_doc.id,
            "document_name": db_doc.name,
            "version": db_doc.version,
            "total_nodes": len(flat_nodes),
            "orphans_detected": len(orphans),
            "images_extracted": len(images_meta),
            "validation_report": validation_report.dict()
        }

    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Ingestion failed: {str(e)}")

@router.get("/api/documents/{doc_id}/browse", response_model=DocumentTreeResponse)
def browse_document_tree(
    doc_id: int,
    db: Session = Depends(get_db)
):
    """
    Returns the complete, hierarchical tree of sections/paragraphs for a document.
    """
    doc = repo.get_document_tree(db, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    tree = repo.assemble_tree(db, doc_id)
    
    # We find the document title from the root node
    title = "Untitled Document"
    if tree:
        title = tree[0]["heading"]

    return DocumentTreeResponse(
        document_id=doc.id,
        name=doc.name,
        version=doc.version,
        title=title,
        sections=tree
    )

@router.get("/api/documents/browse-latest", response_model=DocumentTreeResponse)
def browse_latest_document_tree(
    name: str = Query("CardioTrack CT-200", description="Document name"),
    version: Optional[int] = Query(None, description="Specific document version to browse (defaults to latest)"),
    db: Session = Depends(get_db)
):
    """
    Browse a specific version (or latest if not specified) of a document's hierarchical tree by name.
    """
    if version is None:
        version = repo.get_latest_document_version(db, name)
        if version is None:
            raise HTTPException(status_code=404, detail="No document found with that name")
        
    doc = repo.get_document_by_version(db, name, version)
    if not doc:
         raise HTTPException(status_code=404, detail=f"Document version {version} not found")
         
    tree = repo.assemble_tree(db, doc.id)
    title = tree[0]["heading"] if tree else "Untitled"
    return DocumentTreeResponse(
        document_id=doc.id,
        name=doc.name,
        version=doc.version,
        title=title,
        sections=tree
    )

@router.get("/api/nodes/{node_id}/diff", response_model=NodeDiffResponse)
def diff_node_versions(
    node_id: str,
    document_name: str = Query("CardioTrack CT-200", description="Document name"),
    v1: int = Query(1, description="Source version"),
    v2: int = Query(2, description="Target version"),
    db: Session = Depends(get_db)
):
    """
    Returns a unified diff summary of a section (heading, body) between two versions.
    """
    diff_report = repo.diff_node_versions(db, document_name, node_id, v1, v2)
    if "error" in diff_report:
        raise HTTPException(status_code=404, detail=diff_report["error"])
    return diff_report

@router.get("/api/documents/diff", response_model=DocumentDiffResponse)
def diff_document_versions(
    document_name: str = Query("CardioTrack CT-200", description="Document name"),
    v1: int = Query(1, description="Source version"),
    v2: int = Query(2, description="Target version"),
    db: Session = Depends(get_db)
):
    """
    Returns a document-wide diff summary listing all added, removed, modified, and unchanged nodes.
    """
    diff_report = repo.diff_document_versions(db, document_name, v1, v2)
    if "error" in diff_report:
        raise HTTPException(status_code=404, detail=diff_report["error"])
    return diff_report

@router.get("/api/documents/{doc_id}/search")
def search_document_nodes(
    doc_id: int,
    q: str = Query(..., min_length=2, description="Text search query"),
    db: Session = Depends(get_db)
):
    """
    Searches across section headings and body text for a document.
    """
    matches = repo.search_nodes(db, q, doc_id)
    return [
        {
            "id": m.id,
            "node_id": m.node_id,
            "heading": m.heading,
            "page_number": m.page_number,
            "snippet": m.body[:200] + "..." if len(m.body) > 200 else m.body
        }
        for m in matches
    ]

@router.get("/api/nodes/{node_id}", response_model=NodeTreeResponse)
def get_node_by_id(
    node_id: str,
    document_name: str = Query("CardioTrack CT-200", description="Document name"),
    version: Optional[int] = Query(None, description="Document version (defaults to latest)"),
    db: Session = Depends(get_db)
):
    """
    Retrieves a specific section node by its stable node_id, including all children, full text, and content hash.
    """
    if version is None:
        version = repo.get_latest_document_version(db, document_name)
        if version is None:
            raise HTTPException(status_code=404, detail="No document found with that name")
            
    doc = repo.get_document_by_version(db, document_name, version)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document version {version} not found")

    node_serialized = repo.get_node_by_id(db, node_id, doc.id)
    if not node_serialized:
        raise HTTPException(status_code=404, detail=f"Node '{node_id}' not found in document version {version}")

    return node_serialized

@router.post("/api/selections", response_model=SelectionResponse)
def create_selection(
    payload: SelectionCreate,
    db: Session = Depends(get_db)
):
    """
    Submits a set of stable node IDs as a named, version-pinned selection.
    """
    doc = repo.get_document_by_version(db, payload.name, payload.version)
    if not doc:
        # Fallback to checking document_id
        doc = repo.get_document_tree(db, payload.document_id)
        if not doc:
            raise HTTPException(status_code=404, detail="Document version not found")

    selection = repo.save_selection(
        db, 
        name=payload.name, 
        document_id=doc.id, 
        version=payload.version, 
        node_ids=payload.node_ids
    )

    # Get node string IDs
    saved_node_ids = [n.node_id for n in selection.nodes]

    return SelectionResponse(
        id=selection.id,
        name=selection.name,
        document_id=selection.document_id,
        version=selection.version,
        node_ids=saved_node_ids,
        created_at=selection.created_at
    )

@router.post("/api/selections/{selection_id}/generate-qa", response_model=SelectionQAResponse)
def generate_qa_test_cases(
    selection_id: str,
    db: Session = Depends(get_db)
):
    """
    Generates 3-5 QA test cases from the selection's pinned section content.
    Enforces structured JSON output from LLM (Gemini 2.5 Flash) with retries,
    or falls back to a content-aware mocked engine if no API key exists.
    """
    selection = repo.get_selection(db, selection_id)
    if not selection:
        raise HTTPException(status_code=404, detail="Selection not found")

    # Generate QA for each node in the selection
    generations_status = []
    
    for node in selection.nodes:
        # Node contains heading and body
        heading_text = node.heading
        body_text = node.body
        node_id = node.node_id
        content_hash = node.content_hash

        # Run LLM generation with retry logic
        test_cases_list = []
        
        # 1. Check if Gemini API key exists
        if settings.GEMINI_API_KEY:
            # We use google-genai client
            try:
                from google import genai
                from google.genai import types
                
                client = genai.Client(api_key=settings.GEMINI_API_KEY)
                
                prompt = (
                    f"You are an expert QA Engineer for medical devices.\n"
                    f"Generate 3 to 5 concrete QA test cases based on the following section from a user manual:\n\n"
                    f"Section: {heading_text}\n"
                    f"Content:\n{body_text}\n\n"
                    f"Return ONLY a JSON list of objects. Each object must have fields:\n"
                    f"- 'test_case_id': a string ID (e.g. 'tc_001')\n"
                    f"- 'title': test case title\n"
                    f"- 'steps': a list of strings outlining the verification steps\n"
                    f"- 'expected_result': the expected outcome.\n"
                )

                # Retry loop up to 3 times
                success = False
                for attempt in range(3):
                    try:
                        response = client.models.generate_content(
                            model='gemini-2.5-flash',
                            contents=prompt,
                            config=types.GenerateContentConfig(
                                response_mime_type="application/json",
                                response_schema=TestCaseList,
                                temperature=0.1
                            )
                        )
                        raw_json = response.text.strip()
                        parsed = json.loads(raw_json)
                        tcs = []
                        if isinstance(parsed, dict) and "test_cases" in parsed:
                            tcs = parsed["test_cases"]
                        elif isinstance(parsed, list):
                            tcs = parsed
                            
                        if tcs:
                            test_cases_list = [
                                TestCase(
                                    test_case_id=tc.get("test_case_id", f"tc_{i+1}"),
                                    title=tc.get("title", "Verify Specification"),
                                    steps=tc.get("steps", ["Read manual details"]),
                                    expected_result=tc.get("expected_result", "Matches specification")
                                )
                                for i, tc in enumerate(tcs)
                            ]
                            success = True
                            break
                    except Exception:
                        continue
                
                if not success:
                    raise Exception("Failed to generate valid structured test cases after 3 attempts.")

            except Exception as e:
                # If real LLM fails, we fall back to mock to preserve usability
                test_cases_list = generate_local_test_cases(node_id, heading_text, body_text)
        else:
            # Fallback to content-aware mocked engine
            test_cases_list = generate_local_test_cases(node_id, heading_text, body_text)

        # Save to NoSQL-like SQLite table
        # We store test cases as a list of dicts
        tc_dicts = [tc.dict() for tc in test_cases_list]
        repo.save_generation(db, selection_id, node_id, content_hash, tc_dicts)

        generations_status.append(
            TestCaseGenerationResponse(
                node_id=node_id,
                node_heading=heading_text,
                content_hash=content_hash,
                is_stale=False,
                staleness_reason="Up to date.",
                test_cases=test_cases_list
            )
        )

    return SelectionQAResponse(
        selection_id=selection.id,
        selection_name=selection.name,
        document_version=selection.version,
        is_stale=False,
        generations=generations_status
    )

@router.get("/api/selections/{selection_id}/qa-status", response_model=SelectionQAResponse)
def get_selection_qa_status(
    selection_id: str,
    db: Session = Depends(get_db)
):
    """
    Fetches the selection's generated test cases and checks their staleness
    against the latest document version.
    """
    is_stale, generations = repo.check_selection_staleness(db, selection_id)
    
    selection = repo.get_selection(db, selection_id)
    if not selection:
        raise HTTPException(status_code=404, detail="Selection not found")

    tc_gens = [
        TestCaseGenerationResponse(
            node_id=g["node_id"],
            node_heading=g["node_heading"],
            content_hash=g["content_hash"],
            is_stale=g["is_stale"],
            staleness_reason=g.get("staleness_reason"),
            test_cases=[TestCase(**tc) for tc in g["test_cases"]]
        )
        for g in generations
    ]

    return SelectionQAResponse(
        selection_id=selection_id,
        selection_name=selection.name,
        document_version=selection.version,
        is_stale=is_stale,
        generations=tc_gens
    )

@router.get("/api/nodes/{node_id}/qa-status", response_model=List[TestCaseGenerationResponse])
def get_node_qa_status(
    node_id: str,
    document_name: str = Query("CardioTrack CT-200", description="Document name"),
    db: Session = Depends(get_db)
):
    """
    Fetches previously generated QA test cases by a specific node_id and checks their staleness
    against the latest version of the document.
    """
    generations = repo.get_generations_by_node_id(db, node_id, document_name)
    return [
        TestCaseGenerationResponse(
            node_id=g["node_id"],
            node_heading=g["node_heading"],
            content_hash=g["content_hash"],
            is_stale=g["is_stale"],
            staleness_reason=g.get("staleness_reason"),
            test_cases=[TestCase(**tc) for tc in g["test_cases"]]
        )
        for g in generations
    ]
