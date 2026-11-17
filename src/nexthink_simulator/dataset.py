"""ONE seeded canonical dataset: devices, users, sites/subnets, app installs, crash and boot events.

Every NQL table is a view over the same objects, so a device uid, user uid, site uid or timestamp means the same thing
in every table and every endpoint. The scenario only overlays versions, extra crashes and boot slowdowns."""
from __future__ import annotations

import random
import uuid
from datetime import datetime, timedelta

from .model import (
    APPS, HISTORY_DAYS, SITE_SPECS, Device, Install, Site, User, iso, local_time,
)
from .nql import Table
from .scenarios import Scenario, make_scenario

FIRST = ["Ava", "Liam", "Noah", "Emma", "Olivia", "Mia", "Ethan", "Lucas", "Sofia", "Amir", "Priya", "Wei", "Chen", "Ines",
         "Mateo", "Hana", "Yusuf", "Zoe", "Omar", "Nina", "Ravi", "Elena", "Jonas", "Maya", "Tariq", "Lena", "Diego", "Aiko",
         "Kofi", "Greta"]
LAST = ["Nguyen", "Patel", "Garcia", "Kim", "Singh", "Muller", "Rossi", "Silva", "Cohen", "Okafor", "Ivanov", "Haddad", "Lopez",
        "Tanaka", "Dubois", "Khan", "Novak", "Larsen", "Reyes", "Chopra", "Brown", "Evans", "Fischer", "Costa", "Ali", "Berg",
        "Moreau", "Sato", "Walsh", "Young"]
DEPARTMENTS = ["Engineering", "Sales", "Finance", "Support", "Marketing", "HR", "Operations", "Legal"]
WIN_MODELS = [("Dell", "Latitude 7440"), ("Lenovo", "ThinkPad T14 Gen 4"), ("HP", "EliteBook 840 G10")]
CRASH_TYPES = ["access_violation", "unhandled_exception", "not_responding"]
SHARED_DEVICES = 10  # loaner devices reuse an existing user
BASELINE_CRASH_P_WORK, BASELINE_CRASH_P_OFF = 0.004, 0.0003

TIME_FIELD = {"time": "str"}
DEVICE_REF = {"device.uid": "str", "device.name": "str", "user.uid": "str", "user.name": "str", "site.uid": "str",
              "site.name": "str", "network.type": "str", "operating_system.version": "str"}
FIELDS = {
    "devices": {
        "uid": "str", "name": "str", "operating_system.name": "str", "operating_system.version": "str",
        "hardware.manufacturer": "str", "hardware.model": "str", "last_seen": "str", "last_logged_on_user.uid": "str",
        "last_logged_on_user.name": "str", "site.uid": "str", "site.name": "str", "network.type": "str",
        "network.ip_subnet": "str",
    },
    "users": {"uid": "str", "name": "str", "department": "str", "site.uid": "str", "site.name": "str"},
    "sites": {"uid": "str", "name": "str", "region": "str", "subnets": "list"},
    "installations": {
        "device.uid": "str", "device.name": "str", "application.name": "str", "application.publisher": "str",
        "application.version": "str", "installed_at": "str",
    },
    "execution.crashes": {**TIME_FIELD, **DEVICE_REF, "application.name": "str", "application.version": "str", "crash.type": "str"},
    "device_performance.boots": {**TIME_FIELD, **DEVICE_REF, "boot.duration_s": "num"},
}


def _uid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


