"""OpenSearch collector.

APIs called:  ListDomainNames, DescribeDomains
Nodes:        opensearch-domain
Edges:        domain→IN_SUBNET and domain→SECURED_BY from VPCOptions
              (SubnetIds / SecurityGroupIds) when the domain is VPC-attached

Note: the boto3 client key is ``opensearch``; the ATLAS service key is ``es``
so node ids/service stay aligned with the AWS ARN namespace.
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
from atlas.core.schema import (
    RelationType,
    arn_for_security_group,
    arn_for_subnet,
    json_safe,
    name_from,
)

# DescribeDomains accepts at most 5 domain names per call.
_DESCRIBE_BATCH = 5


@register_collector
class OpenSearchCollector(Collector):
    service = "es"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        opensearch = client_for(session, "opensearch")
        f = ResourceFactory("es", account_id, region, ctx)
        result = CollectionResult()

        domain_names = [
            d["DomainName"]
            for d in opensearch.list_domain_names().get("DomainNames", [])
            if d.get("DomainName")
        ]

        for start in range(0, len(domain_names), _DESCRIBE_BATCH):
            batch = domain_names[start : start + _DESCRIBE_BATCH]
            try:
                described = opensearch.describe_domains(DomainNames=batch)
            except ClientError:
                continue
            for domain in described.get("DomainStatusList", []):
                domain_arn = domain["ARN"]
                result.nodes.append(
                    f.node(
                        domain_arn,
                        "opensearch-domain",
                        name_from({}, domain.get("DomainName")),
                        arn=domain_arn,
                        properties=json_safe(domain),
                    )
                )
                vpc_options = domain.get("VPCOptions") or {}
                for subnet_id in vpc_options.get("SubnetIds", []):
                    result.edges.append(
                        f.edge(
                            domain_arn,
                            RelationType.IN_SUBNET,
                            arn_for_subnet(region, account_id, subnet_id),
                        )
                    )
                for sg_id in vpc_options.get("SecurityGroupIds", []):
                    result.edges.append(
                        f.edge(
                            domain_arn,
                            RelationType.SECURED_BY,
                            arn_for_security_group(region, account_id, sg_id),
                        )
                    )

        return result
