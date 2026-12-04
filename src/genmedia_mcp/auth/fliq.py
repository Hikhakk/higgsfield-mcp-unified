"""fliq API key auth: ``Authorization: Bearer sk-fliq-...`` (https://letsfliq.com/docs)."""

from __future__ import annotations

import os

from genmedia_mcp.auth.api_key import MissingCredentialsError

FLIQ_CONSOLE_URL = "https://letsfliq.com/app"
FLIQ_SIGNUP_URL = "https://letsfliq.com/signup"


def load_fliq_key() -> str:
    key = os.getenv("FLIQ_API_KEY")
    if not key:
        raise MissingCredentialsError(
            "FLIQ_API_KEY must be set to use fliq models. "
            f"Create a key at {FLIQ_CONSOLE_URL}. "
            f"No fliq account yet? Sign up at {FLIQ_SIGNUP_URL}"
        )
    return key
