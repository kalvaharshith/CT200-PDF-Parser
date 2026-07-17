import os
from typing import Optional

class Settings:
    # Resolve the project root dynamically (parent of app directory)
    BASE_DIR: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    
    # Database
    DATABASE_URL: str = os.getenv("DATABASE_URL", f"sqlite:///{os.path.join(BASE_DIR, 'sqlite_data.db')}")
    
    # Directories
    WORKSPACE_DIR: str = os.getenv("WORKSPACE_DIR", BASE_DIR)
    OUTPUT_DIR: str = os.path.join(WORKSPACE_DIR, "output")
    LOG_DIR: str = os.path.join(WORKSPACE_DIR, "logs")
    
    # Gemini API Key
    GEMINI_API_KEY: Optional[str] = os.getenv("GEMINI_API_KEY", None)
    
    # MongoDB
    MONGODB_URI: Optional[str] = os.getenv("MONGODB_URI", None)
    STORAGE_DIR: str = os.path.join(WORKSPACE_DIR, "storage")

settings = Settings()

# Ensure directories exist
os.makedirs(settings.OUTPUT_DIR, exist_ok=True)
os.makedirs(settings.LOG_DIR, exist_ok=True)
os.makedirs(settings.STORAGE_DIR, exist_ok=True)
