import os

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
        value = os.getenv(name)
        if not value:
            raise ApplicationError(
                "SECRET_UNAVAILABLE", "A configured runtime credential is unavailable.", 503
            )
        return value
