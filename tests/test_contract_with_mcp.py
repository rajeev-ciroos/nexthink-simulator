"""Contract tests: the REAL nexthink-mcp tools running against this simulator in-process (no network).

They prove the MCP and the simulator agree with each other and that each scenario's root cause is findable through the
tools. They do NOT prove either matches real Nexthink: see the assumptions list in the nexthink-mcp README.
Skipped when nexthink-mcp is not installed (`pip install -e ../nexthink-mcp`).
"""
import asyncio
import json

import httpx
import pytest

pytest.importorskip("nexthink_mcp")

from mcp.server.fastmcp.exceptions import ToolError  # noqa: E402
from nexthink_mcp.client import NexthinkClient  # noqa: E402
from nexthink_mcp.config import Settings as McpSettings  # noqa: E402
from nexthink_mcp.server import build_server  # noqa: E402
from nexthink_mcp.tools.context import AppContext  # noqa: E402

from nexthink_simulator.app import create_app  # noqa: E402
from tests.conftest import CLIENT_ID, CLIENT_SECRET, make_settings  # noqa: E402


async def _instant(_):
    return None


def mcp_for(datasets, scenario="healthy_baseline", secret=CLIENT_SECRET, query_ids=None, **sim_kw):
    app = create_app(make_settings(scenario=scenario, **sim_kw), datasets[scenario])
    settings = McpSettings(base_url="http://sim", client_id=CLIENT_ID, client_secret=secret, query_ids=query_ids or {})
    client = NexthinkClient(settings, transport=httpx.ASGITransport(app=app), sleep=_instant, poll_interval_s=0)
    return build_server(settings, ctx=AppContext(settings, client))


def call(mcp, name, args=None):
    async def go():
        content = await mcp.call_tool(name, args or {})
        if isinstance(content, tuple):
            content = content[0]
        return json.loads(content[0].text)

    return asyncio.run(go())


def test_the_simulators_saved_queries_are_the_ones_the_mcp_defines():
    from nexthink_mcp.client import SAVED_QUERIES

    from nexthink_simulator.saved_queries import SAVED_QUERIES as SIM

    assert SIM == {q.default_id: q.nql for q in SAVED_QUERIES.values()}


def test_check_connection_and_bad_secret(datasets):
    out = call(mcp_for(datasets), "check_connection")
    assert out["status"] == "ok" and out["sitesReturned"] == 8
    out = call(mcp_for(datasets, secret="wrong"), "check_connection")
    assert out["status"] == "error" and "invalid_client" in out["error"]


def test_ids_are_consistent_across_tools(datasets):
    mcp = mcp_for(datasets)
    devices = call(mcp, "list_devices", {"site": "Chicago", "limit": 5})
    d = devices["devices"][0]
    got = call(mcp, "get_device", {"device_id": d["deviceId"]})
    assert got["device"] == d
    assert got["device"]["siteId"] == d["siteId"] and got["device"]["userId"] == d["userId"]
    ds = datasets["healthy_baseline"]
    assert {x["deviceId"] for x in devices["devices"]} <= {x.uid for x in ds.devices}


def test_limits_and_truncation_through_the_real_stack(datasets):
    mcp = mcp_for(datasets)
    out = call(mcp, "list_devices", {"limit": 200})
    assert out["count"] == 200 and out["truncated"] is True
    out = call(mcp, "run_saved_query", {"query_id": "#ciroos_device_counts_by_site", "max_rows": 500})
    assert out["rowCount"] == 8 and out["truncated"] is False
    out = call(mcp, "run_saved_query", {"query_id": "#ciroos_device_counts_by_site", "max_rows": 3})
    assert out["rowCount"] == 3 and out["truncated"] is True
    out = call(mcp, "summarize_experience", {"days": 14, "max_rows": 100})
    assert out["truncated"] is True and out["truncatedSources"] == ["crashes", "boots"]
    out = call(mcp, "summarize_experience", {"days": 14})
    assert out["truncated"] is False and out["totals"]["boots"] == len(datasets["healthy_baseline"].boots)


