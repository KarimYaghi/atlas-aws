"""AWS Organizations collector (global).

Only functional from the org management account. Every call is wrapped so that
an AWSOrganizationsNotInUseException / AccessDeniedException (both ClientError)
yields an *empty* CollectionResult rather than an error — a member account that
cannot see the org simply contributes nothing.

APIs called:  ListRoots, ListAccounts, ListOrganizationalUnitsForParent,
              ListAccountsForParent, ListPolicies, ListTargetsForPolicy
Nodes:        org-account, org-unit, scp-policy
Edges:        parent→CONTAINS child (OU or account, walking the tree from each
              root — roots have no node so top-level children get no edge),
              scp-policy→ATTACHED_TO target (account/OU an SCP is attached to)
"""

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
from atlas.core.schema import RelationType, arn_for_global, json_safe, name_from


@register_collector
class OrganizationsCollector(Collector):
    service = "organizations"
    regional = False

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        orgs = client_for(session, "organizations")
        f = ResourceFactory("organizations", account_id, "global", ctx)
        result = CollectionResult()

        def account_node_id(acct_id: str) -> str:
            return arn_for_global("organizations", account_id, f"account/{acct_id}")

        def walk(parent_id: str, parent_node_id: str | None) -> None:
            """Recurse the containment tree, emitting CONTAINS edges from the
            parent node (None for roots, which have no node) to each child."""
            for page in orgs.get_paginator("list_organizational_units_for_parent").paginate(
                ParentId=parent_id
            ):
                for ou in page["OrganizationalUnits"]:
                    ou_arn = ou.get("Arn")
                    if not ou_arn:
                        continue
                    result.nodes.append(
                        f.node(
                            ou_arn,
                            "org-unit",
                            name_from({}, ou.get("Name"), ou.get("Id")),
                            arn=ou_arn,
                            properties=json_safe(ou),
                        )
                    )
                    if parent_node_id:
                        result.edges.append(f.edge(parent_node_id, RelationType.CONTAINS, ou_arn))
                    if ou.get("Id"):
                        walk(ou["Id"], ou_arn)
            for page in orgs.get_paginator("list_accounts_for_parent").paginate(ParentId=parent_id):
                for acct in page["Accounts"]:
                    if not acct.get("Id") or not parent_node_id:
                        continue
                    result.edges.append(
                        f.edge(
                            parent_node_id,
                            RelationType.CONTAINS,
                            account_node_id(acct["Id"]),
                        )
                    )

        try:
            # --- accounts (flat) → org-account nodes ---
            for page in orgs.get_paginator("list_accounts").paginate():
                for acct in page["Accounts"]:
                    node_id = account_node_id(acct["Id"]) if acct.get("Id") else acct.get("Arn")
                    if not node_id:
                        continue
                    result.nodes.append(
                        f.node(
                            node_id,
                            "org-account",
                            name_from({}, acct.get("Name"), acct.get("Id")),
                            arn=acct.get("Arn") or node_id,
                            state=(acct.get("Status") or "").lower(),
                            properties=json_safe(acct),
                        )
                    )

            # --- OU tree + containment edges (from each root) ---
            for root in orgs.list_roots().get("Roots", []):
                if root.get("Id"):
                    walk(root["Id"], None)

            # --- service control policies + attachments ---
            for page in orgs.get_paginator("list_policies").paginate(
                Filter="SERVICE_CONTROL_POLICY"
            ):
                for pol in page["Policies"]:
                    pol_arn = pol.get("Arn")
                    if not pol_arn:
                        continue
                    result.nodes.append(
                        f.node(
                            pol_arn,
                            "scp-policy",
                            name_from({}, pol.get("Name"), pol.get("Id")),
                            arn=pol_arn,
                            properties=json_safe(pol),
                        )
                    )
                    if not pol.get("Id"):
                        continue
                    for tpage in orgs.get_paginator("list_targets_for_policy").paginate(
                        PolicyId=pol["Id"]
                    ):
                        for tgt in tpage["Targets"]:
                            target_id = _target_node_id(tgt, account_node_id)
                            if target_id:
                                result.edges.append(
                                    f.edge(pol_arn, RelationType.ATTACHED_TO, target_id)
                                )
        except ClientError:
            # Not the management account (or org not in use / access denied):
            # return whatever we managed to gather, never an error.
            return result

        return result


def _target_node_id(tgt: dict[str, Any], account_node_id: Any) -> str | None:
    """Map an SCP target to the node id it should join to. Account targets are
    rebuilt via arn_for_global so they match the org-account nodes; OU/root
    targets carry their own Arn (an OU's matches its org-unit node)."""
    if tgt.get("Type") == "ACCOUNT" and tgt.get("TargetId"):
        target: str = account_node_id(tgt["TargetId"])
        return target
    return tgt.get("Arn")
