"""Synthetic network graph builder for reachability scenario tests (spec 3.2.4).

`NetworkFixture` assembles an `nx.MultiDiGraph` identical in shape to what
`GraphStore.to_networkx` produces from a real collection: node attributes carry
`resource_type` / `properties`, edges are keyed by a unique id and carry the
`relation` attribute plus rule/route properties. This lets the pure `evaluate`
run against hand-built scenarios without any DB or AWS.

The helpers mirror AWS structure (an instance gets a primary ENI; a route table
holds routes) so a fixture reads like the topology it describes.
"""

from __future__ import annotations

import itertools
from typing import Any

import networkx as nx

from atlas.core.schema import (
    RelationType as R,
)
from atlas.core.schema import (
    arn_for_db_instance,
    arn_for_eni,
    arn_for_instance,
    arn_for_internet_gateway,
    arn_for_nat_gateway,
    arn_for_network_acl,
    arn_for_route_table,
    arn_for_security_group,
    arn_for_subnet,
    arn_for_tgw_attachment,
    arn_for_vpc,
    arn_for_vpc_peering,
    cidr_node_id,
    ec2_arn,
)

ACCOUNT = "123456789012"
REGION = "us-east-1"


class NetworkFixture:
    def __init__(self, account: str = ACCOUNT, region: str = REGION) -> None:
        self.account = account
        self.region = region
        self.g: nx.MultiDiGraph[str] = nx.MultiDiGraph()
        self._edge_seq = itertools.count()

    # -- ids ---------------------------------------------------------------
    def vpc_id(self, v: str) -> str:
        return arn_for_vpc(self.region, self.account, v)

    def subnet_id(self, s: str) -> str:
        return arn_for_subnet(self.region, self.account, s)

    def rtb_id(self, r: str) -> str:
        return arn_for_route_table(self.region, self.account, r)

    def sg_id(self, s: str) -> str:
        return arn_for_security_group(self.region, self.account, s)

    def instance_id(self, i: str) -> str:
        return arn_for_instance(self.region, self.account, i)

    def eni_id(self, e: str) -> str:
        return arn_for_eni(self.region, self.account, e)

    def nacl_id(self, n: str) -> str:
        return arn_for_network_acl(self.region, self.account, n)

    def db_id(self, d: str) -> str:
        return arn_for_db_instance(self.region, self.account, d)

    # -- low level ---------------------------------------------------------
    def node(
        self,
        node_id: str,
        service: str,
        resource_type: str,
        *,
        name: str | None = None,
        state: str | None = None,
        properties: dict[str, Any] | None = None,
    ) -> str:
        self.g.add_node(
            node_id,
            name=name or node_id,
            service=service,
            resource_type=resource_type,
            region="global" if node_id.startswith("cidr:") else self.region,
            account_id=self.account,
            state=state,
            tags={},
            properties=properties or {},
            arn=None if node_id.startswith("cidr:") else node_id,
        )
        return node_id

    def edge(
        self, source: str, relation: R, target: str, props: dict[str, Any] | None = None
    ) -> None:
        key = f"{source}|{relation.value}|{target}|{next(self._edge_seq)}"
        self.g.add_edge(source, target, key=key, relation=relation.value, **(props or {}))

    # -- topology ----------------------------------------------------------
    def vpc(self, v: str, cidr: str = "10.0.0.0/16") -> str:
        return self.node(self.vpc_id(v), "vpc", "vpc", name=v, properties={"CidrBlock": cidr})

    def subnet(self, s: str, vpc: str, cidr: str) -> str:
        sid = self.node(
            self.subnet_id(s),
            "vpc",
            "subnet",
            name=s,
            properties={"CidrBlock": cidr, "VpcId": vpc},
        )
        self.edge(self.vpc_id(vpc), R.CONTAINS, sid)
        return sid

    def route_table(self, r: str, vpc: str) -> str:
        return self.node(self.rtb_id(r), "vpc", "route-table", name=r, properties={"VpcId": vpc})

    def associate_rtb(self, subnet: str, rtb: str, *, explicit: bool = True) -> None:
        self.edge(
            self.subnet_id(subnet),
            R.ASSOCIATED_WITH,
            self.rtb_id(rtb),
            {"association_type": "explicit" if explicit else "main"},
        )

    def route(
        self, rtb: str, cidr: str, target: str, *, state: str = "active"
    ) -> None:
        self.edge(
            self.rtb_id(rtb),
            R.ROUTES_TO,
            target,
            {"destination_cidr": cidr, "state": state},
        )

    def igw(self, i: str, vpc: str) -> str:
        gid = arn_for_internet_gateway(self.region, self.account, i)
        self.node(gid, "vpc", "internet-gateway", name=i)
        self.edge(gid, R.ATTACHED_TO, self.vpc_id(vpc))
        return gid

    def nat(self, n: str, subnet: str) -> str:
        nid = arn_for_nat_gateway(self.region, self.account, n)
        self.node(nid, "vpc", "nat-gateway", name=n)
        self.edge(nid, R.IN_SUBNET, self.subnet_id(subnet))
        return nid

    def peering(self, pcx: str, vpc_a: str, vpc_b: str, *, status: str = "active") -> str:
        pid = arn_for_vpc_peering(self.region, self.account, pcx)
        self.node(pid, "vpc", "vpc-peering", name=pcx, state=status)
        props = {"peering_id": pcx, "status": status}
        self.edge(self.vpc_id(vpc_a), R.PEERED_WITH, self.vpc_id(vpc_b), dict(props))
        self.edge(self.vpc_id(vpc_b), R.PEERED_WITH, self.vpc_id(vpc_a), dict(props))
        return pid

    def tgw_attachment(self, att: str, vpc: str) -> str:
        aid = arn_for_tgw_attachment(self.region, self.account, att)
        self.node(aid, "vpc", "tgw-attachment", name=att)
        self.edge(aid, R.ATTACHED_TO, self.vpc_id(vpc))
        return aid

    def tgw_target(self, tgw: str) -> str:
        return ec2_arn(self.region, self.account, "transit-gateway", tgw)

    # -- security groups ---------------------------------------------------
    def sg(self, s: str, vpc: str, *, egress_all: bool = True) -> str:
        props: dict[str, Any] = {
            "GroupId": s,
            "VpcId": vpc,
            "IpPermissions": [],
            "IpPermissionsEgress": [],
        }
        sid = self.node(self.sg_id(s), "ec2", "security-group", name=s, properties=props)
        if egress_all:
            # default SG egress: allow all to 0.0.0.0/0
            self.allow_egress(s, "0.0.0.0/0", protocol="-1", from_port=None, to_port=None)
        return sid

    def _cidr_node(self, cidr: str) -> str:
        cid = cidr_node_id(cidr)
        if not self.g.has_node(cid):
            self.node(cid, "network", "cidr", name="internet" if cidr == "0.0.0.0/0" else cidr,
                      properties={"cidr": cidr})
        return cid

    def _peer_target(self, peer: str) -> str:
        # a security-group short name → its arn; a CIDR string → its cidr node
        if "/" in peer or peer.count(".") == 3 or ":" in peer:
            return self._cidr_node(peer)
        return self.sg_id(peer)

    def _rule_props(
        self, direction: str, protocol: str, from_port: int | None, to_port: int | None
    ) -> dict[str, Any]:
        return {
            "direction": direction,
            "protocol": protocol,
            "from_port": from_port,
            "to_port": to_port,
        }

    def allow_ingress(
        self,
        sg: str,
        peer: str,
        *,
        protocol: str = "tcp",
        from_port: int | None = None,
        to_port: int | None = None,
    ) -> None:
        """Ingress rule on `sg` permitting `peer` → edge peer ALLOWS sg (ingress)."""
        target = self._peer_target(peer)
        self.edge(target, R.ALLOWS, self.sg_id(sg),
                  self._rule_props("ingress", protocol, from_port, to_port))
        self._record_perm(sg, "IpPermissions", peer, protocol, from_port, to_port)

    def allow_egress(
        self,
        sg: str,
        peer: str,
        *,
        protocol: str = "tcp",
        from_port: int | None = None,
        to_port: int | None = None,
    ) -> None:
        """Egress rule on `sg` permitting `peer` → edge sg ALLOWS peer (egress)."""
        target = self._peer_target(peer)
        self.edge(self.sg_id(sg), R.ALLOWS, target,
                  self._rule_props("egress", protocol, from_port, to_port))
        self._record_perm(sg, "IpPermissionsEgress", peer, protocol, from_port, to_port)

    def prefix_list_ingress(
        self, sg: str, pl_id: str, *, protocol: str = "tcp",
        from_port: int | None = None, to_port: int | None = None,
    ) -> None:
        """A prefix-list ingress rule: recorded in SG properties only (the
        collector emits NO edge for it), so the engine sees it as skipped."""
        perm = {
            "IpProtocol": protocol,
            "FromPort": from_port,
            "ToPort": to_port,
            "PrefixListIds": [{"PrefixListId": pl_id}],
            "UserIdGroupPairs": [],
            "IpRanges": [],
        }
        self.g.nodes[self.sg_id(sg)]["properties"]["IpPermissions"].append(perm)

    def _record_perm(
        self, sg: str, key: str, peer: str, protocol: str,
        from_port: int | None, to_port: int | None,
    ) -> None:
        perm: dict[str, Any] = {
            "IpProtocol": protocol,
            "FromPort": from_port,
            "ToPort": to_port,
            "UserIdGroupPairs": [],
            "IpRanges": [],
            "PrefixListIds": [],
        }
        if "/" in peer or (peer.count(".") == 3):
            perm["IpRanges"] = [{"CidrIp": peer}]
        else:
            perm["UserIdGroupPairs"] = [{"GroupId": peer}]
        self.g.nodes[self.sg_id(sg)]["properties"][key].append(perm)

    # -- NACLs -------------------------------------------------------------
    def nacl(
        self, n: str, subnets: list[str], entries: list[dict[str, Any]], *, is_default: bool = False
    ) -> str:
        nid = self.node(
            self.nacl_id(n), "vpc", "network-acl", name=n,
            properties={"Entries": entries, "IsDefault": is_default},
        )
        for s in subnets:
            self.edge(self.subnet_id(s), R.ASSOCIATED_WITH, nid, {"association_type": "explicit"})
        return nid

    # -- workloads ---------------------------------------------------------
    def instance(
        self, i: str, subnet: str, sgs: list[str], private_ip: str, *,
        eni: str | None = None, public_ip: str | None = None,
    ) -> str:
        inst_props: dict[str, Any] = {"PrivateIpAddress": private_ip}
        if public_ip:
            inst_props["PublicIpAddress"] = public_ip
        iid = self.node(
            self.instance_id(i), "ec2", "instance", name=i, state="running",
            properties=inst_props,
        )
        eni_name = eni or f"eni-{i}"
        priv_entry: dict[str, Any] = {"PrivateIpAddress": private_ip, "Primary": True}
        if public_ip:
            priv_entry["Association"] = {"PublicIp": public_ip}
        eid = self.node(
            self.eni_id(eni_name), "ec2", "eni", name=eni_name, state="in-use",
            properties={
                "PrivateIpAddresses": [priv_entry],
                "PrivateIpAddress": private_ip,
                "Attachment": {"InstanceId": i, "DeviceIndex": 0},
                **({"Association": {"PublicIp": public_ip}} if public_ip else {}),
            },
        )
        self.edge(eid, R.ATTACHED_TO, iid, {"device": 0})
        self.edge(eid, R.IN_SUBNET, self.subnet_id(subnet))
        for sg in sgs:
            self.edge(eid, R.SECURED_BY, self.sg_id(sg))
            self.edge(iid, R.SECURED_BY, self.sg_id(sg))
        self.edge(iid, R.IN_SUBNET, self.subnet_id(subnet))
        return iid

    def db_instance(self, d: str, subnets: list[str], sgs: list[str]) -> str:
        did = self.node(
            self.db_id(d), "rds", "db-instance", name=d, state="available",
            properties={"DBInstanceIdentifier": d},
        )
        for s in subnets:
            self.edge(did, R.IN_SUBNET, self.subnet_id(s))
        for sg in sgs:
            self.edge(did, R.SECURED_BY, self.sg_id(sg))
        return did

    def load_balancer(
        self, name: str, subnets: list[str], sgs: list[str], *,
        lb_type: str = "network", scheme: str = "internal",
    ) -> str:
        lid = ec2_arn(self.region, self.account, "loadbalancer", name)
        self.node(
            lid, "elbv2", "load-balancer", name=name, state="active",
            properties={"Type": lb_type, "Scheme": scheme},
        )
        for s in subnets:
            self.edge(lid, R.IN_SUBNET, self.subnet_id(s))
        for sg in sgs:
            self.edge(lid, R.SECURED_BY, self.sg_id(sg))
        return lid

    # -- persistence (for API / exposure tests) ----------------------------
    def to_rows(self, collection_id: str, collected_at: Any) -> tuple[list[Any], list[Any]]:
        """Convert the built graph into NodeRow / EdgeRow objects for a run."""
        from atlas.db.models import EdgeRow, NodeRow

        nodes = [
            NodeRow(
                id=nid, collection_id=collection_id, account_id=data["account_id"],
                region=data["region"], service=data["service"],
                resource_type=data["resource_type"], name=data["name"], arn=data.get("arn"),
                state=data.get("state"), tags=dict(data.get("tags") or {}),
                properties=dict(data.get("properties") or {}), collected_at=collected_at,
            )
            for nid, data in self.g.nodes(data=True)
        ]
        edges = [
            EdgeRow(
                id=key, collection_id=collection_id, source_id=u, target_id=v,
                relation=data["relation"],
                properties={k: val for k, val in data.items() if k != "relation"},
                collected_at=collected_at,
            )
            for u, v, key, data in self.g.edges(keys=True, data=True)
        ]
        return nodes, edges


