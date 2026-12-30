"""Digest (Phase 6 spec Section 6, acceptance 6).

Quiet digest is ONE line; a world-open change leads with the open_admin
exposure. All against built Digest objects — no live Telegram in CI.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.core.registry import Account, AccountRegistry
from atlas.db.models import CollectionRunRow, EnablementAuditRow, RecommendationRow
from atlas.digest.build import DigestBuilder
from atlas.digest.render import chunk_message, render_digest
from atlas.digest.telegram import TelegramNotConfiguredError, send_digest
from tests.conftest import NOW
from tests.fixtures.network import NetworkFixture, nacl_allow_all

ALIAS = "acme"
SINCE = NOW - timedelta(hours=24)


def _scenario(fx: NetworkFixture, *, world_ssh: bool) -> None:
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("pub", "vpc-a", "10.0.1.0/24")
    fx.route_table("rtb-pub", "vpc-a")
    fx.associate_rtb("pub", "rtb-pub")
    igw = fx.igw("igw-a", "vpc-a")
    fx.route("rtb-pub", "0.0.0.0/0", igw)
    fx.nacl("nacl-pub", ["pub"], nacl_allow_all())
    fx.sg("sg-web", "vpc-a")
    fx.instance("web", "pub", ["sg-web"], "10.0.1.10", public_ip="1.2.3.4")
    if world_ssh:
        fx.allow_ingress("sg-web", "0.0.0.0/0", protocol="tcp", from_port=22, to_port=22)


async def _seed(
    db_sessionmaker: async_sessionmaker[AsyncSession],
    *,
    second_run_world_ssh: bool,
) -> None:
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(
            Account(alias=ALIAS, account_id="123456789012", role_arn="arn:x",
                    regions=["us-east-1"])
        )
        for run_id, offset, world_ssh in (
            ("run-1", 0, False),
            ("run-2", 1, second_run_world_ssh),
        ):
            fx = NetworkFixture()
            _scenario(fx, world_ssh=world_ssh)
            nodes, edges = fx.to_rows(run_id, NOW + timedelta(hours=offset))
            db.add(CollectionRunRow(
                id=run_id, account_alias=ALIAS, status="success",
                started_at=NOW + timedelta(hours=offset),
                finished_at=NOW + timedelta(hours=offset, minutes=5),
            ))
            for row in (*nodes, *edges):
                db.add(row)
        await db.commit()


async def test_quiet_digest_is_one_line(
    db_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    await _seed(db_sessionmaker, second_run_world_ssh=False)
    async with db_sessionmaker() as db:
        digest = await DigestBuilder(db).build(since=SINCE)
    assert digest.notable is False
    text = render_digest(digest)
    _header, body = text.split("\n", 1)
    assert body == "1 account(s) collected, nothing notable."
    assert "\n" not in body  # ONE line — padding trains people to stop reading


async def test_open_admin_exposure_leads_the_digest(
    db_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    await _seed(db_sessionmaker, second_run_world_ssh=True)
    async with db_sessionmaker() as db:
        # extra content that must sort BELOW the exposure
        db.add(RecommendationRow(
            id="rec-1", collection_id="run-2", account_alias=ALIAS, lens="cost",
            dedup_key="k", payload={"severity": "high", "title": "Delete unattached volume"},
            first_seen=NOW + timedelta(hours=1), created_at=NOW + timedelta(hours=1),
        ))
        db.add(EnablementAuditRow(
            id="aud-1", plan_id="166d1c2e-0000", account_alias=ALIAS, region="us-east-1",
            service_key="guardduty", plan_json={}, confirmation=f"{ALIAS}/us-east-1",
            caller="api-token@127.0.0.1", status="applied", results_json=[],
            started_at=NOW + timedelta(hours=1), finished_at=NOW + timedelta(hours=1),
        ))
        await db.commit()
    async with db_sessionmaker() as db:
        digest = await DigestBuilder(db).build(since=SINCE)

    assert digest.notable is True
    account = digest.accounts[0]
    assert len(account.open_admin) == 1
    assert "web" in account.open_admin[0]
    assert account.new_recommendations == ["[high] Delete unattached volume"]
    assert account.enablement_entries == ["guardduty applied in us-east-1 (plan 166d1c2e)"]

    text = render_digest(digest)
    lines = text.splitlines()
    first_finding = next(line for line in lines if line.startswith("  "))
    assert "OPEN ADMIN" in first_finding  # the top line of any digest containing one
    assert text.index("OPEN ADMIN") < text.index("security:")
    assert text.index("security:") < text.index("advisor:")
    assert text.index("advisor:") < text.index("enablement:")


async def test_never_collected_account_is_reported_not_invented(
    db_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(
            Account(alias="empty", account_id="222222222222", role_arn="arn:y", regions=[])
        )
        digest = await DigestBuilder(db).build(since=SINCE)
    assert digest.accounts[0].collection_status is None
    assert digest.notable is False


def test_chunking_splits_on_section_boundaries() -> None:
    sections = [f"section {i}\n" + "x" * 500 for i in range(10)]
    text = "\n\n".join(sections)
    chunks = chunk_message(text, limit=1200)
    assert all(len(c) <= 1200 for c in chunks)
    # no section was cut mid-finding: every section header survives intact
    joined = "\n\n".join(chunks)
    for i in range(10):
        assert f"section {i}" in joined
    # sections are whole within chunks (each chunk starts at a boundary)
    assert all(chunk.startswith("section") for chunk in chunks)


def test_oversized_single_section_falls_back_to_lines() -> None:
    text = "\n".join(f"line {i} " + "y" * 100 for i in range(50))
    chunks = chunk_message(text, limit=1000)
    assert all(len(c) <= 1000 for c in chunks)
    assert sum(c.count("line ") for c in chunks) == 50


async def test_telegram_unconfigured_raises_not_sends() -> None:
    with pytest.raises(TelegramNotConfiguredError):
        await send_digest("test digest")
