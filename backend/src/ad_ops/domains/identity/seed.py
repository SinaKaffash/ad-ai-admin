"""Idempotent system role/permission definitions; never creates users or passwords."""

from dataclasses import dataclass

from ad_ops.domains.identity.permissions import Permission, RoleCode
from ad_ops.domains.identity.ports import UnitOfWorkFactory


@dataclass(frozen=True, slots=True)
class RoleDefinition:
    name: str
    description: str
    permissions: frozenset[Permission]


READ_CONTEXT = frozenset(
    {
        Permission.ORGANIZATION_READ,
        Permission.CHANNEL_READ,
    }
)

ROLE_DEFINITIONS: dict[RoleCode, RoleDefinition] = {
    RoleCode.OWNER: RoleDefinition(
        "Owner",
        "Full organization authority; consequential domain services still enforce workflow rules.",
        frozenset(Permission),
    ),
    RoleCode.OPERATIONS_MANAGER: RoleDefinition(
        "Operations Manager",
        "Coordinates advertising operations without finance, approval, role, or audit decisions.",
        READ_CONTEXT
        | {
            Permission.IDENTITY_USER_READ,
            Permission.IDENTITY_ROLE_READ,
            Permission.ACCOUNT_READ,
            Permission.ACCOUNT_MANAGE,
            Permission.CHANNEL_MANAGE,
            Permission.KNOWLEDGE_MANAGE,
            Permission.CATALOG_MANAGE,
            Permission.KNOWLEDGE_READ,
            Permission.CATALOG_READ,
            Permission.KNOWLEDGE_MANAGE,
            Permission.CATALOG_MANAGE,
            Permission.INVENTORY_READ,
            Permission.INVENTORY_MANAGE,
            Permission.CONVERSATION_READ,
            Permission.CONVERSATION_MANAGE,
            Permission.QUOTATION_READ,
            Permission.QUOTATION_MANAGE,
            Permission.DISCOUNT_REQUEST,
            Permission.ORDER_READ,
            Permission.ORDER_MANAGE,
            Permission.PAYMENT_READ,
            Permission.APPROVAL_READ,
            Permission.ADVERTISEMENT_READ,
            Permission.PUBLISHING_READ,
        },
    ),
    RoleCode.CHANNEL_MANAGER: RoleDefinition(
        "Channel Manager",
        "Manages assigned channels and makes channel-scoped approval decisions.",
        READ_CONTEXT
        | {
            Permission.CHANNEL_MANAGE,
            Permission.KNOWLEDGE_MANAGE,
            Permission.CATALOG_MANAGE,
            Permission.KNOWLEDGE_READ,
            Permission.CATALOG_READ,
            Permission.INVENTORY_READ,
            Permission.INVENTORY_MANAGE,
            Permission.ORDER_READ,
            Permission.APPROVAL_READ,
            Permission.APPROVAL_REVIEW,
            Permission.ADVERTISEMENT_READ,
            Permission.PUBLISHING_READ,
        },
    ),
    RoleCode.FINANCE_REVIEWER: RoleDefinition(
        "Finance Reviewer",
        "Reviews submitted payment evidence without automatic confirmation.",
        frozenset(
            {
                Permission.ORGANIZATION_READ,
                Permission.ORDER_READ,
                Permission.PAYMENT_READ,
                Permission.PAYMENT_REVIEW,
            }
        ),
    ),
    RoleCode.HUMAN_SUPPORT_AGENT: RoleDefinition(
        "Human Support Agent",
        "Handles assigned conversations and prepares human-controlled sales records.",
        READ_CONTEXT
        | {
            Permission.KNOWLEDGE_READ,
            Permission.CATALOG_READ,
            Permission.INVENTORY_READ,
            Permission.CONVERSATION_READ,
            Permission.CONVERSATION_MANAGE,
            Permission.QUOTATION_READ,
            Permission.QUOTATION_MANAGE,
            Permission.DISCOUNT_REQUEST,
            Permission.ORDER_READ,
        },
    ),
    RoleCode.CONTENT_REVIEWER: RoleDefinition(
        "Content Reviewer",
        "Reviews advertisement content for assigned channels.",
        READ_CONTEXT
        | {
            Permission.ORDER_READ,
            Permission.ADVERTISEMENT_READ,
            Permission.ADVERTISEMENT_REVIEW,
        },
    ),
    RoleCode.AUDITOR: RoleDefinition(
        "Auditor",
        "Reads organization audit evidence without mutation authority.",
        frozenset({Permission.ORGANIZATION_READ, Permission.AUDIT_READ}),
    ),
}


async def seed_system_rbac(uow_factory: UnitOfWorkFactory) -> None:
    async with uow_factory() as uow:
        permission_ids = {
            permission: await uow.seed_permission(
                permission.value, permission.value.replace(".", " ").capitalize()
            )
            for permission in Permission
        }
        for code, definition in ROLE_DEFINITIONS.items():
            role_id = await uow.seed_role(code.value, definition.name, definition.description)
            for permission in definition.permissions:
                await uow.seed_role_permission(role_id, permission_ids[permission])
        await uow.commit()
