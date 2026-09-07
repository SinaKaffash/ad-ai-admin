import pytest

from ad_ops.domains.identity.permissions import Permission, RoleCode
from ad_ops.domains.identity.seed import ROLE_DEFINITIONS, seed_system_rbac
from tests.fakes import FakeUnitOfWork


@pytest.mark.asyncio
async def test_seed_is_idempotent_and_contains_all_required_roles() -> None:
    uow = FakeUnitOfWork()

    await seed_system_rbac(lambda: uow)
    first_links = set(uow.seeded_links)
    await seed_system_rbac(lambda: uow)

    assert set(uow.seeded_roles) == {role.value for role in RoleCode}
    assert set(uow.seeded_permissions) == {permission.value for permission in Permission}
    assert uow.seeded_links == first_links
    assert ROLE_DEFINITIONS[RoleCode.OWNER].permissions == frozenset(Permission)
