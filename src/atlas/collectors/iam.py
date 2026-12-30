"""IAM collector (global).

APIs called:  ListRoles, ListInstanceProfiles, ListUsers, ListGroups,
              GetGroup, ListGroupsForUser, ListAttached{Role,User,Group}Policies,
              List{Role,User,Group}Policies + Get{Role,User,Group}Policy (inline),
              ListPolicies(Scope=Local) + GetPolicyVersion
Nodes:        role, instance-profile, iam-user, iam-group, iam-policy
Edges:        instance-profile→CONTAINS role, iam-user→MEMBER_OF iam-group,
              iam-policy→ATTACHED_TO {role,iam-user,iam-group}

Full-collection note (operator-requested): unlike Phase 1, principals now carry
their effective Allow *resource patterns* in properties (`access_patterns` +
`wildcard_access`). The post-collection policy-access pass
(analysis/policy_access.py) turns those into `CAN_ACCESS` edges to the concrete
resource nodes they match — "which user/role can reach which server". Full
policy documents are still not stored on the nodes; only the extracted
Effect=Allow resource strings are kept.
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
from atlas.core.schema import RelationType, json_safe, name_from, normalize_tags


def _as_list(value: Any) -> list[Any]:
    """AWS policy fields are string-or-list; normalize to a list."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _allow_resources(document: Any) -> list[str]:
    """Extract Effect=Allow Resource strings from a policy document."""
    out: list[str] = []
    if not isinstance(document, dict):
        return out
    for stmt in _as_list(document.get("Statement")):
        if not isinstance(stmt, dict) or stmt.get("Effect") != "Allow":
            continue
        for res in _as_list(stmt.get("Resource")):
            if isinstance(res, str):
                out.append(res)
    return out


