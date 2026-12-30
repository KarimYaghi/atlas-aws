from fastapi import APIRouter
from pydantic import BaseModel, Field

from atlas.api.deps import DbSession
from atlas.core.graph import CollectionRun, GraphStore
from atlas.core.registry import Account, AccountRegistry

router = APIRouter(tags=["accounts"])


class AccountCreate(BaseModel):
    alias: str = Field(min_length=1, max_length=64)
    account_id: str = Field(pattern=r"^\d{12}$")
    role_arn: str
    regions: list[str] = Field(default_factory=list)
    client_name: str | None = None
    profile: str | None = None


class AccountWithStatus(BaseModel):
    account: Account
    last_run: CollectionRun | None = None


@router.post("/accounts", status_code=201)
async def register_account(payload: AccountCreate, db: DbSession) -> Account:
    return await AccountRegistry(db).add(Account(**payload.model_dump()))


@router.get("/accounts")
async def list_accounts(db: DbSession) -> list[AccountWithStatus]:
    registry = AccountRegistry(db)
    store = GraphStore(db)
    out: list[AccountWithStatus] = []
    for account in await registry.list():
        out.append(
            AccountWithStatus(account=account, last_run=await store.last_run(account.alias))
        )
    return out


@router.delete("/accounts/{alias}", status_code=204)
async def delete_account(alias: str, db: DbSession) -> None:
    await AccountRegistry(db).remove(alias)
