"""Vendor-neutral provider request/response contract and deterministic test provider."""

from collections.abc import Callable, Mapping
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from ad_ops.domains.ai_runtime.context import PromptSection


class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    provider: Annotated[str, Field(min_length=1, max_length=80)]
    model: Annotated[str, Field(min_length=1, max_length=160)]
    config_version: Annotated[str, Field(min_length=1, max_length=80)]
    temperature: Annotated[float, Field(ge=0, le=1)] = 0.0
    max_output_tokens: Annotated[int, Field(ge=128, le=8192)] = 1200


class ProviderRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, arbitrary_types_allowed=True
    )

    prompt_version: str
    instructions: str
    sections: tuple[PromptSection, ...]
    output_json_schema: dict[str, JsonValue]
    config: ProviderConfig
    completion_validator: Callable[["ProviderCompletion"], None] | None = None


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    input_tokens: Annotated[int, Field(ge=0)]
    output_tokens: Annotated[int, Field(ge=0)]


class ProviderCompletion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    output_json: str
    provider: str
    model: str
    config_version: str
    mechanism: Annotated[str, Field(min_length=1, max_length=80)] = "direct_provider"
    usage: TokenUsage


class AIProvider(Protocol):
    async def complete(self, request: ProviderRequest) -> ProviderCompletion: ...


class DeterministicFakeProvider:
    """Select a fixed response by exact current-batch JSON; never calls a network."""

    def __init__(self, responses: Mapping[str, str], *, failure: Exception | None = None) -> None:
        self._responses = dict(responses)
        self._failure = failure
        self.requests: list[ProviderRequest] = []

    async def complete(self, request: ProviderRequest) -> ProviderCompletion:
        self.requests.append(request)
        if self._failure is not None:
            raise self._failure
        batch = next(
            section.content_json
            for section in request.sections
            if section.name == "customer_message_batch"
        )
        return ProviderCompletion(
            output_json=self._responses[batch],
            provider=request.config.provider,
            model=request.config.model,
            config_version=request.config.config_version,
            usage=TokenUsage(input_tokens=100, output_tokens=50),
        )
