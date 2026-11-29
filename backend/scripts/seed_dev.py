"""Create a ready-to-use data dir for debugging: an admin user, areas, spots, plants and instances.

Usage (from backend/):
    .venv/bin/python scripts/seed_dev.py [--data-dir data-dev] [--reset]

Without --reset an already-seeded data dir is left alone, so restarts keep your changes.

Integrations come from the repo-root .env (same file the launch configs use):
  * Open Plantbook: with PLANTASAURUS_OPB_CLIENT_ID/SECRET set, a few plants are imported from OPB
    (real care ranges and images); otherwise they are created locally with hand-filled ranges.
  * Home Assistant: with PLANTASAURUS_HA_URL/TOKEN set, devices are synced from your HA and the
    first labelled ones are assigned to spots. Otherwise fake devices are written to the device
    cache so the HA parts of the UI have something to show (no background sync runs without a
    connection, so they stay put).
"""

import argparse
import os
import shutil
import sys
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
warnings.filterwarnings("ignore")

USERNAME, PASSWORD = "admin", "admin1234"

AREAS = [
    {"name": "Living Room", "environment": "indoor", "description": "South-facing lounge"},
    {"name": "Back Garden", "environment": "outdoor"},
    {"name": "Greenhouse", "environment": "greenhouse"},
]
# (area, spot payload)
SPOTS = [
    ("Living Room", {"name": "Windowsill", "spot_type": "windowsill", "aspect": "S", "sun_exposure": "full_sun",
                     "near_window": True, "is_container": True, "position_count": 3}),
    ("Living Room", {"name": "Bookshelf", "spot_type": "shelf", "sun_exposure": "shade", "humidity_level": "low"}),
    ("Back Garden", {"name": "Flowerbed", "spot_type": "flowerbed", "aspect": "N", "sun_exposure": "part_shade",
                     "soil_type": "clay"}),
    ("Back Garden", {"name": "Veg Bed", "spot_type": "raised_bed", "aspect": "S", "sun_exposure": "full_sun",
                     "position_count": 4}),
    ("Greenhouse", {"name": "Staging", "spot_type": "shelf", "humidity_level": "high", "is_container": True,
                    "position_count": 6}),
]
# OPB pid, display name, and local fallback fields when OPB isn't configured.
PLANTS = [
    ("monstera deliciosa", "Monstera", {"category": "Araceae", "min_temp": 12, "max_temp": 32,
     "min_env_humid": 40, "max_env_humid": 80, "min_soil_moist": 15, "max_soil_moist": 60,
     "min_light_lux": 1500, "max_light_lux": 30000}),
    ("sansevieria trifasciata", "Snake Plant", {"category": "Asparagaceae", "min_temp": 10, "max_temp": 35,
     "min_env_humid": 20, "max_env_humid": 70, "min_soil_moist": 7, "max_soil_moist": 50,
     "min_light_lux": 500, "max_light_lux": 40000}),
    ("solanum lycopersicum", "Tomato", {"category": "Solanaceae", "min_temp": 10, "max_temp": 35,
     "min_env_humid": 30, "max_env_humid": 80, "min_soil_moist": 20, "max_soil_moist": 60,
     "min_light_lux": 4000, "max_light_lux": 80000}),
    ("lavandula angustifolia", "Lavender", {"category": "Lamiaceae", "min_temp": -10, "max_temp": 35,
     "min_env_humid": 20, "max_env_humid": 60, "min_soil_moist": 10, "max_soil_moist": 45,
     "min_light_lux": 4000, "max_light_lux": 90000}),
    ("ocimum basilicum", "Basil", {"category": "Lamiaceae", "min_temp": 10, "max_temp": 35,
     "min_env_humid": 30, "max_env_humid": 80, "min_soil_moist": 20, "max_soil_moist": 60,
     "min_light_lux": 3000, "max_light_lux": 60000}),
]
# (plant name, spot name, position label or None, nickname, days ago acquired)
INSTANCES = [
    ("Monstera", "Windowsill", "1", "Big Monty", 400),
    ("Basil", "Windowsill", "2", None, 30),
    ("Snake Plant", "Bookshelf", None, None, 200),
    ("Lavender", "Flowerbed", None, "Hedge row", 600),
    ("Tomato", "Veg Bed", "1", "Gardener's Delight", 60),
    ("Tomato", "Veg Bed", "2", "Sungold", 60),
    ("Basil", "Staging", "1", "Seedlings", 14),
]

FAKE_HA = {
    "zones": ["fake_zone_garden", "fake_zone_veg"],
    "monitors": ["fake_monitor_1", "fake_monitor_2"],
    "humidity": ["fake_hygro_lounge"],
    "devices": [
        {"id": "fake_zone_garden", "name": "Garden Zone", "area": "Garden", "entities": ["switch.garden_zone"]},
        {"id": "fake_zone_veg", "name": "Veg Bed Zone", "area": "Garden", "entities": ["switch.veg_zone"]},
        {"id": "fake_monitor_1", "name": "Flower Care 1", "area": "Living Room",
         "entities": ["sensor.flower_care_1_moisture", "sensor.flower_care_1_illuminance"]},
        {"id": "fake_monitor_2", "name": "Flower Care 2", "area": "Greenhouse",
         "entities": ["sensor.flower_care_2_moisture"]},
        {"id": "fake_hygro_lounge", "name": "Lounge Thermo-Hygrometer", "area": "Living Room",
         "entities": ["sensor.lounge_humidity", "sensor.lounge_temperature"]},
    ],
}


