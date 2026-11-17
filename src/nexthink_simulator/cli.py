from __future__ import annotations

import argparse

import uvicorn

from .app import create_app
from .config import Settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="nexthink-simulator", description="Fake Nexthink API over a seeded dataset")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    settings = Settings.from_env()
    app = create_app(settings)
    print(
        f"\nScenario: {settings.scenario}  (ground truth: GET /_sim/state)\n"
        "Point nexthink-mcp at this simulator:\n"
        f"  NEXTHINK_BASE_URL=http://{args.host}:{args.port}\n"
        "  NEXTHINK_CLIENT_ID / NEXTHINK_CLIENT_SECRET = the SIM_CLIENT_ID / SIM_CLIENT_SECRET you set\n",
        flush=True,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
