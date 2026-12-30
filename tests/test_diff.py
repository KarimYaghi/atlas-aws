"""Diff engine (Phase 6 spec Section 2).

The two tests that matter most, per the spec's acceptance list:
- identical snapshots (plus AWS bookkeeping motion) diff to ZERO changes —
  a diff that cries wolf on every run is dead on arrival;
- a real change reports exactly once, with the right significance, and a
  world-open rule lands in `exposure_delta.newly_exposed`.
"""

from __future__ import annotations

from datetime import timedelta

from atlas.core.graph import CollectionRun, GraphPayload, _row_to_edge, _row_to_node
from atlas.core.schema import Edge, RelationType
from atlas.diff.compare import compute_diff
from atlas.diff.models import Significance
from tests.conftest import NOW
from tests.fixtures.network import NetworkFixture, nacl_allow_all


def _run(run_id: str, *, offset_h: int = 0, status: str = "success") -> CollectionRun:
    return CollectionRun(
        id=run_id,
        account_alias="acme",
        started_at=NOW + timedelta(hours=offset_h),
        finished_at=NOW + timedelta(hours=offset_h, minutes=5),
        status=status,
    )


def _payload(fx: NetworkFixture, cid: str) -> GraphPayload:
    node_rows, edge_rows = fx.to_rows(cid, NOW)
    return GraphPayload(
        collection_id=cid,
        nodes=[_row_to_node(r) for r in node_rows],
        edges=[_row_to_edge(r) for r in edge_rows],
    )


def _base_scenario(fx: NetworkFixture, *, world_ssh: bool = False) -> None:
    """Public subnet + one instance; identical call order on both fixtures
    keeps common edge ids identical (they embed a per-fixture sequence)."""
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


def _diff(fx_a: NetworkFixture, fx_b: NetworkFixture, **kw: bool):  # type: ignore[no-untyped-def]
    return compute_diff(
        _run("run-a"),
        _run("run-b", offset_h=1),
        _payload(fx_a, "run-a"),
        _payload(fx_b, "run-b"),
        **kw,
    )


# --- acceptance 1: the noise test ---------------------------------------------


def test_identical_snapshots_diff_to_zero() -> None:
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    _base_scenario(fx_a, world_ssh=True)
    _base_scenario(fx_b, world_ssh=True)

    diff = _diff(fx_a, fx_b)
    assert diff.summary.total_changes == 0
    assert diff.added_nodes == [] and diff.removed_nodes == [] and diff.changed_nodes == []
    assert diff.added_edges == [] and diff.removed_edges == [] and diff.modified_edges == []
    assert diff.exposure_delta.newly_exposed == []
    assert diff.exposure_delta.no_longer_exposed == []


def test_aws_bookkeeping_motion_is_filtered_and_disclosed() -> None:
    """RDS restore horizon + status flap + IAM RoleLastUsed move on their own;
    the diff must stay empty AND say what it filtered."""
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    for fx, restorable, status, used in (
        (fx_a, "2026-07-15T10:00:00Z", "available", "2026-07-14T00:00:00Z"),
        (fx_b, "2026-07-15T10:05:00Z", "backing-up", "2026-07-15T00:00:00Z"),
    ):
        _base_scenario(fx)
        fx.node(
            fx.db_id("db1"), "rds", "db-instance", name="db1", state="available",
            properties={
                "DBInstanceIdentifier": "db1",
                "LatestRestorableTime": restorable,
                "DBInstanceStatus": status,
                "Engine": "postgres",
            },
        )
        fx.node(
            "arn:aws:iam::123456789012:role/app", "iam", "role", name="app",
            properties={"RoleName": "app", "RoleLastUsed": {"LastUsedDate": used}},
        )

    diff = _diff(fx_a, fx_b)
    assert diff.summary.total_changes == 0
    assert "db-instance:properties.LatestRestorableTime" in diff.ignored_paths_applied
    assert "db-instance:properties.DBInstanceStatus" in diff.ignored_paths_applied
    assert "role:properties.RoleLastUsed" in diff.ignored_paths_applied

    # the filter hides nothing when asked not to filter
    raw = _diff(fx_a, fx_b, include_noise=True)
    assert raw.summary.total_changes == 2
    assert raw.ignored_paths_applied == []
    paths = {c.path for change in raw.changed_nodes for c in change.changes}
    assert "properties.LatestRestorableTime" in paths


