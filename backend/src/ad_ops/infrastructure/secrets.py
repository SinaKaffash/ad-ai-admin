import os
from pathlib import Path

from ad_ops.shared.errors import ApplicationError


class EnvironmentSecretResolver:
    """Resolve explicit ``env:NAME`` references without persisting credential values."""

    def resolve(self, reference: str) -> str:
        prefix = "env:"
        if not reference.startswith(prefix):
            raise ApplicationError(
                "SECRET_REFERENCE_UNSUPPORTED",
                "The configured secret reference is unsupported.",
                503,
            )
        name = reference[len(prefix) :]
        if not name or not name.replace("_", "A").isalnum() or name.upper() != name:
            raise ApplicationError(
                "SECRET_REFERENCE_INVALID", "The configured secret reference is invalid.", 503
            )
        value = os.getenv(name) or _local_env_value(name)
        if not value:
            raise ApplicationError(
                "SECRET_UNAVAILABLE", "A configured runtime credential is unavailable.", 503
            )
        return value


def _local_env_value(name: str) -> str | None:
    """Resolve local development secrets from the same .env file as settings.

    Pydantic reads .env for configured AD_OPS_* settings, but it does not export
    unrelated credential variables such as PRIMARY_LLM_API_KEY into os.environ.
    This fallback keeps direct local entry points aligned with the launcher
    scripts and Docker Compose without changing production environment behavior.
    """

    for directory in (Path.cwd(), *Path.cwd().parents):
        path = directory / ".env"
        if not path.is_file():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() != name:
                continue
            normalized = value.strip()
            if (
                len(normalized) >= 2
                and normalized[0] == normalized[-1]
                and normalized[0]
                in {
                    '"',
                    "'",
                }
            ):
                normalized = normalized[1:-1]
            return normalized or None
        return None
    return None
