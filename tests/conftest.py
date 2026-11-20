from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from nexthink_simulator.app import create_app
from nexthink_simulator.config import Settings
from nexthink_simulator.dataset import Dataset

ANCHOR = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)
CLIENT_ID, CLIENT_SECRET = "test-client", "test-secret"


# Saved queries only the tests use, to exercise the API with shapes the Ciroos set does not cover.
TEST_QUERIES = {
    "#t_devices3": "devices | list uid, name | sort name asc | limit 3",
    "#t_all_uids": "devices | list uid",
    "#t_uids10": "devices | list uid | limit 10",
    "#t_unsupported": "devices | with foo | list uid",
    "#t_by_name": "devices | where name == $name | list uid, name",
}


def make_app(settings=None, **kw):
    return create_app(settings or make_settings(**kw), extra_saved_queries=TEST_QUERIES)


def make_settings(**kw):
    return Settings(client_id=CLIENT_ID, client_secret=CLIENT_SECRET, anchor=ANCHOR, seed=7, **kw)


@pytest.fixture(scope="session")
def datasets():
    from nexthink_simulator.scenarios import SCENARIO_NAMES

    return {s: Dataset(7, ANCHOR, s) for s in SCENARIO_NAMES}


@pytest.fixture()
def client():
    with TestClient(make_app()) as c:
        yield c


def token(client, **form):
    data = {"grant_type": "client_credentials", "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, **form}
    return client.post("/api/v1/token", data=data)


@pytest.fixture()
def auth(client):
    return {"Authorization": f"Bearer {token(client).json()['access_token']}"}
