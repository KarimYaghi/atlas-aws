"""Synthetic demo-environment seed (operator-requested).

`atlas seed-demo` builds a rich, multi-VPC, multi-region graph directly in the
database — no AWS account, no cost — so the topology and inventory can be
exercised against a complex environment. Not collected from AWS; every node is
fabricated but shaped exactly like a real collection (same ids, services,
resource_types, edges), so every view renders it identically to a real account.
"""

from atlas.seed.demo import DEMO_ALIAS, build_demo

__all__ = ["DEMO_ALIAS", "build_demo"]
