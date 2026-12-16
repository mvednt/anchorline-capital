"""Configuration for the Anchorline pilot.

Hard constraint: this system trades a PAPER account only. The brief is explicit --
"Do not open or use a live trading account, and do not connect any real money to this
build." That is enforced here, at load time, rather than left to discipline.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Any Alpaca trading host that is not this one is a live-money endpoint.
PAPER_TRADING_HOST = "paper-api.alpaca.markets"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- broker ---
    alpaca_api_key_id: str = ""
    alpaca_api_secret_key: str = ""
    alpaca_trading_base_url: str = f"https://{PAPER_TRADING_HOST}/v2"
    alpaca_data_base_url: str = "https://data.alpaca.markets"

    # --- llm ---
    # The pilot runs on OpenRouter. The account behind this key exposes Google's
    # models only, so the decision engine is written against OpenRouter's
    # OpenAI-compatible endpoint rather than any one vendor's SDK -- swapping the
    # model is then a config change, not a code change.
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str = "google/gemini-4-hydrogen"
    llm_timeout_seconds: float = 90.0
    # Direct-to-Google fallback. OpenRouter is a broker: when it is down, out of
    # credit, or rate limiting us, the pilot still has to decide before the open.
    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_model: str = "gemini-flash-latest"

    # --- email ---
    gmail_address: str = ""
    # SMTP/IMAP with a Gmail app password, not OAuth. The mailbox is a
    # consumer gmail.com account, and an OAuth client still in "Testing" has its
    # refresh token expire after seven days -- shorter than the pilot, and it
    # would die at night with nobody awake. An app password does not expire and
    # covers both directions.
    gmail_app_password: str = ""
    counterparty_email: str = "squad_1@pg27.mesaschool.co"

    # --- persistence ---
    database_url: str = ""

    # --- sources ---
    sec_user_agent: str = ""

    # --- runtime ---
    execution_enabled: bool = False
    log_level: str = "INFO"

    @field_validator("alpaca_trading_base_url")
    @classmethod
    def _refuse_live_trading(cls, v: str) -> str:
        if PAPER_TRADING_HOST not in v:
            raise ValueError(
                f"Refusing to start: trading base URL {v!r} is not the Alpaca paper "
                f"endpoint. This build is paper-only by design."
            )
        return v

    @property
    def is_paper(self) -> bool:
        return PAPER_TRADING_HOST in self.alpaca_trading_base_url


# ---------------------------------------------------------------------------
# Pilot mandate defaults.
#
# These are the *starting* conditions. Karthik may email a change during the
# window; applied changes are stored as new mandate versions in the database and
# the live engine always reads the latest version, never these constants.
# ---------------------------------------------------------------------------

DEFAULT_MANDATE = {
    "max_position_pct": 0.10,        # R5 -- no single stock above 10% of portfolio
    "cash_floor_pct": 0.05,          # R6 -- never run the account out of cash
    "max_holding_days": 3,           # R4 -- sold within three trading days
    "max_new_positions_per_day": 4,
    "max_concurrent_positions": 8,
    "max_sector_pct": 0.30,
    "stop_loss_pct": 0.04,
    "take_profit_pct": 0.06,
    "conviction_floor": 0.62,        # R8 -- below this, no trade is better than a trade
    "use_margin": False,             # buying power shows 2x; we size off cash only
    "trading_paused": False,
    "banned_symbols": [],
    "banned_sectors": [],
}

# The only fields an inbound email is permitted to change. Anything outside this
# set is logged, refused and reported -- an email cannot repoint the broker,
# change credentials, or redirect where reports are sent.
MANDATE_MUTABLE_FIELDS = frozenset(DEFAULT_MANDATE) - {"use_margin"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
