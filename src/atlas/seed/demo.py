"""Builds the synthetic "megacorp" demo environment (nodes + edges).

Four VPCs across two regions, joined by a Transit Gateway; each VPC carries
public/private subnets across AZs with EC2, EKS, RDS, EFS and the data/edge
services; global IAM users/roles/groups with policy-derived CAN_ACCESS edges to
the servers and buckets they can reach; plus regional S3, DynamoDB, and Bedrock.
Everything is fabricated but shaped exactly like a real collection so every view
renders it as-is. Ids are built through the real ARN helpers so edges join.
"""

from datetime import datetime
from typing import Any

from atlas.core.schema import (
    Edge,
    Node,
    RelationType,
    arn_for,
    arn_for_db_cluster,
    arn_for_db_instance,
    arn_for_global,
    arn_for_instance,
    arn_for_internet_gateway,
    arn_for_nat_gateway,
    arn_for_s3_bucket,
    arn_for_security_group,
    arn_for_subnet,
    arn_for_vpc,
    cidr_node_id,
    make_edge_id,
)

DEMO_ALIAS = "megacorp"
DEMO_ACCOUNT_ID = "111122223333"
DEMO_REGIONS = ["us-east-1", "eu-west-1"]


class _G:
    """Tiny node/edge factory that stamps the shared collection metadata."""

    def __init__(self, account_id: str, run_id: str, ts: datetime) -> None:
        self.account_id = account_id
        self.run_id = run_id
        self.ts = ts
        self.nodes: list[Node] = []
        self.edges: list[Edge] = []
        self._ids: set[str] = set()

    def n(
        self,
        node_id: str,
        service: str,
        resource_type: str,
        name: str,
        region: str,
        *,
        state: str | None = None,
        tags: dict[str, str] | None = None,
        properties: dict[str, Any] | None = None,
    ) -> str:
        if node_id not in self._ids:
            self._ids.add(node_id)
            self.nodes.append(
                Node(
                    id=node_id,
                    account_id=self.account_id,
                    region=region,
                    service=service,
                    resource_type=resource_type,
                    name=name,
                    arn=node_id if node_id.startswith("arn:") else None,
                    state=state,
                    tags=tags or {},
                    properties=properties or {},
                    collected_at=self.ts,
                    collection_id=self.run_id,
                )
            )
        return node_id

    def e(
        self,
        source: str,
        relation: RelationType,
        target: str,
        qualifier: str | None = None,
        properties: dict[str, Any] | None = None,
    ) -> None:
        self.edges.append(
            Edge(
                id=make_edge_id(source, relation, target, qualifier),
                source_id=source,
                target_id=target,
                relation=relation,
                properties=properties or {},
                collected_at=self.ts,
                collection_id=self.run_id,
            )
        )


# (name, region, cidr, azs, has_igw, has_vpn) — the four VPCs
_VPCS = [
    ("prod", "us-east-1", "10.0.0.0/16", ["us-east-1a", "us-east-1b"], True, False),
    ("data", "us-east-1", "10.1.0.0/16", ["us-east-1a", "us-east-1b"], False, False),
    ("shared", "us-east-1", "10.2.0.0/16", ["us-east-1a"], True, True),
    ("eu-prod", "eu-west-1", "10.3.0.0/16", ["eu-west-1a", "eu-west-1b"], True, False),
]


