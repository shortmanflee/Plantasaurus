"""Rules shared by every endpoint that logs care/observation events."""

from datetime import datetime

from fastapi import HTTPException, status

from app.db import as_utc, utcnow
from app.models.enums import SYSTEM_EVENT_TYPES, EventType

_ACTION_HINT = (
    "'{t}' events change placement, status or assessments and must be created via the "
    "/instances/{{id}}/move|transplant|repot|retire|revive|propagate|assess endpoints"
)


def check_care_event(event_type: EventType, occurred_at: datetime | None) -> datetime:
    """Refuse lifecycle event types and future times; returns when the event happened (UTC)."""
    if event_type in SYSTEM_EVENT_TYPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _ACTION_HINT.format(t=event_type.value))
    when = as_utc(occurred_at) if occurred_at else utcnow()
    if when > utcnow():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "occurred_at cannot be in the future")
    return when
