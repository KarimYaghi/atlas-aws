"""Reachability engine scenario tests (spec 3.2.4) — VPC path + routing layer.

Table-driven: each scenario builds a synthetic graph via NetworkFixture, then
asserts the verdict, the blocker codes, and (later steps) the fixes. SG and
NACL scenarios live alongside these as those layers land.
"""

from __future__ import annotations

from datetime import UTC, datetime

from atlas.analysis.models import ReachabilityQuery
from atlas.analysis.reachability import evaluate
from tests.fixtures.network import NetworkFixture, nacl_allow_all, nacl_entry

NOW = datetime(2026, 7, 15, 12, 0, 0, tzinfo=UTC)
CID = "run-test"


def run(
    fx: NetworkFixture, source: str, dest: str, *, protocol: str = "tcp", port: int | None = 443
):
    return evaluate(
        fx.g,
        ReachabilityQuery(source_id=source, destination_id=dest, protocol=protocol, port=port),  # type: ignore[arg-type]
        evaluated_at=NOW,
        collection_id=CID,
    )


def _blocker_codes(verdict) -> set[str]:
    return {b.evidence.get("blocker") for b in verdict.blockers}


def _has_fix_cli(verdict, *needles: str) -> bool:
    return any(all(n in fix.cli for n in needles) for fix in verdict.fixes)


def _base_same_vpc(fx: NetworkFixture) -> None:
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("sub-a1", "vpc-a", "10.0.1.0/24")
    fx.route_table("rtb-a1", "vpc-a")
    fx.associate_rtb("sub-a1", "rtb-a1")
    fx.nacl("nacl-a1", ["sub-a1"], nacl_allow_all())


# --- same VPC ----------------------------------------------------------------


def test_same_subnet_reachable() -> None:
    fx = NetworkFixture()
    _base_same_vpc(fx)
    fx.sg("sg-web", "vpc-a")
    fx.allow_ingress("sg-web", "sg-web", protocol="tcp", from_port=443, to_port=443)
    fx.instance("web", "sub-a1", ["sg-web"], "10.0.1.10")
    fx.instance("app", "sub-a1", ["sg-web"], "10.0.1.20")

    v = run(fx, fx.instance_id("web"), fx.instance_id("app"))
    assert v.verdict == "reachable"
    assert [c.status for c in v.checks if c.check == "vpc_path"] == ["pass"]
    assert any(c.check == "route_forward" and c.status == "pass" for c in v.checks)


def test_same_vpc_different_subnet_reachable() -> None:
    fx = NetworkFixture()
    _base_same_vpc(fx)
    fx.subnet("sub-a2", "vpc-a", "10.0.2.0/24")
    fx.route_table("rtb-a2", "vpc-a")
    fx.associate_rtb("sub-a2", "rtb-a2")
    fx.nacl("nacl-a2", ["sub-a2"], nacl_allow_all())
    fx.sg("sg-web", "vpc-a")
    fx.allow_ingress("sg-web", "sg-web", protocol="tcp", from_port=443, to_port=443)
    fx.instance("web", "sub-a1", ["sg-web"], "10.0.1.10")
    fx.instance("app", "sub-a2", ["sg-web"], "10.0.2.20")

    v = run(fx, fx.instance_id("web"), fx.instance_id("app"))
    assert v.verdict == "reachable"


# --- routing failures --------------------------------------------------------


def test_blackhole_route_blocked() -> None:
    fx = NetworkFixture()
    _peered_pair(fx, forward_state="blackhole", return_route=True)
    v = run(fx, fx.instance_id("web"), fx.instance_id("db"))
    assert v.verdict == "blocked"
    assert "route_blackhole" in _blocker_codes(v)
    assert _has_fix_cli(v, "ec2 replace-route", "--vpc-peering-connection-id pcx-ab")


def test_no_vpc_path_blocked() -> None:
    fx = NetworkFixture()
    # two unconnected VPCs
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("sub-a1", "vpc-a", "10.0.1.0/24")
    fx.route_table("rtb-a1", "vpc-a")
    fx.associate_rtb("sub-a1", "rtb-a1")
    fx.vpc("vpc-b", "10.1.0.0/16")
    fx.subnet("sub-b1", "vpc-b", "10.1.1.0/24")
    fx.route_table("rtb-b1", "vpc-b")
    fx.associate_rtb("sub-b1", "rtb-b1")
    fx.sg("sg-a", "vpc-a")
    fx.sg("sg-b", "vpc-b")
    fx.instance("web", "sub-a1", ["sg-a"], "10.0.1.10")
    fx.instance("db", "sub-b1", ["sg-b"], "10.1.1.10")

    v = run(fx, fx.instance_id("web"), fx.instance_id("db"))
    assert v.verdict == "blocked"
    assert "no_vpc_path" in _blocker_codes(v)