def build_demo(account_id: str, run_id: str, ts: datetime) -> tuple[list[Node], list[Edge]]:
    acct = account_id
    g = _G(account_id, run_id, ts)
    tag_env = {"Env": "demo", "Owner": "platform"}

    # --- Transit Gateway joining every VPC -------------------------------
    tgw = g.n(
        arn_for("ec2", "us-east-1", acct, "transit-gateway/tgw-0mega"),
        "vpc",
        "transit-gateway",
        "megacorp-tgw",
        "us-east-1",
        state="available",
        tags=tag_env,
    )

    vpc_ids: dict[str, str] = {}
    private_subnets: dict[str, list[str]] = {}
    public_subnets: dict[str, list[str]] = {}

    for name, region, cidr, azs, has_igw, has_vpn in _VPCS:
        vpc_id = arn_for_vpc(region, acct, f"vpc-{name}")
        vpc_ids[name] = vpc_id
        g.n(vpc_id, "vpc", "vpc", f"{name}-vpc", region, state="available",
            tags=tag_env, properties={"CidrBlock": cidr})
        private_subnets[name] = []
        public_subnets[name] = []

        # gateways
        rt = g.n(arn_for("ec2", region, acct, f"route-table/rtb-{name}"),
                 "vpc", "route-table", f"{name}-rt", region)
        if has_igw:
            igw = g.n(arn_for_internet_gateway(region, acct, f"igw-{name}"),
                      "vpc", "internet-gateway", f"{name}-igw", region, tags=tag_env)
            g.e(igw, RelationType.ATTACHED_TO, vpc_id)
            g.e(rt, RelationType.ROUTES_TO, igw, qualifier="0.0.0.0/0",
                properties={"destination_cidr": "0.0.0.0/0"})
            nat = g.n(arn_for_nat_gateway(region, acct, f"nat-{name}"),
                      "vpc", "nat-gateway", f"{name}-nat", region, state="available")
            g.e(rt, RelationType.ROUTES_TO, nat, qualifier="0.0.0.0/0-nat",
                properties={"destination_cidr": "0.0.0.0/0"})
        if has_vpn:
            vgw = g.n(arn_for("ec2", region, acct, f"vpn-gateway/vgw-{name}"),
                      "vpc", "vpn-gateway", f"{name}-vpn", region, state="available",
                      properties={"Type": "ipsec.1"})
            g.e(vgw, RelationType.ATTACHED_TO, vpc_id)
        # transit-gateway attachment — this is the cross-VPC join
        tgwa = g.n(arn_for("ec2", region, acct, f"transit-gateway-attachment/tgw-attach-{name}"),
                   "vpc", "tgw-attachment", f"{name}-tgw-attach", region, state="available")
        g.e(vpc_id, RelationType.ATTACHED_TO, tgwa)
        g.e(tgwa, RelationType.ATTACHED_TO, tgw)
        g.e(rt, RelationType.ROUTES_TO, tgwa, qualifier="10.0.0.0/8",
            properties={"destination_cidr": "10.0.0.0/8"})

        # subnets: first AZ public, rest private (shared has one public)
        for i, az in enumerate(azs):
            is_public = has_igw and i == 0
            sub_cidr = f"{cidr.split('.')[0]}.{cidr.split('.')[1]}.{i * 16}.0/20"
            sid = arn_for_subnet(region, acct, f"subnet-{name}-{az[-2:]}")
            g.n(sid, "vpc", "subnet", f"{name}-{'public' if is_public else 'private'}-{az}",
                region, tags=tag_env,
                properties={"AvailabilityZone": az, "CidrBlock": sub_cidr,
                            "MapPublicIpOnLaunch": is_public})
            g.e(vpc_id, RelationType.CONTAINS, sid)
            g.e(sid, RelationType.ASSOCIATED_WITH, rt)
            (public_subnets if is_public else private_subnets)[name].append(sid)
        # ensure at least one of each bucket exists
        if not public_subnets[name]:
            public_subnets[name] = private_subnets[name][:1]
        if not private_subnets[name]:
            private_subnets[name] = public_subnets[name][:1]

    _build_prod(g, acct, vpc_ids, public_subnets, private_subnets, tag_env)
    _build_data(g, acct, private_subnets, tag_env)
    _build_eu(g, acct, public_subnets, private_subnets, tag_env)
    _build_regional(g, acct, tag_env)
    _build_iam(g, acct)

    return g.nodes, g.edges


