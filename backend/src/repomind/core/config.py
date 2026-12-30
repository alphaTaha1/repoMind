"""Application settings, loaded from the environment and ``backend/.env``."""

from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path

from pydantic import Field, HttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[3]


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    """Validated runtime configuration. Variables use the ``REPOMIND_`` prefix."""

    model_config = SettingsConfigDict(
        env_prefix="REPOMIND_",
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="forbid",
        frozen=True,
    )

    ollama_base_url: HttpUrl = HttpUrl("http://127.0.0.1:11434")
    generation_model: str = Field(default="qwen2.5:3b-instruct", min_length=1)
    embedding_model: str = Field(default="nomic-embed-text", min_length=1)
    ollama_timeout_seconds: float = Field(default=5.0, gt=0)
    embedding_timeout_seconds: float = Field(default=180.0, gt=0)
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    data_dir: Path = Field(default=Path("../data"), validate_default=True)
    max_file_bytes: int = Field(default=1_000_000, gt=0)

    @field_validator("ollama_base_url")
    @classmethod
    def require_local_ollama(cls, value: HttpUrl) -> HttpUrl:
        """Refuse remote hosts so that source code never leaves this machine."""
        if value.host is None or not _is_loopback(value.host):
            raise ValueError("Ollama must run on this machine (localhost or a loopback address)")
        return value

    @field_validator("generation_model", "embedding_model")
    @classmethod
    def require_local_model(cls, value: str) -> str:
        """Refuse cloud models: a local Ollama server would forward source code to them."""
        tag = value.lower().rpartition(":")[2]
        if tag == "cloud" or tag.endswith("-cloud"):
            raise ValueError("Cloud models are not allowed; choose a model that runs locally")
        return value

    @field_validator("data_dir")
    @classmethod
    def resolve_data_dir(cls, value: Path) -> Path:
        """Resolve against the backend folder, so the working directory does not matter."""
        return (BACKEND_DIR / value).resolve()

    @property
    def database_path(self) -> Path:
        return self.data_dir / "repomind.sqlite3"

    @property
    def vector_path(self) -> Path:
        return self.data_dir / "chroma"


@lru_cache
def get_settings() -> Settings:
    return Settings()