def test_tgw_only_unknown() -> None:
    fx = NetworkFixture()
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("sub-a1", "vpc-a", "10.0.1.0/24")
    fx.route_table("rtb-a1", "vpc-a")
    fx.associate_rtb("sub-a1", "rtb-a1")
    fx.tgw_attachment("tgwatt-a", "vpc-a")
    fx.vpc("vpc-b", "10.1.0.0/16")
    fx.subnet("sub-b1", "vpc-b", "10.1.1.0/24")
    fx.route_table("rtb-b1", "vpc-b")
    fx.associate_rtb("sub-b1", "rtb-b1")
    fx.tgw_attachment("tgwatt-b", "vpc-b")
    fx.sg("sg-a", "vpc-a")
    fx.sg("sg-b", "vpc-b")
    # permissive SGs so the TGW routing gap is the sole undecidable factor
    fx.allow_ingress("sg-b", "0.0.0.0/0", protocol="tcp", from_port=0, to_port=65535)
    fx.instance("web", "sub-a1", ["sg-a"], "10.0.1.10")
    fx.instance("db", "sub-b1", ["sg-b"], "10.1.1.10")

    v = run(fx, fx.instance_id("web"), fx.instance_id("db"))
    assert v.verdict == "unknown"
    assert "tgw_route_tables_not_collected" in v.unknowns


# --- peering -----------------------------------------------------------------


def _peered_pair(
    fx: NetworkFixture, *, forward_state: str = "active", return_route: bool = True,
    peering_status: str = "active",
) -> None:
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("sub-a1", "vpc-a", "10.0.1.0/24")
    fx.route_table("rtb-a1", "vpc-a")
    fx.associate_rtb("sub-a1", "rtb-a1")
    fx.nacl("nacl-a1", ["sub-a1"], nacl_allow_all())
    fx.vpc("vpc-b", "10.1.0.0/16")
    fx.subnet("sub-b1", "vpc-b", "10.1.1.0/24")
    fx.route_table("rtb-b1", "vpc-b")
    fx.associate_rtb("sub-b1", "rtb-b1")
    fx.nacl("nacl-b1", ["sub-b1"], nacl_allow_all())
    pcx = fx.peering("pcx-ab", "vpc-a", "vpc-b", status=peering_status)
    fx.route("rtb-a1", "10.1.0.0/16", pcx, state=forward_state)
    if return_route:
        fx.route("rtb-b1", "10.0.0.0/16", pcx)
    fx.sg("sg-a", "vpc-a")
    fx.sg("sg-b", "vpc-b")
    # permissive SGs so the peering/route layer is what's under test
    fx.allow_egress("sg-a", "0.0.0.0/0", protocol="-1")
    fx.allow_ingress("sg-b", "0.0.0.0/0", protocol="tcp", from_port=0, to_port=65535)
    fx.instance("web", "sub-a1", ["sg-a"], "10.0.1.10")
    fx.instance("db", "sub-b1", ["sg-b"], "10.1.1.10")


def test_peered_reachable() -> None:
    fx = NetworkFixture()
    _peered_pair(fx)
    v = run(fx, fx.instance_id("web"), fx.instance_id("db"))
    assert v.verdict == "reachable"
    assert any("peered" in c.detail for c in v.checks if c.check == "vpc_path")


def test_peered_missing_return_route_blocked() -> None:
    fx = NetworkFixture()
    _peered_pair(fx, return_route=False)
    v = run(fx, fx.instance_id("web"), fx.instance_id("db"))
    assert v.verdict == "blocked"
    # forward passes, the return route is what's missing
    assert any(c.check == "route_forward" and c.status == "pass" for c in v.checks)
    assert any(c.check == "route_return" and c.status == "fail" for c in v.checks)
    assert _has_fix_cli(v, "ec2 create-route", "--vpc-peering-connection-id pcx-ab")


# --- security groups ---------------------------------------------------------


def _sg_scenario(
    fx: NetworkFixture, *, ingress: bool = True, ingress_port: int = 5432, egress_all: bool = True
) -> None:
    """web (sg-web) → db (sg-db) in one VPC; caller controls the sg-db ingress."""
    _base_same_vpc(fx)
    fx.sg("sg-web", "vpc-a", egress_all=egress_all)
    fx.sg("sg-db", "vpc-a")
    if ingress:
        fx.allow_ingress("sg-db", "sg-web", protocol="tcp", from_port=ingress_port,
                          to_port=ingress_port)
    fx.instance("web", "sub-a1", ["sg-web"], "10.0.1.10")
    fx.instance("db", "sub-a1", ["sg-db"], "10.0.1.20")


