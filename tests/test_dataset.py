from collections import Counter, defaultdict
from statistics import mean

from nexthink_simulator.dataset import Dataset
from nexthink_simulator.scenarios import SCENARIO_NAMES
from tests.conftest import ANCHOR


def test_same_seed_same_data():
    a, b = Dataset(7, ANCHOR, "app_rollout_crashes"), Dataset(7, ANCHOR, "app_rollout_crashes")
    assert a.crashes == b.crashes and a.boots == b.boots
    assert Dataset(8, ANCHOR, "healthy_baseline").devices[0].uid != a.devices[0].uid


def test_size_and_ids_are_stable_across_scenarios(datasets):
    ids = {s: ([d.uid for d in ds.devices], [u.uid for u in ds.users], [x.uid for x in ds.sites]) for s, ds in datasets.items()}
    assert len(set(map(repr, ids.values()))) == 1
    assert len(datasets["healthy_baseline"].devices) == 300


def test_all_tables_reference_the_same_entities(datasets):
    for ds in datasets.values():
        dev = {d["uid"]: d for d in ds.tables["devices"].rows}
        users = {u["uid"] for u in ds.tables["users"].rows}
        sites = {s["uid"]: s["name"] for s in ds.tables["sites"].rows}
        for table in ("execution.crashes", "device_performance.boots"):
            for r in ds.tables[table].rows:
                d = dev[r["device.uid"]]
                assert r["device.name"] == d["name"] and r["user.uid"] == d["last_logged_on_user.uid"]
                assert r["site.uid"] == d["site.uid"] and sites[r["site.uid"]] == r["site.name"]
                assert r["time"] <= d["last_seen"] and r["time"] <= "2026-11-17T12:00:00Z"
        assert {d["last_logged_on_user.uid"] for d in dev.values()} <= users
        for i in ds.tables["installations"].rows:
            assert dev[i["device.uid"]]["name"] == i["device.name"]


def test_subnets_belong_to_the_devices_site(datasets):
    ds = datasets["healthy_baseline"]
    subnets = {s["uid"]: s["subnets"] for s in ds.tables["sites"].rows}
    assert all(d["network.ip_subnet"] in subnets[d["site.uid"]] for d in ds.tables["devices"].rows)


def test_baseline_events_are_shared_across_scenarios(datasets):
    base = {(c["time"], c["device.uid"], c["application.name"]) for c in datasets["healthy_baseline"].crashes}
    for name in ("app_rollout_crashes", "site_wifi_degradation"):
        assert base <= {(c["time"], c["device.uid"], c["application.name"]) for c in datasets[name].crashes}
    assert [b["time"] for b in datasets["healthy_baseline"].boots] == [b["time"] for b in datasets["windows_update_slow_boot"].boots]


def test_healthy_baseline_is_quiet(datasets):
    ds = datasets["healthy_baseline"]
    assert len(ds.crashes) < 250
    assert 30 < mean(b["boot.duration_s"] for b in ds.boots) < 55


def test_app_rollout_signal(datasets):
    ds, gt = datasets["app_rollout_crashes"], datasets["app_rollout_crashes"].scenario.ground_truth()
    by_version = Counter((c["application.name"], c["application.version"]) for c in ds.crashes)
    top = by_version.most_common(1)[0][0]
    assert top == (gt["application"], gt["badVersion"])
    installs = [i for i in ds.tables["installations"].rows if i["application.version"] == gt["badVersion"]]
    assert len(installs) == gt["devicesOnBadVersion"]
    # a crash on the bad version never precedes that device's install of it
    installed = {i["device.uid"]: i["installed_at"] for i in installs}
    for c in ds.crashes:
        if c["application.version"] == gt["badVersion"]:
            assert c["time"] >= installed[c["device.uid"]]


def test_wifi_signal(datasets):
    ds = datasets["site_wifi_degradation"]
    gt = ds.scenario.ground_truth()
    by = Counter((c["site.name"], c["network.type"]) for c in ds.crashes if c["time"] >= gt["onset"])
    assert by.most_common(1)[0][0] == (gt["site"], "wifi")
    assert by[(gt["site"], "wifi")] > 5 * max(v for k, v in by.items() if k != (gt["site"], "wifi"))


def test_update_signal(datasets):
    ds, gt = datasets["windows_update_slow_boot"], datasets["windows_update_slow_boot"].scenario.ground_truth()
    by = defaultdict(list)
    for b in ds.boots:
        by[b["operating_system.version"]].append(b["boot.duration_s"])
    assert mean(by[gt["osVersion"]]) > 2 * mean(by["10.0.22631.4602"])
    now = [d for d in ds.tables["devices"].rows if d["operating_system.version"] == gt["osVersion"]]
    assert len(now) == gt["devicesUpdated"]
