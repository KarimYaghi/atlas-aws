"""Security group collector.

APIs called:  DescribeSecurityGroups
Nodes:        security-group, cidr (synthetic, for CIDR-based rules)
Edges:        ALLOWS with direction initiator→responder (spec 5.3 rule):
              - ingress rule on sg-b referencing sg-a → sg-a ALLOWS sg-b
                {direction: ingress, protocol, from_port, to_port}
              - egress rule on sg-a referencing sg-b → sg-a ALLOWS sg-b
                {direction: egress, ...}
              - CIDR rules connect synthetic cidr:{cidr} nodes the same way;
                0.0.0.0/0 is the well-known "internet" node.
"""

from typing import Any

import boto3

from atlas.aws.sessions import client_for
from atlas.collectors.base import (
    CollectionContext,
    CollectionResult,
    Collector,
    ResourceFactory,
    register_collector,
)
from atlas.core.schema import (
    RelationType,
    arn_for_security_group,
    cidr_node_id,
    json_safe,
    make_cidr_node,
    name_from,
    normalize_tags,
)


@register_collector
class SecurityGroupCollector(Collector):
    service = "sg"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        ec2 = client_for(session, "ec2")
        f = ResourceFactory("ec2", account_id, region, ctx)
        result = CollectionResult()
        seen_cidrs: set[str] = set()

        def cidr_node(cidr: str) -> str:
            if cidr not in seen_cidrs:
                seen_cidrs.add(cidr)
                result.nodes.append(
                    make_cidr_node(cidr, account_id, ctx.collected_at, ctx.run_id)
                )
            return cidr_node_id(cidr)

        def rule_props(direction: str, perm: dict[str, Any]) -> dict[str, Any]:
            return {
                "direction": direction,
                "protocol": perm.get("IpProtocol"),
                "from_port": perm.get("FromPort"),
                "to_port": perm.get("ToPort"),
            }

        def rule_qualifier(direction: str, perm: dict[str, Any]) -> str:
            ports = f"{perm.get('FromPort')}-{perm.get('ToPort')}"
            return f"{direction}:{perm.get('IpProtocol')}:{ports}"

        def peer_ids(perm: dict[str, Any]) -> list[str]:
            """All initiator/responder peers one rule references: SGs + CIDRs."""
            peers = [
                arn_for_security_group(
                    region, pair.get("UserId", account_id), pair["GroupId"]
                )
                for pair in perm.get("UserIdGroupPairs", [])
                if pair.get("GroupId")
            ]
            peers.extend(cidr_node(r["CidrIp"]) for r in perm.get("IpRanges", []) if "CidrIp" in r)
            peers.extend(
                cidr_node(r["CidrIpv6"]) for r in perm.get("Ipv6Ranges", []) if "CidrIpv6" in r
            )
            return peers

        for page in ec2.get_paginator("describe_security_groups").paginate():
            for sg in page["SecurityGroups"]:
                sg_arn = arn_for_security_group(region, account_id, sg["GroupId"])
                tags = normalize_tags(sg.get("Tags"))
                result.nodes.append(
                    f.node(
                        sg_arn,
                        "security-group",
                        name_from(tags, sg.get("GroupName"), sg["GroupId"]),
                        arn=sg_arn,
                        tags=tags,
                        properties=json_safe(sg),  # raw rule set kept (spec 7.3)
                    )
                )

                # ingress rule on THIS sg referencing a peer → peer ALLOWS this sg
                for perm in sg.get("IpPermissions", []):
                    for peer in peer_ids(perm):
                        result.edges.append(
                            f.edge(
                                peer,
                                RelationType.ALLOWS,
                                sg_arn,
                                rule_props("ingress", perm),
                                qualifier=rule_qualifier("ingress", perm),
                            )
                        )

                # egress rule on THIS sg referencing a peer → this sg ALLOWS peer
                for perm in sg.get("IpPermissionsEgress", []):
                    for peer in peer_ids(perm):
                        result.edges.append(
                            f.edge(
                                sg_arn,
                                RelationType.ALLOWS,
                                peer,
                                rule_props("egress", perm),
                                qualifier=rule_qualifier("egress", perm),
                            )
                        )

        return result
