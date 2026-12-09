from uuid import uuid4

import pytest

from app.core.permissions import (
    Permission,
    Principal,
    Role,
    can_decide_proposal,
    can_read_private_conversation,
    has_permission,
)


@pytest.mark.parametrize(
    ("permission", "allowed"),
    [
        (Permission.VIEW_BUSINESS_DATA, set(Role)),
        (Permission.CREATE_INVESTIGATION, set(Role)),
        (Permission.VIEW_SHARED_INCIDENT, set(Role)),
        (Permission.CREATE_ACTION_PROPOSAL, {Role.ADMIN, Role.OPS_MANAGER}),
        (Permission.SUBMIT_ACTION_PROPOSAL, {Role.ADMIN, Role.OPS_MANAGER}),
        (Permission.DECIDE_ACTION_PROPOSAL, {Role.ADMIN, Role.OPS_MANAGER}),
        (Permission.EXECUTE_ACTION, {Role.ADMIN, Role.OPS_MANAGER}),
        (Permission.MANAGE_USERS, {Role.ADMIN}),
        (Permission.MANAGE_SETTINGS, {Role.ADMIN}),
        (Permission.MANAGE_SIMULATIONS, {Role.ADMIN, Role.OPS_MANAGER}),
        (Permission.MANAGE_INGESTION, {Role.ADMIN}),
    ],
)
def test_permission_matrix(permission: Permission, allowed: set[Role]) -> None:
    for role in Role:
        principal = Principal(user_id=uuid4(), role=role, is_active=True)
        assert has_permission(principal, permission) is (role in allowed)
        assert not has_permission(
            Principal(user_id=principal.user_id, role=role, is_active=False), permission
        )


@pytest.mark.parametrize("role", list(Role))
def test_private_conversation_requires_active_owner(role: Role) -> None:
    owner_id = uuid4()
    owner = Principal(user_id=owner_id, role=role, is_active=True)
    other = Principal(user_id=uuid4(), role=role, is_active=True)
    inactive_owner = Principal(user_id=owner_id, role=role, is_active=False)
    assert can_read_private_conversation(owner, owner_id)
    assert not can_read_private_conversation(other, owner_id)
    assert not can_read_private_conversation(inactive_owner, owner_id)


@pytest.mark.parametrize("role", list(Role))
def test_decision_requires_operator_other_than_proposer(role: Role) -> None:
    principal = Principal(user_id=uuid4(), role=role, is_active=True)
    assert not can_decide_proposal(principal, principal.user_id)
    assert can_decide_proposal(principal, uuid4()) is (role != Role.ANALYST)
    assert not can_decide_proposal(
        Principal(user_id=principal.user_id, role=role, is_active=False), uuid4()
    )
