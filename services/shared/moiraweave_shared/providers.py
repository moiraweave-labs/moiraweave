"""Model server addresses are operator configuration, never client input."""

import os
from urllib.parse import urlparse

PROVIDERS = {"ollama": "MOIRA_OLLAMA_URL", "openai": "MOIRA_OPENAI_URL"}


def provider_url(provider: str) -> str:
    key = PROVIDERS[provider]
    value = os.getenv(key, "").strip().rstrip("/")
    parsed = urlparse(value)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or parsed.port == 0
        or any(c.isspace() for c in value)
    ):
        raise ValueError(f"Configure {key} with a model server base URL.")
    return value
