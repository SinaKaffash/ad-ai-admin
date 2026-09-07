from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class LifecycleState(StrEnum):
    ACTIVE = "ACTIVE"
    RETIRED = "RETIRED"


class PlanVersionState(StrEnum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"


class RuleOperator(StrEnum):
    EQUALS = "EQUALS"
    IN = "IN"
    GTE = "GTE"
    LTE = "LTE"


@dataclass(frozen=True, slots=True)
class Rule:
    key: str
    operator: RuleOperator
    values: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Constraint:
    key: str
    value: str
    unit: str | None = None


@dataclass(frozen=True, slots=True)
class DraftData:
    name: str
    description: str | None
    price_minor_units: int
    currency: str
    valid_from: datetime
    valid_to: datetime | None
    eligibility_rules: tuple[Rule, ...]
    content_constraints: tuple[Constraint, ...]


@dataclass(frozen=True, slots=True)
class AccountView:
    id: UUID
    name: str
    platform: str
    state: LifecycleState
    revision: int


@dataclass(frozen=True, slots=True)
class ChannelView:
    id: UUID
    account_id: UUID
    name: str
    state: LifecycleState
    revision: int


@dataclass(frozen=True, slots=True)
class PlanVersionView:
    id: UUID
    plan_id: UUID
    channel_id: UUID
    code: str
    version_number: int
    revision: int
    state: PlanVersionState
    data: DraftData
    published_at: datetime | None


@dataclass(frozen=True, slots=True)
class PlanHistory:
    plan_id: UUID
    channel_id: UUID
    code: str
    state: LifecycleState
    revision: int
    versions: tuple[PlanVersionView, ...]
