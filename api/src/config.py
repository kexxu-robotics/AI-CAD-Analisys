from pathlib import Path
from typing import List
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    BINARY_PATH: Path = Path("/app/engine_bin")
    TMP_DIR: Path = Path("tmp")
    
    LOG_LEVEL: str = "INFO"
    
    MAX_FILE_SIZE_MB: int = 500
    PROCESS_TIMEOUT_SECONDS: int = 900
    CHUNK_SIZE_MB: int = 1
    MAX_CONCURRENT_JOBS: int = 3
    
    CORS_ORIGINS: str | List[str] = "*"

    VLM_BASE_URL: str = ""
    VLM_MODEL: str = ""
    VLM_API_KEY: str = ""
    VLM_TIMEOUT_SECONDS: int = 120
    VLM_MAX_REGIONS: int = 50
    VLM_STREAM: bool = False
    VLM_MAX_BODY_MB: int = Field(default=32, gt=0)
    ASK_MAX_FILE_SIZE_MB: int = 20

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