def _sg_triple(g: _G, acct: str, region: str, vpc: str, prefix: str) -> dict[str, str]:
    """web/app/db security groups with the classic 3-tier ALLOWS chain."""
    sgs = {
        tier: g.n(arn_for_security_group(region, acct, f"sg-{prefix}-{tier}"), "ec2",
                  "security-group", f"{prefix}-{tier}-sg", region,
                  properties={"VpcId": vpc.split("/")[-1]})
        for tier in ("web", "app", "db")
    }
    inet = g.n(cidr_node_id("0.0.0.0/0"), "network", "cidr", "internet", "global")
    g.e(sgs["web"], RelationType.ALLOWS, inet, qualifier="443",
        properties={"direction": "ingress", "protocol": "tcp", "from_port": 443, "to_port": 443})
    g.e(sgs["app"], RelationType.ALLOWS, sgs["web"], qualifier="8080",
        properties={"direction": "ingress", "protocol": "tcp", "from_port": 8080, "to_port": 8080})
    g.e(sgs["db"], RelationType.ALLOWS, sgs["app"], qualifier="5432",
        properties={"direction": "ingress", "protocol": "tcp", "from_port": 5432, "to_port": 5432})
    return sgs


def _build_prod(
    g: _G,
    acct: str,
    vpc_ids: dict[str, str],
    public_subnets: dict[str, list[str]],
    private_subnets: dict[str, list[str]],
    tags: dict[str, str],
) -> None:
    region, vpc = "us-east-1", vpc_ids["prod"]
    sgs = _sg_triple(g, acct, region, vpc, "prod")
    pub, priv = public_subnets["prod"], private_subnets["prod"]

    _instances(g, acct, region, "prod-web", 2, pub[0], sgs["web"], "t3.medium", tags)
    app = _instances(g, acct, region, "prod-app", 2, priv[0], sgs["app"], "t3.large", tags)

    # EKS in the private subnets
    node_role = arn_for_global("iam", acct, "role/prod-eks-node-role")
    cluster = g.n(arn_for("eks", region, acct, "cluster/prod-eks"), "eks", "eks-cluster",
                  "prod-eks", region, state="active", tags=tags,
                  properties={"version": "1.29"})
    for s in priv:
        g.e(cluster, RelationType.IN_SUBNET, s)
    g.e(cluster, RelationType.SECURED_BY, sgs["app"])
    ng = g.n(arn_for("eks", region, acct, "nodegroup/prod-eks/workers"), "eks",
             "eks-nodegroup", "workers", region, state="active",
             properties={"instanceTypes": ["m5.large"]})
    g.e(cluster, RelationType.CONTAINS, ng)
    g.e(ng, RelationType.USES_ROLE, node_role)
    for s in priv:
        g.e(ng, RelationType.IN_SUBNET, s)

    # RDS cluster + instances
    dbc = g.n(arn_for_db_cluster(region, acct, "prod-orders"), "rds", "db-cluster",
              "prod-orders", region, state="available", tags=tags,
              properties={"Engine": "aurora-postgresql"})
    for n in range(1, 3):
        dbi = g.n(arn_for_db_instance(region, acct, f"prod-orders-{n}"), "rds", "db-instance",
                  f"prod-orders-{n}", region, state="available",
                  properties={"Engine": "aurora-postgresql", "DBInstanceClass": "db.r6g.large"})
        g.e(dbc, RelationType.CONTAINS, dbi)
        g.e(dbi, RelationType.IN_SUBNET, priv[0])
        g.e(dbi, RelationType.SECURED_BY, sgs["db"])

    # EFS shared by the app tier
    efs = g.n(arn_for("elasticfilesystem", region, acct, "file-system/fs-prodshared"), "efs",
              "efs-file-system", "prod-shared-efs", region, state="available", tags=tags)
    for i, s in enumerate(priv):
        mt = g.n(arn_for("elasticfilesystem", region, acct, f"mount-target/fsmt-prod-{i}"), "efs",
                 "efs-mount-target", f"prod-efs-mt-{i}", region)
        g.e(efs, RelationType.CONTAINS, mt)
        g.e(mt, RelationType.IN_SUBNET, s)
        g.e(mt, RelationType.SECURED_BY, sgs["app"])
    for inst in app:
        g.e(inst, RelationType.MOUNTS, efs)


