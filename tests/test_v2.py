"""0.2: power, equipment, dosing, the daily brief, the to-do list, the calendar and alert events."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.reefability.const import ALERT_INTERVAL, DOMAIN, SCAN_INTERVAL

from .conftest import FakeApi, setup_entry


def _eid(hass: HomeAssistant, platform: str, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    assert entity_id, unique_id
    return entity_id


def _missing(hass: HomeAssistant, platform: str, unique_id: str) -> bool:
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id) is None


async def test_power_and_equipment(
    hass: HomeAssistant, api: FakeApi, config_entry: MockConfigEntry, extras: dict[int, dict[str, Any]]
) -> None:
    """The tank's power, and a sensor only for devices that report their draw."""
    api.extras = extras
    await setup_entry(hass, config_entry)

    power = hass.states.get(_eid(hass, "sensor", "1_power"))
    assert power.entity_id == "sensor.display_tank_power"
    assert float(power.state) == 164
    assert power.attributes["device_class"] == "power"
    assert power.attributes["unit_of_measurement"] == "W"
    assert power.attributes["measured_watts"] == 42
    assert power.attributes["estimated"] is True
    assert power.attributes["rated_devices"] == [
        {"name": "Heater", "rated_watts": 300},
        {"name": "Skimmer", "rated_watts": 22},
    ]

    pump = hass.states.get(_eid(hass, "sensor", "1_equipment_501_power"))
    assert pump.name == "Display Tank Return pump power"
    assert float(pump.state) == 41.5
    assert pump.attributes["rated_watts"] == 45
    assert pump.attributes["controller"] == "apex"
    # measured once, but not in the last 3 hours: the sensor exists and reads unknown, never the rating
    heater = hass.states.get(_eid(hass, "sensor", "1_equipment_502_power"))
    assert heater.state == STATE_UNKNOWN
    assert heater.attributes["rated_watts"] == 300
    # never measured: no sensor
    assert _missing(hass, "sensor", "1_equipment_503_power")
    assert _missing(hass, "sensor", "1_equipment_504_power")
    # a tank with no equipment gets no power sensor
    assert _missing(hass, "sensor", "2_power")


async def test_dosing_and_brief(
    hass: HomeAssistant, api: FakeApi, config_entry: MockConfigEntry, extras: dict[int, dict[str, Any]]
) -> None:
    """Three numbers per dosing product, and the brief as text."""
    api.extras = extras
    await setup_entry(hass, config_entry)

    left = hass.states.get(_eid(hass, "sensor", "1_dosing_701_left"))
    assert left.name == "Display Tank Calcium part left"
    assert float(left.state) == 480.5
    assert left.attributes["unit_of_measurement"] == "mL"
    assert left.attributes["container_ml"] == 1000
    days = hass.states.get(_eid(hass, "sensor", "1_dosing_701_days_left"))
    assert days.state == "22"
    assert days.attributes["unit_of_measurement"] == "d"
    given = hass.states.get(_eid(hass, "sensor", "1_dosing_701_given_today"))
    assert float(given.state) == 8.4
    assert given.attributes["planned_ml_per_day"] == 21.0
    assert given.attributes["done_today"] is True
    assert given.attributes["by_pump"] is True
    # a product with no container tracked: the sensors exist and read unknown
    assert hass.states.get(_eid(hass, "sensor", "1_dosing_702_left")).state == STATE_UNKNOWN
    assert hass.states.get(_eid(hass, "sensor", "1_dosing_702_days_left")).state == STATE_UNKNOWN

    brief = hass.states.get(_eid(hass, "sensor", "1_brief"))
    assert brief.state == "Alkalinity is drifting down"
    assert brief.attributes["summary"].startswith("Alkalinity dipped")
    assert brief.attributes["text"].startswith("Good morning.")
    assert brief.attributes["date"] == "2026-11-28"
    assert _missing(hass, "sensor", "2_brief")

    # the product is switched off in the app: its sensors turn unavailable, they do not vanish
    api.extras = {1: {**extras[1], "dosing": [extras[1]["dosing"][1]]}}
    async_fire_time_changed(hass, dt_util.utcnow() + SCAN_INTERVAL + timedelta(seconds=5))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(_eid(hass, "sensor", "1_dosing_701_left")).state == STATE_UNAVAILABLE


