from typing import Literal

from pydantic import Field, SecretStr, model_validator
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

    # The offline strategy pair (research/agent_pair.py). Any service with an OpenAI-compatible
    # /chat/completions address works; model names are the ones that service uses.
    llm_base_url: str = Field(
        default="https://api.anthropic.com/v1", validation_alias="LLM_BASE_URL"
    )
    llm_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="LLM_API_KEY")
    builder_model: str = Field(default="claude-opus-5-5", validation_alias="BUILDER_MODEL")
    reviewer_model: str = Field(default="claude-opus-5-5", validation_alias="REVIEWER_MODEL")

    # "capital": EURUSD pipeline cycles read real prices from a Capital.com demo account.
    # Every other symbol stays simulated.
    market_data_source: Literal["demo", "capital"] = Field(
        default="demo", validation_alias="MARKET_DATA_SOURCE"
    )
    capital_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="CAPITAL_API_KEY")
    capital_identifier: SecretStr = Field(
        default=SecretStr(""), validation_alias="CAPITAL_IDENTIFIER"
    )
    # The custom password set for the API key, not the account's login password.
    capital_api_password: SecretStr = Field(
        default=SecretStr(""), validation_alias="CAPITAL_API_PASSWORD"
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Validation errors reach the server log; they must not repeat secret values.
        hide_input_in_errors=True,
    )

    @model_validator(mode="after")
    def _capital_needs_credentials(self) -> "Settings":
        if self.market_data_source == "capital":
            required = {
                "CAPITAL_API_KEY": self.capital_api_key,
                "CAPITAL_IDENTIFIER": self.capital_identifier,
                "CAPITAL_API_PASSWORD": self.capital_api_password,
            }
            missing = [name for name, value in required.items() if not value.get_secret_value()]
            if missing:
                raise ValueError(f"MARKET_DATA_SOURCE=capital also needs {', '.join(missing)}.")
        return self


settings = Settings()
