import asyncio

from src.domain.schema.user import User, UserPermissions
from src.features.authentication.opa import OPARBACEnforcer


def _make_user(
    email="alice@askme.local", groups=None, upload_common=False, upload_private=True
):
    """Create a user with the requested test permissions."""
    return User(
        id=email,
        password="",
        email=email,
        name="Alice",
        groups=groups or ["engineering"],
        domain="local",
        permissions=UserPermissions(
            upload_common=upload_common,
            upload_private=upload_private,
        ),
        last_login="2026-01-01 00:00:00",
        tot_token_limit=10000,
        tot_limit_reset_period="month",
        expiring_date_trial="2100/01/01 00:00:00",
    )


def test_opa_rbac_enforces_upload_and_visibility_groups():
    """Test that opa rbac enforces upload and visibility groups."""
    enforcer = OPARBACEnforcer(opa_url="", enabled=True)
    user = _make_user(groups=["engineering"], upload_common=False, upload_private=True)

    assert asyncio.run(enforcer.check_permission(user, "chat:invoke")).allowed is True
    assert (
        asyncio.run(enforcer.check_permission(user, "document:upload_private")).allowed
        is True
    )
    assert (
        asyncio.run(enforcer.check_permission(user, "document:upload_common")).allowed
        is False
    )

    assert (
        asyncio.run(
            enforcer.check_permission(
                user, "document:read", resource={"visibility_groups": ["engineering"]}
            )
        ).allowed
        is True
    )
    assert (
        asyncio.run(
            enforcer.check_permission(
                user, "document:read", resource={"visibility_groups": ["finance"]}
            )
        ).allowed
        is False
    )


def test_opa_rbac_grants_search_tools_only_to_policy_groups():
    """Test that opa rbac grants search tools only to policy groups."""
    enforcer = OPARBACEnforcer(opa_url="", enabled=True)
    demo = _make_user(email="demo-full@gmail.com", groups=["demo-full-access"])
    web_only = _make_user(groups=["web-search-enabled"])
    ordinary = _make_user(groups=["engineering"])

    assert (
        asyncio.run(enforcer.check_permission(demo, "tool:web_search")).allowed is True
    )
    assert (
        asyncio.run(enforcer.check_permission(demo, "tool:doc_search")).allowed is True
    )
    assert (
        asyncio.run(enforcer.check_permission(web_only, "tool:web_search")).allowed
        is True
    )
    assert (
        asyncio.run(enforcer.check_permission(web_only, "tool:doc_search")).allowed
        is False
    )
    assert (
        asyncio.run(enforcer.check_permission(ordinary, "tool:web_search")).allowed
        is False
    )
    assert (
        asyncio.run(enforcer.check_permission(ordinary, "tool:doc_search")).allowed
        is False
    )


def test_opa_rbac_admin_and_hitl_approver_rules():
    """Test that opa rbac admin and hitl approver rules."""
    enforcer = OPARBACEnforcer(opa_url="", enabled=True)
    admin = _make_user(email="admin@askme.local", groups=["admin"])
    user = _make_user(email="bob@askme.local", groups=["sales"])

    assert (
        asyncio.run(enforcer.check_permission(admin, "document:upload_common")).allowed
        is True
    )
    assert (
        asyncio.run(
            enforcer.check_permission(
                admin, "hitl:approve", resource={"requested_by": "bob@askme.local"}
            )
        ).allowed
        is True
    )
    assert (
        asyncio.run(
            enforcer.check_permission(
                user, "hitl:approve", resource={"requested_by": "alice@askme.local"}
            )
        ).allowed
        is False
    )


def test_opa_rbac_fail_closed_when_remote_opa_unreachable():
    """Test that opa rbac fail closed when remote opa unreachable."""
    enforcer = OPARBACEnforcer(
        opa_url="http://127.0.0.1:19999/v1/data/askme/rbac/allow",
        enabled=True,
        fail_closed=True,
    )
    user = _make_user()

    decision = asyncio.run(enforcer.check_permission(user, "chat:invoke"))
    assert decision.allowed is False
    assert decision.evaluated_by == "opa_error"
