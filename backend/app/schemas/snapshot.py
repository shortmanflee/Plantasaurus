"""The one-call payload the Home Assistant integration polls (`GET /homeassistant/snapshot`)."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import ResponseModel
from app.schemas.homeassistant import HAIssue
from app.schemas.location import AreaRead, OccupantSummary, SpotRead
from app.services.ranges import MetricBounds

# Bump only on breaking changes to the snapshot payload.
SNAPSHOT_API_VERSION = 1


class SnapshotServer(ResponseModel):
    id: str = Field(description="Stable for the life of the server; survives restarts and restores")
    version: str


class SnapshotSpotRanges(ResponseModel):
    plant_count: int = Field(description="Distinct plants (species/cultivars) currently in the spot")
    metrics: list[MetricBounds]


class SnapshotSpot(SpotRead):
    occupants: list[OccupantSummary] = Field(description="Active instances here, by plant name then instance id")
    ranges: SnapshotSpotRanges
    last_events: dict[str, datetime | None] = Field(
        description="Latest occurred_at per care event type (every type a user can log except photo) across the "
        "instances currently active in this spot, including events from before they moved here. Every key is "
        "always present; null means never."
    )


class RangeBounds(ResponseModel):
    min: float | None
    max: float | None


class PlantRanges(ResponseModel):
    """A plant's own care ranges. Keys match the metric names used in spot ranges, plus light."""

    temperature: RangeBounds
    soil_moisture: RangeBounds
    soil_ec: RangeBounds
    air_humidity: RangeBounds
    light_lux: RangeBounds
    light_mmol: RangeBounds


class SnapshotPlant(ResponseModel):
    id: int
    common_name: str
    scientific_name: str | None
    cultivar: str | None
    category: str | None
    openplantbook_pid: str | None
    image_media_id: int | None
    sun_preference: str | None
    water_needs: str | None
    ranges: PlantRanges
    active_instance_count: int = Field(description="Sum of quantity across active instances")
    active_instance_rows: int = Field(description="Number of active instances")
    spot_ids: list[int] = Field(description="Spots where the plant currently has active instances")


class HASnapshot(ResponseModel):
    api_version: Literal[1] = SNAPSHOT_API_VERSION
    server: SnapshotServer
    generated_at: datetime
    areas: list[AreaRead]
    spots: list[SnapshotSpot] = Field(description="Ordered by area, then spot sort order and name")
    plants: list[SnapshotPlant] = Field(description="Every plant, including ones with no active instances")
    issues: list[HAIssue]