def test_missing_sg_ingress_blocked() -> None:
    fx = NetworkFixture()
    _sg_scenario(fx, ingress=False)
    v = run(fx, fx.instance_id("web"), fx.instance_id("db"), port=5432)
    assert v.verdict == "blocked"
    assert any(
        c.check == "sg_ingress" and c.status == "fail" for c in v.checks
    )
    assert any(b.evidence.get("blocker") == "sg_ingress_denied" for b in v.blockers)
    # fix prefers SG-to-SG and carries a valid CLI (spec 2.3)
    assert _has_fix_cli(
        v, "authorize-security-group-ingress", "--group-id sg-db",
        "--source-group sg-web", "--port 5432",
    )


def test_sg_port_mismatch_cites_closest_miss() -> None:
    fx = NetworkFixture()
    # ingress rule exists for the right peer (sg-web) but on port 22, not 5432
    _sg_scenario(fx, ingress=True, ingress_port=22)
    v = run(fx, fx.instance_id("web"), fx.instance_id("db"), port=5432)
    assert v.verdict == "blocked"
    ingress = next(c for c in v.checks if c.check == "sg_ingress")
    assert ingress.status == "fail"
    assert ingress.evidence.get("closest_miss") is not None
    assert "tcp 22" in ingress.evidence["closest_miss"]
    assert "sg-web" in ingress.evidence["closest_miss"]
    assert _has_fix_cli(v, "authorize-security-group-ingress", "--port 5432")


def test_sg_ingress_reachable() -> None:
    fx = NetworkFixture()
    _sg_scenario(fx, ingress=True, ingress_port=5432)
    v = run(fx, fx.instance_id("web"), fx.instance_id("db"), port=5432)
    assert v.verdict == "reachable"
    assert any(c.check == "sg_ingress" and c.status == "pass" for c in v.checks)


def test_prefix_list_only_unknown() -> None:
    fx = NetworkFixture()
    _base_same_vpc(fx)
    fx.sg("sg-web", "vpc-a")
    fx.sg("sg-db", "vpc-a")
    # the ONLY ingress rule that could match 5432 references a prefix list
    fx.prefix_list_ingress("sg-db", "pl-0abc", protocol="tcp", from_port=5432, to_port=5432)
    fx.instance("web", "sub-a1", ["sg-web"], "10.0.1.10")
    fx.instance("db", "sub-a1", ["sg-db"], "10.0.1.20")

    v = run(fx, fx.instance_id("web"), fx.instance_id("db"), port=5432)
    assert v.verdict == "unknown"
    assert "prefix_list_rule_skipped" in v.unknowns


# --- NACLs -------------------------------------------------------------------


def _two_subnet_base(fx: NetworkFixture, *, dst_nacl_entries) -> None:
    """web (sub-a1) → db (sub-a2), one VPC, permissive SGs. sub-a1 has a
    default allow-all NACL; sub-a2's NACL is supplied by the caller."""
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("sub-a1", "vpc-a", "10.0.1.0/24")
    fx.subnet("sub-a2", "vpc-a", "10.0.2.0/24")
    fx.route_table("rtb-a", "vpc-a")
    fx.associate_rtb("sub-a1", "rtb-a")
    fx.associate_rtb("sub-a2", "rtb-a")
    fx.nacl("nacl-a1", ["sub-a1"], nacl_allow_all())
    fx.nacl("nacl-a2", ["sub-a2"], dst_nacl_entries)
    fx.sg("sg-web", "vpc-a")
    fx.sg("sg-db", "vpc-a")
    fx.allow_ingress("sg-db", "sg-web", protocol="tcp", from_port=5432, to_port=5432)
    fx.instance("web", "sub-a1", ["sg-web"], "10.0.1.10")
    fx.instance("db", "sub-a2", ["sg-db"], "10.0.2.20")


