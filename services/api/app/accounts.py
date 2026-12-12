from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_registry_db
from app.errors import error_response
from app.models import Account, AccountRole, AccountZone, AuditLog, Zone
from app.security import hash_password, require_admin
from app.zone_scope import account_payload

router = APIRouter(prefix="/accounts", tags=["admin"])


def check_password(password: str) -> str:
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password exceeds bcrypt's byte limit")
    return password


class CreateAccount(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]{2,31}$")
    role: AccountRole
    initialPassword: str = Field(min_length=10)
    zoneIds: list[UUID] = Field(default_factory=list)

    check_length = field_validator("initialPassword")(check_password)


class AccountPatch(BaseModel):
    role: AccountRole | None = None
    status: Literal["active", "disabled"] | None = None
    zoneIds: list[UUID] | None = None


class ResetPassword(BaseModel):
    newPassword: str = Field(min_length=10)

    check_length = field_validator("newPassword")(check_password)


async def replace_zones(db, account_id, requested):
    ids = set(requested)
    found = set((await db.scalars(select(Zone.id).where(Zone.id.in_(ids)))).all())
    if found != ids:
        raise HTTPException(status_code=422, detail="Unknown zone")
    await db.execute(delete(AccountZone).where(AccountZone.account_id == account_id))
    db.add_all([AccountZone(account_id=account_id, zone_id=zone_id) for zone_id in ids])


def audit(db, admin_id, account_id, action):
    db.add(AuditLog(account_id=admin_id, action=action, target_type="account", target_id=account_id, details={}))


@router.get("")
async def list_accounts(
    db: AsyncSession = Depends(get_registry_db),
    admin: Account = Depends(require_admin),
):
    return [await account_payload(db, account) for account in (await db.scalars(
        select(Account).order_by(Account.username)
    )).all()]


@router.post("", status_code=201)
async def create_account(
    request: CreateAccount,
    db: AsyncSession = Depends(get_registry_db),
    admin: Account = Depends(require_admin),
):
    account = Account(username=request.username, role=request.role, password_hash=hash_password(request.initialPassword))
    db.add(account)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        return error_response("USERNAME_TAKEN", status_code=409)
    await replace_zones(db, account.id, request.zoneIds)
    audit(db, admin.id, account.id, "account.create")
    await db.commit()
    return await account_payload(db, account)


@router.patch("/{account_id}")
async def update_account(
    account_id: UUID,
    request: AccountPatch,
    db: AsyncSession = Depends(get_registry_db),
    admin: Account = Depends(require_admin),
):
    # Serialize administrator removals so the last active administrator always survives.
    await db.execute(text("LOCK TABLE accounts IN SHARE ROW EXCLUSIVE MODE"))
    account = await db.get(Account, account_id, populate_existing=True)
    if account is None:
        raise HTTPException(status_code=404)
    if account.role == AccountRole.admin and not account.disabled and (
        request.status == "disabled" or request.role not in (None, AccountRole.admin)
    ):
        another = await db.scalar(select(Account.id).where(
            Account.id != account.id, Account.role == AccountRole.admin, Account.disabled.is_(False),
        ).limit(1))
        if not another:
            return error_response("CONFLICT", "Keep at least one active administrator.", status_code=409)

    if request.status is not None:
        account.disabled = request.status == "disabled"
    if request.role is not None:
        account.role = request.role
    if request.zoneIds is not None:
        await replace_zones(db, account.id, request.zoneIds)
    audit(db, admin.id, account.id, "account.update")
    await db.commit()
    await db.refresh(account)
    return await account_payload(db, account)


@router.put("/{account_id}/password", status_code=204)
async def reset_password(
    account_id: UUID,
    request: ResetPassword,
    db: AsyncSession = Depends(get_registry_db),
    admin: Account = Depends(require_admin),
):
    account = await db.get(Account, account_id, with_for_update=True)
    if account is None:
        raise HTTPException(status_code=404)
    account.password_hash = hash_password(request.newPassword)
    audit(db, admin.id, account.id, "account.password_reset")
    await db.commit()
    return Response(status_code=204)
