"""Agent tools (spec 2.3) — thin, read-only wrappers over existing services.

Every tool reads the stored graph (or the pricing cache) and none mutates
anything (P1). One documented exception to "never touches AWS live":
`get_timeline` (Phase 6 spec Section 9) serves from the CloudTrail cache and
fetches gaps via `cloudtrail:LookupEvents` — read-only, through the READ role.
The schemas' descriptions are the contract the model reasons over, so they are
deliberately crisp. `ToolBox.run` dispatches by name and always returns a JSON
string.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from atlas.ai.pricing import PricingClient, PricingService, parse_query
from atlas.analysis.exposure import compute_exposure
from atlas.analysis.models import ReachabilityQuery
from atlas.analysis.reachability import evaluate
from atlas.core.graph import GraphStore, NoCollectionError, NodeNotFoundError
from atlas.core.registry import AccountNotFoundError, AccountRegistry

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "search_resources",
        "description": (
            "Search collected AWS resources in one account by structured filters. "
            "Returns compact rows (id, name, type, region, state, key tags). Use this "
            "first to find resources by service/type/state/tag/name before asking for "
            "detail. Does NOT search across accounts — use find_pattern for that."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "account": {"type": "string", "description": "Alias. Omit to use current scope."},
                "service": {"type": "string", "description": "e.g. ec2, vpc, rds, elbv2, s3, iam"},
                "resource_type": {"type": "string", "description": "e.g. instance, security-group"},
                "region": {"type": "string"},
                "state": {"type": "string", "description": "e.g. running, stopped, available"},
                "tag": {"type": "string", "description": "K:V exact-match tag filter"},
                "name_contains": {"type": "string"},
                "limit": {"type": "integer", "description": "max rows, capped at 100"},
            },
        },
    },
    {
        "name": "get_resource_detail",
        "description": (
            "Full detail for one resource by node id: its useful properties (filtered) "
            "and its relations (what it's in, what it's secured by, what it targets). "
            "Use after search_resources to inspect a specific resource."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "account": {"type": "string"},
                "node_id": {"type": "string", "description": "The node id (usually an ARN)."},
            },
            "required": ["node_id"],
        },
    },
    {
        "name": "get_graph_summary",
        "description": (
            "Inventory counts by service, type, and region for an account, plus the "
            "last collection's freshness. Use to answer 'how many X' or 'when was this "
            "collected' without listing resources."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"account": {"type": "string"}},
        },
    },
    {
        "name": "check_reachability",
        "description": (
            "Statically evaluate whether traffic can flow from a source resource to a "
            "destination on a protocol/port, using only the collected graph. Returns a "
            "verdict (reachable|blocked|unknown), the ordered check trace, the blockers, "
            "and copy-ready fix CLIs. Never guesses — undecidable checks return unknown."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "account": {"type": "string"},
                "source_id": {"type": "string", "description": "source node id"},
                "destination_id": {"type": "string"},
                "protocol": {"type": "string", "enum": ["tcp", "udp", "icmp"]},
                "port": {"type": "integer", "description": "required for tcp/udp"},
            },
            "required": ["source_id", "destination_id", "protocol"],
        },
    },
    {
        "name": "get_exposure",
        "description": (
            "List resources open to the internet in an account: only those with a "
            "world-open SG ingress AND a public IP / internet-facing LB AND a route to "
            "an internet gateway. Returns open ports, the SG rule refs, the path from "
            "0.0.0.0/0, and a severity (open_admin > open_service > open_other)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"account": {"type": "string"}},
        },
    },
    {
        "name": "find_pattern",
        "description": (
            "Run one resource filter across ALL registered accounts at once. Returns "
            "per-account match counts and a few sample rows each. Use for questions like "
            "'which accounts still run gp2 volumes' or 'find every public RDS'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "service": {"type": "string"},
                "resource_type": {"type": "string"},
                "region": {"type": "string"},
                "state": {"type": "string"},
                "tag": {"type": "string", "description": "K:V"},
                "name_contains": {"type": "string"},
            },
        },
    },
    {
        "name": "get_pricing",
        "description": (
            "Look up on-demand AWS prices (EC2/EBS/RDS/NAT) from the AWS Price List API "
            "cache. Query is freeform, e.g. 't3.large us-east-1', 'db.r6g.large', 'gp3'. "
            "Returns unit price and a 730-hour monthly estimate. Cite real numbers from "
            "here rather than estimating."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "region": {"type": "string", "description": "default us-east-1"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "diff_collections",
        "description": (
            "Compare two collection snapshots of an account: what was added, removed, "
            "and changed, classified by significance (security > structural > state > "
            "config > cosmetic), plus the exposure delta (newly internet-reachable "
            "resources). Give run_a/run_b ids (from earlier runs), or `since` "
            "('24h', '7d', or ISO time) to compare the latest run against that point. "
            "Returns the classified summary, not the raw dump."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "account": {"type": "string"},
                "run_a": {"type": "string", "description": "older run id"},
                "run_b": {"type": "string", "description": "newer run id (default latest)"},
                "since": {"type": "string", "description": "window like 24h/7d, or ISO time"},
            },
        },
    },
    {
        "name": "get_timeline",
        "description": (
            "CloudTrail Event history for an account: who changed what, when. Write "
            "events only, correlated to graph nodes as CANDIDATE matches (name+time "
            "heuristic, not proof). Covers at most the last 90 days — say so if asked "
            "about anything older. Changes made by ATLAS itself appear with an "
            "atlas_plan_prefix tying them to their enablement plan."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "account": {"type": "string"},
                "since": {"type": "string", "description": "window like 24h/7d, or ISO time"},
                "until": {"type": "string"},
                "resource_id": {"type": "string", "description": "node id to filter on"},
                "event_name": {
                    "type": "string",
                    "description": "e.g. AuthorizeSecurityGroupIngress",
                },
                "username": {"type": "string", "description": "substring match"},
                "limit": {"type": "integer", "description": "max events, capped at 50"},
            },
        },
    },
    {
        "name": "get_tag_compliance",
        "description": (
            "Tag compliance for an account against its required-tag policy: coverage "
            "percentage overall / per key / per service, resources missing required "
            "tags or with off-policy values, and case-drift (prod vs Prod) per key. "
            "Says so honestly if no policy is configured."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"account": {"type": "string"}},
        },
    },
]

_PROP_WHITELIST: dict[str, list[str]] = {
    "instance": ["InstanceType", "PrivateIpAddress", "PublicIpAddress", "VpcId", "SubnetId"],
    "db-instance": ["DBInstanceClass", "Engine", "EngineVersion", "MultiAZ", "PubliclyAccessible",
                    "AllocatedStorage", "StorageType", "DBInstanceStatus"],
    "volume": ["VolumeType", "Size", "State", "Iops", "Encrypted", "AvailabilityZone"],
    "load-balancer": ["Type", "Scheme", "State", "DNSName"],
    "security-group": ["GroupName", "Description", "VpcId"],
    "subnet": ["CidrBlock", "AvailabilityZone", "VpcId"],
    "vpc": ["CidrBlock", "IsDefault"],
    "function": ["Runtime", "MemorySize", "Timeout", "Handler"],
    "nat-gateway": ["State", "SubnetId"],
    "eip": ["PublicIp", "AllocationId", "AssociationId"],
    "snapshot": ["VolumeSize", "State", "Description"],
}


class ToolBox:
    def __init__(
        self,
        db: AsyncSession,
        *,
        default_account: str | None = None,
        pricing_client: PricingClient | None = None,
    ) -> None:
        self._db = db
        self._default_account = default_account
        self._store = GraphStore(db)
        self._registry = AccountRegistry(db)
        self._pricing = PricingService(db, pricing_client)

    def schemas(self) -> list[dict[str, Any]]:
        return TOOL_SCHEMAS

    async def run(self, name: str, inp: dict[str, Any]) -> str:
        handler = {
            "search_resources": self._search_resources,
            "get_resource_detail": self._get_resource_detail,
            "get_graph_summary": self._get_graph_summary,
            "check_reachability": self._check_reachability,
            "get_exposure": self._get_exposure,
            "find_pattern": self._find_pattern,
            "get_pricing": self._get_pricing,
            "diff_collections": self._diff_collections,
            "get_timeline": self._get_timeline,
            "get_tag_compliance": self._get_tag_compliance,
        }.get(name)
        if handler is None:
            return _err(f"unknown tool {name!r}")
        try:
            return await handler(inp)
        except (NoCollectionError, NodeNotFoundError, AccountNotFoundError) as err:
            return _err(str(err))

    # -- tools -------------------------------------------------------------
    def _account(self, inp: dict[str, Any]) -> str:
        acct = inp.get("account") or self._default_account
        if not acct:
            raise AccountNotFoundError("no account specified and no current scope")
        return str(acct)

    async def _search_resources(self, inp: dict[str, Any]) -> str:
        alias = self._account(inp)
        page = await self._store.get_nodes(
            alias,
            service=inp.get("service"),
            resource_type=inp.get("resource_type"),
            region=inp.get("region"),
            state=inp.get("state"),
            tag=_parse_tag(inp.get("tag")),
            name_contains=inp.get("name_contains"),
            limit=min(int(inp.get("limit", 50)), 100),
        )
        return _dumps({
            "account": alias,
            "total": page.total,
            "items": [_row(n) for n in page.items],
        })

    async def _get_resource_detail(self, inp: dict[str, Any]) -> str:
        alias = self._account(inp)
        detail = await self._store.get_node(str(inp["node_id"]), alias)
        node = detail.node
        return _dumps({
            "id": node.id,
            "name": node.name,
            "type": f"{node.service}:{node.resource_type}",
            "region": node.region,
            "state": node.state,
            "tags": node.tags,
            "properties": _filter_props(node.resource_type, node.properties),
            "relations": [
                {"direction": "out", "relation": e.relation.value, "peer_id": e.peer_id,
                 "peer": e.peer.name if e.peer else None}
                for e in detail.outbound
            ] + [
                {"direction": "in", "relation": e.relation.value, "peer_id": e.peer_id,
                 "peer": e.peer.name if e.peer else None}
                for e in detail.inbound
            ],
        })

    async def _get_graph_summary(self, inp: dict[str, Any]) -> str:
        alias = self._account(inp)
        return _dumps(await self._store.summary(alias))

    async def _check_reachability(self, inp: dict[str, Any]) -> str:
        alias = self._account(inp)
        protocol = str(inp["protocol"])
        port = inp.get("port")
        if protocol in ("tcp", "udp") and port is None:
            return _err(f"port is required for {protocol}")
        payload = await self._store.get_graph(alias)
        graph = self._store.to_networkx(payload)
        query = ReachabilityQuery(
            source_id=str(inp["source_id"]),
            destination_id=str(inp["destination_id"]),
            protocol=protocol,
            port=int(port) if port is not None else None,
        )
        verdict = evaluate(
            graph, query, evaluated_at=datetime.now(UTC), collection_id=payload.collection_id
        )
        return _dumps(verdict.model_dump(mode="json"))

    async def _get_exposure(self, inp: dict[str, Any]) -> str:
        alias = self._account(inp)
        payload = await self._store.get_graph(alias)
        graph = self._store.to_networkx(payload)
        report = compute_exposure(graph, payload.collection_id, computed_at=datetime.now(UTC))
        return _dumps(report.model_dump(mode="json"))

    async def _find_pattern(self, inp: dict[str, Any]) -> str:
        accounts = await self._registry.list()
        per_account: list[dict[str, Any]] = []
        for account in accounts:
            try:
                page = await self._store.get_nodes(
                    account.alias,
                    service=inp.get("service"),
                    resource_type=inp.get("resource_type"),
                    region=inp.get("region"),
                    state=inp.get("state"),
                    tag=_parse_tag(inp.get("tag")),
                    name_contains=inp.get("name_contains"),
                    limit=3,
                )
            except NoCollectionError:
                continue
            if page.total:
                per_account.append({
                    "account": account.alias,
                    "matches": page.total,
                    "samples": [_row(n) for n in page.items],
                })
        return _dumps({
            "accounts_scanned": len(accounts),
            "accounts_with_matches": len(per_account),
            "results": per_account,
        })

    async def _get_pricing(self, inp: dict[str, Any]) -> str:
        if not self._pricing.available:
            return _err("pricing lookups are not configured (no pricing credentials)")
        parsed = parse_query(str(inp["query"]), str(inp.get("region", "us-east-1")))
        results = await self._pricing.search(parsed.service_code, parsed.region, parsed.filters)
        return _dumps({
            "label": parsed.label,
            "region": parsed.region,
            "results": [r.model_dump() for r in results[:10]],
        })

    async def _diff_collections(self, inp: dict[str, Any]) -> str:
        from atlas.core.graph import RunNotFoundError
        from atlas.core.timewindow import parse_since

        alias = self._account(inp)
        run_a = inp.get("run_a")
        run_b = inp.get("run_b")
        if not run_a:
            since = parse_since(str(inp.get("since") or "24h"))
            if since is None:
                return _err(f"cannot parse since={inp.get('since')!r} — use 24h/7d or ISO time")
            found = await self._store.run_at_or_before(alias, since)
            if found is None:
                return _err(f"no collection for {alias!r} at or before {since.isoformat()}")
            run_a = found.id
        if not run_b:
            latest = await self._store.latest_collection(alias)
            if latest is None:
                return _err(f"no successful collection for {alias!r}")
            run_b = latest.id
        try:
            diff = await self._store.diff(alias, str(run_a), str(run_b))
        except RunNotFoundError as err:
            return _err(str(err))
        # the classified summary, never the raw dump — a full diff of a large
        # account would blow the context window (spec Section 9)
        delta = diff.exposure_delta
        return _dumps({
            "account": alias,
            "run_a": {"id": diff.run_a.id, "started_at": diff.run_a.started_at.isoformat()},
            "run_b": {"id": diff.run_b.id, "started_at": diff.run_b.started_at.isoformat()},
            "summary": diff.summary.model_dump(),
            "exposure_delta": {
                "newly_exposed": [
                    {"name": r.name, "type": r.resource_type, "severity": r.severity,
                     "path": r.path}
                    for r in delta.newly_exposed
                ],
                "no_longer_exposed": [
                    {"name": r.name, "type": r.resource_type} for r in delta.no_longer_exposed
                ],
            },
            "security_changes": [
                {"kind": "node", "type": c.resource_type, "name": c.name,
                 "paths": [p.path for p in c.changes[:5]]}
                for c in diff.changed_nodes if c.significance.value == "security"
            ][:15] + [
                {"kind": f"edge_{group}", "relation": e.relation,
                 "source": e.source_name, "target": e.target_name}
                for group, edges in (("added", diff.added_edges),
                                     ("removed", diff.removed_edges),
                                     ("modified", diff.modified_edges))
                for e in edges if e.significance.value == "security"
            ][:15],
            "added_nodes": [
                {"type": n.resource_type, "name": n.name} for n in diff.added_nodes[:20]
            ],
            "removed_nodes": [
                {"type": n.resource_type, "name": n.name} for n in diff.removed_nodes[:20]
            ],
            "ignored_paths_applied": diff.ignored_paths_applied,
            "warnings": diff.warnings,
        })

    async def _get_timeline(self, inp: dict[str, Any]) -> str:
        from atlas.core.timewindow import parse_since
        from atlas.timeline.lookup import TimelineService

        alias = self._account(inp)
        account = await self._registry.get(alias)
        since = parse_since(str(inp.get("since") or "24h"))
        if since is None:
            return _err(f"cannot parse since={inp.get('since')!r} — use 24h/7d or ISO time")
        until = parse_since(str(inp["until"])) if inp.get("until") else None
        result = await TimelineService(self._db).get_timeline(
            account,
            since=since,
            until=until,
            resource_id=inp.get("resource_id"),
            event_name=inp.get("event_name"),
            username=inp.get("username"),
            limit=min(int(inp.get("limit", 25)), 50),
        )
        return _dumps({
            "account": alias,
            "since": result.since.isoformat(),
            "until": result.until.isoformat(),
            "clamped_to_90_day_history": result.clamped_to_history,
            "region_failures": [f.model_dump() for f in result.region_failures],
            "events": [
                {
                    "time": e.event_time.isoformat(),
                    "name": e.event_name,
                    "username": e.username,
                    "source_ip": e.source_ip,
                    "error_code": e.error_code,
                    "resources": e.resources,
                    "candidate_node_matches": e.matched_node_ids,
                    "atlas_plan_prefix": e.atlas_plan_prefix,
                }
                for e in result.events
            ],
        })

    async def _get_tag_compliance(self, inp: dict[str, Any]) -> str:
        from atlas.tags.compliance import compute_tag_compliance
        from atlas.tags.policy import TagPolicyStore

        alias = self._account(inp)
        payload = await self._store.get_graph(alias)
        policy, source = await TagPolicyStore(self._db).resolve(alias)
        report = compute_tag_compliance(alias, payload.collection_id, payload.nodes,
                                        policy, source)
        if report.policy is None:
            return _dumps({
                "account": alias,
                "policy": None,
                "message": "no tag policy configured for this account (and no default)",
            })
        return _dumps({
            "account": alias,
            "policy_source": report.policy_source,
            "required_keys": report.policy.required_keys if report.policy else [],
            "in_scope": report.in_scope,
            "excluded_untaggable": report.excluded,
            "coverage_pct": report.coverage_pct,
            "per_key": [k.model_dump() for k in report.per_key],
            "per_service": report.per_service,
            "offenders": [
                {"name": o.name, "type": o.resource_type, "missing": o.missing,
                 "invalid": o.invalid}
                for o in report.offenders[:20]
            ],
            "offenders_total": len(report.offenders),
            "value_drift": [
                {"key": d.key,
                 "variants": {v.value: v.count for v in d.variants}}
                for d in report.drift
            ],
        })


# --- helpers ----------------------------------------------------------------


def _row(node: Any) -> dict[str, Any]:
    return {
        "id": node.id,
        "name": node.name,
        "type": f"{node.service}:{node.resource_type}",
        "region": node.region,
        "state": node.state,
        "tags": {k: node.tags[k] for k in list(node.tags)[:4]},
    }


def _filter_props(resource_type: str, props: dict[str, Any]) -> dict[str, Any]:
    keys = _PROP_WHITELIST.get(resource_type)
    if keys:
        return {k: props[k] for k in keys if k in props}
    # unknown type: keep a few scalar top-level keys so context stays small
    out: dict[str, Any] = {}
    for key, value in props.items():
        if isinstance(value, str | int | float | bool) and len(out) < 12:
            out[key] = value
    return out


def _parse_tag(tag: str | None) -> tuple[str, str] | None:
    if not tag or ":" not in tag:
        return None
    key, _, value = tag.partition(":")
    return (key, value)


def _dumps(obj: Any) -> str:
    return json.dumps(obj, default=str)


def _err(message: str) -> str:
    return json.dumps({"error": message})
