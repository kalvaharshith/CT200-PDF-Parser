# Assignment Approach Document: CardioTrack CT-200 Document Ingestion, Version Control, & QA Traceability Pipeline

---

## 1. Executive Summary & Objectives

The goal of this project is to build a modular, production-ready, and reliable **Document Ingestion and Parsing Pipeline** for CardioTrack CT-200 blood pressure monitor manuals. Manuals undergo frequent updates, making manual QA test case updates slow and error-prone. 

This solution parses PDFs into structured, versioned hierarchical trees, links QA test cases to specific document sections, tracks section updates using stable IDs and content hashes, and alerts developers when existing test cases become stale.

### Core Architecture Components
1. **Hierarchical Document Ingestion Pipeline**: Extracts text, tables, lists, and images from PDFs, classifies layout elements, sorts reading flows, and builds a nested section tree (up to H4).
2. **Metadata & Relationship Persistence**: Stores document trees in SQLite (using SQLAlchemy) with stable path-based node identifiers.
3. **Version Control & Change Traceability**: Detects edits, insertions, or deletions of section nodes across manual versions by computing SHA256 hashes of headings, paragraphs, and serialized tables.
4. **Structured QA Generation**: Leverages Gemini (with Structured Output and retry logic) or an offline content-aware mock engine to generate 3–5 targeted QA test cases per selected section.
5. **Staleness Auditing**: Identifies which QA test cases are out-of-date after a new manual version is uploaded.

---

## 2. Ingestion & Parsing Pipeline Workflow

The parsing pipeline processes PDF documents through a series of modular stages:

```mermaid
flowchart TD
    PDF[Raw PDF Document] --> Loader[pdf_loader.py: PyMuPDF Block Extractor]
    PDF --> TableExt[table_extractor.py: pdfplumber Table Extractor]
    
    Loader --> |Raw Text Blocks & Spans| Layout[layout_detector.py: Block Classifier]
    TableExt --> |Table Bounding Boxes & JSON Data| Layout
    
    Layout --> |Classified Layout Blocks| Order[reading_order.py: Geometric Re-sorting]
    Order --> |Ordered Layout Blocks| Skeleton[hierarchy_builder.py: Tree Builder]
    
    Skeleton --> |Document Skeleton Tree| Assigner[paragraph_assigner.py: Text Attacher]
    Order --> |Body & List Blocks| Assigner
    
    Assigner --> |Assembled Document Tree| Hash[hashing.py: SHA256 Node Content Hasher]
    TableExt --> |Tabular JSON| Hash
    
    Hash --> |Hashed Node Tree| Val[validator.py: Hierarchy Diagnostics]
    Val --> |Validation Report| DB[(sqlite_data.db: SQLAlchemy Persistence)]
```

### Modular Stage Descriptions

#### 1. PDF Loading (`pdf_loader.py`)
Uses **PyMuPDF (fitz)** to load the document. It extracts raw text blocks along with detailed metadata (spans, coordinates, font names, font sizes, weights, and text colors) to preserve structural context.

#### 2. Layout Classification (`layout_detector.py`)
Classifies text blocks into structural types (Title, Heading, Paragraph, List, Table, Image, Caption, and Header/Footer).
* **Heuristics**: Uses font size thresholding, bold weight flags, and text patterns.
* **Table Overlap Filtering**: Text blocks that fall inside the bounding boxes of tables detected by `pdfplumber` are classified as `Table` blocks to prevent text duplication.

#### 3. Reading Order Reconstruction (`reading_order.py`)
Prevents reading flow errors by clustering blocks into visual line rows based on vertical overlap (Y-axis), then sorting each row from left to right (X-axis). This supports clean single-column reconstruction and handles multi-column pages.

#### 4. Heading Level Resolution (`heading_detector.py`)
Resolves font styling and numbering inconsistencies:
* Uses regex patterns (e.g., `^\d+\.\d+` matching `1.1`, `2.1.1.1`) to identify section numbers.
* Maps headings to levels (0 = Title, 1 = H1, 2 = H2, 3 = H3, 4 = H4) by combining numbering paths with font sizes.

#### 5. Hierarchy Tree Construction (`hierarchy_builder.py`)
Constructs a parent-child skeleton tree from the resolved headings.
* **Stable Node IDs**: Instead of random UUIDs, section node IDs are determined by their numbering path (e.g., `sec_2_1_1_1` for section *2.1.1.1*). This stable path-based identifier is key for cross-version change tracking.
* **Title Fallbacks**: Automatically inserts a root node if the PDF lacks an explicit title block.

#### 6. Paragraph, List, and Table Attacher (`paragraph_assigner.py`)
Performs a sequential sweep to link body text blocks (paragraphs, list items, tables) to their nearest preceding heading node.
* **Orphan Detection**: Captures text blocks that appear before any heading (such as cover page notes) and flags them for diagnostic logging.
* **List Serialization**: Groups contiguous list blocks into structured JSON lists.

#### 7. Table Extraction (`table_extractor.py`)
Uses `pdfplumber` to extract tables, resolve column spans, merge cells, and export the grid into a structured JSON format:
```json
{
  "headers": ["Parameter", "Specification"],
  "rows": [
    ["Pulse Rate Range", "40 - 199 beats/min"],
    ["Cuff Pressure Range", "0 - 299 mmHg"]
  ]
}
```
This structured data is attached to the parent node and included in the content hash.

#### 8. Image & Caption Association (`image_extractor.py`)
Extracts raster images, saves them to disk, and matches each image with its closest caption block using vertical distance checks on the same page.

#### 9. Content Hashing (`hashing.py`)
Normalizes whitespaces and calculates a **SHA256 hash** of the combined heading, body paragraphs, and serialized table/list data for each node:
$$\text{Content Hash} = \text{SHA256}(\text{Heading} + \text{Body Paragraphs} + \text{Serialized Tables/Lists})$$

