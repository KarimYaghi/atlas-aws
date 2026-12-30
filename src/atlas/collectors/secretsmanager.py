"""Secrets Manager collector.

APIs called:  ListSecrets (paginator)
Nodes:        secret
Edges:        secret→ENCRYPTED_BY kms key (only when KmsKeyId is an ARN)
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
from atlas.core.schema import RelationType, json_safe


@register_collector
class SecretsManagerCollector(Collector):
    service = "secretsmanager"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        sm = client_for(session, "secretsmanager")
        f = ResourceFactory("secretsmanager", account_id, region, ctx)
        result = CollectionResult()

        for page in sm.get_paginator("list_secrets").paginate():
            for secret in page.get("SecretList", []):
                secret_arn = secret["ARN"]
                result.nodes.append(
                    f.node(
                        secret_arn,
                        "secret",
                        secret.get("Name") or secret_arn,
                        arn=secret_arn,
                        properties=json_safe(secret),
                    )
                )
                kms_key_id = secret.get("KmsKeyId")
                if kms_key_id and kms_key_id.startswith("arn:"):
                    result.edges.append(f.edge(secret_arn, RelationType.ENCRYPTED_BY, kms_key_id))

        return result
