"""Server pieces the Home Assistant integration relies on: stable server id, snapshot, spot events."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.db import get_engine, utcnow
from tests.test_backup import _make_backup
from tests.test_homeassistant import FakeHA, connected, fake_ha  # noqa: F401  (fixtures)

SNAPSHOT = "/api/v1/homeassistant/snapshot"


def _instance(client, plant_id, **placement):
    r = client.post("/api/v1/instances", json={"plant_id": plant_id, **placement})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def planted(client, garden):
    """garden + a second plant with ranges, two instances on the windowsill and one in the flowerbed."""
    fern = client.post(
        "/api/v1/plants",
        json={"common_name": "Boston fern", "min_temp": 15, "max_temp": 28, "min_soil_moist": 30,
              "max_soil_moist": 70, "min_env_humid": 50, "max_env_humid": 90, "min_light_lux": 800},
    ).json()
    client.patch(f"/api/v1/plants/{garden['plant']['id']}", json={"min_temp": 12, "max_temp": 32, "min_soil_moist": 15,
                                                                  "max_soil_moist": 60})
    monty = _instance(client, garden["plant"]["id"], position_id=garden["positions"][1]["id"], nickname="Monty")
    ferns = _instance(client, fern["id"], spot_id=garden["sill"]["id"], quantity=3)
    bed = _instance(client, fern["id"], spot_id=garden["bed"]["id"])
    unplaced = client.post("/api/v1/plants", json={"common_name": "Aloe"}).json()
    return {**garden, "fern": fern, "aloe": unplaced, "monty": monty, "ferns": ferns, "bed_fern": bed}


# ---- Snapshot ---------------------------------------------------------------


def test_snapshot_shape(client, planted):
    snap = client.get(SNAPSHOT).json()
    assert snap["api_version"] == 1
    assert snap["server"]["version"] == "0.3.0" and len(snap["server"]["id"]) == 32
    assert snap["generated_at"]
    assert [a["name"] for a in snap["areas"]] == ["Back Garden", "Living Room"]
    assert set(snap["areas"][0]) >= {"id", "name", "environment", "sort_order", "humidity_monitor"}

    spots = {s["id"]: s for s in snap["spots"]}
    sill = spots[planted["sill"]["id"]]
    assert set(sill) >= {"area_id", "spot_type", "aspect", "archived", "plant_monitor_device_id", "plant_monitor",
                         "irrigation_zone", "humidity_monitor", "occupants", "ranges", "last_events"}
    assert sill["occupants"] == [
        {"instance_id": planted["ferns"]["id"], "plant_id": planted["fern"]["id"], "plant_name": "Boston fern",
         "nickname": None, "quantity": 3, "position_id": None, "position_label": None},
        {"instance_id": planted["monty"]["id"], "plant_id": planted["plant"]["id"], "plant_name": "Monstera",
         "nickname": "Monty", "quantity": 1, "position_id": planted["positions"][1]["id"], "position_label": "2"},
    ]
    assert [o["instance_id"] for o in spots[planted["bed"]["id"]]["occupants"]] == [planted["bed_fern"]["id"]]

    # ranges are /spots/{id}/ranges without the per-plant rows, sensor and spot_id
    for spot_id, spot in spots.items():
        full = client.get(f"/api/v1/spots/{spot_id}/ranges").json()
        assert spot["ranges"] == {
            "plant_count": full["plant_count"],
            "metrics": [{k: v for k, v in m.items() if k not in ("plants", "sensor")} for m in full["metrics"]],
        }
    soil = next(m for m in sill["ranges"]["metrics"] if m["metric"] == "soil_moisture")
    assert (soil["min"], soil["max"], soil["min_limited_by"], soil["max_limited_by"]) == (
        30, 60, [planted["fern"]["id"]], [planted["plant"]["id"]]
    )

    plants = {p["common_name"]: p for p in snap["plants"]}
    assert list(plants) == ["Aloe", "Boston fern", "Monstera"]
    assert plants["Aloe"]["active_instance_count"] == 0 and plants["Aloe"]["spot_ids"] == []
    assert plants["Boston fern"]["active_instance_count"] == 4 and plants["Boston fern"]["active_instance_rows"] == 2
    assert plants["Boston fern"]["spot_ids"] == sorted([planted["sill"]["id"], planted["bed"]["id"]])
    assert plants["Monstera"]["openplantbook_pid"] is None
    from app.services.ranges import METRICS

    assert set(plants["Boston fern"]["ranges"]) == {m.metric for m in METRICS} | {"light_lux", "light_mmol"}
    assert plants["Boston fern"]["ranges"]["air_humidity"] == {"min": 50, "max": 90}
    assert plants["Boston fern"]["ranges"]["light_lux"] == {"min": 800, "max": None}
    assert snap["issues"] == []


def test_snapshot_excludes_retired_and_archived(client, planted):
    client.post(f"/api/v1/instances/{planted['bed_fern']['id']}/retire", json={"status": "dead"})
    shed = client.post("/api/v1/spots", json={"area_id": planted["garden"]["id"], "name": "Old shed", "archived": True})
    snap = client.get(SNAPSHOT).json()
    assert shed.json()["id"] not in {s["id"] for s in snap["spots"]}
    assert next(s for s in snap["spots"] if s["id"] == planted["bed"]["id"])["occupants"] == []
    fern = next(p for p in snap["plants"] if p["common_name"] == "Boston fern")
    assert fern["active_instance_count"] == 3 and fern["spot_ids"] == [planted["sill"]["id"]]

    snap = client.get(SNAPSHOT, params={"include_archived": True}).json()
    archived = next(s for s in snap["spots"] if s["id"] == shed.json()["id"])
    assert archived["archived"] is True and archived["ranges"]["plant_count"] == 0


def test_tree_occupants_gain_quantity_and_position_label(client, planted):
    tree = {a["name"]: a for a in client.get("/api/v1/locations/tree").json()}
    sill = tree["Living Room"]["spots"][0]
    [occupant] = sill["positions"][1]["occupants"]
    assert occupant["position_label"] == "2" and occupant["quantity"] == 1
    assert sill["unpositioned_occupants"][0]["quantity"] == 3


def test_snapshot_reports_device_issues(connected, fake_ha, planted):  # noqa: F811
    connected.patch(f"/api/v1/spots/{planted['sill']['id']}", json={"plant_monitor_device_id": "mon1"})
    connected.patch(f"/api/v1/areas/{planted['living']['id']}", json={"humidity_monitor_device_id": "hum1"})
    snap = connected.get(SNAPSHOT).json()
    sill = next(s for s in snap["spots"] if s["id"] == planted["sill"]["id"])
    assert sill["plant_monitor"]["name"] == "Flower Care 1" and sill["humidity_monitor"]["device_id"] == "hum1"
    living = next(a for a in snap["areas"] if a["id"] == planted["living"]["id"])
    assert living["humidity_monitor"]["name"] == "Lounge Thermo-Hygrometer"
    assert snap["issues"] == []

    del fake_ha.devices["mon1"]
    connected.post("/api/v1/homeassistant/sync")
    snap = connected.get(SNAPSHOT).json()
    assert snap["issues"] == connected.get("/api/v1/homeassistant/issues").json()
    [issue] = snap["issues"]
    assert issue["spot_id"] == planted["sill"]["id"] and issue["problem"] == "deleted"
    assert next(s for s in snap["spots"] if s["id"] == planted["sill"]["id"])["plant_monitor"]["problem"] == "deleted"


def _count_statements(fn) -> int:
    statements = []

    def record(conn, cursor, statement, *args):
        statements.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", record)
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return len(statements)


def test_snapshot_query_count_does_not_grow_with_spots(client, garden):
    plants = [client.post("/api/v1/plants", json={"common_name": f"Plant {i}", "min_temp": i}).json() for i in range(3)]

    def add_spots(n):
        for _ in range(n):
            i = len(client.get("/api/v1/spots").json())
            spot = client.post(
                "/api/v1/spots", json={"area_id": garden["living"]["id"], "name": f"Shelf {i}", "position_count": 2}
            ).json()
            positions = client.get(f"/api/v1/spots/{spot['id']}/positions").json()
            placed = [
                _instance(client, plants[i % 3]["id"], position_id=positions[0]["id"]),
                _instance(client, plants[(i + 1) % 3]["id"], spot_id=spot["id"], quantity=2),
            ]
            for inst in placed:
                for event_type in ("watered", "fed", "note", "watered"):
                    client.post("/api/v1/events", json={"instance_id": inst["id"], "event_type": event_type})

    def fetch():
        assert client.get(SNAPSHOT).status_code == 200

    add_spots(2)
    small = _count_statements(fetch)
    add_spots(8)
    assert len(client.get(SNAPSHOT).json()["spots"]) == 12
    assert _count_statements(fetch) == small
    assert small <= 12, small
    assert any(s["last_events"]["watered"] for s in client.get(SNAPSHOT).json()["spots"])


# ---- Last events ------------------------------------------------------------


def _log(client, instance_id, event_type, ago):
    when = (utcnow() - ago).isoformat()
    r = client.post("/api/v1/events", json={"instance_id": instance_id, "event_type": event_type, "occurred_at": when})
    assert r.status_code == 201, r.text
    return r.json()["occurred_at"]


def _last_events(client, spot_id, **params):
    return next(s for s in client.get(SNAPSHOT, params=params).json()["spots"] if s["id"] == spot_id)["last_events"]


CARE_KEYS = {"watered", "fed", "pruned", "pest_disease", "treated", "flowered", "fruited", "harvested", "note"}


def test_last_events_latest_across_spot_instances(client, planted):
    _log(client, planted["monty"]["id"], "watered", timedelta(days=1))
    recent = _log(client, planted["ferns"]["id"], "watered", timedelta(hours=1))
    _log(client, planted["ferns"]["id"], "watered", timedelta(days=3))
    _log(client, planted["ferns"]["id"], "photo", timedelta(minutes=5))
    last = _last_events(client, planted["sill"]["id"])
    assert set(last) == CARE_KEYS  # no system types, no photo
    assert last["watered"] == recent and last["fed"] is None
    assert all(v is None for k, v in last.items() if k != "watered")


def test_last_events_follow_current_occupants(client, planted):
    sill, bed = planted["sill"]["id"], planted["bed"]["id"]
    # retired instance on the sill: its events no longer count
    dead = _instance(client, planted["fern"]["id"], spot_id=sill)
    _log(client, dead["id"], "fed", timedelta(hours=1))
    client.post(f"/api/v1/instances/{dead['id']}/retire", json={"status": "dead"})
    # Monty leaves the sill for the bed, taking its history with it
    watered = _log(client, planted["monty"]["id"], "watered", timedelta(hours=2))
    client.post(f"/api/v1/instances/{planted['monty']['id']}/move", json={"spot_id": bed})

    assert _last_events(client, sill)["fed"] is None
    assert _last_events(client, sill)["watered"] is None
    assert _last_events(client, bed)["watered"] == watered  # from before it moved in


def test_last_events_empty_and_archived_spots(client, planted):
    shed = client.post("/api/v1/spots", json={"area_id": planted["garden"]["id"], "name": "Shed", "archived": True})
    client.post(f"/api/v1/instances/{planted['bed_fern']['id']}/retire", json={"status": "dead"})
    assert _last_events(client, planted["bed"]["id"]) == dict.fromkeys(CARE_KEYS)
    assert _last_events(client, shed.json()["id"], include_archived=True) == dict.fromkeys(CARE_KEYS)


# ---- Server id --------------------------------------------------------------


def test_server_id_is_stable_across_restarts(client, settings):
    from app.main import create_app

    first = client.get(SNAPSHOT).json()["server"]["id"]
    assert (settings.data_dir / ".server_id").read_text().strip() == first
    restarted = TestClient(create_app(settings))
    restarted.post("/api/v1/auth/login", json={"username": "admin", "password": "password123"})
    assert restarted.get(SNAPSHOT).json()["server"]["id"] == first
    assert "server" not in client.get("/api/v1/health").json()


def test_server_id_env_override_wins(client, settings, monkeypatch):
    from app import config
    from app.main import create_app

    client.get(SNAPSHOT)  # creates the file
    monkeypatch.setenv("PLANTASAURUS_SERVER_ID", "my-fixed-id")
    config.get_settings.cache_clear()
    app = TestClient(create_app(config.get_settings()))
    app.post("/api/v1/auth/login", json={"username": "admin", "password": "password123"})
    assert app.get(SNAPSHOT).json()["server"]["id"] == "my-fixed-id"


def test_server_id_survives_backup_and_restore(client, settings, planted):
    import zipfile

    before = client.get(SNAPSHOT).json()
    backup = _make_backup(client)
    with zipfile.ZipFile(settings.data_dir / "backups" / backup["filename"]) as zf:
        assert not any(".server_id" in n for n in zf.namelist())
        assert before["server"]["id"] not in zf.read("manifest.json").decode()
    client.post("/api/v1/plants", json={"common_name": "Added later"})
    assert client.post(f"/api/v1/backups/{backup['id']}/restore").status_code == 200
    after = client.get(SNAPSHOT).json()
    assert after["server"]["id"] == before["server"]["id"]
    # primary keys come back unchanged, so HA entity ids stay valid
    assert [(s["id"], s["area_id"], [o["instance_id"] for o in s["occupants"]]) for s in after["spots"]] == [
        (s["id"], s["area_id"], [o["instance_id"] for o in s["occupants"]]) for s in before["spots"]
    ]
    assert [p["id"] for p in after["plants"]] == [p["id"] for p in before["plants"]]


# ---- Spot events ------------------------------------------------------------


def _spot_events(client, spot_id, **body):
    return client.post(f"/api/v1/spots/{spot_id}/events", json={"event_type": "watered", **body})


def test_spot_event_logs_one_per_active_instance(client, planted):
    sill = planted["sill"]["id"]
    moved = _instance(client, planted["fern"]["id"], spot_id=sill)
    client.post(f"/api/v1/instances/{moved['id']}/move", json={"spot_id": planted["bed"]["id"]})
    dead = _instance(client, planted["fern"]["id"], spot_id=sill)
    client.post(f"/api/v1/instances/{dead['id']}/retire", json={"status": "dead"})

    r = _spot_events(client, sill, notes="Irrigation: Front Lawn Zone", data={"zone": "zone1"})
    assert r.status_code == 200, r.text
    events = r.json()
    assert [e["instance_id"] for e in events] == [planted["ferns"]["id"], planted["monty"]["id"]]
    me = client.get("/api/v1/auth/me").json()
    assert all(
        e["event_type"] == "watered" and e["notes"] == "Irrigation: Front Lawn Zone" and e["data"] == {"zone": "zone1"}
        and e["user_id"] == me["id"] and e["id"]
        for e in events
    )
    assert len({e["occurred_at"] for e in events}) == 1
    timeline = client.get("/api/v1/events", params={"instance_id": planted["monty"]["id"], "event_type": "watered"})
    assert timeline.json()["total"] == 1
    assert client.get("/api/v1/events", params={"instance_id": moved["id"], "event_type": "watered"}).json()["total"] == 0


def test_spot_event_validation(client, planted):
    sill = planted["sill"]["id"]
    r = _spot_events(client, sill, event_type="moved")
    assert r.status_code == 422 and "/instances/{id}/move" in r.json()["detail"]
    future = (utcnow() + timedelta(hours=1)).isoformat()
    r = _spot_events(client, sill, occurred_at=future)
    assert r.status_code == 422 and "future" in r.json()["detail"]
    assert _spot_events(client, 9999).status_code == 404
    assert client.get("/api/v1/events", params={"event_type": "watered"}).json()["total"] == 0

    past = (utcnow() - timedelta(days=1)).replace(tzinfo=None).isoformat()  # naive is taken as UTC
    [first, _] = _spot_events(client, sill, occurred_at=past, event_type="fed").json()
    assert first["occurred_at"].startswith(past[:16])


def test_spot_event_empty_and_archived_spots(client, planted):
    shed = client.post("/api/v1/spots", json={"area_id": planted["garden"]["id"], "name": "Shed", "archived": True})
    r = _spot_events(client, shed.json()["id"])
    assert r.status_code == 200 and r.json() == []


def test_spot_event_subset_of_instances(client, planted):
    sill = planted["sill"]["id"]
    [event] = _spot_events(client, sill, instance_ids=[planted["monty"]["id"]]).json()
    assert event["instance_id"] == planted["monty"]["id"]
    r = _spot_events(client, sill, instance_ids=[planted["monty"]["id"], planted["bed_fern"]["id"]])
    assert r.status_code == 422 and str(planted["bed_fern"]["id"]) in r.json()["detail"]


# ---- Auth -------------------------------------------------------------------


def test_bearer_token_and_session_both_work(client, planted):
    token = client.post("/api/v1/tokens", json={"name": "ha"}).json()["token"]
    bare = TestClient(client.app)  # no session cookie
    assert bare.get(SNAPSHOT).status_code == 401
    assert _spot_events(bare, planted["sill"]["id"]).status_code == 401

    headers = {"Authorization": f"Bearer {token}"}
    assert bare.get(SNAPSHOT, headers=headers).json()["server"] == client.get(SNAPSHOT).json()["server"]
    r = bare.post(f"/api/v1/spots/{planted['sill']['id']}/events", json={"event_type": "watered"}, headers=headers)
    assert r.status_code == 200 and len(r.json()) == 2


def test_mcp_tools(client, planted):
    import asyncio

    from fastmcp import Client

    from app.mcp_server import Backend, build_server

    token = client.post("/api/v1/tokens", json={"name": "mcp"}).json()["token"]
    mcp = build_server(Backend.in_process(client.app, token))

    async def go():
        async with Client(mcp) as c:
            snap = (await c.call_tool("get_homeassistant_snapshot", {})).data
            events = (await c.call_tool("log_spot_event", {"spot_id": planted["sill"]["id"], "event_type": "fed",
                                                           "notes": "tomato feed"})).data
            return snap, events

    snap, events = asyncio.run(go())
    assert snap["api_version"] == 1 and len(snap["spots"]) == 2
    assert [e["event_type"] for e in events] == ["fed", "fed"]
