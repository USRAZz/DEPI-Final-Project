"""Company, users, invitations and roles (PDF item 8), and the audit screens.

    GET   /company                   the signed-in user's company
    GET   /users                     company users                                   Admin
    POST  /users/invite              {email, full_name, role, language?} -> user + temporary password (shown once)
    PATCH /users/{id}                {role?, is_active?, language?}                  Admin; never yourself
    GET   /audit?limit=              the company's audit log + hash-chain check      Admin / Approver
    GET   /security/summary          decisions by type, chain status (Control page)  Admin

Four roles: Viewer, Accountant, Approver, Admin. Invited users have no other way in than the temporary password,
which they change after the first sign-in (POST /me/password).
"""
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from securefin_contracts import Company, Language, Role, User

from .auth import EMAIL_PATTERN
from .billing import require_room
from .deps import AdminDep, GatewayDep, StoreDep, UserDep
from .gateway import GatewayUnavailable
from .passwords import hash_password, temporary_password
from .routes import record_event
from .store import DuplicateRecord

router = APIRouter()

# The audit log shows who did what to which payment: the people who check payments read it. Accountants prepare the
# payments it records and viewers only look at figures, so neither reads it (separation of duties).
AUDIT_READERS = {Role.ADMIN, Role.APPROVER}


@router.get("/company")
def my_company(user: UserDep, store: StoreDep) -> Company:
    company = store.company(user.company_id)
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "company not found")
    return company


@router.get("/users")
def list_users(user: AdminDep, store: StoreDep) -> list[User]:
    return store.company_users(user.company_id)


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)
    full_name: str = Field(min_length=2, max_length=120)
    role: Role
    language: Language = Language.AR


class InviteOut(BaseModel):
    user: User
    temporary_password: str


@router.post("/users/invite", status_code=status.HTTP_201_CREATED)
def invite_user(body: InviteIn, user: AdminDep, store: StoreDep, gateway: GatewayDep) -> InviteOut:
    require_room(store, user.company_id, "users")
    password = temporary_password()
    try:
        invited = store.add_user(user.company_id, body.email, body.full_name, body.role, body.language,
                                 hash_password(password))
    except DuplicateRecord:
        raise HTTPException(status.HTTP_409_CONFLICT, ["this e-mail is already registered"]) from None
    record_event(gateway, user, "user_invite", "invited", {"user_id": invited.id, "role": body.role.value})
    return InviteOut(user=invited, temporary_password=password)


class UserUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role | None = None
    is_active: bool | None = None
    language: Language | None = None


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdateIn, user: AdminDep, store: StoreDep, gateway: GatewayDep) -> User:
    target = store.user(user_id)
    if target is None or target.company_id != user.company_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "user not found")
    changes = body.model_dump(exclude_none=True)
    if target.id == user.id and ("role" in changes or changes.get("is_active") is False):
        raise HTTPException(status.HTTP_403_FORBIDDEN, ["you cannot change your own role or deactivate yourself"])
    if not changes:
        return target
    if changes.get("is_active") is True and not target.is_active:
        require_room(store, user.company_id, "users")  # turning a user back on takes a seat
    updated = store.update_user(user_id, **changes)
    record_event(gateway, user, "user_update", "updated",
                 {"user_id": user_id, **{k: (v.value if hasattr(v, "value") else v) for k, v in changes.items()}})
    return updated


def _entries(gateway, user: User, limit: int) -> dict:
    try:
        return gateway.audit_entries(user.company_id, limit)
    except GatewayUnavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, ["audit log unavailable"]) from None


@router.get("/audit")
def audit_log(user: UserDep, gateway: GatewayDep, limit: int = Query(200, ge=1, le=1000)) -> dict:
    if user.role not in AUDIT_READERS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ["your role cannot read the audit log"])
    return _entries(gateway, user, limit)


@router.get("/security/summary")
def security_summary(user: AdminDep, gateway: GatewayDep) -> dict:
    """How the controls are doing (the Control page): the admin's view, who sets the controls."""
    data = _entries(gateway, user, 1000)
    counts: dict[str, int] = {}
    by_action: dict[str, int] = {}
    for e in data["entries"]:
        if e.get("decision"):
            counts[e["decision"]] = counts.get(e["decision"], 0) + 1
        by_action[e["action"]] = by_action.get(e["action"], 0) + 1
    recent_blocks = [{"id": e["id"], "timestamp": e["timestamp"], "action": e["action"], "result": e.get("result")}
                     for e in data["entries"] if e.get("decision") == "BLOCK"][:10]
    return {"total": data["total"], "chain_ok": data["chain_ok"], "head_hash": data["head_hash"],
            "decisions": counts, "actions": by_action, "recent_blocks": recent_blocks}
