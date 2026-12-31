"""Settings, read from environment variables or a local .env file."""

import os

from dotenv import load_dotenv

AI_MODEL = "gemini-3.5-flash-lite"
AI_CALL_LIMIT = 300

load_dotenv()


def _required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"{name} is not set. See .env.example.")
    return value


def database_url() -> str:
    """The owner. Only migrations and the generator use it."""
    return _required("DATABASE_URL")


def app_database_url() -> str:
    """The web app and matching. Can't edit the ledger or read the answer key."""
    return _required("APP_DATABASE_URL")


def ai_key() -> str:
    """Only `python -m tieout.suggest` uses it, on Adam's Mac. The live site never has it."""
    return _required("GEMINI_API_KEY")


def eval_database_url() -> str:
    """Eval and the scorecard. Can read the answer key and change nothing."""
    return _required("EVAL_DATABASE_URL")
