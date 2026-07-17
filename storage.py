import os
import json
import logging
from datetime import datetime
from typing import List, Dict, Any, Optional

logger = logging.getLogger("app.storage")

class StorageRepository:
    """Base class for QA test case storage abstraction."""
    def save_generation(self, selection_id: str, node_id: str, content_hash: str, test_cases: List[Dict[str, Any]], is_stale: bool = False) -> Dict[str, Any]:
        raise NotImplementedError

    def get_generations_by_selection(self, selection_id: str) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def get_generations_by_node(self, node_id: str) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def mark_generation_stale(self, selection_id: str, node_id: str, is_stale: bool) -> None:
        raise NotImplementedError

class MongoRepository(StorageRepository):
    """MongoDB implementation of the QA storage repository."""
    def __init__(self, uri: str):
        # Import dynamically to avoid crash if pymongo is not installed
        import pymongo
        self.client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=2000)
        # Ping database to verify active connection
        self.client.admin.command('ping')
        self.db = self.client["cardiotrack"]
        self.collection = self.db["generations"]
        logger.info("Connected successfully to MongoDB")

    def save_generation(self, selection_id: str, node_id: str, content_hash: str, test_cases: List[Dict[str, Any]], is_stale: bool = False) -> Dict[str, Any]:
        doc_id = f"gen_{selection_id}_{node_id}"
        doc = {
            "_id": doc_id,
            "selection_id": selection_id,
            "node_id": node_id,
            "content_hash": content_hash,
            "test_cases": test_cases,
            "created_at": datetime.utcnow().isoformat(),
            "is_stale": is_stale
        }
        self.collection.replace_one({"_id": doc_id}, doc, upsert=True)
        return doc

    def get_generations_by_selection(self, selection_id: str) -> List[Dict[str, Any]]:
        docs = list(self.collection.find({"selection_id": selection_id}))
        # Map fields for SQL compatibility
        for doc in docs:
            doc["id"] = doc.pop("_id")
        return docs

    def get_generations_by_node(self, node_id: str) -> List[Dict[str, Any]]:
        docs = list(self.collection.find({"node_id": node_id}))
        for doc in docs:
            doc["id"] = doc.pop("_id")
        return docs

    def mark_generation_stale(self, selection_id: str, node_id: str, is_stale: bool) -> None:
        doc_id = f"gen_{selection_id}_{node_id}"
        self.collection.update_one({"_id": doc_id}, {"$set": {"is_stale": is_stale}})

class JsonRepository(StorageRepository):
    """Local JSON file-based implementation of the QA storage repository."""
    def __init__(self, storage_dir: str):
        self.storage_dir = storage_dir
        os.makedirs(self.storage_dir, exist_ok=True)
        logger.info(f"Initialized JsonRepository using storage directory: {self.storage_dir}")

    def _get_filepath(self, selection_id: str, node_id: str) -> str:
        # Sanitize filename components
        s_id = "".join(c for c in selection_id if c.isalnum() or c in "-_")
        n_id = "".join(c for c in node_id if c.isalnum() or c in "-_")
        return os.path.join(self.storage_dir, f"gen_{s_id}_{n_id}.json")

    def save_generation(self, selection_id: str, node_id: str, content_hash: str, test_cases: List[Dict[str, Any]], is_stale: bool = False) -> Dict[str, Any]:
        filepath = self._get_filepath(selection_id, node_id)
        doc = {
            "id": f"gen_{selection_id}_{node_id}",
            "selection_id": selection_id,
            "node_id": node_id,
            "content_hash": content_hash,
            "test_cases": test_cases,
            "created_at": datetime.utcnow().isoformat(),
            "is_stale": is_stale
        }
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2, ensure_ascii=False)
        return doc

    def get_generations_by_selection(self, selection_id: str) -> List[Dict[str, Any]]:
        generations = []
        if not os.path.exists(self.storage_dir):
            return []
        prefix = f"gen_{selection_id}_"
        for filename in os.listdir(self.storage_dir):
            if filename.startswith(prefix) and filename.endswith(".json"):
                filepath = os.path.join(self.storage_dir, filename)
                try:
                    with open(filepath, "r", encoding="utf-8") as f:
                        generations.append(json.load(f))
                except Exception as e:
                    logger.error(f"Error reading JSON generation file {filename}: {e}")
        return generations

    def get_generations_by_node(self, node_id: str) -> List[Dict[str, Any]]:
        generations = []
        if not os.path.exists(self.storage_dir):
            return []
        suffix = f"_{node_id}.json"
        for filename in os.listdir(self.storage_dir):
            if filename.startswith("gen_") and filename.endswith(suffix):
                filepath = os.path.join(self.storage_dir, filename)
                try:
                    with open(filepath, "r", encoding="utf-8") as f:
                        generations.append(json.load(f))
                except Exception as e:
                    logger.error(f"Error reading JSON generation file {filename}: {e}")
        return generations

    def mark_generation_stale(self, selection_id: str, node_id: str, is_stale: bool) -> None:
        filepath = self._get_filepath(selection_id, node_id)
        if os.path.exists(filepath):
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    doc = json.load(f)
                doc["is_stale"] = is_stale
                with open(filepath, "w", encoding="utf-8") as f:
                    json.dump(doc, f, indent=2, ensure_ascii=False)
            except Exception as e:
                logger.error(f"Error updating staleness in JSON generation file: {e}")

_storage_repo_instance: Optional[StorageRepository] = None

def get_storage_repository() -> StorageRepository:
    """Factory to get the correct storage repository based on availability."""
    global _storage_repo_instance
    if _storage_repo_instance is not None:
        return _storage_repo_instance

    from app.config import settings
    # Try using MONGODB_URI if provided in environment/settings
    mongodb_uri = getattr(settings, "MONGODB_URI", None) or os.getenv("MONGODB_URI", None)

    if mongodb_uri:
        try:
            _storage_repo_instance = MongoRepository(mongodb_uri)
            return _storage_repo_instance
        except Exception as e:
            logger.warning(f"Could not connect to MongoDB at URI: {mongodb_uri}. Error: {e}. Falling back to JsonRepository.")

    # Fallback to local JsonRepository
    storage_dir = getattr(settings, "STORAGE_DIR", os.path.join(settings.BASE_DIR, "storage"))
    _storage_repo_instance = JsonRepository(storage_dir)
    return _storage_repo_instance