def test_nacl_return_leg_blocked() -> None:
    # forward legs pass; the destination subnet's NACL denies ephemeral egress,
    # so the RETURN traffic is dropped — the classic stateless-NACL gotcha.
    entries = [
        nacl_entry(100, "allow", egress=False, protocol="-1"),  # ingress: allow all
        nacl_entry(100, "allow", egress=True, protocol="tcp", from_port=443, to_port=443),
        nacl_entry(200, "deny", egress=True, protocol="-1"),  # deny everything else out
    ]
    fx = NetworkFixture()
    _two_subnet_base(fx, dst_nacl_entries=entries)
    v = run(fx, fx.instance_id("web"), fx.instance_id("db"), port=5432)
    assert v.verdict == "blocked"
    # forward legs pass, the return-outbound leg is the blocker
    assert any(c.check == "nacl_in" and c.status == "pass" for c in v.checks)
    assert any(c.check == "nacl_out" and c.status == "pass" for c in v.checks)
    ret = next(c for c in v.checks if c.check == "nacl_return_out")
    assert ret.status == "fail"
    assert ret.evidence.get("blocker") == "nacl_denied"
    assert ret.evidence.get("rule_number") == 200
    # fix adds an allow entry below the blocking rule, on the ephemeral range
    assert _has_fix_cli(
        v, "create-network-acl-entry", "--network-acl-id nacl-a2",
        "From=1024,To=65535", "--egress",
    )


def test_nacl_forward_deny_cites_rule() -> None:
    # an explicit ingress deny on the destination subnet blocks the forward leg
    entries = [
        nacl_entry(90, "deny", egress=False, protocol="tcp", from_port=5432, to_port=5432),
        nacl_entry(100, "allow", egress=False, protocol="-1"),
        nacl_entry(100, "allow", egress=True, protocol="-1"),
    ]
    fx = NetworkFixture()
    _two_subnet_base(fx, dst_nacl_entries=entries)
    v = run(fx, fx.instance_id("web"), fx.instance_id("db"), port=5432)
    assert v.verdict == "blocked"
    leg = next(c for c in v.checks if c.check == "nacl_in")
    assert leg.status == "fail"
    assert leg.evidence.get("rule_number") == 90
    # lowest free rule number below the blocker (90) → 89
    assert _has_fix_cli(v, "create-network-acl-entry", "--rule-number 89", "--ingress")


def test_nacl_default_allow_reachable() -> None:
    fx = NetworkFixture()
    _two_subnet_base(fx, dst_nacl_entries=nacl_allow_all())
    v = run(fx, fx.instance_id("web"), fx.instance_id("db"), port=5432)
    assert v.verdict == "reachable"
    assert sum(1 for c in v.checks if c.check.startswith("nacl") and c.status == "pass") == 4


# --- RDS + NLB destinations --------------------------------------------------


def test_rds_destination_reachable() -> None:
    # RDS has no known IP → treated as "any IP in its subnet(s)" (spec 3.2.1)
    fx = NetworkFixture()
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("sub-a1", "vpc-a", "10.0.1.0/24")
    fx.subnet("sub-db", "vpc-a", "10.0.9.0/24")
    fx.route_table("rtb-a", "vpc-a")
    fx.associate_rtb("sub-a1", "rtb-a")
    fx.associate_rtb("sub-db", "rtb-a")
    fx.nacl("nacl-a1", ["sub-a1"], nacl_allow_all())
    fx.nacl("nacl-db", ["sub-db"], nacl_allow_all())
    fx.sg("sg-web", "vpc-a")
    fx.sg("sg-db", "vpc-a")
    fx.allow_ingress("sg-db", "sg-web", protocol="tcp", from_port=5432, to_port=5432)
    fx.instance("web", "sub-a1", ["sg-web"], "10.0.1.10")
    fx.db_instance("orders", ["sub-db"], ["sg-db"])

    v = run(fx, fx.instance_id("web"), fx.db_id("orders"), port=5432)
    assert v.verdict == "reachable"
    assert v.destination.resource_type == "db-instance"


def test_nlb_without_sg_destination_reachable() -> None:
    # NLB with no security groups → SG ingress auto-passes, noted in the trace
    fx = NetworkFixture()
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("sub-a1", "vpc-a", "10.0.1.0/24")
    fx.subnet("sub-lb", "vpc-a", "10.0.8.0/24")
    fx.route_table("rtb-a", "vpc-a")
    fx.associate_rtb("sub-a1", "rtb-a")
    fx.associate_rtb("sub-lb", "rtb-a")
    fx.nacl("nacl-a1", ["sub-a1"], nacl_allow_all())
    fx.nacl("nacl-lb", ["sub-lb"], nacl_allow_all())
    fx.sg("sg-web", "vpc-a")
    fx.instance("web", "sub-a1", ["sg-web"], "10.0.1.10")
    fx.load_balancer("edge", ["sub-lb"], [], lb_type="network")

    lb_id = next(n for n in fx.g.nodes if "loadbalancer" in n)
    v = run(fx, fx.instance_id("web"), lb_id, port=443)
    assert v.verdict == "reachable"
    ingress = next(c for c in v.checks if c.check == "sg_ingress")
    assert ingress.status == "pass"
    assert "NLB" in ingress.detail
