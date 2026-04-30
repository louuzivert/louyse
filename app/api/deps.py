from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.entities import Cliente, User
from app.models.enums import UserRole
from app.security import decode_token_safe

security_scheme = HTTPBearer(auto_error=True)
security_scheme_optional = HTTPBearer(auto_error=False)


def get_db() -> Session:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_token_payload(
    creds: Annotated[HTTPAuthorizationCredentials, Depends(security_scheme)],
) -> dict:
    try:
        return decode_token_safe(creds.credentials)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token invalido ou expirado.") from exc


def get_optional_token_payload(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(security_scheme_optional)],
) -> dict | None:
    if creds is None:
        return None
    try:
        return decode_token_safe(creds.credentials)
    except ValueError:
        return None


def get_current_user(
    payload: Annotated[dict, Depends(get_current_token_payload)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    uid = payload.get("sub")
    if not uid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token mal formado.")
    user = db.get(User, uid)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuario inativo ou inexistente.")
    return user


def require_roles(*roles: UserRole) -> Callable[[User], User]:
    allowed = {r.value for r in roles}

    def _checker(user: User = Depends(get_current_user)) -> User:
        role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
        if role_val not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Permissao insuficiente.")
        return user

    return _checker


def cliente_id_escopo(user: User, db: Session) -> str:
    cid = db.scalar(select(Cliente.id).where(Cliente.user_id == user.id))
    if cid is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cliente nao encontrado para este usuario.")
    return str(cid)


def require_cliente_escopo(payload_cliente_id: str | None, user: User, db: Session) -> str:
    esperado = cliente_id_escopo(user, db)
    if payload_cliente_id is not None and payload_cliente_id != esperado:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nao pode agir em nome de outro cliente.")
    return esperado