def _build_data(
    g: _G, acct: str, private_subnets: dict[str, list[str]], tags: dict[str, str]
) -> None:
    region = "us-east-1"
    priv = private_subnets["data"]
    sg = g.n(arn_for_security_group(region, acct, "sg-data"), "ec2", "security-group",
             "data-sg", region)
    rc = g.n(arn_for("redshift", region, acct, "cluster:analytics"), "redshift",
             "redshift-cluster", "analytics", region, state="available", tags=tags,
             properties={"NodeType": "ra3.xlplus"})
    ec = g.n(arn_for("elasticache", region, acct, "cluster:sessions-cache"), "elasticache",
             "elasticache-cluster", "sessions-cache", region, state="available",
             properties={"Engine": "redis"})
    msk = g.n(arn_for("kafka", region, acct, "cluster/events/abc"), "kafka", "msk-cluster",
              "events", region, state="active")
    osd = g.n(arn_for("es", region, acct, "domain/logs-search"), "es", "opensearch-domain",
              "logs-search", region, state="active")
    for r in (rc, ec, msk, osd):
        for s in priv:
            g.e(r, RelationType.IN_SUBNET, s)
        g.e(r, RelationType.SECURED_BY, sg)


def _build_eu(
    g: _G,
    acct: str,
    public_subnets: dict[str, list[str]],
    private_subnets: dict[str, list[str]],
    tags: dict[str, str],
) -> None:
    region, vpc = "eu-west-1", arn_for_vpc("eu-west-1", acct, "vpc-eu-prod")
    sgs = _sg_triple(g, acct, region, vpc, "eu")
    pub, priv = public_subnets["eu-prod"], private_subnets["eu-prod"]
    _instances(g, acct, region, "eu-web", 1, pub[0], sgs["web"], "t3.medium", tags)
    _instances(g, acct, region, "eu-app", 2, priv[0], sgs["app"], "t3.large", tags)
    cluster = g.n(arn_for("eks", region, acct, "cluster/eu-eks"), "eks", "eks-cluster",
                  "eu-eks", region, state="active", tags=tags)
    for s in priv:
        g.e(cluster, RelationType.IN_SUBNET, s)
    dbi = g.n(arn_for_db_instance(region, acct, "eu-orders-1"), "rds", "db-instance",
              "eu-orders-1", region, state="available",
              properties={"Engine": "postgres", "DBInstanceClass": "db.r6g.large"})
    g.e(dbi, RelationType.IN_SUBNET, priv[0])
    g.e(dbi, RelationType.SECURED_BY, sgs["db"])


def _instances(
    g: _G,
    acct: str,
    region: str,
    prefix: str,
    count: int,
    subnet: str,
    sg: str,
    itype: str,
    tags: dict[str, str],
) -> list[str]:
    ids: list[str] = []
    profile = arn_for_global("iam", acct, "instance-profile/app-profile")
    for i in range(1, count + 1):
        iid = arn_for_instance(region, acct, f"i-{prefix}{i}")
        g.n(iid, "ec2", "instance", f"{prefix}-{i}", region, state="running",
            tags={**tags, "Name": f"{prefix}-{i}"},
            properties={"InstanceType": itype, "PrivateIpAddress": f"10.0.{i}.{i}"})
        g.e(iid, RelationType.IN_SUBNET, subnet)
        g.e(iid, RelationType.SECURED_BY, sg)
        g.e(iid, RelationType.USES_ROLE, profile)
        ids.append(iid)
    return ids


