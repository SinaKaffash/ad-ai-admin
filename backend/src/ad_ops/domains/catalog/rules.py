from datetime import datetime
from decimal import Decimal, InvalidOperation

from ad_ops.domains.catalog.entities import (
    Constraint,
    DraftData,
    PlanVersionState,
    Rule,
    RuleOperator,
)
from ad_ops.shared.errors import ApplicationError


def validate_draft(data: DraftData) -> DraftData:
    if not data.name.strip():
        raise ApplicationError("INVALID_PLAN_NAME", "Plan name must not be blank.", 422)
    if data.price_minor_units < 0:
        raise ApplicationError("INVALID_PRICE", "Price must not be negative.", 422)
    if len(data.currency) != 3 or not data.currency.isascii() or not data.currency.isalpha():
        raise ApplicationError("INVALID_CURRENCY", "Currency must be a three-letter code.", 422)
    if data.valid_from.tzinfo is None or (data.valid_to and data.valid_to.tzinfo is None):
        raise ApplicationError(
            "INVALID_VALIDITY", "Validity timestamps must include a timezone.", 422
        )
    if data.valid_to is not None and data.valid_to <= data.valid_from:
        raise ApplicationError("INVALID_VALIDITY", "Valid-to must be after valid-from.", 422)
    _unique_keys(data.eligibility_rules, data.content_constraints)
    for rule in data.eligibility_rules:
        if not rule.key.strip() or not rule.values or any(not item.strip() for item in rule.values):
            raise ApplicationError("INVALID_ELIGIBILITY_RULE", "Eligibility rule is invalid.", 422)
        if rule.operator is not RuleOperator.IN and len(rule.values) != 1:
            raise ApplicationError(
                "INVALID_ELIGIBILITY_RULE", "Only IN rules may contain multiple values.", 422
            )
    return DraftData(
        name=data.name.strip(),
        description=data.description.strip() if data.description else None,
        price_minor_units=data.price_minor_units,
        currency=data.currency.upper(),
        valid_from=data.valid_from,
        valid_to=data.valid_to,
        eligibility_rules=data.eligibility_rules,
        content_constraints=data.content_constraints,
    )


def is_effective(valid_from: datetime, valid_to: datetime | None, at: datetime) -> bool:
    return valid_from <= at and (valid_to is None or at < valid_to)


def ensure_editable(state: PlanVersionState) -> None:
    if state is not PlanVersionState.DRAFT:
        raise ApplicationError(
            "PUBLISHED_VERSION_IMMUTABLE", "Published versions cannot be edited.", 409
        )


def is_eligible(rules: tuple[Rule, ...], criteria: dict[str, str]) -> bool:
    """Evaluate plan rules deterministically; missing or invalid values are ineligible."""

    for rule in rules:
        actual = criteria.get(rule.key)
        if actual is None:
            return False
        if rule.operator is RuleOperator.EQUALS and actual != rule.values[0]:
            return False
        if rule.operator is RuleOperator.IN and actual not in rule.values:
            return False
        if rule.operator in {RuleOperator.GTE, RuleOperator.LTE}:
            try:
                actual_number = Decimal(actual)
                threshold = Decimal(rule.values[0])
            except InvalidOperation:
                return False
            if rule.operator is RuleOperator.GTE and actual_number < threshold:
                return False
            if rule.operator is RuleOperator.LTE and actual_number > threshold:
                return False
    return True


def require_revision(actual: int, expected: int) -> None:
    if actual != expected:
        raise ApplicationError(
            "REVISION_CONFLICT", "The resource has changed; reload and retry.", 409
        )


def _unique_keys(rules: tuple[Rule, ...], constraints: tuple[Constraint, ...]) -> None:
    if len({rule.key for rule in rules}) != len(rules):
        raise ApplicationError("DUPLICATE_ELIGIBILITY_RULE", "Rule keys must be unique.", 422)
    if len({item.key for item in constraints}) != len(constraints):
        raise ApplicationError(
            "DUPLICATE_CONTENT_CONSTRAINT", "Constraint keys must be unique.", 422
        )
