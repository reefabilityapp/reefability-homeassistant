"""The tank's tasks on a Home Assistant calendar, as all-day events on their due date."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from . import ReefabilityConfigEntry
from .coordinator import ReefabilityCoordinator, Tank, _int
from .entity import ReefabilityTankEntity, add_tank_entities
from .todo import task_due

try:  # Home Assistant 2025.2+
    from homeassistant.helpers.entity_platform import (
        AddConfigEntryEntitiesCallback as AddEntitiesCallback,
    )
except ImportError:  # pragma: no cover
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReefabilityConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """One calendar per tank."""
    coordinator = entry.runtime_data.coordinator

    def build(tank: Tank) -> list[tuple[str, Callable[[], CalendarEntity]]]:
        return [(f"{tank.id}_calendar", lambda: TankCalendar(coordinator, tank))]

    entry.async_on_unload(add_tank_entities(coordinator, async_add_entities, build))


def _event(task: dict[str, Any], today: date) -> CalendarEvent | None:
    due = task_due(task)
    task_id = _int(task.get("id"))
    if due is None or task_id is None:
        return None
    # an overdue task is still to do: it shows on today, with the day it was due in the description
    day = max(due, today)
    note = str(task.get("description") or "")
    if due < today:
        note = f"Due {due.isoformat()}. {note}".strip()
    return CalendarEvent(
        start=day,
        end=day + timedelta(days=1),
        summary=str(task.get("name") or f"Task {task_id}"),
        description=note or None,
        uid=str(task_id),
    )


class TankCalendar(ReefabilityTankEntity, CalendarEntity):
    """Tasks by due date."""

    _attr_translation_key = "tasks"

    def __init__(self, coordinator: ReefabilityCoordinator, tank: Tank) -> None:
        """Initialise."""
        super().__init__(coordinator, tank, "calendar")

    def _events(self) -> list[CalendarEvent]:
        tank = self.tank
        if tank is None:
            return []
        today = dt_util.now().date()
        events = [e for e in (_event(t, today) for t in tank.open_tasks()) if e]
        return sorted(events, key=lambda e: (e.start, e.summary))

    @property
    def event(self) -> CalendarEvent | None:
        """The next task (today's and overdue ones first)."""
        events = self._events()
        return events[0] if events else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Tasks due inside the window."""
        first, last = start_date.date(), end_date.date()
        return [e for e in self._events() if e.start <= last and e.end > first]