class Dataset:
    def __init__(self, seed: int, anchor: datetime, scenario: str):
        self.seed, self.anchor = seed, anchor.replace(minute=0, second=0, microsecond=0)
        self.start = self.anchor - timedelta(days=HISTORY_DAYS)
        self.scenario: Scenario = make_scenario(scenario, seed, self.anchor)
        self.sites: list[Site] = []
        self.users: list[User] = []
        self.devices: list[Device] = []
        self.installs: dict[str, dict[str, Install]] = {}
        self._build_base()
        self.scenario.prepare(self.devices, self.installs)
        self.crashes, self.boots = self._build_events()
        self.tables = self._build_tables()

    # ---- base entities (identical for every scenario) ----
    def _build_base(self) -> None:
        rng = random.Random(f"{self.seed}|base")
        names = [f"{f} {l}" for f in FIRST for l in LAST]
        rng.shuffle(names)
        for i, spec in enumerate(SITE_SPECS):
            remote = spec.region == "remote"
            self.sites.append(Site(_uid(rng), spec, None if remote else f"10.{10 + i}.1.0/24",
                                   "192.168.1.0/24" if remote else f"10.{10 + i}.2.0/24"))
        total = sum(s.spec.devices for s in self.sites)
        for site in self.sites:
            for n in range(site.spec.devices):
                idx = len(self.devices)
                if idx < total - SHARED_DEVICES:
                    user = User(_uid(rng), names[idx], rng.choice(DEPARTMENTS), site)
                    self.users.append(user)
                else:
                    user = rng.choice(self.users)
                mac = rng.random() < 0.08
                win10 = not mac and rng.random() < 0.05
                wifi = site.wired_subnet is None or rng.random() < 0.6
                maker, model = ("Apple", "MacBook Pro 14") if mac else rng.choice(WIN_MODELS)
                stale = rng.random() < 0.08
                age = rng.uniform(24, 240) * 60 if stale else rng.uniform(0, 180)
                kind = "MBP" if mac else "LT"
                self.devices.append(Device(
                    uid=_uid(rng), name=f"{site.spec.code}-{kind}-{idx + 1:04d}", site=site, user=user,
                    platform="mac" if mac else "win",
                    os_name="macOS" if mac else ("Windows 10 Enterprise" if win10 else "Windows 11 Enterprise"),
                    os_version="14.7.1" if mac else ("10.0.19045.5371" if win10 else "10.0.22631.4602"),
                    manufacturer=maker, model=model, network_type="wifi" if wifi else "ethernet",
                    subnet=site.wifi_subnet if wifi else site.wired_subnet,
                    last_seen=self.anchor - timedelta(minutes=age),
                ))
        for d in self.devices:
            self.installs[d.uid] = {}
            for app in APPS:
                r, days = rng.random(), rng.uniform(20, 200)
                version = rng.choices([v for v, _ in app.versions], [w for _, w in app.versions])[0]
                if d.platform in app.platforms and r < app.install_rate:
                    self.installs[d.uid][app.name] = Install(version, self.anchor - timedelta(days=days))

    # ---- events ----
    def _build_events(self) -> tuple[list[dict], list[dict]]:
        rng = random.Random(f"{self.seed}|events")
        hours = [self.start + timedelta(hours=i) for i in range(HISTORY_DAYS * 24 + 1)]
        crashes: list[dict] = []
        boots: list[dict] = []
        for d in self.devices:
            end = min(self.anchor, d.last_seen)
            apps = list(self.installs[d.uid])
            weights = [next(a.crash_weight for a in APPS if a.name == n) for n in apps]
            for h in hours:
                if h > end:
                    break
                lt = local_time(d.site, h)
                work = lt.weekday() < 5 and 8 <= lt.hour < 18
                if rng.random() < (BASELINE_CRASH_P_WORK if work else BASELINE_CRASH_P_OFF):
                    app = rng.choices(apps, weights)[0]
                    t = h + timedelta(minutes=rng.randrange(60), seconds=rng.randrange(60))
                    kind = rng.choice(CRASH_TYPES)
                    if t <= end:
                        crashes.append(self._crash(d, app, t, kind))
            for back in range(HISTORY_DAYS + 1):
                present, jitter, base = rng.random(), rng.gauss(0, 0.6), rng.gauss(25 if d.platform == "mac" else 42, 6 if d.platform == "mac" else 9)
                midnight_local = (self.anchor - timedelta(days=back)).replace(hour=0) - timedelta(hours=d.site.spec.utc_offset)
                t = midnight_local + timedelta(hours=8 + max(-1.5, min(1.5, jitter)))
                lt = local_time(d.site, t)
                if not (self.start <= t <= end) or present >= (0.93 if lt.weekday() < 5 else 0.05):
                    continue
                dur = max(10.0, base) + (10 if d.os_name.startswith("Windows 10") else 0)
                boots.append(self._boot(d, t, round(dur * self.scenario.boot_factor(d, t), 1)))
        for d, app, t in self.scenario.extra_crashes(self.devices, self.installs):
            if t > min(self.anchor, d.last_seen):
                continue
            crashes.append(self._crash(d, app, t, self.scenario.rng.choice(CRASH_TYPES)))
        crashes.sort(key=lambda r: (r["time"], r["device.uid"]))
        boots.sort(key=lambda r: (r["time"], r["device.uid"]))
        return crashes, boots

    def _ref(self, d: Device, t: datetime) -> dict:
        return {
            "time": iso(t), "device.uid": d.uid, "device.name": d.name, "user.uid": d.user.uid, "user.name": d.user.name,
            "site.uid": d.site.uid, "site.name": d.site.name, "network.type": d.network_type,
            "operating_system.version": d.os_version_at(t),
        }

    def _crash(self, d: Device, app: str, t: datetime, kind: str) -> dict:
        return {**self._ref(d, t), "application.name": app, "application.version": self.installs[d.uid][app].version_at(t), "crash.type": kind}

    def _boot(self, d: Device, t: datetime, duration: float) -> dict:
        return {**self._ref(d, t), "boot.duration_s": duration}

    # ---- NQL tables ----
    def _build_tables(self) -> dict[str, Table]:
        devices = [{
            "uid": d.uid, "name": d.name, "operating_system.name": d.os_name, "operating_system.version": d.os_version_at(self.anchor),
            "hardware.manufacturer": d.manufacturer, "hardware.model": d.model, "last_seen": iso(d.last_seen),
            "last_logged_on_user.uid": d.user.uid, "last_logged_on_user.name": d.user.name, "site.uid": d.site.uid,
            "site.name": d.site.name, "network.type": d.network_type, "network.ip_subnet": d.subnet,
        } for d in self.devices]
        users = [{"uid": u.uid, "name": u.name, "department": u.department, "site.uid": u.site.uid, "site.name": u.site.name} for u in self.users]
        sites = [{"uid": s.uid, "name": s.name, "region": s.spec.region, "subnets": s.subnets} for s in self.sites]
        by_app = {a.name: a for a in APPS}
        installs = [{
            "device.uid": d.uid, "device.name": d.name, "application.name": name, "application.publisher": by_app[name].publisher,
            "application.version": inst.version, "installed_at": iso(inst.installed_at),
        } for d in self.devices for name, inst in self.installs[d.uid].items()]
        rows = {"devices": devices, "users": users, "sites": sites, "installations": installs,
                "execution.crashes": self.crashes, "device_performance.boots": self.boots}
        return {n: Table(n, FIELDS[n], r, is_event=n in ("execution.crashes", "device_performance.boots")) for n, r in rows.items()}

    def state(self) -> dict:
        return {
            "scenario": self.scenario.describe(),
            "anchor": iso(self.anchor),
            "seed": self.seed,
            "historyDays": HISTORY_DAYS,
            "counts": {n: len(t.rows) for n, t in self.tables.items()},
        }
