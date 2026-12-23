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
    market_data_provider: Literal["revolut_x", "demo"] = Field(
        default="revolut_x",
        validation_alias="MARKET_DATA_PROVIDER",
    )
    revolut_x_region: Literal["EEA", "UK"] = Field(
        default="EEA",
        validation_alias="REVOLUT_X_REGION",
    )
    revolut_x_maker_fee_percent: float = Field(
        default=0.0, ge=0, le=5, validation_alias="REVOLUT_X_MAKER_FEE_PERCENT"
    )
    revolut_x_taker_fee_percent: float = Field(
        default=0.09, ge=0, le=5, validation_alias="REVOLUT_X_TAKER_FEE_PERCENT"
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
