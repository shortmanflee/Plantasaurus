"""Tolerable growing conditions for a spot, from the care ranges of the plants living there.

Each plant's Open Plantbook range says what it tolerates. A spot is only comfortable for all of
its plants inside the overlap of those ranges: the highest minimum up to the lowest maximum. When
the highest minimum is above the lowest maximum, no single value suits every plant (a conflict).

Each metric is paired with the Home Assistant device that measures it: the spot's plant monitor
for temperature, soil moisture and soil EC, and the area's humidity monitor for air humidity.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Plant, PlantInstance, Spot
from app.models.enums import InstanceStatus
from app.schemas.common import ResponseModel as BaseModel
from app.schemas.homeassistant import HADeviceRef

Metric = Literal["temperature", "soil_moisture", "soil_ec", "air_humidity"]
SensorRole = Literal["plant_monitor", "humidity_monitor"]


@dataclass(frozen=True)
class MetricSpec:
    metric: Metric
    label: str
    unit: str
    min_field: str
    max_field: str
    source: SensorRole


METRICS: tuple[MetricSpec, ...] = (
    MetricSpec("temperature", "Temperature", "°C", "min_temp", "max_temp", "plant_monitor"),
    MetricSpec("soil_moisture", "Soil moisture", "%", "min_soil_moist", "max_soil_moist", "plant_monitor"),
    MetricSpec("soil_ec", "Soil EC", "µS/cm", "min_soil_ec", "max_soil_ec", "plant_monitor"),
    MetricSpec("air_humidity", "Air humidity", "%", "min_env_humid", "max_env_humid", "humidity_monitor"),
)


class PlantRange(BaseModel):
    plant_id: int
    plant_name: str
    min: float | None
    max: float | None


class MetricBounds(BaseModel):
    metric: Metric
    label: str
    unit: str
    min: float | None = Field(description="Tolerable lower bound: the highest minimum of the plants here")
    max: float | None = Field(description="Tolerable upper bound: the lowest maximum of the plants here")
    conflict: bool = Field(description="True when the plants' ranges don't overlap, so no value suits them all")
    min_limited_by: list[int] = Field(description="Plant ids whose minimum sets the lower bound")
    max_limited_by: list[int] = Field(description="Plant ids whose maximum sets the upper bound")
    source: SensorRole = Field(description="Which device measures this: the spot's plant monitor or area's humidity monitor")


class MetricRange(MetricBounds):
    plants: list[PlantRange] = Field(description="Every plant here, including those with no range for this metric")
    sensor: HADeviceRef | None


class SpotRanges(BaseModel):
    spot_id: int
    plant_count: int = Field(description="Distinct plants (species/cultivars) currently in the spot")
    metrics: list[MetricRange]


def _bounds(values: list[tuple[int, float]], pick) -> tuple[float | None, list[int]]:
    if not values:
        return None, []
    bound = pick(v for _, v in values)
    return bound, [pid for pid, v in values if v == bound]


def intersect(plants: list[Plant], spec: MetricSpec) -> dict:
    """The overlap of the plants' ranges for one metric."""
    rows = [
        PlantRange(
            plant_id=p.id,
            plant_name=p.common_name,
            min=getattr(p, spec.min_field),
            max=getattr(p, spec.max_field),
        )
        for p in plants
    ]
    lo, lo_by = _bounds([(r.plant_id, r.min) for r in rows if r.min is not None], max)
    hi, hi_by = _bounds([(r.plant_id, r.max) for r in rows if r.max is not None], min)
    return {
        "min": lo,
        "max": hi,
        "conflict": lo is not None and hi is not None and lo > hi,
        "min_limited_by": lo_by,
        "max_limited_by": hi_by,
        "plants": rows,
    }


def distinct_plants(plants) -> list[Plant]:
    """One entry per plant, in the order ranges list them (name, then id)."""
    unique = {p.id: p for p in plants}
    return sorted(unique.values(), key=lambda p: (p.common_name.lower(), p.id))


def current_plants(db: Session, spot_id: int) -> list[Plant]:
    instances = db.scalars(
        select(PlantInstance)
        .where(PlantInstance.current_spot_id == spot_id, PlantInstance.status == InstanceStatus.active.value)
        .options(selectinload(PlantInstance.plant))
    )
    return distinct_plants(inst.plant for inst in instances)


def ranges_for_spots(spots: Iterable[Spot], plants_by_spot: Mapping[int, Iterable[Plant]]) -> dict[int, SpotRanges]:
    """Ranges for many spots at once, from plants already loaded (no queries of its own).

    `plants_by_spot` maps spot id to the plants currently there; duplicates are fine.
    """
    out: dict[int, SpotRanges] = {}
    for spot in spots:
        plants = distinct_plants(plants_by_spot.get(spot.id, ()))
        sensors = {"plant_monitor": spot.plant_monitor, "humidity_monitor": spot.humidity_monitor}
        out[spot.id] = SpotRanges(
            spot_id=spot.id,
            plant_count=len(plants),
            metrics=[
                MetricRange(
                    metric=spec.metric,
                    label=spec.label,
                    unit=spec.unit,
                    source=spec.source,
                    sensor=sensors[spec.source],
                    **intersect(plants, spec),
                )
                for spec in METRICS
            ],
        )
    return out


def spot_ranges(db: Session, spot: Spot) -> SpotRanges:
    return ranges_for_spots([spot], {spot.id: current_plants(db, spot.id)})[spot.id]
