import os
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from securefin_contracts import Role, User

from .gateway import Gateway
from .store import DataStore


def get_store(request: Request) -> DataStore:
    return request.app.state.store


def get_gateway(request: Request) -> Gateway:
    return request.app.state.gateway


def dev_login_enabled() -> bool:
    """X-User-Id sign-in: on by default locally (tests, the sample users); on a Vercel deployment only when
    DEV_LOGIN=1 is set on purpose. DEV_LOGIN=0 turns it off anywhere."""
    if os.environ.get("DEV_LOGIN") == "0":
        return False
    return not os.environ.get("VERCEL") or os.environ.get("DEV_LOGIN") == "1"


def current_user(
    store: Annotated[DataStore, Depends(get_store)],
    authorization: Annotated[str | None, Header()] = None,
    x_user_id: Annotated[int | None, Header()] = None,
) -> User:
    """Authorization: Bearer <JWT> from POST /auth/login. The stored user decides role and company, so a role change
    or deactivation applies at once; a token for a user moved to another company is refused."""
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in", headers={"WWW-Authenticate": "Bearer"})
        from .auth import decode_token  # auth imports this module

        claims = decode_token(token.strip())
        user = store.user(int(claims["sub"]))
        if user is None or not user.is_active or user.company_id != int(claims["company_id"]):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in", headers={"WWW-Authenticate": "Bearer"})
        return user

    # Development login: the caller names its user in X-User-Id. Anyone who can reach the
    # api can claim any user, so it is off on public deployments.
    if x_user_id is not None and dev_login_enabled():
        user = store.user(x_user_id)
        if user is not None and user.is_active:
            return user
    if x_user_id is not None and not dev_login_enabled():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "sign-in is not available on this deployment")
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in", headers={"WWW-Authenticate": "Bearer"})


def require_roles(*roles: Role):
    """Dependency: the signed-in user must have one of these roles (403 otherwise)."""

    def check(user: Annotated[User, Depends(current_user)]) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, [f"your role ({user.role.value}) cannot do this"])
        return user

    return check


StoreDep = Annotated[DataStore, Depends(get_store)]
GatewayDep = Annotated[Gateway, Depends(get_gateway)]
UserDep = Annotated[User, Depends(current_user)]
AdminDep = Annotated[User, Depends(require_roles(Role.ADMIN))]
FinanceDep = Annotated[User, Depends(require_roles(Role.ADMIN, Role.ACCOUNTANT))]
ApproverDep = Annotated[User, Depends(require_roles(Role.ADMIN, Role.APPROVER))]
