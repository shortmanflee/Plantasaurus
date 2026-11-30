"""Home Assistant integration: discover labelled devices and watch assigned ones.

Devices are found by label through HA's template API (`POST /api/template`), which exposes
the device and label registries over plain REST. That needs a token from an admin user.
"""

import hashlib
import json
import logging
import os
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import httpx
from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app import __version__
from app.config import get_settings, resolve_server_id
from app.db import utcnow
from app.models import (
    Area,
    HAConfig,
    HADevice,
    InstanceEvent,
    Plant,
    PlantInstance,
    Spot,
)
from app.models.enums import CARE_EVENT_TYPES, InstanceStatus
from app.models.homeassistant import ROLE_FLAGS, DeviceRole, device_problem
from app.schemas.location import AreaRead, OccupantSummary, SpotRead
from app.schemas.snapshot import (
    HASnapshot,
    PlantRanges,
    SnapshotPlant,
    SnapshotServer,
    SnapshotSpot,
    SnapshotSpotRanges,
)
from app.services.ranges import METRICS, MetricBounds, ranges_for_spots

log = logging.getLogger("plantasaurus.homeassistant")

ROLES: tuple[DeviceRole, ...] = ("irrigation_zone", "plant_monitor", "humidity_monitor")
ROLE_LABELS = {"irrigation_zone": "irrigation zone", "plant_monitor": "plant monitor", "humidity_monitor": "humidity monitor"}
# Spot roles are assigned per spot; area roles per area (and inherited by the area's spots).
SPOT_ROLES: tuple[DeviceRole, ...] = ("irrigation_zone", "plant_monitor")
AREA_ROLES: tuple[DeviceRole, ...] = ("humidity_monitor",)
NOTIFICATION_ID = "plantasaurus_missing_devices"
SUPERVISOR_URL = "http://supervisor/core"

DEVICES_TEMPLATE = """
{%- set zones = label_devices(zone_label) -%}
{%- set monitors = label_devices(monitor_label) -%}
{%- set humidity = label_devices(humidity_label) -%}
{%- set ns = namespace(devices=[]) -%}
{%- for d in (zones + monitors + humidity + check_ids) | unique -%}
  {%- if device_attr(d, 'id') -%}
    {%- set ns.devices = ns.devices + [{
      "id": d,
      "name": device_attr(d, 'name_by_user') or device_attr(d, 'name'),
      "area": area_name(d),
      "manufacturer": device_attr(d, 'manufacturer'),
      "model": device_attr(d, 'model'),
      "entities": device_entities(d)
    }] -%}
  {%- endif -%}
{%- endfor -%}
{{ {"zones": zones, "monitors": monitors, "humidity": humidity, "devices": ns.devices} | tojson }}
"""


class HAError(Exception):
    pass


@dataclass
class Connection:
    url: str
    token: str
    source: Literal["settings", "environment", "supervisor"]


def get_config(db: Session) -> HAConfig:
    config = db.get(HAConfig, 1)
    if config is None:
        config = HAConfig(id=1)
        db.add(config)
        db.flush()
    return config


def resolve_connection(config: HAConfig) -> Connection | None:
    """UI settings win, then PLANTASAURUS_HA_URL/TOKEN, then the add-on supervisor token."""
    if config.url and config.token:
        return Connection(config.url.rstrip("/"), config.token, "settings")
    settings = get_settings()
    if settings.ha_url and settings.ha_token:
        return Connection(settings.ha_url.rstrip("/"), settings.ha_token, "environment")
    if supervisor_token := os.environ.get("SUPERVISOR_TOKEN"):
        return Connection(SUPERVISOR_URL, supervisor_token, "supervisor")
    return None


def _request(conn: Connection, method: str, path: str, body: dict[str, Any]) -> httpx.Response:
    try:
        resp = httpx.request(
            method,
            f"{conn.url}{path}",
            json=body,
            headers={"Authorization": f"Bearer {conn.token}"},
            timeout=15,
        )
    except httpx.HTTPError as exc:
        raise HAError(f"Could not reach Home Assistant at {conn.url}: {exc}") from exc
    if resp.status_code == 401:
        raise HAError("Home Assistant rejected the access token")
    if resp.status_code == 403:
        raise HAError("The access token must belong to a Home Assistant administrator")
    if resp.status_code >= 400:
        raise HAError(f"Home Assistant returned {resp.status_code}: {resp.text[:200]}")
    return resp


