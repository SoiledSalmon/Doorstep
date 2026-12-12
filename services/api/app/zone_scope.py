from sqlalchemy import select

from app.models import Account, AccountRole, AccountZone, Zone


async def assigned_zones(db, account_id):
    if account_id is None:
        return []
    account = await db.get(Account, account_id)
    if account is None or account.disabled:
        return []
    query = select(Zone.id) if account.role == AccountRole.admin else (
        select(AccountZone.zone_id).where(AccountZone.account_id == account_id)
    )
    return list((await db.scalars(query)).all())


async def account_payload(db, account):
    return {
        "id": str(account.id), "username": account.username, "role": account.role.value,
        "status": "disabled" if account.disabled else "active",
        "zoneIds": [str(zone) for zone in await assigned_zones(db, account.id)],
        "createdAt": account.created_at, "updatedAt": account.updated_at,
    }
