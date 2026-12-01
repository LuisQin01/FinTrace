from dataclasses import dataclass
from pathlib import Path
import os


@dataclass(frozen=True)
class Settings:
    runtime_dir: Path
    provider: str = 'openai-compatible'
    base_url: str = ''
    model: str = ''
    api_key: str = ''
    model_calls: int = 4
    tool_calls: int = 8
    timeout_seconds: float = 90

    @property
    def model_configured(self):
        return bool(self.base_url and self.model and self.api_key)

    @classmethod
    def from_env(cls):
        return cls(runtime_dir=Path(os.getenv('FINTRACE_DATA_DIR', 'runtime')).resolve(),
                   provider=os.getenv('LLM_PROVIDER', 'openai-compatible'),
                   base_url=os.getenv('LLM_BASE_URL', ''), model=os.getenv('LLM_MODEL', ''),
                   api_key=os.getenv('LLM_API_KEY', ''))