def fetch_devices(conn: Connection, config: HAConfig, check_ids: list[str]) -> dict[str, Any]:
    resp = _request(
        conn,
        "POST",
        "/api/template",
        {
            "template": DEVICES_TEMPLATE,
            "variables": {
                "zone_label": config.irrigation_label,
                "monitor_label": config.monitor_label,
                "humidity_label": config.humidity_label,
                "check_ids": check_ids,
            },
        },
    )
    try:
        data = json.loads(resp.text)
        assert isinstance(data, dict) and isinstance(data.get("devices"), list)
    except (ValueError, AssertionError) as exc:
        raise HAError("Unexpected response from Home Assistant's template API") from exc
    return data


def _assigned(db: Session) -> dict[DeviceRole, dict[str, list[int]]]:
    """role -> device_id -> spot ids (for spot roles) or area ids (for area roles)."""
    out: dict[DeviceRole, dict[str, list[int]]] = {role: {} for role in ROLES}
    rows = db.execute(select(Spot.id, Spot.irrigation_zone_device_id, Spot.plant_monitor_device_id)).all()
    for spot_id, zone, monitor in rows:
        if zone:
            out["irrigation_zone"].setdefault(zone, []).append(spot_id)
        if monitor:
            out["plant_monitor"].setdefault(monitor, []).append(spot_id)
    for area_id, humidity in db.execute(select(Area.id, Area.humidity_monitor_device_id)).all():
        if humidity:
            out["humidity_monitor"].setdefault(humidity, []).append(area_id)
    return out


def sync(db: Session, *, notify: bool = True) -> HAConfig:
    """Refresh the device cache from HA and flag assigned devices that have gone.

    If HA can't be reached nothing is flagged: the error is recorded and raised as HAError.
    """
    config = get_config(db)
    conn = resolve_connection(config)
    if conn is None:
        raise HAError("Home Assistant is not configured")
    assigned = _assigned(db)
    assigned_ids = set().union(*(assigned[role] for role in ROLES))
    try:
        data = fetch_devices(conn, config, sorted(assigned_ids))
    except HAError as exc:
        config.last_sync_error = str(exc)
        db.commit()
        raise
    apply_snapshot(db, data, assigned)
    config.last_sync_at = utcnow()
    config.last_sync_error = None
    db.commit()
    if notify:
        notify_issues(db, config, conn)
    return config


def apply_snapshot(db: Session, data: dict[str, Any], assigned: dict[DeviceRole, dict[str, list[int]]]) -> None:
    now = utcnow()
    labelled = {
        "irrigation_zone": set(data.get("zones") or []),
        "plant_monitor": set(data.get("monitors") or []),
        "humidity_monitor": set(data.get("humidity") or []),
    }
    found = {d["id"]: d for d in data["devices"] if isinstance(d, dict) and d.get("id")}
    rows = {row.device_id: row for row in db.scalars(select(HADevice))}

    for device_id, info in found.items():
        row = rows.get(device_id)
        if row is None:
            row = rows[device_id] = HADevice(device_id=device_id)
            db.add(row)
        row.name = info.get("name")
        row.area_name = info.get("area")
        row.manufacturer = info.get("manufacturer")
        row.model = info.get("model")
        row.entities = [e for e in info.get("entities") or [] if isinstance(e, str)]
        row.exists_in_ha = True
        for role in ROLES:
            setattr(row, ROLE_FLAGS[role], device_id in labelled[role])
        row.last_seen_at = now

    for device_id, row in rows.items():
        if device_id not in found:
            row.exists_in_ha = False
            for role in ROLES:
                setattr(row, ROLE_FLAGS[role], False)
        roles = [role for role in ROLES if device_id in assigned[role]]
        if not roles and not any(row.has_role(role) for role in ROLES):
            db.delete(row)  # neither labelled nor in use: forget it
            continue
        broken = any(device_problem(row, role) for role in roles)
        if broken and row.missing_since is None:
            row.missing_since = now
        elif not broken:
            row.missing_since = None


