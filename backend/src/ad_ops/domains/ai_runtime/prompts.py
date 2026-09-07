"""Immutable prompt definitions and explicit activation/rollback metadata."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PromptVersion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: UUID
    organization_id: UUID
    prompt_key: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]{0,79}$")]
    version: Annotated[int, Field(gt=0)]
    instructions: Annotated[str, Field(min_length=1, max_length=16000)]
    created_at: datetime


class PromptActivation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: UUID
    organization_id: UUID
    prompt_version_id: UUID
    activated_at: datetime
    supersedes_activation_id: UUID | None = None
    rollback_of_activation_id: UUID | None = None
    rollback_reason: Annotated[str, Field(min_length=1, max_length=500)] | None = None

    @model_validator(mode="after")
    def validate_rollback_metadata(self) -> "PromptActivation":
        if (self.rollback_of_activation_id is None) != (self.rollback_reason is None):
            raise ValueError("rollback activation and reason must be recorded together")
        return self


class ImmutablePromptRegistry:
    """Small in-process registry useful for tests and bootstrapped deployments."""

    def __init__(
        self,
        versions: tuple[PromptVersion, ...],
        activations: tuple[PromptActivation, ...],
    ) -> None:
        version_by_id = {version.id: version for version in versions}
        if len(version_by_id) != len(versions):
            raise ValueError("prompt version IDs must be unique")
        if not activations:
            raise ValueError("at least one prompt activation is required")
        for activation in activations:
            version = version_by_id.get(activation.prompt_version_id)
            if version is None or version.organization_id != activation.organization_id:
                raise ValueError("activation must reference a prompt version in the same tenant")
        self._versions = version_by_id
        self._activations = tuple(activations)

    async def active(self, organization_id: UUID, prompt_key: str) -> PromptVersion:
        matches = [
            activation
            for activation in self._activations
            if activation.organization_id == organization_id
            and self._versions[activation.prompt_version_id].prompt_key == prompt_key
        ]
        if not matches:
            raise LookupError("active prompt version not found")
        latest = max(matches, key=lambda item: (item.activated_at, str(item.id)))
        return self._versions[latest.prompt_version_id]
