"""The saved queries this fake tenant has, keyed by ID. A real Nexthink admin creates saved queries like these in their tenant;
nexthink-mcp's examples/simulator_catalog.json lists them, and tests/test_contract_with_mcp.py fails if the two drift.

`$name` in a definition is replaced by the request parameter of that name (a simulator convention: how a real tenant
declares parameters is unverified).
"""
from __future__ import annotations

SAVED_QUERIES: dict[str, str] = {
    '#ciroos_devices': (
        'devices\n'
        '| list uid, name, last_logged_on_user.uid, last_logged_on_user.name, site.uid, site.name, operating_system.name, operating_system.version, hardware.manufacturer, hardware.model, network.type, network.ip_subnet, last_seen\n'
        '| sort name asc'
    ),
    '#ciroos_device_counts_by_site': (
        'devices\n'
        '| summarize devices = count() by site.name\n'
        '| sort devices desc'
    ),
    '#ciroos_app_installs': (
        'installations\n'
        '| summarize devices = count() by application.name, application.publisher, application.version\n'
        '| sort devices desc'
    ),
    '#ciroos_crashes': (
        'execution.crashes\n'
        '| during past 30d\n'
        '| list time, device.uid, device.name, user.uid, user.name, site.uid, site.name, network.type, operating_system.version, application.name, application.version, crash.type\n'
        '| sort time desc'
    ),
    '#ciroos_boots': (
        'device_performance.boots\n'
        '| during past 30d\n'
        '| list time, device.uid, device.name, user.uid, user.name, site.uid, site.name, network.type, operating_system.version, boot.duration_s\n'
        '| sort time desc'
    ),
    '#ciroos_device_apps': (
        'installations\n'
        '| where device.uid == $device_id\n'
        '| list application.name, application.publisher, application.version, installed_at\n'
        '| sort application.name asc'
    ),
}