def list_issues(db: Session) -> list[dict[str, Any]]:
    spots = db.scalars(
        select(Spot)
        .where(
            Spot.archived.is_(False),
            or_(Spot.irrigation_zone_device_id.is_not(None), Spot.plant_monitor_device_id.is_not(None)),
        )
        .options(selectinload(Spot.area))
        .order_by(Spot.area_id, Spot.sort_order, Spot.name)
    )
    issues = []
    areas = db.scalars(
        select(Area).where(Area.humidity_monitor_device_id.is_not(None)).order_by(Area.sort_order, Area.name)
    )
    for area in areas:
        ref = area.humidity_monitor
        if ref and ref["problem"]:
            issues.append(
                {
                    "spot_id": None,
                    "spot_name": None,
                    "area_id": area.id,
                    "area_name": area.name,
                    "role": "humidity_monitor",
                    "device_id": ref["device_id"],
                    "device_name": ref["name"],
                    "problem": ref["problem"],
                    "missing_since": ref["missing_since"],
                }
            )
    for spot in spots:
        for role, ref in (("irrigation_zone", spot.irrigation_zone), ("plant_monitor", spot.plant_monitor)):
            if ref and ref["problem"]:
                issues.append(
                    {
                        "spot_id": spot.id,
                        "spot_name": spot.name,
                        "area_id": spot.area_id,
                        "area_name": spot.area.name,
                        "role": role,
                        "device_id": ref["device_id"],
                        "device_name": ref["name"],
                        "problem": ref["problem"],
                        "missing_since": ref["missing_since"],
                    }
                )
    return issues


def _plant_ranges(plant: Plant) -> PlantRanges:
    bounds = {spec.metric: (spec.min_field, spec.max_field) for spec in METRICS}
    bounds |= {"light_lux": ("min_light_lux", "max_light_lux"), "light_mmol": ("min_light_mmol", "max_light_mmol")}
    return PlantRanges(
        **{key: {"min": getattr(plant, lo), "max": getattr(plant, hi)} for key, (lo, hi) in bounds.items()}
    )


def _last_events_by_spot(db: Session, spot_of: dict[int, int]) -> dict[int, dict[str, datetime]]:
    """Latest care event of each type per spot, over the instances now in it, in one grouped query."""
    if not spot_of:
        return {}
    latest: dict[int, dict[str, datetime]] = defaultdict(dict)
    rows = db.execute(
        select(InstanceEvent.instance_id, InstanceEvent.event_type, func.max(InstanceEvent.occurred_at))
        .where(InstanceEvent.instance_id.in_(spot_of))
        .where(InstanceEvent.event_type.in_([t.value for t in CARE_EVENT_TYPES]))
        .group_by(InstanceEvent.instance_id, InstanceEvent.event_type)
    )
    for instance_id, event_type, occurred_at in rows:
        spot = latest[spot_of[instance_id]]
        if event_type not in spot or occurred_at > spot[event_type]:
            spot[event_type] = occurred_at
    return latest


def build_snapshot(db: Session, *, include_archived: bool = False, server_id: str | None = None) -> HASnapshot:
    """Everything the Home Assistant integration shows, in one payload.

    Runs a fixed number of queries however many spots, plants and instances there are.
    """
    plants = list(db.scalars(select(Plant)))
    plants_by_id = {p.id: p for p in plants}
    areas = list(
        db.scalars(select(Area).order_by(Area.sort_order, Area.name).options(selectinload(Area.spots)))
    )
    instances = list(
        db.scalars(
            select(PlantInstance)
            .where(PlantInstance.status == InstanceStatus.active.value)
            .options(selectinload(PlantInstance.current_position))
        )
    )

    count: dict[int, int] = defaultdict(int)
    rows: dict[int, int] = defaultdict(int)
    spots_of: dict[int, set[int]] = defaultdict(set)
    occupants: dict[int, list[OccupantSummary]] = defaultdict(list)
    plants_by_spot: dict[int, list[Plant]] = defaultdict(list)
    for inst in instances:
        plant = plants_by_id[inst.plant_id]
        count[plant.id] += inst.quantity
        rows[plant.id] += 1
        if inst.current_spot_id is None:
            continue
        spots_of[plant.id].add(inst.current_spot_id)
        plants_by_spot[inst.current_spot_id].append(plant)
        occupants[inst.current_spot_id].append(
            OccupantSummary(
                instance_id=inst.id,
                plant_id=plant.id,
                plant_name=plant.common_name,
                nickname=inst.nickname,
                quantity=inst.quantity,
                position_id=inst.current_position_id,
                position_label=inst.current_position.label if inst.current_position else None,
            )
        )

    last_events = _last_events_by_spot(db, {i.id: i.current_spot_id for i in instances if i.current_spot_id})
    spots = [spot for area in areas for spot in area.spots if include_archived or not spot.archived]
    ranges = ranges_for_spots(spots, plants_by_spot)
    bounds_fields = set(MetricBounds.model_fields)
    snapshot_spots = [
        SnapshotSpot(
            **SpotRead.model_validate(spot).model_dump(),
            occupants=sorted(occupants.get(spot.id, []), key=lambda o: (o.plant_name.lower(), o.instance_id)),
            ranges=SnapshotSpotRanges(
                plant_count=ranges[spot.id].plant_count,
                metrics=[MetricBounds(**m.model_dump(include=bounds_fields)) for m in ranges[spot.id].metrics],
            ),
            last_events={t.value: last_events.get(spot.id, {}).get(t.value) for t in CARE_EVENT_TYPES},
        )
        for spot in spots
    ]
    snapshot_plants = [
        SnapshotPlant(
            id=p.id,
            common_name=p.common_name,
            scientific_name=p.scientific_name,
            cultivar=p.cultivar,
            category=p.category,
            openplantbook_pid=p.openplantbook_pid,
            image_media_id=p.image_media_id,
            sun_preference=p.sun_preference,
            water_needs=p.water_needs,
            ranges=_plant_ranges(p),
            active_instance_count=count[p.id],
            active_instance_rows=rows[p.id],
            spot_ids=sorted(spots_of[p.id]),
        )
        for p in sorted(plants, key=lambda p: (p.common_name.lower(), p.id))
    ]
    return HASnapshot(
        server=SnapshotServer(id=server_id or resolve_server_id(get_settings()), version=__version__),
        generated_at=utcnow(),
        areas=[AreaRead.model_validate(a) for a in areas],
        spots=snapshot_spots,
        plants=snapshot_plants,
        issues=list_issues(db),
    )


