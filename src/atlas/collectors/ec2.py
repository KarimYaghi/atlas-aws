"""EC2 collector.

APIs called:  DescribeInstances, DescribeVolumes, DescribeNetworkInterfaces,
              DescribeAddresses, DescribeSnapshots(OwnerIds=self),
              DescribeImages(Owners=self)
Nodes:        instance, volume, eni, eip, snapshot, image
Edges:        instance→IN_SUBNET subnet, instance→SECURED_BY sg,
              instance→USES_ROLE instance-profile (profile→role resolved via
              iam collector's CONTAINS edge), instance→LAUNCHED_FROM image,
              volume→ATTACHED_TO instance {device}, eni→ATTACHED_TO instance,
              eni→IN_SUBNET, eni→SECURED_BY, eip→ATTACHED_TO eni,
              snapshot→SNAPSHOT_OF volume
"""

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
    arn_for_eip,
    arn_for_eni,
    arn_for_image,
    arn_for_instance,
    arn_for_security_group,
    arn_for_snapshot,
    arn_for_subnet,
    arn_for_volume,
    json_safe,
    name_from,
    normalize_tags,
)


@register_collector
class Ec2Collector(Collector):
    service = "ec2"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        ec2 = client_for(session, "ec2")
        f = ResourceFactory("ec2", account_id, region, ctx)
        result = CollectionResult()

        # --- instances ---
        for page in ec2.get_paginator("describe_instances").paginate():
            for reservation in page["Reservations"]:
                for inst in reservation["Instances"]:
                    iid = inst["InstanceId"]
                    node_id = arn_for_instance(region, account_id, iid)
                    tags = normalize_tags(inst.get("Tags"))
                    result.nodes.append(
                        f.node(
                            node_id,
                            "instance",
                            name_from(tags, iid),
                            arn=node_id,
                            state=(inst.get("State") or {}).get("Name", "").lower(),
                            tags=tags,
                            properties=json_safe(inst),
                        )
                    )
                    if inst.get("SubnetId"):
                        result.edges.append(
                            f.edge(
                                node_id,
                                RelationType.IN_SUBNET,
                                arn_for_subnet(region, account_id, inst["SubnetId"]),
                            )
                        )
                    for sg in inst.get("SecurityGroups", []):
                        result.edges.append(
                            f.edge(
                                node_id,
                                RelationType.SECURED_BY,
                                arn_for_security_group(region, account_id, sg["GroupId"]),
                            )
                        )
                    profile = inst.get("IamInstanceProfile")
                    if profile and profile.get("Arn"):
                        result.edges.append(
                            f.edge(node_id, RelationType.USES_ROLE, profile["Arn"])
                        )
                    if inst.get("ImageId"):
                        result.edges.append(
                            f.edge(
                                node_id,
                                RelationType.LAUNCHED_FROM,
                                arn_for_image(region, account_id, inst["ImageId"]),
                            )
                        )

        # --- volumes ---
        for page in ec2.get_paginator("describe_volumes").paginate():
            for vol in page["Volumes"]:
                node_id = arn_for_volume(region, account_id, vol["VolumeId"])
                tags = normalize_tags(vol.get("Tags"))
                result.nodes.append(
                    f.node(
                        node_id,
                        "volume",
                        name_from(tags, vol["VolumeId"]),
                        arn=node_id,
                        state=(vol.get("State") or "").lower(),
                        tags=tags,
                        properties=json_safe(vol),
                    )
                )
                for att in vol.get("Attachments", []):
                    if att.get("InstanceId"):
                        result.edges.append(
                            f.edge(
                                node_id,
                                RelationType.ATTACHED_TO,
                                arn_for_instance(region, account_id, att["InstanceId"]),
                                {"device": att.get("Device")},
                            )
                        )

        # --- ENIs ---
        for page in ec2.get_paginator("describe_network_interfaces").paginate():
            for eni in page["NetworkInterfaces"]:
                node_id = arn_for_eni(region, account_id, eni["NetworkInterfaceId"])
                tags = normalize_tags(eni.get("TagSet"))
                result.nodes.append(
                    f.node(
                        node_id,
                        "eni",
                        name_from(tags, eni["NetworkInterfaceId"]),
                        arn=node_id,
                        state=(eni.get("Status") or "").lower(),
                        tags=tags,
                        properties=json_safe(eni),
                    )
                )
                attachment = eni.get("Attachment") or {}
                if attachment.get("InstanceId"):
                    result.edges.append(
                        f.edge(
                            node_id,
                            RelationType.ATTACHED_TO,
                            arn_for_instance(region, account_id, attachment["InstanceId"]),
                            {"device": attachment.get("DeviceIndex")},
                        )
                    )
                if eni.get("SubnetId"):
                    result.edges.append(
                        f.edge(
                            node_id,
                            RelationType.IN_SUBNET,
                            arn_for_subnet(region, account_id, eni["SubnetId"]),
                        )
                    )
                for group in eni.get("Groups", []):
                    result.edges.append(
                        f.edge(
                            node_id,
                            RelationType.SECURED_BY,
                            arn_for_security_group(region, account_id, group["GroupId"]),
                        )
                    )

        # --- EIPs (DescribeAddresses is not paginated) ---
        for addr in ec2.describe_addresses()["Addresses"]:
            alloc_id = addr.get("AllocationId") or addr.get("PublicIp", "")
            node_id = arn_for_eip(region, account_id, alloc_id)
            tags = normalize_tags(addr.get("Tags"))
            result.nodes.append(
                f.node(
                    node_id,
                    "eip",
                    name_from(tags, addr.get("PublicIp"), alloc_id),
                    arn=node_id,
                    tags=tags,
                    properties=json_safe(addr),
                )
            )
            if addr.get("NetworkInterfaceId"):
                result.edges.append(
                    f.edge(
                        node_id,
                        RelationType.ATTACHED_TO,
                        arn_for_eni(region, account_id, addr["NetworkInterfaceId"]),
                    )
                )

        # --- snapshots (owned) ---
        for page in ec2.get_paginator("describe_snapshots").paginate(OwnerIds=[account_id]):
            for snap in page["Snapshots"]:
                node_id = arn_for_snapshot(region, account_id, snap["SnapshotId"])
                tags = normalize_tags(snap.get("Tags"))
                result.nodes.append(
                    f.node(
                        node_id,
                        "snapshot",
                        name_from(tags, snap["SnapshotId"]),
                        arn=node_id,
                        state=(snap.get("State") or "").lower(),
                        tags=tags,
                        properties=json_safe(snap),
                    )
                )
                if snap.get("VolumeId") and snap["VolumeId"] != "vol-ffffffff":
                    result.edges.append(
                        f.edge(
                            node_id,
                            RelationType.SNAPSHOT_OF,
                            arn_for_volume(region, account_id, snap["VolumeId"]),
                        )
                    )

        # --- AMIs (owned) ---
        for image in ec2.describe_images(Owners=[account_id])["Images"]:
            node_id = arn_for_image(region, account_id, image["ImageId"])
            tags = normalize_tags(image.get("Tags"))
            result.nodes.append(
                f.node(
                    node_id,
                    "image",
                    name_from(tags, image.get("Name"), image["ImageId"]),
                    arn=node_id,
                    state=(image.get("State") or "").lower(),
                    tags=tags,
                    properties=json_safe(image),
                )
            )

        return result
