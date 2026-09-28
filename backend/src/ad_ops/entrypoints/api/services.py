from dataclasses import dataclass

from ad_ops.domains.ai_runtime.persistence import CreativeGateReviewService
from ad_ops.domains.catalog.importer import CatalogImportService
from ad_ops.domains.catalog.packages import PackageService
from ad_ops.domains.catalog.persistence import SqlAlchemyCatalogUnitOfWorkFactory
from ad_ops.domains.catalog.service import CatalogService
from ad_ops.domains.catalog.workspace import WorkspaceService
from ad_ops.domains.conversations.persistence import SqlAlchemyConversationUnitOfWorkFactory
from ad_ops.domains.conversations.service import InboxService, ReplyService
from ad_ops.domains.identity.persistence import SqlAlchemyUnitOfWorkFactory
from ad_ops.domains.identity.rate_limit import RedisLoginRateLimiter
from ad_ops.domains.identity.security import (
    Argon2idPasswordVerifier,
    AuditIdentifierHasher,
    HmacTokenProtector,
)
from ad_ops.domains.identity.service import (
    AuditQueryService,
    AuthenticationService,
    AuthorizationService,
    IdentityAdministrationService,
)
from ad_ops.domains.inventory.persistence import SqlAlchemyInventoryUnitOfWorkFactory
from ad_ops.domains.inventory.service import InventoryService
from ad_ops.domains.orders.persistence import SqlAlchemyCommercialUnitOfWorkFactory
from ad_ops.domains.orders.ports import ReceiptStorage
from ad_ops.domains.orders.service import CommercialService
from ad_ops.domains.publishing.persistence import SqlAlchemyPublishingUnitOfWorkFactory
from ad_ops.domains.publishing.service import PublishingService
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import DependencyResources
from ad_ops.infrastructure.receipt_storage import LocalReceiptStorage, S3ReceiptStorage
from ad_ops.infrastructure.secrets import EnvironmentSecretResolver
from ad_ops.infrastructure.telegram import TelegramBusinessAdapter


@dataclass(frozen=True, slots=True)
class ApiServices:
    authentication: AuthenticationService
    authorization: AuthorizationService
    identity_administration: IdentityAdministrationService
    audit_query: AuditQueryService
    catalog: CatalogService
    inventory: InventoryService
    replies: ReplyService
    inbox: InboxService
    creative_gate_reviews: CreativeGateReviewService
    commercial: CommercialService
    publishing: PublishingService
    workspace: WorkspaceService | None = None
    catalog_import: CatalogImportService | None = None
    packages: PackageService | None = None
    local_receipts: LocalReceiptStorage | None = None


def build_api_services(settings: Settings, resources: DependencyResources) -> ApiServices:
    uow_factory = SqlAlchemyUnitOfWorkFactory(resources.session_factory)
    passwords = Argon2idPasswordVerifier()
    session_tokens = HmacTokenProtector(settings.session_hmac_key.get_secret_value())
    audit_hasher = AuditIdentifierHasher(settings.audit_hash_key.get_secret_value())
    local_receipts: LocalReceiptStorage | None = None
    receipt_storage: ReceiptStorage
    if settings.object_storage_backend == "local":
        receipt_storage = local_receipts = LocalReceiptStorage(
            settings.local_storage_path,
            settings.session_hmac_key.get_secret_value(),
            settings.public_api_base_url,
            max_bytes=settings.receipt_max_bytes,
            access_ttl_seconds=settings.receipt_access_ttl_seconds,
        )
    else:
        assert resources.s3 is not None
        receipt_storage = S3ReceiptStorage(
            resources.s3,
            settings.s3_bucket,
            max_bytes=settings.receipt_max_bytes,
            access_ttl_seconds=settings.receipt_access_ttl_seconds,
        )
    return ApiServices(
        authentication=AuthenticationService(
            uow_factory,
            passwords,
            session_tokens,
            audit_hasher,
            RedisLoginRateLimiter(resources.redis),
            session_ttl_seconds=settings.session_ttl_seconds,
        ),
        authorization=AuthorizationService(uow_factory),
        identity_administration=IdentityAdministrationService(uow_factory, passwords),
        audit_query=AuditQueryService(uow_factory),
        catalog=CatalogService(SqlAlchemyCatalogUnitOfWorkFactory(resources.session_factory)),
        inventory=InventoryService(
            SqlAlchemyInventoryUnitOfWorkFactory(resources.session_factory),
            settings.inventory_hold_ttl_seconds,
        ),
        replies=ReplyService(
            SqlAlchemyConversationUnitOfWorkFactory(resources.session_factory),
            TelegramBusinessAdapter(
                api_base_url=settings.telegram_api_base_url,
                timeout_seconds=settings.telegram_http_timeout_seconds,
                trust_env=settings.telegram_http_trust_env,
                proxy_url=(
                    settings.telegram_http_proxy_url.get_secret_value()
                    if settings.telegram_http_proxy_url is not None
                    else None
                ),
            ),
            EnvironmentSecretResolver(),
        ),
        inbox=InboxService(SqlAlchemyConversationUnitOfWorkFactory(resources.session_factory)),
        creative_gate_reviews=CreativeGateReviewService(resources.session_factory),
        commercial=CommercialService(
            SqlAlchemyCommercialUnitOfWorkFactory(resources.session_factory),
            receipt_storage,
        ),
        publishing=PublishingService(
            SqlAlchemyPublishingUnitOfWorkFactory(resources.session_factory),
            production_enabled=settings.production_publishing_enabled,
            max_attempts=settings.publication_max_attempts,
        ),
        workspace=WorkspaceService(resources.session_factory),
        catalog_import=CatalogImportService(resources.session_factory),
        packages=PackageService(resources.session_factory),
        local_receipts=local_receipts,
    )