def test_reordered_arrays_are_not_changes() -> None:
    """AWS returns arrays (NACL associations, SG rules) in nondeterministic
    order — found live by the double-collect acceptance test. Same elements,
    different order, must diff to zero; a REAL element change must survive."""
    assoc = [
        {"SubnetId": "subnet-1", "NetworkAclAssociationId": "aclassoc-1"},
        {"SubnetId": "subnet-2", "NetworkAclAssociationId": "aclassoc-2"},
    ]
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    for fx, order in ((fx_a, assoc), (fx_b, list(reversed(assoc)))):
        _base_scenario(fx)
        fx.g.nodes[fx.nacl_id("nacl-pub")]["properties"]["Associations"] = [
            dict(entry) for entry in order
        ]
    assert _diff(fx_a, fx_b).summary.total_changes == 0

    # same shape but a real content change is still reported
    changed = [dict(assoc[0]), {**assoc[1], "NetworkAclAssociationId": "aclassoc-NEW"}]
    fx_c = NetworkFixture()
    _base_scenario(fx_c)
    fx_c.g.nodes[fx_c.nacl_id("nacl-pub")]["properties"]["Associations"] = changed
    diff = _diff(fx_a, fx_c)
    assert diff.summary.nodes_changed == 1


def test_real_state_change_survives_the_noise_filter() -> None:
    """The normalized top-level `state` must still report even though the raw
    DBInstanceStatus property is filtered."""
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    for fx, state in ((fx_a, "available"), (fx_b, "stopped")):
        _base_scenario(fx)
        fx.node(
            fx.db_id("db1"), "rds", "db-instance", name="db1", state=state,
            properties={"DBInstanceIdentifier": "db1", "DBInstanceStatus": state},
        )

    diff = _diff(fx_a, fx_b)
    assert diff.summary.nodes_changed == 1
    change = diff.changed_nodes[0]
    assert change.significance == Significance.STATE
    assert [c.path for c in change.changes] == ["state"]


# --- acceptance 2: real changes -----------------------------------------------


def test_tag_add_is_exactly_one_cosmetic_change() -> None:
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    _base_scenario(fx_a)
    _base_scenario(fx_b)
    fx_b.g.nodes[fx_b.instance_id("web")]["tags"] = {"Owner": "karim"}

    diff = _diff(fx_a, fx_b)
    assert diff.summary.total_changes == 1
    change = diff.changed_nodes[0]
    assert change.significance == Significance.COSMETIC
    assert change.changes == [
        type(change.changes[0])(path="tags.Owner", before=None, after="karim")
    ]


def test_world_open_ssh_is_security_and_newly_exposed() -> None:
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    _base_scenario(fx_a, world_ssh=False)
    _base_scenario(fx_b, world_ssh=True)

    diff = _diff(fx_a, fx_b)
    allows = [e for e in diff.added_edges if e.relation == "ALLOWS"]
    assert len(allows) == 1
    assert allows[0].significance == Significance.SECURITY
    assert allows[0].source_id == "cidr:0.0.0.0/0"
    # the SG's raw rule set changed too — that is SECURITY, not noise
    sg_change = next(c for c in diff.changed_nodes if c.resource_type == "security-group")
    assert sg_change.significance == Significance.SECURITY

    newly = diff.exposure_delta.newly_exposed
    assert [r.node_id for r in newly] == [fx_b.instance_id("web")]
    assert newly[0].severity == "open_admin"