def ok(resp, *codes: int):
    if resp.status_code not in (codes or (200, 201)):
        raise SystemExit(f"{resp.request.method} {resp.request.url.path} -> {resp.status_code}: {resp.text}")
    return resp.json() if resp.content else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=BACKEND / "data-dev")
    parser.add_argument("--reset", action="store_true", help="wipe the data dir and seed again")
    args = parser.parse_args()
    data_dir = args.data_dir.resolve()

    if args.reset and data_dir.exists():
        shutil.rmtree(data_dir)
    if (data_dir / "plantasaurus.db").exists():
        print(f"Dev data already present in {data_dir} (use --reset to start over)")
        return

    from dotenv import load_dotenv

    load_dotenv(BACKEND.parent / ".env")
    os.environ["PLANTASAURUS_DATA_DIR"] = str(data_dir)
    os.environ["PLANTASAURUS_HA_SYNC_INTERVAL_SECONDS"] = "0"  # no background loop while seeding

    from fastapi.testclient import TestClient

    from app.config import get_settings
    from app.db import new_session
    from app.main import create_app
    from app.services import homeassistant as ha

    settings = get_settings()
    api = TestClient(create_app(settings))
    ok(api.post("/api/v1/auth/setup", json={"username": USERNAME, "display_name": "Dev Admin", "password": PASSWORD}))

    # --- Home Assistant devices ------------------------------------------------------------
    with new_session() as db:
        if ha.resolve_connection(ha.get_config(db)) is not None:
            ha_mode = "real"
            ok(api.post("/api/v1/homeassistant/sync"))
        else:
            ha_mode = "fake"
            ha.apply_snapshot(db, FAKE_HA, ha._assigned(db))
            db.commit()

    def devices(role: str) -> list[str]:
        return [d["device_id"] for d in ok(api.get("/api/v1/homeassistant/devices", params={"role": role, "refresh": False}))]

    zones, monitors, hygros = devices("irrigation_zone"), devices("plant_monitor"), devices("humidity_monitor")

    # --- Locations -------------------------------------------------------------------------
    areas = {}
    for payload in AREAS:
        if payload["name"] == "Living Room" and hygros:
            payload = {**payload, "humidity_monitor_device_id": hygros[0]}
        areas[payload["name"]] = ok(api.post("/api/v1/areas", json=payload))

    spot_devices = {
        "Flowerbed": {"irrigation_zone_device_id": zones[0] if zones else None},
        "Veg Bed": {"irrigation_zone_device_id": zones[1] if len(zones) > 1 else (zones[0] if zones else None)},
        "Windowsill": {"plant_monitor_device_id": monitors[0] if monitors else None},
        "Staging": {"plant_monitor_device_id": monitors[1] if len(monitors) > 1 else None},
    }
    spots, positions = {}, {}
    for area_name, payload in SPOTS:
        extra = {k: v for k, v in spot_devices.get(payload["name"], {}).items() if v}
        spot = ok(api.post("/api/v1/spots", json={**payload, **extra, "area_id": areas[area_name]["id"]}))
        spots[spot["name"]] = spot
        for pos in ok(api.get(f"/api/v1/spots/{spot['id']}/positions")):
            positions[(spot["name"], pos["label"])] = pos["id"]

    # --- Plants ----------------------------------------------------------------------------
    opb_mode = "real" if ok(api.get("/api/v1/openplantbook/status")).get("configured") else "local"
    plants = {}
    for pid, name, fallback in PLANTS:
        plant = None
        if opb_mode == "real":
            r = api.post("/api/v1/plants/import-opb", json={"pid": pid, "common_name": name})
            if r.status_code == 201:
                plant = r.json()
            else:
                print(f"  OPB import of {pid!r} failed ({r.status_code}); creating it locally")
        if plant is None:
            plant = ok(api.post("/api/v1/plants", json={"common_name": name, "scientific_name": pid, **fallback}))
        plants[name] = plant

    # --- Instances, with a bit of history --------------------------------------------------
    now = datetime.now(timezone.utc)
    instances = []
    for plant_name, spot_name, pos_label, nickname, days in INSTANCES:
        target = {"position_id": positions[(spot_name, pos_label)]} if pos_label else {"spot_id": spots[spot_name]["id"]}
        instances.append(ok(api.post("/api/v1/instances", json={
            "plant_id": plants[plant_name]["id"], "nickname": nickname, "source": "bought",
            "occurred_at": (now - timedelta(days=days)).isoformat(), **target,
        })))
    monty, _, snake, *_ = instances
    ok(api.post(f"/api/v1/instances/{monty['id']}/repot", json={
        "occurred_at": (now - timedelta(days=100)).isoformat(), "pot_size": "30cm", "soil": "aroid mix"}))
    ok(api.post("/api/v1/assessments", json={
        "instance_id": monty["id"], "health": 4, "vigour": 5, "overall": 4,
        "would_buy_again": "yes", "would_keep_location": "yes", "notes": "New leaf every few weeks"}))
    ok(api.post(f"/api/v1/instances/{snake['id']}/retire", json={
        "status": "dead", "reason": "overwatering",
        "final_assessment": {"health": 1, "overall": 2, "would_buy_again": "maybe", "would_keep_location": "try_elsewhere"}}))

    print(f"Seeded {data_dir}")
    print(f"  login: {USERNAME} / {PASSWORD}")
    print(f"  Open Plantbook: {opb_mode}   Home Assistant devices: {ha_mode}")


if __name__ == "__main__":
    main()