def test_unknown_saved_query_is_a_clear_tool_error_and_names_the_call(datasets):
    with pytest.raises(ToolError, match="execute #nope.*no saved query"):
        call(mcp_for(datasets), "run_saved_query", {"query_id": "#nope"})
    out = call(mcp_for(datasets, query_ids={"device_counts_by_site": "#renamed"}), "check_connection")
    assert out["status"] == "error" and "QUERY_NOT_FOUND" in out["error"] and "execute #renamed" in out["error"]


def test_device_applications_through_the_parameterised_saved_query(datasets):
    ds = datasets["healthy_baseline"]
    mcp = mcp_for(datasets, query_ids={"device_apps": "#ciroos_device_apps"})
    device_id = call(mcp, "list_devices", {"limit": 1})["devices"][0]["deviceId"]
    got = call(mcp, "get_device", {"device_id": device_id})
    apps = got["installedApplications"]
    assert apps["available"] and apps["count"] == len(ds.installs[device_id])
    assert call(mcp_for(datasets), "get_device", {"device_id": device_id})["installedApplications"]["available"] is False


def test_app_rollout_is_findable(datasets):
    mcp = mcp_for(datasets, "app_rollout_crashes")
    gt = datasets["app_rollout_crashes"].scenario.ground_truth()
    out = call(mcp, "summarize_experience", {"group_by": "application_version", "days": 7})
    assert out["highlights"]["mostCrashes"] == f"{gt['application']} {gt['badVersion']}"
    assert out["highlights"]["highestCrashRate"] == f"{gt['application']} {gt['badVersion']}"
    crashes = call(mcp, "get_app_crashes", {"application": "zoom", "days": 7})
    top = crashes["byVersion"][0]
    assert top["appVersion"] == gt["badVersion"] and top["devicesInstalled"] == gt["devicesOnBadVersion"]
    bad = call(mcp, "get_app_crashes", {"application": "zoom", "version": gt["badVersion"], "days": 7})
    assert all(o["osVersion"].startswith("10.0.") for o in bad["byOsVersion"])  # the bug is Windows-only
    crashing = call(mcp, "get_device", {"device_id": crashes["devices"][0]["deviceId"]})
    assert crashing["crashesLast14Days"]["items"][0]["application"] == gt["application"]


def test_wifi_degradation_is_findable(datasets):
    mcp = mcp_for(datasets, "site_wifi_degradation")
    gt = datasets["site_wifi_degradation"].scenario.ground_truth()
    by_site = call(mcp, "summarize_experience", {"group_by": "site", "days": 1})
    assert by_site["highlights"]["mostCrashes"] == gt["site"]
    by_net = call(mcp, "summarize_experience", {"group_by": "network_type", "site": gt["site"], "days": 1})
    wifi, wired = by_net["groups"][0], [g for g in by_net["groups"] if g["group"] == "ethernet"][0]
    assert wifi["group"] == "wifi" and wifi["crashes"] > 5 * max(wired["crashes"], 1)
    assert wifi["boots"]["avgSeconds"] > 1.4 * wired["boots"]["avgSeconds"]


def test_slow_boot_after_windows_update_is_findable(datasets):
    mcp = mcp_for(datasets, "windows_update_slow_boot")
    gt = datasets["windows_update_slow_boot"].scenario.ground_truth()
    out = call(mcp, "summarize_experience", {"group_by": "os_version", "days": 7})
    assert out["highlights"]["slowestBoots"] == gt["osVersion"]
    slow = {g["group"]: g["boots"]["avgSeconds"] for g in out["groups"] if g["boots"]}
    assert slow[gt["osVersion"]] > 2 * slow["10.0.22631.4602"]
    apps = call(mcp, "list_applications", {"name_contains": "teams"})
    assert apps["applications"][0]["application"] == "Microsoft Teams"


def test_healthy_baseline_has_no_standout_site(datasets):
    out = call(mcp_for(datasets), "summarize_experience", {"group_by": "site", "days": 14})
    rates = [g["crashesPer100Devices"] for g in out["groups"] if g["crashesPer100Devices"] is not None]
    assert max(rates) < 3 * (sum(rates) / len(rates)) + 5
