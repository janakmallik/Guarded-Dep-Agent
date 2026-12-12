from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    deepseek_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_base_url: str = "https://api.deepseek.com"
    llm_timeout_seconds: int = 60

    postgres_url: str = "postgresql://dep:dep@localhost:5432/dep_agent"

    tracing_enabled: int = 0
    phoenix_collector_endpoint: str = "http://localhost:6006"

    sandbox_image: str = "guarded-dep-agent-sandbox:0.1.0"
    sandbox_network_whitelist: str = "pypi.org,files.pythonhosted.org"

    max_steps: int = 30
    max_tokens: int = 200_000
    approval_timeout_seconds: int = 86_400

    approval_api_host: str = "0.0.0.0"
    approval_api_port: int = 8000
    approval_api_token: str = "change-me"

    @property
    def network_whitelist(self) -> list[str]:
        return [h.strip() for h in self.sandbox_network_whitelist.split(",") if h.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
