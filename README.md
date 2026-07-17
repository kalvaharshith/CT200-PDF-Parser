# CardioTrack CT-200 Document Parser & QA Traceability API

This project implements a modular, production-ready document ingestion and parsing pipeline in Python. It parses structured engineering or regulatory manuals (specifically the CardioTrack CT-200 upper-arm blood pressure monitor PDF manuals) into a logical section hierarchy tree. It also exposes a FastAPI backend that persists the extracted tree, manages document versions, pins selections, generates QA test-case ideas, and detects when existing test cases become stale as manuals change.

---

## 🚀 Key Features

*   **PDF Hierarchical Parser**: Uses PyMuPDF and Layout heuristics to convert raw pages into a structural tree up to H4.
*   **Version Control & Diffs**: Generates side-by-side node diffs and document-wide diff analyses using content hashes.
*   **Dual LLM / Local QA Generation**: Enforces structured outputs via Gemini 2.5 Flash if `GEMINI_API_KEY` is set, or automatically falls back to an intelligent, rule-based **Local QA Generator** when offline.
*   **Dual Database Abstraction**: Persists structured documents in local SQLite, and uses `StorageRepository` (auto-falling back from **MongoDB** to local **JSON files** in `storage/` if offline) for QA generation storage.

---

## 📂 Folder Structure

```
project/
├── app/
│   ├── config.py         # App directories, parameters, and API configuration
│   ├── database.py       # SQLite connection and SQLAlchemy session pool
│   ├── repository.py     # Database CRUD (versioning, matching, diffing, selections, staleness)
│   ├── routes.py         # FastAPI endpoints for ingestion, browsing, selections, diffs, and LLM
│   ├── storage.py        # StorageRepository abstraction (Mongo vs JSON fallback)
│   ├── local_generator.py# Local Rule-Based QA Test Case Generator (offline fallback)
│   └── main.py           # Application entrypoint
├── models/
│   ├── db_models.py      # SQLAlchemy schemas (Document, Node, Selection, Generation)
│   └── schemas.py        # Pydantic serialization models for requests/responses
├── parser/
│   ├── pdf_loader.py       # PyMuPDF engine extracting text spans, positions, fonts, and sizes
│   ├── layout_detector.py  # Spatial heuristics classifying blocks (Title, Heading, Table, List, Paragraph)
│   ├── reading_order.py    # Geometric re-sorting sorting vertical/horizontal block flows
│   ├── heading_detector.py # Heading level resolution, parsing section numbers (1.1, 2.1.1.1)
│   ├── hierarchy_builder.py# Document skeleton assembly establishing parent-child-sibling relationships
│   ├── paragraph_assigner.py # Contextual linking of paragraphs, lists, and tables to headings
│   ├── table_extractor.py  # pdfplumber table extraction exporting tabular grids as JSON structures
│   ├── image_extractor.py  # Image locator and proximity caption association
│   ├── hashing.py          # SHA256 content hashing for change detection
│   └── validator.py        # Pipeline validator detecting broken structures, gaps, and orphans
├── tests/
│   ├── conftest.py       # In-memory SQLite session and TestClient fixtures
│   ├── test_parser.py    # Unit tests for heading levels, tree builds, list detections, validator
│   ├── test_api.py       # Integration tests for Ingest, Browse, Diff, Selections, Staleness
├── requirements.txt      # Python dependencies
├── ARCHITECTURE.md       # Technical architecture explanation
└── README.md             # This document
```

---

## 🛠️ Offline-First Architecture

This application is designed to run completely offline on a fresh machine with zero external service configuration.

### 1. Database Storage Fallback (SQLite + JSON/MongoDB)
*   **Metadata**: Managed via a local `sqlite_data.db` file.
*   **QA Generations**: Stored using the `StorageRepository` abstraction:
    *   **MongoDB**: If the `MONGODB_URI` environment variable is set and a connection can be established, the system stores generations in MongoDB.
    *   **JSON Storage**: If MongoDB is unavailable or connection fails, the system automatically falls back to storing generations as standalone JSON files in the local `storage/` directory.

### 2. QA Generator Fallback (Gemini / Local QA)
*   **Gemini 2.5 Flash**: If `GEMINI_API_KEY` is provided, structured JSON test cases are generated using the Google GenAI SDK.
*   **Local QA Generator**: If the key is missing or offline, the app switches to `local_generator.py` which extracts specifications, error codes, ranges, and warning thresholds from the selected section to construct 3-5 high-quality, realistic, and formatted QA test cases containing:
    *   *Title*
    *   *Preconditions*
    *   *Steps*
    *   *Expected Result*
    *   *Priority*
    *   *Requirement Reference*

---

## 💻 Installation & Setup

1.  **Prerequisites**: Python 3.10+
2.  **Install Dependencies**:
    ```bash
    pip install -r requirements.txt
    ```
3.  **Run Server**:
    ```bash
    uvicorn app.main:app --reload
    ```
    The server will start at `http://127.0.0.1:8000`. No database installation or API configuration is required!

---

## 🧪 Testing

Execute all integration and unit tests using pytest:
```bash
python -m pytest -v tests/
```
All tests will pass successfully offline without requiring any API keys or database servers.
