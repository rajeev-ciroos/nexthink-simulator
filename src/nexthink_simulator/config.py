from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .scenarios import SCENARIO_NAMES


def parse_dt(s: str) -> datetime:
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class Settings:
    client_id: str
    client_secret: str = field(repr=False)
    scenario: str = "healthy_baseline"
    seed: int = 42
    anchor: datetime | None = None  # the simulator's "now"; None = current time floored to the hour at startup
    token_ttl_seconds: int = 3600
    execute_max_rows: int = 1000  # assumed synchronous limit; larger results must use the export flow
    export_max_rows: int = 100_000
    export_polls: int = 2  # status polls that report SUBMITTED / IN_PROGRESS before COMPLETED

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get
        missing = [k for k in ("SIM_CLIENT_ID", "SIM_CLIENT_SECRET") if not env(k)]
        if missing:
            raise SystemExit(f"Set {', '.join(missing)} (the credentials this fake token endpoint will accept).")
        scenario = env("SCENARIO", "healthy_baseline")
        if scenario not in SCENARIO_NAMES:
            raise SystemExit(f"Unknown SCENARIO {scenario!r}; choose one of {', '.join(SCENARIO_NAMES)}")
        anchor = env("SIM_ANCHOR", "now")
        return cls(
            client_id=env("SIM_CLIENT_ID"),
            client_secret=env("SIM_CLIENT_SECRET"),
            scenario=scenario,
            seed=int(env("SIM_SEED", "42")),
            anchor=None if anchor == "now" else parse_dt(anchor),
            token_ttl_seconds=int(env("SIM_TOKEN_TTL_SECONDS", "3600")),
            execute_max_rows=int(env("SIM_EXECUTE_MAX_ROWS", "1000")),
            export_max_rows=int(env("SIM_EXPORT_MAX_ROWS", "100000")),
            export_polls=int(env("SIM_EXPORT_POLLS", "2")),
        )
