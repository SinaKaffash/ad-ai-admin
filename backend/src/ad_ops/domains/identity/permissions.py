from enum import StrEnum


class Permission(StrEnum):
    ORGANIZATION_READ = "organization.read"
    IDENTITY_USER_READ = "identity.user.read"
    IDENTITY_USER_CREATE = "identity.user.create"
    IDENTITY_ROLE_READ = "identity.role.read"
    IDENTITY_ROLE_ASSIGN = "identity.role.assign"
    ACCOUNT_READ = "account.read"
    ACCOUNT_MANAGE = "account.manage"
    CHANNEL_READ = "channel.read"
    CHANNEL_MANAGE = "channel.manage"
    KNOWLEDGE_READ = "knowledge.read"
    KNOWLEDGE_MANAGE = "knowledge.manage"
    CATALOG_READ = "catalog.read"
    CATALOG_MANAGE = "catalog.manage"
    INVENTORY_READ = "inventory.read"
    INVENTORY_MANAGE = "inventory.manage"
    CONVERSATION_READ = "conversation.read"
    CONVERSATION_MANAGE = "conversation.manage"
    QUOTATION_READ = "quotation.read"
    QUOTATION_MANAGE = "quotation.manage"
    DISCOUNT_REQUEST = "discount.request"
    DISCOUNT_REVIEW = "discount.review"
    ORDER_READ = "order.read"
    ORDER_MANAGE = "order.manage"
    PAYMENT_READ = "payment.read"
    PAYMENT_REVIEW = "payment.review"
    APPROVAL_READ = "approval.read"
    APPROVAL_REVIEW = "approval.review"
    ADVERTISEMENT_READ = "advertisement.read"
    ADVERTISEMENT_REVIEW = "advertisement.review"
    PUBLISHING_READ = "publishing.read"
    PUBLISHING_MANAGE = "publishing.manage"
    AUDIT_READ = "audit.read"


class RoleCode(StrEnum):
    OWNER = "OWNER"
    OPERATIONS_MANAGER = "OPERATIONS_MANAGER"
    CHANNEL_MANAGER = "CHANNEL_MANAGER"
    FINANCE_REVIEWER = "FINANCE_REVIEWER"
    HUMAN_SUPPORT_AGENT = "HUMAN_SUPPORT_AGENT"
    CONTENT_REVIEWER = "CONTENT_REVIEWER"
    AUDITOR = "AUDITOR"


class ResourceType(StrEnum):
    CHANNEL = "CHANNEL"
