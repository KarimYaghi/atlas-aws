"""THE core file (spec Section 5): Node, Edge, RelationType, canonical ID builders.

Every collector must build node and edge IDs through the helpers here —
edge joins die on inconsistent IDs (spec 7.2).
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class RelationType(StrEnum):
    """Fixed edge vocabulary (spec 5.3). Do not invent ad hoc strings."""

    CONTAINS = "CONTAINS"
    IN_SUBNET = "IN_SUBNET"
    MEMBER_OF = "MEMBER_OF"
    SECURED_BY = "SECURED_BY"
    ALLOWS = "ALLOWS"
    TARGETS = "TARGETS"
    ATTACHED_TO = "ATTACHED_TO"
    ROUTES_TO = "ROUTES_TO"
    ASSOCIATED_WITH = "ASSOCIATED_WITH"
    USES_ROLE = "USES_ROLE"
    LAUNCHED_FROM = "LAUNCHED_FROM"
    SNAPSHOT_OF = "SNAPSHOT_OF"
    PEERED_WITH = "PEERED_WITH"
    ENDPOINT_FOR = "ENDPOINT_FOR"
    # --- Full-collection expansion (operator-requested) ---------------------
    USES = "USES"  # generic dependency: lambda→dynamodb, ecs task→ecr image
    MOUNTS = "MOUNTS"  # compute (ec2/eks/ecs) → efs file system
    CAN_ACCESS = "CAN_ACCESS"  # IAM principal → resource it may act on (policy graph)
    TRIGGERS = "TRIGGERS"  # event source → compute: sqs/apigw/eventbridge → lambda
    PUBLISHES_TO = "PUBLISHES_TO"  # producer → topic/queue; sns topic → sqs subscription
    ENCRYPTED_BY = "ENCRYPTED_BY"  # resource → kms key
    RESOLVES_TO = "RESOLVES_TO"  # route53 record → target (alias/CNAME/A)
    DISTRIBUTES = "DISTRIBUTES"  # cloudfront distribution → origin (s3/alb/custom)


class Node(BaseModel):
    id: str  # canonical: ARN if it exists, else synthetic (spec 5.4)
    account_id: str  # 12-digit
    region: str  # "us-east-1", or "global" (IAM, S3 control plane)
    service: str
    resource_type: str
    name: str  # Name tag > resource name > id
    arn: str | None = None
    state: str | None = None  # normalized lowercase
    tags: dict[str, str] = Field(default_factory=dict)
    properties: dict[str, Any] = Field(default_factory=dict)  # FULL raw metadata, JSON-safe
    collected_at: datetime
    collection_id: str


class Edge(BaseModel):
    id: str  # deterministic, built via make_edge_id
    source_id: str
    target_id: str
    relation: RelationType
    properties: dict[str, Any] = Field(default_factory=dict)
    collected_at: datetime
    collection_id: str


def make_edge_id(
    source_id: str, relation: RelationType, target_id: str, qualifier: str | None = None
) -> str:
    """Deterministic edge id (spec 5.2).

    `qualifier` disambiguates legitimately parallel edges between the same
    node pair — multiple ALLOWS rules (per port range), multiple ROUTES_TO
    routes (per destination CIDR) — which would otherwise collide on the
    (id, collection_id) primary key.
    """
    base = f"{source_id}|{relation.value}|{target_id}"
    return f"{base}|{qualifier}" if qualifier else base


def json_safe(value: Any) -> Any:
    """Recursively convert an AWS API response object to JSON-safe types.

    datetimes → ISO 8601 strings (spec 7.2); tuples/sets → lists; bytes → utf-8.
    """
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, Mapping):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, str):
        return value
    if isinstance(value, Sequence | set | frozenset):
        return [json_safe(v) for v in value]
    return value


def normalize_tags(aws_tags: Sequence[Mapping[str, str]] | None) -> dict[str, str]:
    """AWS `[{Key, Value}]` shape → `dict[str, str]` (spec 7.2)."""
    if not aws_tags:
        return {}
    return {t["Key"]: t.get("Value", "") for t in aws_tags if "Key" in t}


def name_from(tags: dict[str, str], *fallbacks: str | None) -> str:
    """`name` = Name tag > first non-empty fallback (API name field, resource id)."""
    if tags.get("Name"):
        return tags["Name"]
    for fb in fallbacks:
        if fb:
            return fb
    return ""


# ---------------------------------------------------------------------------
# Canonical node IDs (spec 5.4). ARN-bearing resources use the ARN verbatim;
# EC2-family resources get their standard ARN built here so all collectors agree.
# ---------------------------------------------------------------------------


def ec2_arn(region: str, account_id: str, resource_type: str, resource_id: str) -> str:
    """Standard EC2-family ARN, e.g. arn:aws:ec2:us-east-1:123:instance/i-abc."""
    return f"arn:aws:ec2:{region}:{account_id}:{resource_type}/{resource_id}"


def arn_for_instance(region: str, account_id: str, instance_id: str) -> str:
    return ec2_arn(region, account_id, "instance", instance_id)


def arn_for_volume(region: str, account_id: str, volume_id: str) -> str:
    return ec2_arn(region, account_id, "volume", volume_id)


def arn_for_snapshot(region: str, account_id: str, snapshot_id: str) -> str:
    return ec2_arn(region, account_id, "snapshot", snapshot_id)


def arn_for_image(region: str, account_id: str, image_id: str) -> str:
    return ec2_arn(region, account_id, "image", image_id)


def arn_for_eni(region: str, account_id: str, eni_id: str) -> str:
    return ec2_arn(region, account_id, "network-interface", eni_id)


def arn_for_eip(region: str, account_id: str, allocation_id: str) -> str:
    return ec2_arn(region, account_id, "elastic-ip", allocation_id)


def arn_for_security_group(region: str, account_id: str, group_id: str) -> str:
    return ec2_arn(region, account_id, "security-group", group_id)


def arn_for_vpc(region: str, account_id: str, vpc_id: str) -> str:
    return ec2_arn(region, account_id, "vpc", vpc_id)


def arn_for_subnet(region: str, account_id: str, subnet_id: str) -> str:
    return ec2_arn(region, account_id, "subnet", subnet_id)


def arn_for_route_table(region: str, account_id: str, rtb_id: str) -> str:
    return ec2_arn(region, account_id, "route-table", rtb_id)


def arn_for_internet_gateway(region: str, account_id: str, igw_id: str) -> str:
    return ec2_arn(region, account_id, "internet-gateway", igw_id)


def arn_for_nat_gateway(region: str, account_id: str, nat_id: str) -> str:
    return ec2_arn(region, account_id, "natgateway", nat_id)


def arn_for_vpc_peering(region: str, account_id: str, pcx_id: str) -> str:
    return ec2_arn(region, account_id, "vpc-peering-connection", pcx_id)


def arn_for_vpc_endpoint(region: str, account_id: str, vpce_id: str) -> str:
    return ec2_arn(region, account_id, "vpc-endpoint", vpce_id)


def arn_for_network_acl(region: str, account_id: str, nacl_id: str) -> str:
    return ec2_arn(region, account_id, "network-acl", nacl_id)


def arn_for_tgw_attachment(region: str, account_id: str, attachment_id: str) -> str:
    return ec2_arn(region, account_id, "transit-gateway-attachment", attachment_id)


def arn_for_launch_template(region: str, account_id: str, template_id: str) -> str:
    return ec2_arn(region, account_id, "launch-template", template_id)


def arn_for_s3_bucket(bucket_name: str) -> str:
    return f"arn:aws:s3:::{bucket_name}"


def arn_for(service: str, region: str, account_id: str, resource: str) -> str:
    """Generic regional ARN, e.g. arn:aws:dynamodb:us-east-1:123:table/foo.

    Most non-EC2 services return their own ARN in the API response — use that
    verbatim as the node id. This helper is only for the handful that hand back
    a bare name (some ElastiCache / Route53 / EFS shapes)."""
    return f"arn:aws:{service}:{region}:{account_id}:{resource}"


def arn_for_global(service: str, account_id: str, resource: str) -> str:
    """Global-service ARN (no region segment): IAM, Organizations, CloudFront,
    Route53, WAF-global, Global Accelerator."""
    return f"arn:aws:{service}::{account_id}:{resource}"


def arn_for_db_instance(region: str, account_id: str, identifier: str) -> str:
    """Matches the DBInstanceArn AWS returns — needed where APIs hand back
    only a DBInstanceIdentifier (e.g. snapshots)."""
    return f"arn:aws:rds:{region}:{account_id}:db:{identifier}"


def arn_for_db_cluster(region: str, account_id: str, identifier: str) -> str:
    return f"arn:aws:rds:{region}:{account_id}:cluster:{identifier}"


# --- Synthetic node IDs (spec 5.4) -----------------------------------------

INTERNET_NODE_ID = "cidr:0.0.0.0/0"


def cidr_node_id(cidr: str) -> str:
    return f"cidr:{cidr}"


def awsservice_node_id(service_name: str) -> str:
    return f"awsservice:{service_name}"


def ip_node_id(account_id: str, ip: str) -> str:
    return f"ip:{account_id}:{ip}"


def make_cidr_node(cidr: str, account_id: str, collected_at: datetime, collection_id: str) -> Node:
    """Synthetic CIDR node (service `network`, type `cidr`)."""
    return Node(
        id=cidr_node_id(cidr),
        account_id=account_id,
        region="global",
        service="network",
        resource_type="cidr",
        name="internet" if cidr == "0.0.0.0/0" else cidr,
        properties={"cidr": cidr},
        collected_at=collected_at,
        collection_id=collection_id,
    )


def make_awsservice_node(
    service_name: str, account_id: str, collected_at: datetime, collection_id: str
) -> Node:
    """Synthetic node for a VPC endpoint service name."""
    return Node(
        id=awsservice_node_id(service_name),
        account_id=account_id,
        region="global",
        service="network",
        resource_type="aws-service",
        name=service_name,
        properties={"service_name": service_name},
        collected_at=collected_at,
        collection_id=collection_id,
    )


def make_ip_node(
    ip: str, account_id: str, collected_at: datetime, collection_id: str
) -> Node:
    """Synthetic node for an IP target (e.g. target group IP targets)."""
    return Node(
        id=ip_node_id(account_id, ip),
        account_id=account_id,
        region="global",
        service="network",
        resource_type="ip",
        name=ip,
        properties={"ip": ip},
        collected_at=collected_at,
        collection_id=collection_id,
    )
