from collections.abc import Iterator

import boto3
import pytest

from atlas.collectors.base import CollectionContext, CollectionResult
from atlas.core.registry import Account
from atlas.core.schema import RelationType
from tests.conftest import NOW

ACCOUNT_ID = "123456789012"  # moto's default account
REGION = "us-east-1"

ACCOUNT = Account(
    alias="acme",
    account_id=ACCOUNT_ID,
    role_arn=f"arn:aws:iam::{ACCOUNT_ID}:role/AtlasReadOnlyRole",
    regions=[REGION],
)


@pytest.fixture
def ctx() -> CollectionContext:
    return CollectionContext(account=ACCOUNT, run_id="run-1", collected_at=NOW)


@pytest.fixture
def aws(moto_aws: None) -> Iterator[boto3.Session]:
    yield boto3.Session(region_name=REGION)


def assert_edge(
    result: CollectionResult,
    source_id: str,
    relation: RelationType,
    target_id: str,
) -> None:
    matches = [
        e
        for e in result.edges
        if e.source_id == source_id and e.relation == relation and e.target_id == target_id
    ]
    assert matches, (
        f"expected edge {source_id} --{relation}--> {target_id}; "
        f"have {[(e.source_id, e.relation.value, e.target_id) for e in result.edges]}"
    )


def nodes_of_type(result: CollectionResult, resource_type: str) -> list:
    return [n for n in result.nodes if n.resource_type == resource_type]