def test_rule_removed_is_no_longer_exposed() -> None:
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    _base_scenario(fx_a, world_ssh=True)
    _base_scenario(fx_b, world_ssh=False)

    diff = _diff(fx_a, fx_b)
    removed = [e for e in diff.removed_edges if e.relation == "ALLOWS"]
    assert removed and removed[0].significance == Significance.SECURITY
    closed = diff.exposure_delta.no_longer_exposed
    assert [r.node_id for r in closed] == [fx_a.instance_id("web")]
    assert diff.exposure_delta.newly_exposed == []


def test_node_added_is_structural() -> None:
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    _base_scenario(fx_a)
    _base_scenario(fx_b)
    fx_b.instance("worker", "pub", ["sg-web"], "10.0.1.20")

    diff = _diff(fx_a, fx_b)
    added_types = {n.resource_type for n in diff.added_nodes}
    assert "instance" in added_types and "eni" in added_types
    assert diff.summary.by_significance.get("structural", 0) >= 2
    assert diff.removed_nodes == []


def test_route_to_blackhole_is_modified_state_edge() -> None:
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    for fx, state in ((fx_a, "active"), (fx_b, "blackhole")):
        fx.vpc("vpc-a", "10.0.0.0/16")
        fx.subnet("app", "vpc-a", "10.0.3.0/24")
        fx.route_table("rtb-app", "vpc-a")
        fx.associate_rtb("app", "rtb-app")
        nat = fx.nat("nat-a", "app")
        fx.route("rtb-app", "0.0.0.0/0", nat, state=state)

    diff = _diff(fx_a, fx_b)
    assert diff.summary.edges_modified == 1
    edge = diff.modified_edges[0]
    assert edge.relation == "ROUTES_TO"
    assert edge.significance == Significance.STATE
    assert edge.properties_before == {"destination_cidr": "0.0.0.0/0", "state": "active"}
    assert edge.properties_after == {"destination_cidr": "0.0.0.0/0", "state": "blackhole"}


def test_igw_route_added_is_security() -> None:
    """A subnet just became public — SECURITY, not structural."""
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    for fx, public in ((fx_a, False), (fx_b, True)):
        fx.vpc("vpc-a", "10.0.0.0/16")
        fx.subnet("app", "vpc-a", "10.0.3.0/24")
        fx.route_table("rtb-app", "vpc-a")
        fx.associate_rtb("app", "rtb-app")
        igw = fx.igw("igw-a", "vpc-a")
        if public:
            fx.route("rtb-app", "0.0.0.0/0", igw)

    diff = _diff(fx_a, fx_b)
    routes = [e for e in diff.added_edges if e.relation == "ROUTES_TO"]
    assert routes and routes[0].significance == Significance.SECURITY


def test_dangling_edges_are_excluded() -> None:
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    _base_scenario(fx_a)
    _base_scenario(fx_b)
    payload_b = _payload(fx_b, "run-b")
    # a cross-account AMI reference whose target was never collected
    payload_b.edges.append(
        Edge(
            id="dangling-1",
            source_id=fx_b.instance_id("web"),
            target_id="arn:aws:ec2:us-east-1:999999999999:image/ami-external",
            relation=RelationType.LAUNCHED_FROM,
            collected_at=NOW,
            collection_id="run-b",
        )
    )
    diff = compute_diff(
        _run("run-a"), _run("run-b", offset_h=1), _payload(fx_a, "run-a"), payload_b
    )
    assert diff.summary.total_changes == 0


def test_partial_run_carries_warning() -> None:
    fx_a, fx_b = NetworkFixture(), NetworkFixture()
    _base_scenario(fx_a)
    _base_scenario(fx_b)
    diff = compute_diff(
        _run("run-a"),
        _run("run-b", offset_h=1, status="partial"),
        _payload(fx_a, "run-a"),
        _payload(fx_b, "run-b"),
    )
    assert diff.warnings and "partial" in diff.warnings[0]
