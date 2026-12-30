"""KMS collector.

APIs called:  ListKeys (paginator), DescribeKey (per key, guarded),
              ListAliases (paginator, key id → alias name)
Nodes:        kms-key
Edges:        none
"""

import boto3
from botocore.exceptions import ClientError

from atlas.aws.sessions import client_for
from atlas.collectors.base import (
    CollectionContext,
    CollectionResult,
    Collector,
    ResourceFactory,
    register_collector,
)
from atlas.core.schema import json_safe


@register_collector
class KmsCollector(Collector):
    service = "kms"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        kms = client_for(session, "kms")
        f = ResourceFactory("kms", account_id, region, ctx)
        result = CollectionResult()

        # --- key id → alias name map ---
        alias_by_key: dict[str, str] = {}
        for page in kms.get_paginator("list_aliases").paginate():
            for alias in page.get("Aliases", []):
                key_id = alias.get("TargetKeyId")
                alias_name = alias.get("AliasName")
                if key_id and alias_name and key_id not in alias_by_key:
                    alias_by_key[key_id] = alias_name

        # --- keys ---
        for page in kms.get_paginator("list_keys").paginate():
            for key in page.get("Keys", []):
                key_id = key.get("KeyId")
                if not key_id:
                    continue
                try:
                    meta = kms.describe_key(KeyId=key_id)["KeyMetadata"]
                except ClientError:
                    continue
                result.nodes.append(
                    f.node(
                        meta["Arn"],
                        "kms-key",
                        alias_by_key.get(key_id) or key_id,
                        arn=meta["Arn"],
                        state=(meta.get("KeyState") or "").lower(),
                        properties=json_safe(meta),
                    )
                )

        return result
