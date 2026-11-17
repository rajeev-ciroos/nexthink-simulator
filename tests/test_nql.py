import pytest

from nexthink_simulator import nql
from nexthink_simulator.nql import NqlError, Table
from tests.conftest import ANCHOR

TABLES = {
    "devices": Table("devices", {"name": "str", "uid": "str", "ram": "num", "tags": "list"}, [
        {"name": "A-1", "uid": "u1", "ram": 8, "tags": ["x"]},
        {"name": "B-2", "uid": "u2", "ram": 16, "tags": []},
        {"name": "a-3", "uid": "u3", "ram": None, "tags": []},
    ]),
    "ev": Table("ev", {"time": "str", "uid": "str", "dur": "num"}, [
        {"time": "2026-11-17T11:30:00Z", "uid": "u1", "dur": 10.0},
        {"time": "2026-11-17T09:00:00Z", "uid": "u1", "dur": 30.0},
        {"time": "2026-11-10T09:00:00Z", "uid": "u2", "dur": 50.0},
    ], is_event=True),
}


def run(text):
    return nql.execute(nql.parse(text), TABLES, ANCHOR)


def test_list_where_sort_limit():
    assert run('devices | where ram >= 8 | list name, ram | sort ram desc | limit 1') == [{"name": "B-2", "ram": 16}]


def test_contains_is_case_insensitive_and_eq_is_not():
    assert [r["uid"] for r in run('devices | where name contains "a-" | list uid')] == ["u1", "u3"]
    assert run('devices | where name == "a-1" | list uid') == []


def test_and_conditions_and_repeated_where():
    q = 'devices | where ram > 1 and name == "A-1" | where uid == "u1" | list uid'
    assert run(q) == [{"uid": "u1"}]


def test_during_filters_relative_to_anchor():
    assert [r["uid"] for r in run("ev | during past 1d | list uid, time")] == ["u1", "u1"]
    assert len(run("ev | during past 30d | list uid")) == 3
    assert len(run("ev | during past 120m | list uid")) == 1


def test_summarize_group_and_aggregates():
    rows = run("ev | summarize n = count(), avg_d = avg(dur), last = max(time) by uid | sort n desc")
    assert rows[0] == {"uid": "u1", "n": 2, "avg_d": 20.0, "last": "2026-11-17T11:30:00Z"}
    assert run("ev | summarize total = count()") == [{"total": 3}]


def test_none_sorts_last_both_ways():
    assert run("devices | list name, ram | sort ram desc")[-1]["name"] == "a-3"
    assert run("devices | list name, ram | sort ram asc")[-1]["name"] == "a-3"


def test_pipe_inside_string_literal_is_not_a_clause():
    assert run('devices | where name == "A-1 | limit 1" | list uid') == []


@pytest.mark.parametrize("text,code", [
    ("", "NQL_SYNTAX"),
    ("devices", "NQL_UNSUPPORTED"),
    ("devices | list uid | where uid == \"x\"", "NQL_UNSUPPORTED"),
    ("devices | list uid | list name", "NQL_UNSUPPORTED"),
    ("devices | with x | list uid", "NQL_UNSUPPORTED"),
    ('devices | where uid == "a" or uid == "b" | list uid', "NQL_UNSUPPORTED"),
    ('devices | where uid == "a | list uid', "NQL_SYNTAX"),
    ("devices | list uid | limit 0", "NQL_SYNTAX"),
    ("nope | list uid", "NQL_UNKNOWN_FIELD"),
    ("devices | list nope", "NQL_UNKNOWN_FIELD"),
    ("devices | where ram == \"8\" | list uid", "NQL_TYPE"),
    ("devices | where ram contains 8 | list uid", "NQL_TYPE"),
    ("devices | where tags == \"x\" | list uid", "NQL_UNSUPPORTED"),
    ("devices | during past 1d | list uid", "NQL_UNSUPPORTED"),
    ("devices | summarize s = avg(name)", "NQL_TYPE"),
    ("devices | list uid | sort name", "NQL_UNKNOWN_FIELD"),
])
def test_errors_are_clear(text, code):
    with pytest.raises(NqlError) as e:
        run(text)
    assert e.value.code == code
    if code == "NQL_UNSUPPORTED":
        assert "supports only" in e.value.message
