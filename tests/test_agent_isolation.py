"""S3 — the agent never gets a write tool (Phase 5 acceptance #1).

This test exists to fail loudly when a future refactor gets clever. If either
assertion trips, someone has connected the LLM to the write path: stop.
"""

from __future__ import annotations

import subprocess
import sys

from atlas.ai.tools import TOOL_SCHEMAS

# The explicit read-only allowlist. Adding a tool here is a deliberate,
# reviewed act — the diff to this list IS the review trigger.
READ_ONLY_AGENT_TOOLS = frozenset(
    {
        "search_resources",
        "get_resource_detail",
        "get_graph_summary",
        "check_reachability",
        "get_exposure",
        "find_pattern",
        "get_pricing",
        "diff_collections",
        # Phase 6, reviewed against S3: diff/tag-compliance read the stored
        # graph; get_timeline calls cloudtrail:LookupEvents — read-only on
        # AWS, cached-first, via the READ role only
        "get_timeline",
        "get_tag_compliance",
    }
)


def test_every_agent_tool_is_on_the_readonly_allowlist() -> None:
    registered = {schema["name"] for schema in TOOL_SCHEMAS}
    unexpected = registered - READ_ONLY_AGENT_TOOLS
    assert not unexpected, (
        f"agent registry gained tool(s) not on the read-only allowlist: "
        f"{sorted(unexpected)} — if this is intentional, it must be reviewed "
        f"against Phase 5 safety rule S3 before this list is amended"
    )
    # no enablement-shaped name may ever appear, even if someone edits the list
    for name in registered:
        assert "enable" not in name and "apply" not in name and "plan" not in name


def test_agent_import_does_not_import_the_executor() -> None:
    """Run in a FRESH interpreter — this session's imports must not mask a
    transitive import creeping in."""
    code = (
        "import sys; "
        "import atlas.ai.agent, atlas.ai.tools, atlas.ai.chat; "
        "bad = [m for m in sys.modules if m == 'atlas.enablement.executor']; "
        "sys.exit(1 if bad else 0)"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, (
        "importing the agent modules pulled in atlas.enablement.executor — "
        f"S3 violation. stderr: {proc.stderr}"
    )
