import pytest

from tests.test_homeassistant import connected, fake_ha  # noqa: F401  (fixtures)


def _plant(client, name, **ranges):
    return client.post("/api/v1/plants", json={"common_name": name, **ranges}).json()


def _place(client, plant, spot):
    r = client.post("/api/v1/instances", json={"plant_id": plant["id"], "spot_id": spot["id"]})
    assert r.status_code == 201, r.text
    return r.json()


def _metrics(client, spot):
    r = client.get(f"/api/v1/spots/{spot['id']}/ranges")
    assert r.status_code == 200, r.text
    return {m["metric"]: m for m in r.json()["metrics"]}


def test_empty_spot_has_no_ranges(client, garden):
    data = client.get(f"/api/v1/spots/{garden['sill']['id']}/ranges").json()
    assert data["plant_count"] == 0
    assert [m["metric"] for m in data["metrics"]] == ["temperature", "soil_moisture", "soil_ec", "air_humidity"]
    assert all(m["min"] is None and m["max"] is None and not m["conflict"] for m in data["metrics"])
    assert client.get("/api/v1/spots/9999/ranges").status_code == 404


def test_ranges_are_the_overlap_of_plants_here(client, garden):
    sill = garden["sill"]
    a = _plant(client, "Fern", min_temp=12, max_temp=28, min_soil_moist=30, max_soil_moist=60,
               min_env_humid=50, max_env_humid=90, min_soil_ec=350, max_soil_ec=2000)
    b = _plant(client, "Calathea", min_temp=16, max_temp=30, min_soil_moist=25, max_soil_moist=60,
               min_env_humid=60, max_env_humid=85)
    _place(client, a, sill)
    _place(client, a, sill)  # a second instance of the same plant doesn't count twice
    _place(client, b, sill)
    _place(client, _plant(client, "Elsewhere", min_temp=40, max_temp=50), garden["bed"])

    data = client.get(f"/api/v1/spots/{sill['id']}/ranges").json()
    assert data["plant_count"] == 2
    m = {x["metric"]: x for x in data["metrics"]}
    t = m["temperature"]
    assert (t["min"], t["max"], t["conflict"], t["unit"]) == (16, 28, False, "°C")
    assert t["min_limited_by"] == [b["id"]] and t["max_limited_by"] == [a["id"]]
    assert (m["soil_moisture"]["min"], m["soil_moisture"]["max"]) == (30, 60)
    assert sorted(m["soil_moisture"]["max_limited_by"]) == sorted([a["id"], b["id"]])  # tie
    assert (m["air_humidity"]["min"], m["air_humidity"]["max"]) == (60, 85)
    # a plant without data for a metric is listed but doesn't constrain it
    ec = m["soil_ec"]
    assert (ec["min"], ec["max"]) == (350, 2000)
    assert {p["plant_name"]: p["max"] for p in ec["plants"]} == {"Calathea": None, "Fern": 2000}
    assert [x["source"] for x in data["metrics"]] == ["plant_monitor"] * 3 + ["humidity_monitor"]


def test_conflicting_ranges_are_flagged(client, garden):
    sill = garden["sill"]
    _place(client, _plant(client, "Cactus", min_soil_moist=5, max_soil_moist=20), sill)
    _place(client, _plant(client, "Bog plant", min_soil_moist=60, max_soil_moist=90), sill)
    sm = _metrics(client, sill)["soil_moisture"]
    assert (sm["min"], sm["max"], sm["conflict"]) == (60, 20, True)


def test_ended_plants_are_ignored(client, garden):
    sill = garden["sill"]
    inst = _place(client, _plant(client, "Basil", min_temp=15, max_temp=30), sill)
    assert _metrics(client, sill)["temperature"]["min"] == 15
    r = client.post(f"/api/v1/instances/{inst['id']}/retire", json={"status": "dead"})
    assert r.status_code == 200, r.text
    assert _metrics(client, sill)["temperature"]["min"] is None


@pytest.mark.usefixtures("fake_ha")
def test_ranges_name_the_measuring_devices(connected, garden):
    sill = garden["sill"]
    connected.patch(f"/api/v1/spots/{sill['id']}", json={"plant_monitor_device_id": "mon1"})
    connected.patch(f"/api/v1/areas/{garden['living']['id']}", json={"humidity_monitor_device_id": "hum1"})
    m = _metrics(connected, sill)
    assert m["temperature"]["sensor"]["device_id"] == "mon1"
    assert m["soil_ec"]["sensor"]["device_id"] == "mon1"
    assert m["air_humidity"]["sensor"]["device_id"] == "hum1"
    assert _metrics(connected, garden["bed"])["air_humidity"]["sensor"] is None