def _build_regional(g: _G, acct: str, tags: dict[str, str]) -> None:
    # S3 (global control plane), DynamoDB (per region), Bedrock (multi-region)
    for b in ("megacorp-assets", "megacorp-logs", "megacorp-backups", "megacorp-data-lake",
              "megacorp-tf-state"):
        g.n(arn_for_s3_bucket(b), "s3", "bucket", b, "us-east-1", tags=tags,
            properties={"PublicAccessBlock": True})
    for region in DEMO_REGIONS:
        for t in ("orders", "sessions"):
            g.n(arn_for("dynamodb", region, acct, f"table/{t}"), "dynamodb", "dynamodb-table",
                t, region, state="active", tags=tags)
        g.n(arn_for("bedrock", region, acct, "provisioned-model/claude-throughput"), "bedrock",
            "bedrock-provisioned-throughput", "claude-throughput", region)
    g.n(arn_for("bedrock", "us-east-1", acct, "custom-model/megacorp-tuned"), "bedrock",
        "bedrock-custom-model", "megacorp-tuned", "us-east-1")
    # CloudFront in front of the assets bucket
    cf = g.n(arn_for_global("cloudfront", acct, "distribution/E1DEMO"), "cloudfront",
             "cloudfront-distribution", "assets.megacorp.com", "global")
    g.e(cf, RelationType.DISTRIBUTES, arn_for_s3_bucket("megacorp-assets"))
    g.n(arn_for_global("route53", acct, "hostedzone/Z1DEMO"), "route53", "route53-hosted-zone",
        "megacorp.com", "global", properties={"record_set_count": 42})


def _build_iam(g: _G, acct: str) -> None:
    # roles / instance profile
    for r in ("app-role", "prod-eks-node-role", "ci-deploy-role", "admin-role"):
        g.n(arn_for_global("iam", acct, f"role/{r}"), "iam", "role", r, "global",
            properties={"access_patterns": [], "wildcard_access": r == "admin-role"})
    g.n(arn_for_global("iam", acct, "instance-profile/app-profile"), "iam", "instance-profile",
        "app-profile", "global")
    g.e(arn_for_global("iam", acct, "instance-profile/app-profile"), RelationType.CONTAINS,
        arn_for_global("iam", acct, "role/app-role"))
    # groups + users
    for grp in ("developers", "admins"):
        g.n(arn_for_global("iam", acct, f"group/{grp}"), "iam", "iam-group", grp, "global")
    users = {"alice-dev": "developers", "bob-ops": "developers", "carol-admin": "admins"}
    for user, grp in users.items():
        uid = g.n(arn_for_global("iam", acct, f"user/{user}"), "iam", "iam-user", user, "global",
                  properties={"access_patterns": [], "wildcard_access": user == "carol-admin"})
        g.e(uid, RelationType.MEMBER_OF, arn_for_global("iam", acct, f"group/{grp}"))

    # CAN_ACCESS: which principal can reach which server / data store
    access = {
        "role/app-role": [
            arn_for("dynamodb", "us-east-1", acct, "table/orders"),
            arn_for("dynamodb", "us-east-1", acct, "table/sessions"),
            arn_for_s3_bucket("megacorp-assets"),
            arn_for_db_cluster("us-east-1", acct, "prod-orders"),
        ],
        "role/ci-deploy-role": [
            arn_for_s3_bucket("megacorp-tf-state"),
            arn_for("eks", "us-east-1", acct, "cluster/prod-eks"),
            arn_for("eks", "eu-west-1", acct, "cluster/eu-eks"),
        ],
        "role/prod-eks-node-role": [arn_for_s3_bucket("megacorp-assets")],
        "user/alice-dev": [
            arn_for_s3_bucket("megacorp-data-lake"),
            arn_for_s3_bucket("megacorp-logs"),
            arn_for("redshift", "us-east-1", acct, "cluster:analytics"),
        ],
        "user/bob-ops": [
            arn_for_instance("us-east-1", acct, "i-prod-app1"),
            arn_for_instance("us-east-1", acct, "i-prod-web1"),
        ],
    }
    for principal, resources in access.items():
        pid = arn_for_global("iam", acct, principal)
        for res in resources:
            g.e(pid, RelationType.CAN_ACCESS, res, properties={"basis": "demo"})
