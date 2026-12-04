# nexthink-simulator

A **fake Nexthink API** (FastAPI): a client-credentials token endpoint, a synchronous `execute` endpoint and an async
`export` flow that run **saved queries by ID** (like a real tenant, NQL text is refused), all served from **one seeded dataset** with four injectable incident scenarios. Point
[`nexthink-mcp`](../nexthink-mcp) at it to test the MCP server, and an AI agent such as Ciroos through it, against incidents
with a **known root cause** and no Nexthink instance.

> It implements the **assumptions** listed in the nexthink-mcp README, not the real Nexthink API. Passing tests against
> it say the two repos agree, not that either matches Nexthink.

## Quick start

```bash
python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]"
SCENARIO=site_wifi_degradation SIM_CLIENT_ID=sim-client SIM_CLIENT_SECRET=change-me .venv/bin/nexthink-simulator --port 8080
```

Then run the MCP server with `NEXTHINK_BASE_URL=http://127.0.0.1:8080`, `NEXTHINK_CLIENT_ID=sim-client`,
`NEXTHINK_CLIENT_SECRET=change-me` and `NEXTHINK_QUERY_CATALOG` pointing at nexthink-mcp's `examples/simulator_catalog.json`.
See the nexthink-mcp README, "Try it with the simulator", for the full walkthrough. Or run both with `docker compose up --build` (see `.env.example`; needs both repos
side by side; the images were not built in the environment this was written in because no Docker daemon was running).

The credentials have **no defaults**: the simulator will not start without `SIM_CLIENT_ID` and `SIM_CLIENT_SECRET`.

## Configuration (environment)

| Variable | Default | Purpose |
|---|---|---|
| `SCENARIO` | `healthy_baseline` | `app_rollout_crashes`, `site_wifi_degradation`, `windows_update_slow_boot`, `healthy_baseline` |
| `SIM_CLIENT_ID`, `SIM_CLIENT_SECRET` | required | What the token endpoint accepts |
| `SIM_SEED` | 42 | Same seed, anchor and scenario give identical data |
| `SIM_ANCHOR` | now, floored to the hour | The simulator's "now": `during past 7d` is relative to it. Pin it for repeatable timestamps |
| `SIM_TOKEN_TTL_SECONDS` | 3600 | Token lifetime |
| `SIM_EXECUTE_MAX_ROWS` / `SIM_EXPORT_MAX_ROWS` | 1000 / 100000 | Over-limit results are an explicit error, never silent truncation |
| `SIM_EXPORT_POLLS` | 2 | Status polls that answer SUBMITTED / IN_PROGRESS before COMPLETED |

## Endpoints

| Endpoint | Behaviour |
|---|---|
| `POST /api/v1/token` | Client credentials via HTTP Basic or form body. `invalid_client` (401), `unsupported_grant_type` (400) |
| `POST /api/v2/nql/execute` (also `/api/v1`) | `{"queryId": "#id", "parameters": {...}}` returns `{queryId, rows, data, executionDateTime}`. No `queryId`: 400 `request.queryId: must not be blank`; unknown: 404 `QUERY_NOT_FOUND`; over the row limit: 400 `RESULT_TOO_LARGE` |
| `POST /api/v1/nql/export` | Same body; returns `{exportId}` |
| `GET /api/v1/nql/status/{id}` | `SUBMITTED`, `IN_PROGRESS`, then `COMPLETED` with a pre-signed `resultsFileUrl`, or `ERROR` |
| `GET /api/v1/nql/results/{id}?sig=` | The download. No bearer token; wrong signature is 403 |
| `GET /_sim/state`, `/healthz` | Scenario description and **ground truth**, counts; liveness |

NQL endpoints need `Authorization: Bearer <token>` (401 otherwise, or when the token has expired).

## Saved queries

`src/nexthink_simulator/saved_queries.py` holds the queries (`#ciroos_devices`, `#ciroos_crashes`, ...) that
`nexthink-mcp`'s `examples/simulator_catalog.json` lists. A contract test fails if a query in that catalog is missing here,
takes different parameters, or returns different fields. `$name` in a definition is replaced by the request parameter of
that name: a simulator convention, because how a real tenant declares parameters is unverified.

**Limits to know:** `nexthink-mcp`'s `export_saved_query` does not work against the simulator, because the MCP only
downloads results from an `https` URL, a CSV file, and the simulator serves plain-`http` JSON. Use `run_saved_query`
(up to 1,000 rows). `#ciroos_boots` returns more than 1,000 rows, so it is only reachable by export and is not in the
example catalog.

## Supported NQL

The saved queries are written in this subset: only the shapes `nexthink-mcp` defines. Anything else is a 400 with code `NQL_UNSUPPORTED` (or `NQL_SYNTAX`,
`NQL_UNKNOWN_FIELD`, `NQL_TYPE`) and a message that includes the supported grammar:

```
<table>
[| during past <N>m|h|d]                  event tables only
[| where <field> ==|!=|>|>=|<|<=|contains <"text"|number> [and ...]]...
| list <field>, ...   |   summarize <alias> = count()|avg(f)|min(f)|max(f)|sum(f) [, ...] [by <field>, ...]
[| sort <column> [asc|desc]]
[| limit <N>]
```

No joins, `or`, parentheses, functions, or bare tables. Tables: `devices`, `users`, `sites`, `installations`,
`execution.crashes`, `device_performance.boots` (fields: the error message lists them).

## The dataset

One seeded model, so IDs and timestamps agree in every table and endpoint: **300 devices** (Windows 11, some Windows 10
and macOS), 290 users (10 loaner devices reuse a user), **8 sites** each with wired and Wi-Fi subnets, 12 applications with
versions (~2,700 installs), and 14 days of **crash** and **boot** events. Device and user IDs are the same for every
scenario and seed-stable; events only go up to the device's `last_seen`. The baseline is about 0.03 crashes per
device-day (work hours) and ~40 s Windows boots on workdays.

A scenario only overlays the baseline (versions, extra crashes, slower boots); baseline events are identical across scenarios.

| Scenario | What happens | Ground truth in `/_sim/state` |
|---|---|---|
| `healthy_baseline` | Nothing | none |
| `app_rollout_crashes` | Zoom Workplace 6.2.0 rolls out to ~45% of devices over 72 h; on Windows it crashes repeatedly (macOS is fine) | app, version, devices on it, devices crashing |
| `site_wifi_degradation` | Chicago Office Wi-Fi is bad for the last 30 h: network-dependent apps crash, boots ~1.8x slower; ethernet devices at the site are fine | site, network type, onset |
| `windows_update_slow_boot` | A Windows 11 update (build `10.0.22631.4751`) lands on ~60% of Windows 11 devices over 96 h; boots after it are ~2.4x slower | OS build, devices updated |

Only crash and boot events exist, so Wi-Fi degradation shows up as crashes and slow boots at one site and network type,
not as a connectivity metric.

## Tests

```bash
.venv/bin/python -m pytest
```

`tests/test_contract_with_mcp.py` runs the **real nexthink-mcp tools** against this app in-process (no network) and checks
each scenario's root cause is findable through them. It needs `pip install -e ../nexthink-mcp` (the dev install does not do
that for you) and is skipped otherwise.

## License

MIT. See [LICENSE](LICENSE).
