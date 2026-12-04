"""Contract tests: the REAL nexthink-mcp tools running against this simulator in-process (no network).

They prove the MCP and the simulator agree with each other and that each scenario's root cause is findable through the
tools. They do NOT prove either matches real Nexthink: see the assumptions list in the nexthink-mcp README.
Skipped when nexthink-mcp is not installed (`pip install -e ../nexthink-mcp`). The MCP's example catalog
(`examples/simulator_catalog.json`) is the contract: every query in it must exist here and return the fields it declares.
"""
import asyncio
import json

import httpx
import pytest

pytest.importorskip("nexthink_mcp")

import re  # noqa: E402
from collections import Counter  # noqa: E402
from pathlib import Path  # noqa: E402

import nexthink_mcp  # noqa: E402
from mcp.server.fastmcp.exceptions import ToolError  # noqa: E402
from nexthink_mcp.catalog import load_catalog  # noqa: E402
from nexthink_mcp.client import NexthinkClient  # noqa: E402
from nexthink_mcp.config import Settings as McpSettings  # noqa: E402
from nexthink_mcp.server import build_server  # noqa: E402
from nexthink_mcp.tools.context import AppContext  # noqa: E402

from nexthink_simulator.app import create_app  # noqa: E402
from nexthink_simulator.saved_queries import SAVED_QUERIES  # noqa: E402
from tests.conftest import CLIENT_ID, CLIENT_SECRET, make_settings  # noqa: E402

CATALOG = Path(nexthink_mcp.__file__).resolve().parents[2] / "examples" / "simulator_catalog.json"
if not CATALOG.exists():  # nexthink-mcp installed as a wheel, not from a checkout
    pytest.skip("nexthink-mcp examples/simulator_catalog.json not found (install it with pip install -e)", allow_module_level=True)


async def _instant(_):
    return None


def mcp_for(datasets, scenario="healthy_baseline", secret=CLIENT_SECRET):
    app = create_app(make_settings(scenario=scenario), datasets[scenario])
    settings = McpSettings(base_url="http://sim", client_id=CLIENT_ID, client_secret=secret, query_catalog=str(CATALOG))
    client = NexthinkClient(settings, transport=httpx.ASGITransport(app=app), sleep=_instant, poll_interval_s=0)
    return build_server(settings, ctx=AppContext(settings, client, load_catalog(settings.query_catalog)))


def call(mcp, name, args=None):
    async def go():
        content = await mcp.call_tool(name, args or {})
        if isinstance(content, tuple):
            content = content[0]
        return json.loads(content[0].text)

    return asyncio.run(go())


def run(mcp, query_id, **params):
    return call(mcp, "run_saved_query", {"query_id": query_id, "max_rows": 1000, **({"parameters": params} if params else {})})


def test_every_catalog_query_exists_in_the_simulator_with_matching_parameters():
    catalog = load_catalog(str(CATALOG))
    for q in catalog.queries.values():
        assert q.id in SAVED_QUERIES, f"{q.id} is in the MCP example catalog but not in the simulator"
        assert set(re.findall(r"\$(\w+)", SAVED_QUERIES[q.id])) == {p.name for p in q.parameters}


def test_check_connection_and_bad_secret(datasets):
    out = call(mcp_for(datasets), "check_connection")
    assert out["status"] == "ok"
    out = call(mcp_for(datasets, secret="wrong"), "check_connection")
    assert out["status"] == "error" and "invalid_client" in out["error"]


def test_every_catalog_query_returns_exactly_its_declared_fields(datasets):
    mcp = mcp_for(datasets)
    devices = run(mcp, "#ciroos_devices")
    assert devices["rowCount"] == 300
    for q in load_catalog(str(CATALOG)).queries.values():
        params = {p.name: devices["rows"][0]["uid"] for p in q.parameters}
        out = run(mcp, q.id, **params)
        assert out["rows"], q.id
        assert set(out["rows"][0]) == set(q.fields), q.id


def test_personal_data_never_reaches_the_agent(datasets):
    mcp = mcp_for(datasets)
    for q in ("#ciroos_devices", "#ciroos_crashes"):
        for row in run(mcp, q)["rows"]:
            assert not any("user" in k for k in row), (q, sorted(row))


def test_unknown_saved_query_is_a_clear_tool_error(datasets):
    with pytest.raises(ToolError, match="#nope"):
        call(mcp_for(datasets), "run_saved_query", {"query_id": "#nope"})


def test_device_applications_through_the_parameterised_saved_query(datasets):
    mcp = mcp_for(datasets)
    uid = run(mcp, "#ciroos_devices")["rows"][0]["uid"]
    apps = run(mcp, "#ciroos_device_apps", device_id=uid)
    assert apps["rowCount"] == len(datasets["healthy_baseline"].installs[uid])


def test_app_rollout_is_findable(datasets):
    mcp = mcp_for(datasets, "app_rollout_crashes")
    gt = datasets["app_rollout_crashes"].scenario.ground_truth()
    crashes = run(mcp, "#ciroos_crashes")["rows"]
    top = Counter((r["application.name"], r["application.version"]) for r in crashes).most_common(1)[0][0]
    assert top == (gt["application"], gt["badVersion"])
    installs = run(mcp, "#ciroos_app_installs")["rows"]
    bad = next(r for r in installs if (r["application.name"], r["application.version"]) == top)
    assert bad["devices"] >= gt["devicesOnBadVersion"]


def test_wifi_degradation_is_findable(datasets):
    mcp = mcp_for(datasets, "site_wifi_degradation")
    gt = datasets["site_wifi_degradation"].scenario.ground_truth()
    crashes = run(mcp, "#ciroos_crashes")["rows"]
    assert Counter(r["site.name"] for r in crashes).most_common(1)[0][0] == gt["site"]
    assert Counter(r["network.type"] for r in crashes if r["site.name"] == gt["site"]).most_common(1)[0][0] == "wifi"
