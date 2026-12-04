"""Fake Nexthink API. Paths and payloads here mirror nexthink_mcp/client.py. Like a real tenant it runs SAVED queries by ID
and refuses NQL text ("request.queryId: must not be blank").

  POST /api/v1/token                    client credentials (HTTP Basic or form body) -> bearer token
  POST /api/v2/nql/execute (also /api/v1)  {"queryId": "#id", "parameters": {...}} -> {"queryId", "rows", "data", "executionDateTime"}
  POST /api/v1/nql/export               same body -> {"exportId"}
  GET  /api/v1/nql/status/{exportId}    SUBMITTED -> IN_PROGRESS -> COMPLETED {"resultsFileUrl"} | ERROR
  GET  /api/v1/nql/results/{exportId}   presigned-style download (signature in the query string, no bearer token)
  GET  /_sim/state, /healthz            ground truth for the active scenario / liveness
"""
from __future__ import annotations

import base64
import binascii
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

from . import nql
from .config import Settings
from .saved_queries import SAVED_QUERIES
from .dataset import Dataset
from .model import iso
from .nql import NqlError


class SimHttpError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        self.status, self.code, self.message, self.headers = status, code, message, headers or {}


class NqlRequest(BaseModel):
    queryId: str | None = None
    parameters: dict | None = None


@dataclass
class Export:
    rows: list[dict] | None
    error: str | None
    sig: str
    polls: int = 0


_PARAM_VALUE_BAD = re.compile(r'["\\\x00-\x1f]')


def create_app(settings: Settings, dataset: Dataset | None = None, extra_saved_queries: dict[str, str] | None = None) -> FastAPI:
    from datetime import datetime, timezone

    anchor = settings.anchor or datetime.now(timezone.utc)
    ds = dataset or Dataset(settings.seed, anchor, settings.scenario)
    saved = {**SAVED_QUERIES, **(extra_saved_queries or {})}
    tokens: dict[str, float] = {}
    exports: dict[str, Export] = {}
    app = FastAPI(title="nexthink-simulator", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.dataset = ds

    @app.exception_handler(SimHttpError)
    async def _http_error(request: Request, exc: SimHttpError):  # noqa: ARG001
        return JSONResponse({"code": exc.code, "message": exc.message}, status_code=exc.status, headers=exc.headers)

    @app.exception_handler(NqlError)
    async def _nql_error(request: Request, exc: NqlError):  # noqa: ARG001
        return JSONResponse({"code": exc.code, "message": exc.message}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError):  # noqa: ARG001
        return JSONResponse({"code": "INVALID_REQUEST", "message": "body must be JSON like {\"queryId\": \"#id\"}"}, status_code=400)

    def require_bearer(request: Request) -> None:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else ""
        expires = tokens.get(token)
        if expires is None or expires < time.monotonic():
            raise SimHttpError(401, "UNAUTHORIZED", "missing, unknown or expired bearer token", {"WWW-Authenticate": "Bearer"})

    def run(body: NqlRequest) -> list[dict]:
        if not (body.queryId or "").strip():
            raise SimHttpError(400, "INVALID_REQUEST", "request.queryId: must not be blank")
        text = saved.get(body.queryId.strip())
        if text is None:
            raise SimHttpError(404, "QUERY_NOT_FOUND", f"no saved query {body.queryId!r} (or it is not enabled for the API)")
        params = body.parameters or {}
        needed = set(re.findall(r"\$([A-Za-z_]\w*)", text))
        if set(params) != needed:
            raise SimHttpError(400, "INVALID_PARAMETERS", f"saved query {body.queryId} takes parameters {sorted(needed)}, got {sorted(params)}")
        for name, value in params.items():
            if not isinstance(value, (str, int, float)) or isinstance(value, bool) or _PARAM_VALUE_BAD.search(str(value)):
                raise SimHttpError(400, "INVALID_PARAMETERS", f"parameter {name!r} must be text without quotes, backslashes or control characters")
            text = text.replace(f"${name}", f'"{value}"' if isinstance(value, str) else str(value))
        return nql.execute(nql.parse(text), ds.tables, ds.anchor)

    @app.post("/api/v1/token")
    async def token(request: Request):
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8", "replace")).items()}
        client_id, client_secret = form.get("client_id"), form.get("client_secret")
        basic = request.headers.get("authorization", "")
        if basic.lower().startswith("basic "):
            try:
                client_id, _, client_secret = base64.b64decode(basic[6:]).decode().partition(":")
            except (binascii.Error, UnicodeDecodeError):
                raise SimHttpError(400, "invalid_request", "malformed Basic credentials")
        if form.get("grant_type") != "client_credentials":
            raise SimHttpError(400, "unsupported_grant_type", "grant_type must be client_credentials")
        ok = secrets.compare_digest(str(client_id or ""), settings.client_id) & secrets.compare_digest(str(client_secret or ""), settings.client_secret)
        if not ok:
            raise SimHttpError(401, "invalid_client", "unknown client or wrong secret")
        access = secrets.token_urlsafe(32)
        tokens[access] = time.monotonic() + settings.token_ttl_seconds
        return {"token_type": "Bearer", "expires_in": settings.token_ttl_seconds, "access_token": access}

    @app.post("/api/v2/nql/execute")  # what nexthink-mcp calls
    @app.post("/api/v1/nql/execute")
    async def execute(request: Request, body: NqlRequest):
        require_bearer(request)
        rows = run(body)
        if len(rows) > settings.execute_max_rows:
            raise SimHttpError(
                400, "RESULT_TOO_LARGE",
                f"result has {len(rows)} rows, above the synchronous limit of {settings.execute_max_rows}; use /api/v1/nql/export",
            )
        return {"queryId": body.queryId, "rows": len(rows), "data": rows, "executionDateTime": iso(ds.anchor)}

    @app.post("/api/v1/nql/export")
    async def export(request: Request, body: NqlRequest):
        require_bearer(request)
        rows = run(body)
        error = None
        if len(rows) > settings.export_max_rows:
            error, rows = f"result has {len(rows)} rows, above the export limit of {settings.export_max_rows}", None
        export_id = secrets.token_hex(8)
        exports[export_id] = Export(rows, error, secrets.token_urlsafe(16))
        return {"exportId": export_id}

    def get_export(export_id: str) -> Export:
        ex = exports.get(export_id)
        if ex is None:
            raise SimHttpError(404, "EXPORT_NOT_FOUND", f"no export {export_id!r}")
        return ex

    @app.get("/api/v1/nql/status/{export_id}")
    async def status(request: Request, export_id: str):
        require_bearer(request)
        ex = get_export(export_id)
        ex.polls += 1
        if ex.error:
            return {"status": "ERROR", "errorDescription": ex.error}
        if ex.polls <= settings.export_polls:
            return {"status": "SUBMITTED" if ex.polls == 1 else "IN_PROGRESS"}
        url = f"{str(request.base_url).rstrip('/')}/api/v1/nql/results/{export_id}?sig={ex.sig}"
        return {"status": "COMPLETED", "resultsFileUrl": url}

    @app.get("/api/v1/nql/results/{export_id}")
    async def results(export_id: str, sig: str = ""):
        ex = get_export(export_id)
        if ex.rows is None or not secrets.compare_digest(sig, ex.sig):
            raise SimHttpError(403, "FORBIDDEN", "bad or missing signature")
        return {"rows": len(ex.rows), "data": ex.rows, "executionDateTime": iso(ds.anchor)}

    @app.get("/_sim/state")
    async def state():
        return ds.state()

    @app.get("/healthz")
    async def healthz():
        return PlainTextResponse("ok")

    return app
