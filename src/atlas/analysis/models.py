"""Reachability engine data model (spec 3.2.3).

The verdict is the contract the API and UI depend on. Two invariants the whole
engine upholds: `checks` is always the complete ordered trace (even the passes),
and there is no path from data-we-cannot-read to a `reachable` verdict — the
absence of proof is `unknown`, never `reachable`.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

Protocol = Literal["tcp", "udp", "icmp"]
Verdict = Literal["reachable", "blocked", "unknown"]
CheckStatus = Literal["pass", "fail", "unknown", "skipped"]


class UnknownReason(StrEnum):
    """Every UNKNOWN names one of these — no silent guesses (spec Section 1)."""

    TGW_ROUTE_TABLES_NOT_COLLECTED = "tgw_route_tables_not_collected"
    PREFIX_LIST_RULE_SKIPPED = "prefix_list_rule_skipped"
    VPC_ENDPOINT_POLICY_NOT_EVALUATED = "vpc_endpoint_policy_not_evaluated"
    IPV6_NOT_SUPPORTED = "ipv6_not_supported"
    NAT_HAIRPIN_NOT_EVALUATED = "nat_hairpin_not_evaluated"
    NETWORK_FIREWALL_NOT_EVALUATED = "network_firewall_not_evaluated"
    PRIVATELINK_NOT_EVALUATED = "privatelink_not_evaluated"
    LAMBDA_NOT_IN_VPC = "lambda_not_in_vpc"
    CROSS_REGION_OR_ACCOUNT = "cross_region_or_account"
    ENDPOINT_UNRESOLVED = "endpoint_unresolved"
    NO_IP_KNOWN = "no_ip_known"


class ReachabilityQuery(BaseModel):
    source_id: str
    destination_id: str
    protocol: Protocol
    port: int | None = None  # required for tcp/udp; None for icmp


class NodeRef(BaseModel):
    id: str
    name: str = ""
    resource_type: str = ""


class CheckResult(BaseModel):
    check: str  # vpc_path|route_forward|route_return|sg_egress|sg_ingress|nacl_*
    status: CheckStatus
    detail: str  # human sentence, mentions concrete ids and rules
    evidence: dict[str, Any] = Field(default_factory=dict)


class Fix(BaseModel):
    summary: str
    cli: str  # exact aws-cli command, ready to copy — NEVER executed by ATLAS
    risk_note: str | None = None


class ReachabilityVerdict(BaseModel):
    verdict: Verdict
    source: NodeRef
    destination: NodeRef
    protocol: str
    port: int | None
    checks: list[CheckResult] = Field(default_factory=list)
    blockers: list[CheckResult] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    fixes: list[Fix] = Field(default_factory=list)
    evaluated_at: datetime
    collection_id: str


class NetworkPoint(BaseModel):
    """A concrete network location an endpoint resolves to (spec 3.2.1).

    An instance with two ENIs yields two points; RDS yields one point per
    subnet with `ip_known=False`. A `cidr:*` endpoint yields a single point
    that skips SG/NACL checks on its side (it is not inside the VPC).
    """

    node_id: str  # the eni / synthetic node this point represents
    label: str  # human name for traces
    kind: str  # "eni" | "resource" | "cidr"
    subnet_id: str | None = None
    vpc_id: str | None = None
    # representative addresses as CIDR strings: /32 hosts when the IP is known,
    # subnet CIDRs when it is not (RDS). Empty only for a bare cidr endpoint.
    addresses: list[str] = Field(default_factory=list)
    ip_known: bool = True
    sg_ids: list[str] = Field(default_factory=list)
    is_cidr: bool = False
    cidr: str | None = None
    # NLB without SGs: SG checks auto-pass but we note it in the trace.
    nlb_no_sg: bool = False
    # carried so cross-region/account can be detected before evaluation.
    region: str | None = None
    account_id: str | None = None


class EndpointResolution(BaseModel):
    points: list[NetworkPoint] = Field(default_factory=list)
    ref: NodeRef
    # a hard resolution problem (non-VPC lambda, unresolved) → whole query unknown
    unknown_reason: UnknownReason | None = None
    unknown_detail: str = ""


# --- exposure (spec Section 3) ----------------------------------------------

ExposureSeverity = Literal["open_admin", "open_service", "open_other"]


class OpenPort(BaseModel):
    protocol: str
    from_port: int | None
    to_port: int | None
    cidr: str  # 0.0.0.0/0 or ::/0
    sg_id: str
    rule_ref: str  # sg-short/proto/from-to — our stable identity for the rule


class ExposedResource(BaseModel):
    node_id: str
    name: str
    resource_type: str
    subnet_id: str | None = None
    vpc_id: str | None = None
    public_ip: str | None = None
    open_ports: list[OpenPort] = Field(default_factory=list)
    sg_rule_ids: list[str] = Field(default_factory=list)
    path: list[str] = Field(default_factory=list)  # cidr:0.0.0.0/0 → sg-x:443 → name
    severity: ExposureSeverity


class ExposureReport(BaseModel):
    collection_id: str
    computed_at: datetime
    resources: list[ExposedResource] = Field(default_factory=list)