@register_collector
class IamCollector(Collector):
    service = "iam"
    regional = False

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        iam = client_for(session, "iam")
        f = ResourceFactory("iam", account_id, "global", ctx)
        result = CollectionResult()

        # Managed (customer + AWS) policy documents, fetched lazily and cached so
        # a policy attached to many principals is only downloaded once.
        managed_doc_cache: dict[str, list[str]] = {}

        def managed_allow_patterns(policy_arn: str) -> list[str]:
            if policy_arn in managed_doc_cache:
                return managed_doc_cache[policy_arn]
            patterns: list[str] = []
            try:
                meta = iam.get_policy(PolicyArn=policy_arn)["Policy"]
                ver = iam.get_policy_version(
                    PolicyArn=policy_arn, VersionId=meta["DefaultVersionId"]
                )
                patterns = _allow_resources(ver["PolicyVersion"]["Document"])
            except ClientError:
                patterns = []
            managed_doc_cache[policy_arn] = patterns
            return patterns

        def principal_patterns(
            *,
            list_attached: Any,
            list_inline: Any,
            get_inline: Any,
            name_key: str,
            name: str,
        ) -> tuple[list[str], list[dict[str, str]]]:
            """Effective Allow resource patterns for one principal, plus its
            attached-policy list (for the ATTACHED_TO edges)."""
            patterns: list[str] = []
            attached_list: list[dict[str, str]] = []
            try:
                for page in list_attached.paginate(**{name_key: name}):
                    for pol in page.get("AttachedPolicies", []):
                        attached_list.append(
                            {"PolicyName": pol.get("PolicyName", ""), "PolicyArn": pol["PolicyArn"]}
                        )
                        patterns.extend(managed_allow_patterns(pol["PolicyArn"]))
            except ClientError:
                pass
            try:
                for page in list_inline.paginate(**{name_key: name}):
                    for pname in page.get("PolicyNames", []):
                        try:
                            doc = get_inline(**{name_key: name, "PolicyName": pname})[
                                "PolicyDocument"
                            ]
                            patterns.extend(_allow_resources(doc))
                        except ClientError:
                            continue
            except ClientError:
                pass
            return patterns, attached_list

        def emit_principal(
            node_id: str,
            resource_type: str,
            display: str,
            raw: dict[str, Any],
            tags: dict[str, str],
            patterns: list[str],
            attached: list[dict[str, str]],
        ) -> None:
            deduped = sorted(set(patterns))
            props = json_safe(raw)
            props.pop("AssumeRolePolicyDocument", None)  # least data
            props["AttachedPolicies"] = attached  # names/ARNs only, not documents
            props["access_patterns"] = [p for p in deduped if p != "*"]
            props["wildcard_access"] = "*" in deduped
            result.nodes.append(
                f.node(node_id, resource_type, display, arn=node_id, tags=tags, properties=props)
            )

        # --- roles ---------------------------------------------------------
        for page in iam.get_paginator("list_roles").paginate():
            for role in page["Roles"]:
                tags = normalize_tags(role.get("Tags"))
                patterns, attached = principal_patterns(
                    list_attached=iam.get_paginator("list_attached_role_policies"),
                    list_inline=iam.get_paginator("list_role_policies"),
                    get_inline=iam.get_role_policy,
                    name_key="RoleName",
                    name=role["RoleName"],
                )
                emit_principal(
                    role["Arn"],
                    "role",
                    name_from(tags, role.get("RoleName")),
                    role,
                    tags,
                    patterns,
                    attached,
                )
                for pol in attached:
                    result.edges.append(
                        f.edge(pol["PolicyArn"], RelationType.ATTACHED_TO, role["Arn"])
                    )

        # --- instance profiles ---------------------------------------------
        for page in iam.get_paginator("list_instance_profiles").paginate():
            for profile in page["InstanceProfiles"]:
                props = json_safe(profile)
                for contained_role in props.get("Roles", []):
                    contained_role.pop("AssumeRolePolicyDocument", None)
                tags = normalize_tags(profile.get("Tags"))
                result.nodes.append(
                    f.node(
                        profile["Arn"],
                        "instance-profile",
                        name_from(tags, profile.get("InstanceProfileName")),
                        arn=profile["Arn"],
                        tags=tags,
                        properties=props,
                    )
                )
                for role in profile.get("Roles", []):
                    result.edges.append(f.edge(profile["Arn"], RelationType.CONTAINS, role["Arn"]))

        # --- groups (collect first so users can inherit their patterns) ----
        group_patterns: dict[str, list[str]] = {}
        for page in iam.get_paginator("list_groups").paginate():
            for group in page["Groups"]:
                patterns, attached = principal_patterns(
                    list_attached=iam.get_paginator("list_attached_group_policies"),
                    list_inline=iam.get_paginator("list_group_policies"),
                    get_inline=iam.get_group_policy,
                    name_key="GroupName",
                    name=group["GroupName"],
                )
                group_patterns[group["GroupName"]] = patterns
                props = json_safe(group)
                props["AttachedPolicies"] = attached
                props["access_patterns"] = [p for p in sorted(set(patterns)) if p != "*"]
                props["wildcard_access"] = "*" in patterns
                result.nodes.append(
                    f.node(
                        group["Arn"],
                        "iam-group",
                        group["GroupName"],
                        arn=group["Arn"],
                        properties=props,
                    )
                )
                for pol in attached:
                    result.edges.append(
                        f.edge(pol["PolicyArn"], RelationType.ATTACHED_TO, group["Arn"])
                    )

        # --- users ---------------------------------------------------------
        for page in iam.get_paginator("list_users").paginate():
            for user in page["Users"]:
                tags = normalize_tags(user.get("Tags"))
                patterns, attached = principal_patterns(
                    list_attached=iam.get_paginator("list_attached_user_policies"),
                    list_inline=iam.get_paginator("list_user_policies"),
                    get_inline=iam.get_user_policy,
                    name_key="UserName",
                    name=user["UserName"],
                )
                # inherit the policies of every group the user belongs to
                try:
                    for gpage in iam.get_paginator("list_groups_for_user").paginate(
                        UserName=user["UserName"]
                    ):
                        for group in gpage.get("Groups", []):
                            patterns.extend(group_patterns.get(group["GroupName"], []))
                            result.edges.append(
                                f.edge(user["Arn"], RelationType.MEMBER_OF, group["Arn"])
                            )
                except ClientError:
                    pass
                emit_principal(
                    user["Arn"],
                    "iam-user",
                    name_from(tags, user.get("UserName")),
                    user,
                    tags,
                    patterns,
                    attached,
                )
                for pol in attached:
                    result.edges.append(
                        f.edge(pol["PolicyArn"], RelationType.ATTACHED_TO, user["Arn"])
                    )

        # --- customer-managed policy nodes ---------------------------------
        for page in iam.get_paginator("list_policies").paginate(Scope="Local"):
            for pol in page["Policies"]:
                result.nodes.append(
                    f.node(
                        pol["Arn"],
                        "iam-policy",
                        pol.get("PolicyName", pol["Arn"]),
                        arn=pol["Arn"],
                        properties=json_safe(pol),
                    )
                )

        return result
