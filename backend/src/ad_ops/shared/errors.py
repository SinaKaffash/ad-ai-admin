"""Stable application errors safe to expose through transport adapters."""

from dataclasses import dataclass


@dataclass(eq=False)
class ApplicationError(Exception):
    code: str
    message: str
    status_code: int

    def __str__(self) -> str:
        return self.message


def authentication_error(code: str = "AUTHENTICATION_REQUIRED") -> ApplicationError:
    return ApplicationError(code, "Authentication is required.", 401)


def permission_denied() -> ApplicationError:
    return ApplicationError("PERMISSION_DENIED", "You do not have permission for this action.", 403)
