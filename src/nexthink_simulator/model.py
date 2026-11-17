"""Plain data types and constants for the canonical dataset."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

HISTORY_DAYS = 14


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class SiteSpec:
    code: str
    name: str
    region: str
    utc_offset: float
    devices: int


# 300 devices in total.
SITE_SPECS = (
    SiteSpec("SFO", "San Francisco HQ", "us-west", -8, 70),
    SiteSpec("AUS", "Austin Office", "us-central", -6, 40),
    SiteSpec("NYC", "New York Office", "us-east", -5, 45),
    SiteSpec("CHI", "Chicago Office", "us-central", -6, 30),
    SiteSpec("LON", "London Office", "emea", 0, 40),
    SiteSpec("BER", "Berlin Office", "emea", 1, 25),
    SiteSpec("BLR", "Bangalore Office", "apac", 5.5, 35),
    SiteSpec("RMT", "Remote", "remote", -5, 15),
)


@dataclass(frozen=True)
class AppSpec:
    name: str
    publisher: str
    versions: tuple[tuple[str, int], ...]  # (version, weight)
    install_rate: float
    platforms: tuple[str, ...]  # "win" / "mac"
    crash_weight: float  # relative share of baseline crashes
    network_dependent: bool


APPS = (
    AppSpec("Microsoft Teams", "Microsoft", (("24.4.1", 2), ("24.5.1", 8)), 0.97, ("win", "mac"), 3.0, True),
    AppSpec("Microsoft Outlook", "Microsoft", (("16.86", 2), ("16.88", 8)), 0.97, ("win", "mac"), 2.0, True),
    AppSpec("Google Chrome", "Google", (("130.0.6723", 3), ("131.0.6778", 7)), 0.95, ("win", "mac"), 3.0, False),
    AppSpec("Microsoft Edge", "Microsoft", (("131.0.2903", 1),), 0.9, ("win",), 1.0, False),
    AppSpec("Zoom Workplace", "Zoom", (("6.0.12", 1), ("6.1.5", 9)), 0.8, ("win", "mac"), 1.5, True),
    AppSpec("Slack", "Slack Technologies", (("4.40.0", 3), ("4.41.2", 7)), 0.7, ("win", "mac"), 1.5, True),
    AppSpec("Adobe Acrobat Reader", "Adobe", (("24.003", 1),), 0.85, ("win", "mac"), 1.0, False),
    AppSpec("Cisco Secure Client", "Cisco", (("5.1.4", 4), ("5.1.6", 6)), 0.9, ("win", "mac"), 1.0, True),
    AppSpec("CrowdStrike Falcon Sensor", "CrowdStrike", (("7.17", 2), ("7.18", 8)), 1.0, ("win", "mac"), 0.3, False),
    AppSpec("Citrix Workspace", "Citrix", (("2409", 1),), 0.4, ("win",), 1.0, True),
    AppSpec("7-Zip", "Igor Pavlov", (("24.08", 1),), 0.5, ("win",), 0.3, False),
    AppSpec("Notepad++", "Notepad++ Team", (("8.7.1", 1),), 0.35, ("win",), 0.4, False),
)
APP_BY_NAME = {a.name: a for a in APPS}


@dataclass
class Site:
    uid: str
    spec: SiteSpec
    wired_subnet: str | None
    wifi_subnet: str

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def subnets(self) -> list[str]:
        return [s for s in (self.wired_subnet, self.wifi_subnet) if s]


@dataclass
class User:
    uid: str
    name: str
    department: str
    site: Site


@dataclass
class Device:
    uid: str
    name: str
    site: Site
    user: User
    platform: str  # "win" | "mac"
    os_name: str
    os_version: str  # version before any OS update
    manufacturer: str
    model: str
    network_type: str  # "wifi" | "ethernet"
    subnet: str
    last_seen: datetime
    os_update: tuple[datetime, str] | None = None  # (when, new version), set by a scenario

    def os_version_at(self, t: datetime) -> str:
        if self.os_update and t >= self.os_update[0]:
            return self.os_update[1]
        return self.os_version


@dataclass
class Install:
    version: str
    installed_at: datetime  # when the current version was installed
    prev_version: str | None = None  # set when a scenario upgraded the app inside the history window

    def version_at(self, t: datetime) -> str:
        if self.prev_version is not None and t < self.installed_at:
            return self.prev_version
        return self.version


def local_time(site: Site, t: datetime) -> datetime:
    return t + timedelta(hours=site.spec.utc_offset)


def is_work_hour(site: Site, t: datetime) -> bool:
    lt = local_time(site, t)
    return lt.weekday() < 5 and 8 <= lt.hour < 18
