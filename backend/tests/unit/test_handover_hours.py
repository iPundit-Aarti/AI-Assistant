"""Business hours (task 10.4, DESIGN §15.3 `handover.hours`): when a person can be asked
for. Pure: the clock is a parameter."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from lumen.config import BusinessHours, HandoverSettings
from lumen.handover.desk import in_hours

# Monday 2026-12-07 in India (UTC+05:30), Monday to Friday 09:30-18:30.
OFFICE = BusinessHours(
    timezone="Asia/Kolkata",
    days={day: "09:30-18:30" for day in ("mon", "tue", "wed", "thu", "fri")},
)


def utc(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def test_no_business_hours_means_always_open() -> None:
    assert HandoverSettings().hours is None
    assert in_hours(None, utc(13, 3)) is True  # a Sunday night


def test_open_inside_the_hours_in_the_set_time_zone() -> None:
    assert in_hours(OFFICE, utc(7, 4, 0)) is True  # Monday 09:30 in India
    assert in_hours(OFFICE, utc(7, 12, 59)) is True  # Monday 18:29 in India


def test_closed_before_after_and_on_days_without_hours() -> None:
    assert in_hours(OFFICE, utc(7, 3, 59)) is False  # Monday 09:29 in India
    assert in_hours(OFFICE, utc(7, 13, 0)) is False  # Monday 18:30: the end is excluded
    assert in_hours(OFFICE, utc(12, 6, 0)) is False  # Saturday 11:30 in India
    # Friday 23:00 UTC is already Saturday 04:30 in India.
    assert in_hours(OFFICE, utc(11, 23, 0)) is False


def test_hours_with_no_days_are_never_open() -> None:
    assert in_hours(BusinessHours(timezone="UTC", days={}), utc(7, 12)) is False


@pytest.mark.parametrize(
    "hours",
    [
        {"timezone": "Mars/Olympus_Mons", "days": {}},
        {"timezone": "UTC", "days": {"monday": "09:00-17:00"}},
        {"timezone": "UTC", "days": {"mon": "9-17"}},
        {"timezone": "UTC", "days": {"mon": "25:00-26:00"}},
        {"timezone": "UTC", "days": {"mon": "17:00-09:00"}},  # the end must come after
        {"timezone": "UTC", "days": {"mon": "09:00-09:00"}},
    ],
)
def test_wrong_business_hours_are_refused(hours: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        HandoverSettings.model_validate({"hours": hours})


def test_support_email_must_look_like_an_address() -> None:
    assert HandoverSettings(support_email="help@example.com").support_email == "help@example.com"
    assert HandoverSettings().support_email == ""
    with pytest.raises(ValidationError):
        HandoverSettings(support_email="not an address")