def notify_issues(db: Session, config: HAConfig, conn: Connection) -> None:
    """Mirror the current issues into an HA persistent notification (only when they change)."""
    issues = list_issues(db) if config.notify_in_ha else []
    fingerprint = hashlib.sha1(
        json.dumps(
            sorted((i["area_id"], i["spot_id"] or 0, i["role"], i["device_id"], i["problem"]) for i in issues)
        ).encode()
    ).hexdigest()
    if fingerprint == config.last_notified:
        return
    try:
        if issues:
            lines = [
                f"- **{i['area_name']}{' → ' + i['spot_name'] if i['spot_name'] else ''}**: {ROLE_LABELS[i['role']]} "
                f"“{i['device_name'] or i['device_id']}” "
                + ("was removed from Home Assistant" if i["problem"] == "deleted" else "no longer has its label")
                for i in issues
            ]
            _request(
                conn,
                "POST",
                "/api/services/persistent_notification/create",
                {
                    "notification_id": NOTIFICATION_ID,
                    "title": "Plantasaurus: devices need updating",
                    "message": "\n".join(lines) + "\n\nReassign or remove them on each area or spot in Plantasaurus.",
                },
            )
        elif config.last_notified is not None:
            _request(conn, "POST", "/api/services/persistent_notification/dismiss", {"notification_id": NOTIFICATION_ID})
    except HAError as exc:
        log.warning("Could not update Home Assistant notification: %s", exc)
        return
    config.last_notified = fingerprint if issues else None
    db.commit()


def label_for(config: HAConfig, role: DeviceRole) -> str:
    return {
        "irrigation_zone": config.irrigation_label,
        "plant_monitor": config.monitor_label,
        "humidity_monitor": config.humidity_label,
    }[role]


def validate_assignment(db: Session, owner: Spot | Area | None, role: DeviceRole, device_id: str | None) -> None:
    """Check a device id being set on a spot (or area) is a current, correctly-labelled HA device."""
    if device_id is None:
        return
    current = getattr(owner, f"{role}_device_id") if owner else None
    if device_id == current:
        return  # unchanged; don't block unrelated edits while a device is missing
    device = db.get(HADevice, device_id)
    if device_problem(device, role):
        try:
            sync(db, notify=False)  # maybe it was added in HA since the last sync
        except HAError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        device = db.get(HADevice, device_id)
        if device_problem(device, role):
            label = label_for(get_config(db), role)
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"Device {device_id} is not a Home Assistant device labelled '{label}'",
            )
    if role == "plant_monitor":
        other = db.scalar(
            select(Spot).where(Spot.plant_monitor_device_id == device_id, Spot.id != (owner.id if owner else -1))
        )
        if other is not None:
            area = db.get(Area, other.area_id)
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"That plant monitor is already assigned to {area.name if area else ''} → {other.name}",
            )


def run_background_sync() -> None:
    """One scheduled sync tick, with its own session. Quietly skips when HA isn't set up."""
    from app.db import new_session

    with new_session() as db:
        if resolve_connection(get_config(db)) is None:
            return
        try:
            sync(db)
        except HAError as exc:
            log.warning("Home Assistant sync failed: %s", exc)
