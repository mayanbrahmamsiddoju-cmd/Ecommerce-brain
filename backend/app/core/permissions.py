from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class Role(StrEnum):
    ADMIN = "ADMIN"
    OPS_MANAGER = "OPS_MANAGER"
    ANALYST = "ANALYST"


class Permission(StrEnum):
    VIEW_BUSINESS_DATA = "VIEW_BUSINESS_DATA"
    CREATE_INVESTIGATION = "CREATE_INVESTIGATION"
    VIEW_SHARED_INCIDENT = "VIEW_SHARED_INCIDENT"
    CREATE_ACTION_PROPOSAL = "CREATE_ACTION_PROPOSAL"
    SUBMIT_ACTION_PROPOSAL = "SUBMIT_ACTION_PROPOSAL"
    DECIDE_ACTION_PROPOSAL = "DECIDE_ACTION_PROPOSAL"
    EXECUTE_ACTION = "EXECUTE_ACTION"
    MANAGE_USERS = "MANAGE_USERS"
    MANAGE_SETTINGS = "MANAGE_SETTINGS"
    MANAGE_SIMULATIONS = "MANAGE_SIMULATIONS"
    MANAGE_INGESTION = "MANAGE_INGESTION"


_ALL_ROLES = frozenset(Role)
_OPERATORS = frozenset({Role.ADMIN, Role.OPS_MANAGER})
_ADMINS = frozenset({Role.ADMIN})
_ALLOWED_ROLES = {
    Permission.VIEW_BUSINESS_DATA: _ALL_ROLES,
    Permission.CREATE_INVESTIGATION: _ALL_ROLES,
    Permission.VIEW_SHARED_INCIDENT: _ALL_ROLES,
    Permission.CREATE_ACTION_PROPOSAL: _OPERATORS,
    Permission.SUBMIT_ACTION_PROPOSAL: _OPERATORS,
    Permission.DECIDE_ACTION_PROPOSAL: _OPERATORS,
    Permission.EXECUTE_ACTION: _OPERATORS,
    Permission.MANAGE_USERS: _ADMINS,
    Permission.MANAGE_SETTINGS: _ADMINS,
    Permission.MANAGE_SIMULATIONS: _OPERATORS,
    Permission.MANAGE_INGESTION: _ADMINS,
}


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: UUID
    role: Role
    is_active: bool


def has_permission(principal: Principal, permission: Permission) -> bool:
    """Return False for inactive users, unknown roles, or unknown permissions."""
    return principal.is_active and principal.role in _ALLOWED_ROLES.get(permission, ())


def can_read_private_conversation(principal: Principal, owner_id: UUID) -> bool:
    """Private conversations are owner-only, including for administrators."""
    return (
        principal.is_active
        and principal.role in _ALL_ROLES
        and principal.user_id == owner_id
    )


def can_decide_proposal(principal: Principal, proposer_id: UUID) -> bool:
    """Check role and four-eyes rule; proposal state is validated separately."""
    return (
        has_permission(principal, Permission.DECIDE_ACTION_PROPOSAL)
        and principal.user_id != proposer_id
    )
