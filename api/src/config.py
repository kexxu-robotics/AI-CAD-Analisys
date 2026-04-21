from pathlib import Path
from typing import List
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    BINARY_PATH: Path
    TMP_DIR: Path
    
    LOG_LEVEL: str = "INFO"
    
    MAX_FILE_SIZE_MB: int = 500
    PROCESS_TIMEOUT_SECONDS: int = 900
    CHUNK_SIZE_MB: int = 1
    MAX_CONCURRENT_JOBS: int = 3
    
    CORS_ORIGINS: str | List[str]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: str | List[str]) -> List[str]:
        if isinstance(v, str):
            return [i.strip() for i in v.split(",")]
        return v

settings = Settings()