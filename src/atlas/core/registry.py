"""Account registry CRUD (spec Section 4)."""

from datetime import datetime

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.db.models import AccountRow


class Account(BaseModel):
    alias: str
    account_id: str
    role_arn: str
    external_id_ref: str | None = None
    regions: list[str] = Field(default_factory=list)
    client_name: str | None = None
    # AWS profile for the base session before AssumeRole; None → default chain
    profile: str | None = None
    # Phase 5 (S1): write role, deployed separately per account. None = read-only
    # — the account stays read-only until someone deliberately makes it otherwise.
    enablement_role_arn: str | None = None
    enabled: bool = True
    created_at: datetime | None = None


class AccountExistsError(Exception):
    pass


class AccountNotFoundError(Exception):
    pass


def _to_model(row: AccountRow) -> Account:
    return Account(
        alias=row.alias,
        account_id=row.account_id,
        role_arn=row.role_arn,
        external_id_ref=row.external_id_ref,
        regions=list(row.regions or []),
        client_name=row.client_name,
        profile=row.profile,
        enablement_role_arn=row.enablement_role_arn,
        enabled=row.enabled,
        created_at=row.created_at,
    )


class AccountRegistry:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, account: Account) -> Account:
        existing = await self._session.get(AccountRow, account.alias)
        if existing is not None:
            raise AccountExistsError(f"account alias {account.alias!r} already registered")
        row = AccountRow(
            alias=account.alias,
            account_id=account.account_id,
            role_arn=account.role_arn,
            external_id_ref=account.external_id_ref,
            regions=list(account.regions),
            client_name=account.client_name,
            profile=account.profile,
            enablement_role_arn=account.enablement_role_arn,
            enabled=account.enabled,
        )
        self._session.add(row)
        await self._session.commit()
        return _to_model(row)

    async def get(self, alias: str) -> Account:
        row = await self._session.get(AccountRow, alias)
        if row is None:
            raise AccountNotFoundError(f"unknown account alias {alias!r}")
        return _to_model(row)

    async def list(self) -> list[Account]:
        rows = (await self._session.scalars(select(AccountRow).order_by(AccountRow.alias))).all()
        return [_to_model(r) for r in rows]

    async def remove(self, alias: str) -> None:
        row = await self._session.get(AccountRow, alias)
        if row is None:
            raise AccountNotFoundError(f"unknown account alias {alias!r}")
        await self._session.delete(row)
        await self._session.commit()
