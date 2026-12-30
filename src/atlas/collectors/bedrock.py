"""Amazon Bedrock collector.

Bedrock (and Bedrock Agents) is not available in every region — each API group
is guarded independently so a region without Bedrock, or without the agent
control plane, simply contributes no nodes instead of failing the collector.

APIs called:  bedrock: ListCustomModels, ListProvisionedModelThroughputs
              bedrock-agent: ListAgents
Nodes:        bedrock-custom-model, bedrock-provisioned-throughput, bedrock-agent
Edges:        none
"""

from collections.abc import Callable
from typing import Any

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
from atlas.core.schema import arn_for, json_safe, name_from


@register_collector
class BedrockCollector(Collector):
    service = "bedrock"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        bedrock = client_for(session, "bedrock")
        f = ResourceFactory("bedrock", account_id, region, ctx)
        result = CollectionResult()

        # --- custom models ---
        try:
            for m in _paginate(bedrock.list_custom_models, "modelSummaries"):
                arn = m.get("modelArn")
                if not arn:
                    continue
                result.nodes.append(
                    f.node(
                        arn,
                        "bedrock-custom-model",
                        name_from({}, m.get("modelName"), m.get("modelId")),
                        arn=arn,
                        properties=json_safe(m),
                    )
                )
        except ClientError:
            pass

        # --- provisioned model throughputs ---
        try:
            for p in _paginate(
                bedrock.list_provisioned_model_throughputs, "provisionedModelSummaries"
            ):
                arn = p.get("provisionedModelArn")
                if not arn:
                    continue
                result.nodes.append(
                    f.node(
                        arn,
                        "bedrock-provisioned-throughput",
                        name_from({}, p.get("provisionedModelName")),
                        arn=arn,
                        properties=json_safe(p),
                    )
                )
        except ClientError:
            pass

        # --- agents (separate control-plane client, guarded on its own) ---
        try:
            agent_client = client_for(session, "bedrock-agent")
            for a in _paginate(agent_client.list_agents, "agentSummaries"):
                agent_id = a.get("agentId")
                arn = a.get("agentArn") or (
                    arn_for("bedrock", region, account_id, f"agent/{agent_id}")
                    if agent_id
                    else None
                )
                if not arn:
                    continue
                result.nodes.append(
                    f.node(
                        arn,
                        "bedrock-agent",
                        name_from({}, a.get("agentName"), agent_id),
                        arn=arn,
                        properties=json_safe(a),
                    )
                )
        except ClientError:
            pass

        return result


def _paginate(fn: Callable[..., dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """Follow Bedrock's `nextToken` pagination, collecting `key` from each page."""
    items: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        resp = fn(nextToken=token) if token else fn()
        items.extend(resp.get(key, []))
        token = resp.get("nextToken")
        if not token:
            break
    return items
