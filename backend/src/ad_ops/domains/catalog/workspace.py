"""Publish editorial content and expose permission-filtered workspace projections."""

from typing import Any

from ad_ops.domains.catalog.workspace_persistence import WorkspaceRepository
from ad_ops.infrastructure.database import SessionFactory


class WorkspaceService:
    def __init__(self, sessions: SessionFactory) -> None:
        self.sessions = sessions

    async def read(self, operation: str, principal: Any, **arguments: Any) -> Any:
        if operation not in {
            "capabilities",
            "accounts",
            "channels",
            "channel",
            "plans",
            "overview",
            "content_list",
            "preview_content",
        }:
            raise ValueError("Unsupported workspace read")
        async with WorkspaceRepository(self.sessions) as repository:
            result = await getattr(repository, operation)(principal, **arguments)
            await repository.commit()
            return result

    async def write(
        self, operation: str, principal: Any, *, key: str | None = None, **arguments: Any
    ) -> Any:
        if operation not in {
            "create_content",
            "edit_content",
            "publish_content",
            "archive_content",
            "replace_plan",
        }:
            raise ValueError("Unsupported workspace command")
        async with WorkspaceRepository(self.sessions) as repository:

            async def execute() -> Any:
                return await getattr(repository, operation)(principal, **arguments)

            if key:
                # Recheck permission even on an idempotency replay.
                if "content_id" in arguments:
                    await repository.content_locked(principal, arguments["content_id"])
                if operation == "replace_plan":
                    from ad_ops.domains.identity.permissions import Permission

                    channel = await repository.channel_for_version(
                        principal.organization_id, arguments["version_id"]
                    )
                    await repository.require(principal, Permission.CATALOG_MANAGE, channel)
                result = await repository.command(principal, key, [operation, arguments], execute)
            else:
                result = await execute()
            await repository.commit()
            return result
