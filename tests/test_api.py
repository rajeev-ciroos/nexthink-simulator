import base64

from fastapi.testclient import TestClient

from nexthink_simulator.app import create_app
from tests.conftest import CLIENT_ID, CLIENT_SECRET, make_settings, token

Q = 'devices | list uid, name | sort name asc | limit 3'


def post(client, path, query, auth):
    return client.post(path, json={"query": query}, headers=auth)


def test_token_with_form_credentials_and_basic_auth(client):
    body = token(client).json()
    assert body["token_type"] == "Bearer" and body["access_token"] and body["expires_in"] == 3600
    basic = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    r = client.post("/api/v1/token", data={"grant_type": "client_credentials"}, headers={"Authorization": f"Basic {basic}"})
    assert r.status_code == 200


def test_token_rejections(client):
    assert token(client, client_secret="nope").status_code == 401
    assert token(client, client_id="nope").json()["code"] == "invalid_client"
    assert token(client, grant_type="password").json()["code"] == "unsupported_grant_type"


def test_endpoints_need_a_valid_token(client):
    for headers in ({}, {"Authorization": "Bearer nope"}):
        r = client.post("/api/v1/nql/execute", json={"query": Q}, headers=headers)
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
        assert client.get("/api/v1/nql/status/x", headers=headers).status_code == 401


def test_expired_token_is_rejected():
    with TestClient(create_app(make_settings(token_ttl_seconds=-1))) as c:
        t = token(c).json()["access_token"]
        assert c.post("/api/v1/nql/execute", json={"query": Q}, headers={"Authorization": f"Bearer {t}"}).status_code == 401


def test_execute_shape(client, auth):
    r = post(client, "/api/v1/nql/execute", Q, auth)
    body = r.json()
    assert r.status_code == 200 and body["rows"] == 3 == len(body["data"]) and body["executedQuery"] == Q
    assert set(body["data"][0]) == {"uid", "name"} and body["executionDateTime"] == "2026-11-17T12:00:00Z"


def test_execute_errors_are_clear(client, auth):
    r = post(client, "/api/v1/nql/execute", "devices | with foo | list uid", auth)
    assert r.status_code == 400 and r.json()["code"] == "NQL_UNSUPPORTED" and "supports only" in r.json()["message"]
    assert client.post("/api/v1/nql/execute", json={}, headers=auth).json()["code"] == "INVALID_REQUEST"


def test_execute_row_limit_points_at_export():
    with TestClient(create_app(make_settings(execute_max_rows=10))) as c:
        a = {"Authorization": f"Bearer {token(c).json()['access_token']}"}
        r = post(c, "/api/v1/nql/execute", "devices | list uid", a)
        assert r.status_code == 400 and r.json()["code"] == "RESULT_TOO_LARGE" and "export" in r.json()["message"]
        assert post(c, "/api/v1/nql/execute", "devices | list uid | limit 10", a).status_code == 200


def test_export_flow(client, auth):
    export_id = post(client, "/api/v1/nql/export", "devices | list uid", auth).json()["exportId"]
    states = [client.get(f"/api/v1/nql/status/{export_id}", headers=auth).json() for _ in range(3)]
    assert [s["status"] for s in states] == ["SUBMITTED", "IN_PROGRESS", "COMPLETED"]
    # the results URL is presigned: no bearer token needed, wrong signature refused
    url = states[-1]["resultsFileUrl"]
    got = client.get(url)
    assert got.status_code == 200 and got.json()["rows"] == 300
    assert client.get(url.split("?")[0] + "?sig=bad").status_code == 403
    assert client.get(f"/api/v1/nql/status/nope", headers=auth).status_code == 404


def test_export_over_limit_reports_error_status():
    with TestClient(create_app(make_settings(export_max_rows=50))) as c:
        a = {"Authorization": f"Bearer {token(c).json()['access_token']}"}
        eid = post(c, "/api/v1/nql/export", "devices | list uid", a).json()["exportId"]
        s = c.get(f"/api/v1/nql/status/{eid}", headers=a).json()
        assert s["status"] == "ERROR" and "limit" in s["errorDescription"]


def test_state_exposes_ground_truth_but_no_secrets():
    with TestClient(create_app(make_settings(scenario="site_wifi_degradation"))) as c:
        body = c.get("/_sim/state").json()
        assert body["scenario"]["groundTruth"]["site"] == "Chicago Office"
        assert CLIENT_SECRET not in c.get("/_sim/state").text
        assert c.get("/healthz").text == "ok"