#### 10. Pipeline Diagnostics (`validator.py`)
Audits the assembled document tree before persistence, identifying structural gaps:
* **Skipped Numberings**: e.g., Section 1.1 followed immediately by Section 1.3.
* **Broken Hierarchies**: e.g., An H1 node directly nesting an H3 child without an intervening H2 parent.

---

## 3. Database Architecture & Data Models

The system uses an SQLite database with SQLAlchemy ORM schemas to manage document versions, nodes, selections, and QA generations.

```mermaid
erDiagram
    Document {
        int id PK
        string name
        int version
        datetime created_at
    }
    Node {
        int id PK
        string node_id "Stable Path ID (e.g., sec_2_1_1_1)"
        int document_id FK
        int level
        string heading
        text body
        int page_number
        string bbox "JSON Bounding Box"
        string content_hash
        int parent_id FK
        int depth
    }
    Selection {
        string id PK "UUID"
        string name
        int document_id FK
        int version
        datetime created_at
    }
    Generation {
        string id PK "gen_selectionId_nodeId"
        string selection_id FK
        string node_id "Stable Node ID"
        string content_hash "Hash at Gen Time"
        text test_cases "JSON Serialized"
        datetime created_at
        boolean is_stale
    }

    Document ||--o{ Node : "contains"
    Node ||--o{ Node : "parent/child self-reference"
    Selection }o--o{ Node : "selection_node association"
    Selection ||--o{ Generation : "stores"
```

### Table Schema Highlights

1. **`documents`**: Tracks manual metadata (name, version, upload timestamp).
2. **`nodes`**: Stores parsed section nodes. Contains `node_id` (stable path ID) and `parent_id` (self-referencing foreign key to rebuild the tree). Serialized properties (tables, lists, figures) are stored as JSON strings.
3. **`selections`**: Binds a user's chosen section node IDs to a specific document version.
4. **`generations`**: Persists generated QA test cases. Key fields include:
   * `content_hash`: The node's content hash at the time of test case generation.
   * `is_stale`: A boolean flag indicating if the underlying section has changed in a newer manual version.

---

## 4. Change Tracking & Staleness Logic

The pipeline tracks changes across document versions using stable, path-based node IDs (`sec_x_y_z`) rather than database primary keys.

```
Version 1 (Ingested)
  └── sec_2_1_1_1 (Battery Life)
        ├── Content Hash: 9e8a7f...
        └── Generated QA Test Cases (Hash pinned to 9e8a7f...)

Version 2 (Ingested) - Low battery warning threshold changes from 15% to 10%
  └── sec_2_1_1_1 (Battery Life)
        └── Content Hash: 4b2c1d... (New text detected)
        
Staleness Audit Run:
  Compare: Gen Hash (9e8a7f...) != Latest Node Hash (4b2c1d...)
  Action: Flag Gen is_stale = True, Alert User.
```

### Change Analysis Matrix

| Scenario | Change Detection Mechanics | Impact on QA Selection / Test Cases |
| :--- | :--- | :--- |
| **Section Content Modified** | Node ID (`sec_2_1_1_1`) exists in both V1 and V2, but `content_hash` differs. | Test cases for `sec_2_1_1_1` are flagged as **Stale (`is_stale = true`)**. Diff highlights content changes. |
| **Section Deleted** | Node ID (`sec_2_1_1_1`) exists in V1, but is missing in V2. | Selection is flagged as **Stale**. Generation status indicates **Deleted Section**. |
| **Section Added** | New Node ID appears in V2. | No impact on existing selections. The new section is available for selection in V2. |
| **Section Hierarchy Shifted** | Heading text is identical, but numbering shifts (e.g., `2.1.1` becomes `2.1.2`). | The old ID is treated as deleted, and a new node ID is created. The old selection is flagged as **Stale**. |

---

## 5. QA Test Case Generation Engine

The FastAPI backend uses **Gemini 2.5 Flash** to generate structured QA test cases.

### LLM Prompt Design & Constraint Enforcement
```
System Role: You are an expert QA Engineer for medical devices.
Task: Generate 3 to 5 concrete QA test cases based on the provided user manual section.
Format: Return ONLY a JSON list of objects with the following fields:
  - 'test_case_id': string ID (e.g. 'tc_001')
  - 'title': test case title
  - 'steps': array of verification steps
  - 'expected_result': expected outcome
```

### Resilience & Mock Mode Fallback
1. **Structured Outputs**: The API configures `response_mime_type="application/json"` to ensure the model output matches the target JSON schema.
2. **Retry Mechanism**: Implements a 3-pass retry loop in the generation endpoint to handle network drops or parsing errors.
3. **Offline Mock Mode**: If no `GEMINI_API_KEY` is present in the environment variables, the server falls back to an offline generation engine. This engine matches sections (e.g., *Specifications, Error Codes, Intended Use, Inflation*) to generate realistic test cases.

---

## 6. Technical Edge Cases Handled

* **Multi-Column Layouts**: The pipeline uses vertical overlap clustering (Y-axis line bands) and horizontal sorting (X-axis) to process single and multi-column pages in the correct reading order.
* **Formatting Inconsistencies**: Font size irregularities are handled by combining style attributes with regex numbering patterns to resolve the correct hierarchy depth.
* **Tabular Data Changes**: Tables are extracted as structured JSON rather than raw text. Changes to individual cell values directly alter the parent node's SHA256 content hash, flagging linked test cases as stale.
* **Network & API Resilience**: Gemini integrations run within a 3-pass retry safety loop and automatically fall back to a local, rules-based engine when offline or if the API key is missing.
