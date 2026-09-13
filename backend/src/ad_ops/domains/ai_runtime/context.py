"""Allowlisted and size-bounded model context sections."""

import json
import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator


class MessageRole(StrEnum):
    CUSTOMER = "customer"
    ASSISTANT = "assistant"


RECENT_MESSAGE_LIMIT = 10


Text = Annotated[str, Field(min_length=1, max_length=6000)]
ShortText = Annotated[str, Field(min_length=1, max_length=500)]


class ContextMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    role: MessageRole
    text: Text


class WorkflowFact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,79}$")]
    value: JsonValue


class LiveToolFact(WorkflowFact):
    source_tool: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,79}$")]
    observed_at: datetime


class KnowledgePassage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    passage_id: ShortText
    policy_version: ShortText
    content: Text


class DecisionContext(BaseModel):
    """Only approved fields can cross the model boundary; sections never get flattened."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    system_policy: Text
    account_persona: Annotated[str, Field(min_length=1, max_length=2000)]
    workflow_state: tuple[WorkflowFact, ...] = Field(max_length=64)
    live_tool_facts: tuple[LiveToolFact, ...] = Field(max_length=64)
    approved_knowledge: tuple[KnowledgePassage, ...] = Field(max_length=24)
    # The current inbound batch is represented separately below. This section
    # is the bounded dialogue memory immediately preceding that batch.
    recent_messages: tuple[ContextMessage, ...] = Field(max_length=RECENT_MESSAGE_LIMIT)
    older_summary: Annotated[str, Field(max_length=4000)] | None
    customer_message_batch: tuple[ContextMessage, ...] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def reject_sensitive_or_oversized_context(self) -> Self:
        if any(message.role is not MessageRole.CUSTOMER for message in self.customer_message_batch):
            raise ValueError("the current message batch may contain customer messages only")
        payload = self.model_dump(mode="json")
        serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(serialized) > 32_000:
            raise ValueError("model context exceeds the compact-context limit")
        _reject_sensitive_material(payload)
        return self


class PromptSection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: str
    content_json: str


def context_sections(context: DecisionContext) -> tuple[PromptSection, ...]:
    """Serialize each trust/source boundary independently for provider adapters."""

    values: tuple[tuple[str, object], ...] = (
        ("system_policy", context.system_policy),
        ("account_persona", context.account_persona),
        ("workflow_state", context.workflow_state),
        ("live_tool_facts", context.live_tool_facts),
        ("approved_knowledge", context.approved_knowledge),
        ("recent_messages", context.recent_messages),
        ("older_summary", context.older_summary),
        ("customer_message_batch", context.customer_message_batch),
    )
    return tuple(
        PromptSection(
            name=name,
            content_json=json.dumps(
                [item.model_dump(mode="json") for item in value]
                if isinstance(value, tuple)
                else value,
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        )
        for name, value in values
    )


_FORBIDDEN_KEY_PARTS = (
    "authorization",
    "bank_account",
    "card_number",
    "credential",
    "object_key",
    "other_customer",
    "raw_receipt",
    "receipt_image",
    "secret",
    "signed_url",
    "token",
)
_FORBIDDEN_VALUE_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----"),
    re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)^data:image/[^;]+;base64,"),
    re.compile(r"(?i)\b(password|api[_ -]?key|secret)\s*[:=]\s*\S{6,}"),
    re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"),
)
_TRUSTED_KNOWLEDGE_IDENTIFIER_KEYS = frozenset({"passage_id", "policy_version"})


def _reject_sensitive_material(value: JsonValue) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = key.lower()
            if any(part in normalized for part in _FORBIDDEN_KEY_PARTS):
                raise ValueError(f"sensitive context field is forbidden: {key}")
            if (
                key == "name"
                and isinstance(item, str)
                and any(part in item.lower() for part in _FORBIDDEN_KEY_PARTS)
            ):
                raise ValueError(f"sensitive context field is forbidden: {item}")
            # Knowledge identifiers are application-issued, schema-bounded
            # references (for example, plan:<UUID>), not customer content. A
            # UUID can contain a 13–19 digit/hyphen run that resembles a card
            # number to the conservative value detector. Scan the associated
            # passage content normally, but do not reject this trusted metadata.
            if key in _TRUSTED_KNOWLEDGE_IDENTIFIER_KEYS:
                continue
            _reject_sensitive_material(item)
    elif isinstance(value, list):
        for item in value:
            _reject_sensitive_material(item)
    elif isinstance(value, str) and any(
        pattern.search(value) for pattern in _FORBIDDEN_VALUE_PATTERNS
    ):
        raise ValueError("sensitive material is forbidden in model context")
