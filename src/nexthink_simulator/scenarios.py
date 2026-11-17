"""Incident scenarios. Each one overlays the canonical dataset: device/user/site IDs never change, only versions,
event rates and boot times do. Scenario randomness is seeded separately, so the baseline events are the same in all."""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Iterator

from .model import APP_BY_NAME, Device, Install, is_work_hour, iso

SCENARIO_NAMES = ("healthy_baseline", "app_rollout_crashes", "site_wifi_degradation", "windows_update_slow_boot")

Installs = dict[str, dict[str, Install]]  # device uid -> app name -> install


def _hours(start: datetime, end: datetime) -> Iterator[datetime]:
    t = start.replace(minute=0, second=0, microsecond=0)
    if t < start:
        t += timedelta(hours=1)
    while t <= end:
        yield t
        t += timedelta(hours=1)


class Scenario:
    name = ""
    summary = ""
    root_cause = ""

    def __init__(self, seed: int, anchor: datetime):
        self.anchor = anchor
        self.rng = random.Random(f"{seed}|scenario|{self.name}")

    def prepare(self, devices: list[Device], installs: Installs) -> None:
        """Mutate installs / devices before events are generated."""

    def boot_factor(self, dev: Device, t: datetime) -> float:
        return 1.0

    def extra_crashes(self, devices: list[Device], installs: Installs) -> list[tuple[Device, str, datetime]]:
        return []

    def ground_truth(self) -> dict:
        return {}

    def describe(self) -> dict:
        return {"name": self.name, "summary": self.summary, "rootCause": self.root_cause, "groundTruth": self.ground_truth()}

    def _active(self, d: Device) -> bool:
        return d.last_seen >= self.anchor - timedelta(hours=6)


class HealthyBaseline(Scenario):
    name = "healthy_baseline"
    summary = "No incident: low random crash rate, boots around 40 s."
    root_cause = "none"


class AppRolloutCrashes(Scenario):
    name = "app_rollout_crashes"
    app = "Zoom Workplace"
    bad_version = "6.2.0"
    summary = "Zoom Workplace 6.2.0 is rolling out over the last 72 h and crashes repeatedly on Windows devices."
    root_cause = "Zoom Workplace 6.2.0 crashes on Windows (macOS devices on 6.2.0 are fine)."

    def prepare(self, devices, installs):
        self.upgraded: dict[str, datetime] = {}
        self.affected: set[str] = set()
        for d in devices:
            inst = installs[d.uid].get(self.app)
            if inst is None or not self._active(d):
                continue
            if self.rng.random() < 0.45:
                inst.prev_version, inst.version = inst.version, self.bad_version
                inst.installed_at = (self.anchor - timedelta(hours=self.rng.uniform(1, 72))).replace(second=0, microsecond=0)
                self.upgraded[d.uid] = inst.installed_at
                if d.platform == "win" and self.rng.random() < 0.7:
                    self.affected.add(d.uid)

    def extra_crashes(self, devices, installs):
        out = []
        for d in devices:
            if d.uid not in self.affected:
                continue
            for h in _hours(self.upgraded[d.uid], d.last_seen):
                if is_work_hour(d.site, h) and self.rng.random() < 0.22:
                    out.append((d, self.app, h + timedelta(minutes=self.rng.randrange(60))))
        return out

    def ground_truth(self):
        return {
            "application": self.app,
            "badVersion": self.bad_version,
            "devicesOnBadVersion": len(self.upgraded),
            "devicesCrashing": len(self.affected),
            "firstInstall": iso(min(self.upgraded.values())) if self.upgraded else None,
        }


class SiteWifiDegradation(Scenario):
    name = "site_wifi_degradation"
    site_name = "Chicago Office"
    summary = "Wi-Fi at Chicago Office has been degraded for the last 30 h: network-dependent apps crash and boots are slow."
    root_cause = "Wi-Fi problem at Chicago Office. Ethernet devices at the same site are unaffected."

    def prepare(self, devices, installs):
        self.onset = self.anchor - timedelta(hours=30)
        self.affected = {d.uid for d in devices if d.site.name == self.site_name and d.network_type == "wifi"}

    def boot_factor(self, dev, t):
        return 1.8 if dev.uid in self.affected and t >= self.onset else 1.0

    def extra_crashes(self, devices, installs):
        out = []
        for d in devices:
            if d.uid not in self.affected:
                continue
            apps = [a for a in installs[d.uid] if APP_BY_NAME[a].network_dependent]
            if not apps:
                continue
            for h in _hours(self.onset, d.last_seen):
                if self.rng.random() < (0.3 if is_work_hour(d.site, h) else 0.08):
                    out.append((d, self.rng.choice(apps), h + timedelta(minutes=self.rng.randrange(60))))
        return out

    def ground_truth(self):
        return {"site": self.site_name, "networkType": "wifi", "onset": iso(self.onset), "devicesAffected": len(self.affected)}


class WindowsUpdateSlowBoot(Scenario):
    name = "windows_update_slow_boot"
    new_version = "10.0.22631.4751"
    summary = "A Windows 11 cumulative update rolled out over the last 96 h; devices that took it boot about 2.4x slower."
    root_cause = f"Windows 11 build {new_version} roughly doubles boot time."

    def prepare(self, devices, installs):
        self.updated: dict[str, datetime] = {}
        for d in devices:
            if d.os_name == "Windows 11 Enterprise" and self._active(d) and self.rng.random() < 0.6:
                t = (self.anchor - timedelta(hours=self.rng.uniform(2, 96))).replace(second=0, microsecond=0)
                d.os_update = (t, self.new_version)
                self.updated[d.uid] = t

    def boot_factor(self, dev, t):
        return 2.4 if dev.os_update and t >= dev.os_update[0] else 1.0

    def ground_truth(self):
        return {
            "osVersion": self.new_version,
            "devicesUpdated": len(self.updated),
            "firstUpdate": iso(min(self.updated.values())) if self.updated else None,
        }


_BY_NAME = {c.name: c for c in (HealthyBaseline, AppRolloutCrashes, SiteWifiDegradation, WindowsUpdateSlowBoot)}


def make_scenario(name: str, seed: int, anchor: datetime) -> Scenario:
    if name not in _BY_NAME:
        raise ValueError(f"unknown scenario {name!r}; choose one of {', '.join(SCENARIO_NAMES)}")
    return _BY_NAME[name](seed, anchor)
