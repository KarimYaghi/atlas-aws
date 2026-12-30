"""Typer CLI (spec Section 10). Calls the service layer directly — no HTTP.

Event-loop rule: each command executes entirely inside a SINGLE asyncio.run()
call — one loop per process invocation, DB engine created and disposed within
that loop (see db/engine.sessionmaker_scope). Never call _run/_run_db twice
in one command: async resources must not cross event loops.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.core.graph import CollectionRun, GraphStore, NodeDetail
from atlas.core.registry import Account, AccountRegistry
from atlas.db.engine import sessionmaker_scope
from atlas.logging import setup_logging

app = typer.Typer(name="atlas", help="ATLAS — AWS Topology, Lineage & Analysis System")
account_app = typer.Typer(help="Manage registered accounts")
app.add_typer(account_app, name="account")
tags_app = typer.Typer(help="Tag policy + compliance (Phase 6)")
app.add_typer(tags_app, name="tags")
tags_policy_app = typer.Typer(help="Manage required-tag policies")
tags_app.add_typer(tags_policy_app, name="policy")

console = Console()


def _run[T](fn: Callable[[async_sessionmaker[AsyncSession]], Awaitable[T]]) -> T:
    """Run one command coroutine in one fresh event loop with a loop-scoped
    session factory."""

    async def wrapper() -> T:
        async with sessionmaker_scope() as factory:
            return await fn(factory)

    return asyncio.run(wrapper())


def _run_db[T](fn: Callable[[AsyncSession], Awaitable[T]]) -> T:
    """Like _run, for commands that need a single DB session."""

    async def with_factory(factory: async_sessionmaker[AsyncSession]) -> T:
        async with factory() as db:
            return await fn(db)

    return _run(with_factory)


@account_app.command("add")
def account_add(
    alias: Annotated[str, typer.Option()],
    account_id: Annotated[str, typer.Option()],
    role_arn: Annotated[str, typer.Option()],
    regions: Annotated[str, typer.Option(help="comma-separated")] = "",
    client_name: Annotated[str, typer.Option()] = "",
    profile: Annotated[
        str,
        typer.Option(help="AWS profile for the base session (default credential chain if unset)"),
    ] = "",
) -> None:
    """Register a managed account."""
    region_list = [r.strip() for r in regions.split(",") if r.strip()]
    account = Account(
        alias=alias,
        account_id=account_id,
        role_arn=role_arn,
        regions=region_list,
        client_name=client_name or None,
        profile=profile or None,
    )
    created = _run_db(lambda db: AccountRegistry(db).add(account))
    console.print(f"[green]registered[/green] {created.alias} ({created.account_id})")


@account_app.command("list")
def account_list() -> None:
    """List registered accounts with last-collection status."""

    async def fetch(db: AsyncSession) -> list[tuple[Account, CollectionRun | None]]:
        registry, store = AccountRegistry(db), GraphStore(db)
        return [(a, await store.last_run(a.alias)) for a in await registry.list()]

    rows = _run_db(fetch)
    table = Table("alias", "account id", "regions", "client", "last run", "status")
    for account, run in rows:
        table.add_row(
            account.alias,
            account.account_id,
            ",".join(account.regions) or "-",
            account.client_name or "-",
            run.started_at.strftime("%Y-%m-%d %H:%M") if run else "never",
            run.status if run else "-",
        )
    console.print(table)


@app.command()
def collect(
    alias: str,
    wait: Annotated[bool, typer.Option(help="wait for completion (CLI always waits)")] = True,
) -> None:
    """Run a full collection for an account and print the report."""
    import atlas.collectors  # noqa: F401 — registers collectors
    from atlas.collectors.base import CollectionRunner

    setup_logging()

    # run + report inside ONE coroutine / event loop — the engine must not
    # outlive or predate the loop it is used on
    async def do(factory: async_sessionmaker[AsyncSession]) -> CollectionRun | None:
        async with factory() as db:
            account = await AccountRegistry(db).get(alias)
        runner = CollectionRunner(factory)
        run_id = await runner.run(account)
        async with factory() as db:
            return await GraphStore(db).get_run(run_id)

    run = _run(do)
    assert run is not None
    color = {"success": "green", "partial": "yellow"}.get(run.status, "red")
    console.print(f"run [{color}]{run.status}[/{color}] id={run.id}")
    stats = run.stats
    console.print(
        f"nodes={stats.get('nodes')} edges={stats.get('edges')} "
        f"duration={stats.get('duration_s')}s"
    )
    if run.errors:
        table = Table("service", "region", "code", "message")
        for err in run.errors:
            table.add_row(
                err.get("service", ""), err.get("region", ""),
                err.get("error_code", ""), err.get("message", "")[:120],
            )
        console.print(table)


@app.command("ls")
def ls(
    alias: str,
    service: Annotated[str, typer.Option()] = "",
    type_: Annotated[str, typer.Option("--type")] = "",
    region: Annotated[str, typer.Option()] = "",
    state: Annotated[str, typer.Option()] = "",
    tag: Annotated[str, typer.Option(help="K:V")] = "",
    q: Annotated[str, typer.Option(help="name contains")] = "",
    limit: Annotated[int, typer.Option()] = 100,
) -> None:
    """List resources in the latest collection, with filters."""
    tag_tuple = None
    if tag:
        key, _, value = tag.partition(":")
        tag_tuple = (key, value)
    page = _run_db(
        lambda db: GraphStore(db).get_nodes(
            alias,
            service=service or None,
            resource_type=type_ or None,
            region=region or None,
            state=state or None,
            tag=tag_tuple,
            name_contains=q or None,
            limit=limit,
        )
    )
    table = Table("service", "type", "name", "region", "state")
    table.add_column("id", overflow="fold")  # full ids — they feed `atlas show`
    for node in page.items:
        table.add_row(
            node.service, node.resource_type, node.name, node.region,
            node.state or "-", node.id,
        )
    console.print(table)
    console.print(f"{len(page.items)} of {page.total} resources")


@app.command()
def show(alias: str, node_id: str) -> None:
    """Show a resource with everything it belongs to (NodeDetail)."""
    detail: NodeDetail = _run_db(lambda db: GraphStore(db).get_node(node_id, alias))
    node = detail.node
    console.print(f"[bold]{node.name}[/bold]  {node.service}:{node.resource_type}")
    console.print(f"id     {node.id}")
    console.print(f"region {node.region}   state {node.state or '-'}")
    if node.tags:
        console.print("tags   " + ", ".join(f"{k}={v}" for k, v in node.tags.items()))

    for title, edges in (("outbound", detail.outbound), ("inbound", detail.inbound)):
        if not edges:
            continue
        table = Table(title=title, min_width=60)
        table.add_column("relation")
        table.add_column("peer")
        table.add_column("type")
        table.add_column("properties")
        for rel in edges:
            peer_name = rel.peer.name if rel.peer else f"[dim]{rel.peer_id}[/dim]"
            peer_type = (
                f"{rel.peer.service}:{rel.peer.resource_type}" if rel.peer else "dangling"
            )
            props = ", ".join(f"{k}={v}" for k, v in rel.properties.items() if v is not None)
            table.add_row(rel.relation.value, peer_name, peer_type, props)
        console.print(table)


@app.command("diff")
def diff_cmd(
    alias: str,
    since: Annotated[str, typer.Option(help="window (24h/7d) or ISO time; vs latest")] = "",
    a: Annotated[str, typer.Option("--a", help="older run id")] = "",
    b: Annotated[str, typer.Option("--b", help="newer run id (default: latest)")] = "",
    include_noise: Annotated[bool, typer.Option(help="disable the noise filter")] = False,
) -> None:
    """What changed between two collections, security first (Phase 6)."""
    from atlas.api.routes.diff import parse_since
    from atlas.diff.models import GraphDiff, Significance

    async def run(db: AsyncSession) -> GraphDiff:
        store = GraphStore(db)
        run_a = a
        if not run_a:
            when = parse_since(since or "24h")
            found = await store.run_at_or_before(alias, when)
            if found is None:
                raise typer.BadParameter(f"no collection at or before {when.isoformat()}")
            run_a = found.id
        run_b = b
        if not run_b:
            latest = await store.latest_collection(alias)
            if latest is None:
                raise typer.BadParameter(f"no successful collection for {alias!r}")
            run_b = latest.id
        return await store.diff(alias, run_a, run_b, include_noise=include_noise)

    result = _run_db(run)
    console.print(
        f"[bold]{alias}[/bold]  {result.run_a.id[:8]} ({result.run_a.started_at:%Y-%m-%d %H:%M})"
        f" → {result.run_b.id[:8]} ({result.run_b.started_at:%Y-%m-%d %H:%M})"
    )
    for warning in result.warnings:
        console.print(f"[yellow]warning:[/yellow] {warning}")
    if result.summary.total_changes == 0 and not result.exposure_delta.newly_exposed:
        console.print("[green]nothing changed between these two collections[/green]")
        return

    delta = result.exposure_delta
    if delta.newly_exposed:
        table = Table(
            "severity", "resource", "path", title="NEWLY EXPOSED", title_style="bold red"
        )
        for res in delta.newly_exposed:
            table.add_row(res.severity, res.name, " → ".join(res.path))
        console.print(table)
    if delta.no_longer_exposed:
        console.print(
            "[green]no longer exposed:[/green] "
            + ", ".join(r.name for r in delta.no_longer_exposed)
        )

    by_sig: dict[Significance, list[str]] = {}
    for node in result.added_nodes:
        by_sig.setdefault(Significance.STRUCTURAL, []).append(
            f"[green]+[/green] {node.resource_type}  {node.name}"
        )
    for node in result.removed_nodes:
        by_sig.setdefault(Significance.STRUCTURAL, []).append(
            f"[red]-[/red] {node.resource_type}  {node.name}"
        )
    for change in result.changed_nodes:
        details = "; ".join(
            f"{c.path}: {c.before!r} → {c.after!r}" for c in change.changes[:3]
        )
        if len(change.changes) > 3:
            details += f" (+{len(change.changes) - 3} more)"
        by_sig.setdefault(change.significance, []).append(
            f"~ {change.resource_type}  {change.name}  [dim]{details}[/dim]"
        )
    for edges, mark in (
        (result.added_edges, "[green]+[/green]"),
        (result.removed_edges, "[red]-[/red]"),
        (result.modified_edges, "~"),
    ):
        for edge in edges:
            by_sig.setdefault(edge.significance, []).append(
                f"{mark} {edge.relation}  {edge.source_name} → {edge.target_name}"
            )

    for sig in Significance:
        rows = by_sig.get(sig, [])
        if not rows:
            continue
        if sig is Significance.COSMETIC and len(rows) > 5:
            console.print(f"[dim]cosmetic: {len(rows)} changes (tags/names) — collapsed[/dim]")
            continue
        console.print(f"\n[bold]{sig.value.upper()}[/bold] ({len(rows)})")
        for row in rows:
            console.print(f"  {row}")
    if result.ignored_paths_applied:
        console.print(
            f"\n[dim]noise filtered: {', '.join(result.ignored_paths_applied)} "
            "(--include-noise to see)[/dim]"
        )


@tags_policy_app.command("set")
def tags_policy_set(
    alias: Annotated[str, typer.Argument(help="account alias, or 'default' for the global policy")],
    require: Annotated[list[str], typer.Option("--require", help="required tag key (repeat)")],
    allow: Annotated[
        list[str],
        typer.Option("--allow", help="Key=v1,v2 allowed values (repeat per key)"),
    ] = [],  # noqa: B006 — typer needs a literal default
    applies_to: Annotated[
        str, typer.Option(help="comma-separated resource types; empty keeps the default set")
    ] = "",
) -> None:
    """Set the required-tag policy for an account (or the global default)."""
    from atlas.tags.policy import GLOBAL_ALIAS, TagPolicy, TagPolicyStore

    allowed: dict[str, list[str]] = {}
    for spec in allow:
        key, _, values = spec.partition("=")
        if not values:
            raise typer.BadParameter(f"--allow needs Key=v1,v2 — got {spec!r}")
        allowed[key.strip()] = [v.strip() for v in values.split(",") if v.strip()]
    kwargs: dict[str, object] = {"required_keys": require, "allowed_values": allowed}
    if applies_to:
        kwargs["applies_to_types"] = [t.strip() for t in applies_to.split(",") if t.strip()]
    policy = TagPolicy.model_validate(kwargs)
    target = GLOBAL_ALIAS if alias == "default" else alias
    _run_db(lambda db: TagPolicyStore(db).set(target, policy))
    scope = "global default" if target == GLOBAL_ALIAS else target
    console.print(
        f"[green]policy set[/green] for {scope}: require {', '.join(require)}"
        + (f"; allowed values on {', '.join(allowed)}" if allowed else "")
    )


@tags_app.command("report")
def tags_report(alias: str) -> None:
    """Tag compliance for the latest collection: coverage, drift, offenders."""
    from atlas.tags.compliance import TagComplianceReport, compute_tag_compliance
    from atlas.tags.policy import TagPolicyStore

    async def run(db: AsyncSession) -> TagComplianceReport:
        store = GraphStore(db)
        payload = await store.get_graph(alias)
        policy, source = await TagPolicyStore(db).resolve(alias)
        return compute_tag_compliance(alias, payload.collection_id, payload.nodes, policy, source)

    report = _run_db(run)
    if report.policy is None:
        console.print(
            "[yellow]no tag policy configured[/yellow] — "
            "set one with: atlas tags policy set … --require Owner"
        )
        return
    console.print(
        f"[bold]{alias}[/bold] tag compliance ({report.policy_source} policy): "
        f"{report.coverage_pct}% of {report.in_scope} in-scope resources "
        f"({report.excluded} excluded as untaggable/AWS-managed)"
    )
    table = Table("required key", "present", "coverage")
    for kc in report.per_key:
        table.add_row(kc.key, str(kc.present), f"{kc.coverage_pct}%")
    console.print(table)
    if report.drift:
        drift_table = Table("key", "variants", title="value drift (case-insensitive)")
        for d in report.drift:
            drift_table.add_row(
                d.key,
                ", ".join(f"{v.value} ({v.count})" for v in d.variants),
            )
        console.print(drift_table)
    if report.offenders:
        off = Table("resource", "type", "missing", "invalid", title="offenders")
        for o in report.offenders[:25]:
            off.add_row(
                o.name, o.resource_type, ", ".join(o.missing) or "-",
                ", ".join(f"{k}={v}" for k, v in o.invalid.items()) or "-",
            )
        console.print(off)
        if len(report.offenders) > 25:
            console.print(f"[dim]… and {len(report.offenders) - 25} more[/dim]")


@app.command()
def prune(
    keep: Annotated[
        int, typer.Option(help="collections to keep per account (0 = ATLAS_RETENTION_RUNS)")
    ] = 0,
    dry_run: Annotated[
        bool, typer.Option("--dry-run/--execute", help="print what would go (default) or delete")
    ] = True,
) -> None:
    """Prune old collections. Never touches the latest successful run or any
    run referenced by a recommendation or an enablement audit row."""
    from atlas.config import get_settings
    from atlas.db.prune import PrunePlan, execute_prune, plan_prune

    keep_n = keep or get_settings().retention_runs

    async def run(db: AsyncSession) -> tuple[PrunePlan, int]:
        plan = await plan_prune(db, keep_n)
        deleted = 0
        if not dry_run and plan.candidates:
            deleted = await execute_prune(db, plan)
        return plan, deleted

    plan, deleted = _run_db(run)
    if not plan.candidates:
        console.print(f"[green]nothing to prune[/green] (keep={keep_n}, {plan.kept} runs kept)")
        return
    table = Table("run id", "account", "started", "status", "nodes")
    for c in plan.candidates:
        table.add_row(
            c.run_id, c.account_alias, c.started_at.strftime("%Y-%m-%d %H:%M"),
            c.status, str(c.nodes),
        )
    console.print(table)
    if dry_run:
        console.print(
            f"[yellow]dry run:[/yellow] {len(plan.candidates)} collection(s) would be "
            f"deleted, {plan.kept} kept (keep={keep_n}). Run with --execute to delete."
        )
    else:
        console.print(f"[red]deleted[/red] {deleted} collection(s), {plan.kept} kept")


@app.command()
def digest(
    accounts: Annotated[str, typer.Option(help="comma-separated aliases; empty = all")] = "",
    since: Annotated[str, typer.Option(help="window (24h/7d) or ISO time")] = "24h",
    send: Annotated[bool, typer.Option(help="deliver to Telegram (prints by default)")] = False,
) -> None:
    """Build the operations digest; print it, or --send it to Telegram."""
    from atlas.api.routes.diff import parse_since
    from atlas.digest.build import DigestBuilder
    from atlas.digest.lede import generate_lede
    from atlas.digest.render import render_digest
    from atlas.digest.telegram import TelegramNotConfiguredError, send_digest

    aliases = [a.strip() for a in accounts.split(",") if a.strip()] or None

    async def run(db: AsyncSession) -> tuple[str, int]:
        built = await DigestBuilder(db).build(since=parse_since(since), accounts=aliases)
        built.lede = await generate_lede(db, built)
        text = render_digest(built)
        chunks = 0
        if send:
            chunks = await send_digest(text)
        return text, chunks

    try:
        text, chunks = _run_db(run)
    except TelegramNotConfiguredError as err:
        console.print(f"[red]{err}[/red]")
        raise typer.Exit(1) from err
    # markup=False: digest text contains [alias] / [high] which Rich would
    # otherwise silently eat as style tags
    console.print(text, markup=False)
    if send:
        console.print(f"\n[green]sent to Telegram[/green] ({chunks} message(s))")


@app.command()
def schedule() -> None:
    """Opportunistic scheduler loop (Phase 7, compose profile "scheduler").

    Collects every enabled account every ATLAS_COLLECT_INTERVAL_HOURS and
    sends the digest once per day at ATLAS_DIGEST_HOUR. Honest limitation: on
    a laptop this fires while the lid is open and silently misses otherwise —
    it keeps the graph warm during a work day, it is not an alerting
    mechanism. No APScheduler, no Celery, no Redis.
    """
    import time
    from datetime import date, datetime

    from sqlalchemy import text

    import atlas.collectors  # noqa: F401 — registers collectors
    from atlas.api.routes.diff import parse_since
    from atlas.collectors.base import CollectionRunner
    from atlas.config import get_settings
    from atlas.digest.build import DigestBuilder
    from atlas.digest.lede import generate_lede
    from atlas.digest.render import render_digest
    from atlas.digest.telegram import TelegramNotConfiguredError, send_digest

    setup_logging()
    settings = get_settings()
    interval_s = settings.collect_interval_hours * 3600
    # one key for the whole collect sweep: two schedulers against the same
    # database must not double-collect. Session-level advisory lock, held on
    # one pinned connection for the sweep's duration; the server releases it
    # automatically if the process dies.
    lock_key = 0x41544C41  # "ATLA"

    async def sweep(factory: async_sessionmaker[AsyncSession]) -> None:
        async with factory() as lock_db:
            conn = await lock_db.connection()  # pin one connection for lock+unlock
            got = (
                await conn.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_key})
            ).scalar()
            if not got:
                console.print(
                    "[yellow]collect sweep skipped:[/yellow] another scheduler holds the lock"
                )
                return
            try:
                async with factory() as db:
                    accounts = [a for a in await AccountRegistry(db).list() if a.enabled]
                runner = CollectionRunner(factory)
                for account in accounts:
                    try:
                        run_id = await runner.run(account)
                        console.print(f"[green]collected[/green] {account.alias} run={run_id}")
                    except Exception as err:  # fail soft, report loud — never abort the sweep
                        console.print(f"[red]collection failed[/red] {account.alias}: {err}")
            finally:
                await conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})

    async def send_daily_digest(factory: async_sessionmaker[AsyncSession]) -> None:
        async with factory() as db:
            built = await DigestBuilder(db).build(since=parse_since("24h"), accounts=None)
            built.lede = await generate_lede(db, built)
            chunks = await send_digest(render_digest(built))
        console.print(f"[green]digest sent[/green] ({chunks} message(s))")

    async def loop(factory: async_sessionmaker[AsyncSession]) -> None:
        console.print(
            f"scheduler up: collect every {settings.collect_interval_hours}h, "
            f"digest at {settings.digest_hour:02d}:00 local"
        )
        last_sweep: float | None = None
        last_digest: date | None = None
        while True:
            if last_sweep is None or time.monotonic() - last_sweep >= interval_s:
                await sweep(factory)
                last_sweep = time.monotonic()
            now = datetime.now()
            if now.hour == settings.digest_hour and last_digest != now.date():
                try:
                    await send_daily_digest(factory)
                except TelegramNotConfiguredError:
                    console.print("[dim]digest skipped: Telegram not configured[/dim]")
                except Exception as err:  # the loop must survive a bad digest
                    console.print(f"[red]digest failed[/red]: {err}")
                last_digest = now.date()
            await asyncio.sleep(60)

    _run(loop)


@app.command("seed-demo")
def seed_demo() -> None:
    """Seed the synthetic 'megacorp' demo environment (4 VPCs, TGW, multi-region,
    EKS/EC2/RDS/S3/DynamoDB/EFS/IAM/Bedrock) directly into the DB — no AWS."""
    import contextlib
    import uuid
    from datetime import UTC, datetime

    from sqlalchemy import delete, insert

    from atlas.core.registry import Account, AccountExistsError
    from atlas.db.models import CollectionRunRow, EdgeRow, NodeRow
    from atlas.seed import DEMO_ALIAS, build_demo
    from atlas.seed.demo import DEMO_ACCOUNT_ID, DEMO_REGIONS

    async def run(db: AsyncSession) -> tuple[int, int]:
        registry = AccountRegistry(db)
        # re-seeding an existing demo account is fine
        with contextlib.suppress(AccountExistsError):
            await registry.add(
                Account(
                    alias=DEMO_ALIAS,
                    account_id=DEMO_ACCOUNT_ID,
                    role_arn=f"arn:aws:iam::{DEMO_ACCOUNT_ID}:role/AtlasReadOnlyRole",
                    regions=DEMO_REGIONS,
                    client_name="Demo (synthetic)",
                )
            )

        run_id = str(uuid.uuid4())
        ts = datetime.now(UTC)
        nodes, edges = build_demo(DEMO_ACCOUNT_ID, run_id, ts)
        db.add(
            CollectionRunRow(
                id=run_id,
                account_alias=DEMO_ALIAS,
                started_at=ts,
                finished_at=ts,
                status="success",
                stats={"nodes": len(nodes), "edges": len(edges), "duration_s": 0.0},
            )
        )
        # clear any prior demo collections so the account shows exactly this graph
        await db.execute(
            delete(NodeRow).where(
                NodeRow.account_id == DEMO_ACCOUNT_ID, NodeRow.collection_id != run_id
            )
        )
        for i in range(0, len(nodes), 500):
            await db.execute(insert(NodeRow), [n.model_dump() for n in nodes[i : i + 500]])
        for i in range(0, len(edges), 500):
            await db.execute(
                insert(EdgeRow),
                [{**e.model_dump(), "relation": e.relation.value} for e in edges[i : i + 500]],
            )
        await db.commit()
        return len(nodes), len(edges)

    node_count, edge_count = _run_db(run)
    console.print(
        f"[green]seeded[/green] {DEMO_ALIAS}: {node_count} nodes, {edge_count} edges "
        f"across {', '.join(DEMO_REGIONS)}"
    )


@app.command()
def summary(alias: str) -> None:
    """Counts by service/type/region and last run info."""
    data = _run_db(lambda db: GraphStore(db).summary(alias))
    if data["last_run"] is None:
        console.print("[yellow]no collection yet[/yellow]")
        return
    run = data["last_run"]
    console.print(
        f"last run {run['id']} [{run['status']}] at {run['started_at']} "
        f"nodes={run['stats'].get('nodes')} edges={run['stats'].get('edges')}"
    )
    table = Table("service", "count")
    for service, count in sorted(data["by_service"].items()):
        table.add_row(service, str(count))
    console.print(table)
    table = Table("type", "count")
    for rtype, count in sorted(data["by_type"].items()):
        table.add_row(rtype, str(count))
    console.print(table)


if __name__ == "__main__":
    app()
