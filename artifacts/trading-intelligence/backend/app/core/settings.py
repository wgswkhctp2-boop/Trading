from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: Literal["development", "production"] = Field(
        default="development",
        validation_alias="APP_ENV",
    )
    demo_mode: Literal[True] = Field(default=True, validation_alias="DEMO_MODE")
    trading_execution_enabled: Literal[False] = Field(
        default=False,
        validation_alias="TRADING_EXECUTION_ENABLED",
    )
    # Architecture v2: no LLM call happens at runtime unless this is switched on deliberately.
    # Even then the only runtime LLM is the Critic, and only for an entry candidate.
    agents_enabled: bool = Field(default=False, validation_alias="AGENTS_ENABLED")
    # The Debate Room is an offline research script. It can never be served over HTTP.
    debate_offline: Literal[True] = Field(default=True, validation_alias="DEBATE_OFFLINE")
    critic_model: str = Field(default="claude-haiku-5-5", validation_alias="CRITIC_MODEL")
    debate_model: str = Field(default="claude-opus-5-5", validation_alias="DEBATE_MODEL")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
