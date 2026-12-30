from datetime import UTC, datetime

from atlas.core.schema import (
    Edge,
    Node,
    RelationType,
    arn_for_instance,
    cidr_node_id,
    ip_node_id,
    json_safe,
    make_cidr_node,
    make_edge_id,
    name_from,
    normalize_tags,
)

NOW = datetime(2026, 7, 15, 12, 0, 0, tzinfo=UTC)


def test_node_round_trip() -> None:
    node = Node(
        id=arn_for_instance("us-east-1", "123456789012", "i-abc"),
        account_id="123456789012",
        region="us-east-1",
        service="ec2",
        resource_type="instance",
        name="web-1",
        arn=arn_for_instance("us-east-1", "123456789012", "i-abc"),
        state="running",
        tags={"Name": "web-1", "env": "prod"},
        properties={"InstanceId": "i-abc", "LaunchTime": NOW.isoformat()},
        collected_at=NOW,
        collection_id="run-1",
    )
    restored = Node.model_validate_json(node.model_dump_json())
    assert restored == node
    assert restored.id == "arn:aws:ec2:us-east-1:123456789012:instance/i-abc"


def test_edge_round_trip_and_id() -> None:
    edge = Edge(
        id=make_edge_id("a", RelationType.ALLOWS, "b", "ingress:tcp:80-80"),
        source_id="a",
        target_id="b",
        relation=RelationType.ALLOWS,
        properties={"direction": "ingress", "protocol": "tcp", "from_port": 80, "to_port": 80},
        collected_at=NOW,
        collection_id="run-1",
    )
    restored = Edge.model_validate_json(edge.model_dump_json())
    assert restored == edge
    assert edge.id == "a|ALLOWS|b|ingress:tcp:80-80"
    assert make_edge_id("a", RelationType.CONTAINS, "b") == "a|CONTAINS|b"


def test_json_safe_converts_datetimes_recursively() -> None:
    raw = {
        "LaunchTime": NOW,
        "Nested": {"When": NOW, "Ids": ("a", "b")},
        "List": [{"At": NOW}],
        "Bytes": b"hello",
        "Num": 3,
    }
    safe = json_safe(raw)
    assert safe["LaunchTime"] == NOW.isoformat()
    assert safe["Nested"]["When"] == NOW.isoformat()
    assert safe["Nested"]["Ids"] == ["a", "b"]
    assert safe["List"][0]["At"] == NOW.isoformat()
    assert safe["Bytes"] == "hello"
    assert safe["Num"] == 3


def test_normalize_tags_and_name() -> None:
    tags = normalize_tags([{"Key": "Name", "Value": "web"}, {"Key": "env", "Value": "prod"}])
    assert tags == {"Name": "web", "env": "prod"}
    assert normalize_tags(None) == {}
    assert name_from(tags, "fallback") == "web"
    assert name_from({}, None, "i-abc") == "i-abc"


def test_synthetic_ids() -> None:
    assert cidr_node_id("0.0.0.0/0") == "cidr:0.0.0.0/0"
    assert ip_node_id("123456789012", "10.0.0.5") == "ip:123456789012:10.0.0.5"
    internet = make_cidr_node("0.0.0.0/0", "123456789012", NOW, "run-1")
    assert internet.name == "internet"
    assert internet.service == "network"
    assert internet.resource_type == "cidr"