@pytest.mark.freeze_time("2026-11-28 20:00:00+00:00")
async def test_todo_list(
    hass: HomeAssistant, api: FakeApi, config_entry: MockConfigEntry, extras: dict[int, dict[str, Any]]
) -> None:
    """Every open task is on the list; ticking one off completes it in Reefability."""
    api.extras = extras
    await setup_entry(hass, config_entry)

    entity_id = _eid(hass, "todo", "1_tasks")
    assert entity_id == "todo.display_tank_tasks"
    assert hass.states.get(entity_id).state == "4"
    reply = await hass.services.async_call(
        "todo", "get_items", {"entity_id": entity_id}, blocking=True, return_response=True
    )
    items = reply[entity_id]["items"]
    assert [i["summary"] for i in items] == ["Quarantine check", "Clean the skimmer cup", "Water change", "ICP test"]
    assert items[0]["uid"] == "1001"
    assert items[0]["due"] == "2026-09-20"
    assert items[0]["description"] == "Look the new fish over."

    await hass.services.async_call(
        "todo", "update_item", {"entity_id": entity_id, "item": "1002", "status": "completed"}, blocking=True
    )
    assert api.posts_for("complete_task") == [{"action": "complete_task", "task_id": 1002}]

    # renaming is for the app
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "todo", "update_item", {"entity_id": entity_id, "item": "1006", "rename": "Big water change"}, blocking=True
        )
    assert len(api.posts_for("complete_task")) == 1

    # a tank whose server sent no task list falls back to the few the summary names
    fallback = _eid(hass, "todo", "2_tasks")
    assert int(hass.states.get(fallback).state) >= 1


@pytest.mark.freeze_time("2026-11-28 20:00:00+00:00")
async def test_calendar(
    hass: HomeAssistant, api: FakeApi, config_entry: MockConfigEntry, extras: dict[int, dict[str, Any]]
) -> None:
    """Tasks are all-day events on their due date; an overdue one shows today."""
    api.extras = extras
    await hass.config.async_set_time_zone("America/Los_Angeles")
    await setup_entry(hass, config_entry)

    entity_id = _eid(hass, "calendar", "1_calendar")
    state = hass.states.get(entity_id)
    assert state.state == "on"  # something is due today
    assert state.attributes["all_day"] is True

    reply = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": entity_id, "start_date_time": "2026-11-28T00:00:00-08:00", "end_date_time": "2026-12-10T00:00:00-08:00"},
        blocking=True, return_response=True,
    )
    events = reply[entity_id]["events"]
    assert [(e["summary"], e["start"]) for e in events] == [
        ("Clean the skimmer cup", "2026-11-28"),
        ("Quarantine check", "2026-11-28"),
        ("Water change", "2026-12-05"),
    ]
    overdue = next(e for e in events if e["summary"] == "Quarantine check")
    assert overdue["description"].startswith("Due 2026-09-20.")


async def test_alert_events(
    hass: HomeAssistant, api: FakeApi, config_entry: MockConfigEntry, extras: dict[int, dict[str, Any]]
) -> None:
    """A leak found by the one-minute check turns the sensor on and fires an event, without the full refresh."""
    api.extras = extras
    await setup_entry(hass, config_entry)
    leak = _eid(hass, "binary_sensor", "1_leak")
    event = _eid(hass, "event", "1_alert")
    assert hass.states.get(leak).state == "off"
    assert hass.states.get(event).state == STATE_UNKNOWN  # nothing fired at start, though a controller is offline
    polls = len(api.posts_for("ha_state"))

    api.alerts = {
        "1": {"leak": [{"name": "Sump sensor", "since": "2026-11-28T20:00:00+00:00"}],
              "offline": [{"name": "Controller", "since": "2026-10-13T21:02:54+00:00"}]},
        "2": {"leak": [], "offline": []},
    }
    async_fire_time_changed(hass, dt_util.utcnow() + ALERT_INTERVAL + timedelta(seconds=2))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get(leak).state == "on"
    assert "Sump sensor" in str(hass.states.get(leak).attributes["alerts"][0])
    fired = hass.states.get(event)
    assert fired.attributes["event_type"] == "leak_detected"
    assert fired.attributes["name"] == "Sump sensor"
    assert len(api.posts_for("ha_state")) == polls  # no full refresh was needed
    assert len(api.posts_for("ha_alerts")) == 1

    # the leak dries and the controller comes back
    api.alerts = {"1": {"leak": [], "offline": []}, "2": {"leak": [], "offline": []}}
    seen: list[str] = []
    hass.bus.async_listen("state_changed", lambda e: seen.append(e.data["new_state"].attributes.get("event_type"))
                          if e.data["entity_id"] == event else None)
    async_fire_time_changed(hass, dt_util.utcnow() + ALERT_INTERVAL * 2 + timedelta(seconds=4))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(leak).state == "off"
    assert hass.states.get(_eid(hass, "binary_sensor", "1_device_offline")).state == "off"
    assert set(seen) == {"leak_cleared", "device_online"}


async def test_older_server(
    hass: HomeAssistant, api: FakeApi, config_entry: MockConfigEntry
) -> None:
    """A server that does not know ha_state: everything from 0.1 still works, the new entities stay away."""
    api.ha_state_known = False
    await setup_entry(hass, config_entry)
    assert hass.states.get(_eid(hass, "sensor", "1_reading_alkalinity")).state == "8.64"
    assert _missing(hass, "sensor", "1_power")
    assert _missing(hass, "sensor", "1_brief")
    assert hass.states.get(_eid(hass, "todo", "1_tasks")) is not None
