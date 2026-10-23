"""Pydantic request/response models for the JSON API."""

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, PlainSerializer


class RequestModel(BaseModel):
    """Base for request bodies: unknown fields are rejected, not silently ignored.

    Validated from raw JSON in strict mode: ISO date strings parse as dates and
    integers are accepted for floats, but "3" is not a number and true is not 1.
    """

    model_config = ConfigDict(extra="forbid", strict=True)


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def dump(cls, obj: Any) -> dict[str, Any]:
        """ORM object or dict -> JSON-ready dict (ISO dates)."""
        return cls.model_validate(obj).model_dump(mode="json")


# Stored timestamps are naive UTC (SQLite has no tz type); say so on the wire.
UTCDateTime = Annotated[
    datetime, PlainSerializer(lambda dt: dt.isoformat(timespec="seconds") + "Z", return_type=str)
]