# -- common NACL entry helpers ------------------------------------------------


def nacl_allow_all() -> list[dict[str, Any]]:
    """A default NACL: allow all in and out (the engine still evaluates it)."""
    return [
        {"RuleNumber": 100, "Protocol": "-1", "RuleAction": "allow", "Egress": False,
         "CidrBlock": "0.0.0.0/0"},
        {"RuleNumber": 32767, "Protocol": "-1", "RuleAction": "deny", "Egress": False,
         "CidrBlock": "0.0.0.0/0"},
        {"RuleNumber": 100, "Protocol": "-1", "RuleAction": "allow", "Egress": True,
         "CidrBlock": "0.0.0.0/0"},
        {"RuleNumber": 32767, "Protocol": "-1", "RuleAction": "deny", "Egress": True,
         "CidrBlock": "0.0.0.0/0"},
    ]


def nacl_entry(
    rule_number: int,
    action: str,
    *,
    egress: bool,
    cidr: str = "0.0.0.0/0",
    protocol: str = "-1",
    from_port: int | None = None,
    to_port: int | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "RuleNumber": rule_number,
        "Protocol": protocol,
        "RuleAction": action,
        "Egress": egress,
        "CidrBlock": cidr,
    }
    if from_port is not None or to_port is not None:
        entry["PortRange"] = {"From": from_port, "To": to_port}
    return entry
