"""Polling coordinator for Reefability."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    ReefabilityAuthError,
    ReefabilityClient,
    ReefabilityError,
)
from .const import ALERT_INTERVAL, DOMAIN, SCAN_INTERVAL

if TYPE_CHECKING:
    from . import ReefabilityConfigEntry

_LOGGER = logging.getLogger(__name__)


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _num(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


# The alert kinds the one-minute check keeps current, and the event each change fires.
FAST_ALERT_KINDS = ("leak", "offline")
ALERT_EVENTS = {
    ("leak", True): "leak_detected",
    ("leak", False): "leak_cleared",
    ("offline", True): "device_offline",
    ("offline", False): "device_online",
}


@dataclass(slots=True)
class Tank:
    """One tank's summary, parsed defensively from the GET reply."""

    id: int
    name: str
    readings: dict[str, dict[str, Any]] = field(default_factory=dict)
    out_of_range: int | None = None
    tasks_today: int | None = None
    tasks_overdue: int | None = None
    task_items: list[dict[str, Any]] = field(default_factory=list)
    alerts: list[dict[str, Any]] = field(default_factory=list)
    # 0.2: from the reply's `extras` (absent on an older server: everything stays empty)
    equipment: list[dict[str, Any]] = field(default_factory=list)
    power: dict[str, Any] = field(default_factory=dict)
    dosing: list[dict[str, Any]] = field(default_factory=list)
    tasks: list[dict[str, Any]] = field(default_factory=list)
    brief: dict[str, Any] = field(default_factory=dict)
    timezone: str | None = None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> Tank | None:
        """Build from one element of the GET reply's `tanks` list."""
        tank_id = _int(raw.get("id"))
        if tank_id is None:
            inner = raw.get("tank")
            tank_id = _int(inner.get("id")) if isinstance(inner, dict) else None
        if tank_id is None:
            return None
        name = str(raw.get("name") or f"Tank {tank_id}")
        readings: dict[str, dict[str, Any]] = {}
        for reading in raw.get("readings") or []:
            if isinstance(reading, dict) and reading.get("name"):
                readings[str(reading["name"])] = reading
        tasks = raw.get("tasks") if isinstance(raw.get("tasks"), dict) else {}
        items = [t for t in (tasks.get("items") or []) if isinstance(t, dict)]
        alerts = [a for a in (raw.get("alerts") or []) if isinstance(a, dict)]
        extras = raw.get("extras") if isinstance(raw.get("extras"), dict) else {}
        return cls(
            id=tank_id,
            name=name,
            readings=readings,
            out_of_range=_int(raw.get("out_of_range")),
            tasks_today=_int(tasks.get("today")),
            tasks_overdue=_int(tasks.get("overdue")),
            task_items=items,
            alerts=alerts,
            equipment=_dicts(extras.get("equipment")),
            power=extras.get("power") if isinstance(extras.get("power"), dict) else {},
            dosing=_dicts(extras.get("dosing")),
            tasks=_dicts(extras.get("tasks")),
            brief=extras.get("brief") if isinstance(extras.get("brief"), dict) else {},
            timezone=extras.get("timezone") if isinstance(extras.get("timezone"), str) else None,
        )

    def open_tasks(self) -> list[dict[str, Any]]:
        """Every open task (0.2 server), else the few the summary lists."""
        return self.tasks or self.task_items

    def equipment_item(self, item_id: int) -> dict[str, Any] | None:
        """One piece of equipment by id."""
        return next((e for e in self.equipment if _int(e.get("id")) == item_id), None)

    def dosing_item(self, plan_id: int) -> dict[str, Any] | None:
        """One dosing product by its plan id."""
        return next((d for d in self.dosing if _int(d.get("id")) == plan_id), None)

    def alert_names(self, kind: str) -> set[str]:
        """Names of the active alerts of one kind."""
        return {str(a.get("name") or "") for a in self.alerts_of(kind)}

    def alerts_of(self, kind: str) -> list[dict[str, Any]]:
        """Alerts of one kind ("leak", "offline")."""
        return [a for a in self.alerts if a.get("kind") == kind]

    def out_of_range_names(self) -> list[str]:
        """Reading names whose status is high or low."""
        return [
            name
            for name, r in self.readings.items()
            if r.get("status") in ("high", "low")
        ]


class ReefabilityCoordinator(DataUpdateCoordinator[dict[int, Tank]]):
    """Fetches every tank's summary every 5 minutes, and its urgent alerts every minute."""

    config_entry: ReefabilityConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ReefabilityConfigEntry,
        client: ReefabilityClient,
    ) -> None:
        """Initialise."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
        )
        self.client = client
        self._alert_listeners: list[Callable[[int, str, dict[str, Any]], None]] = []
        self._alerts_seen: dict[int, dict[str, set[str]]] | None = None

    # ---- urgent alerts: leak and device offline, checked every minute between full refreshes
    @callback
    def async_start_alert_check(self) -> CALLBACK_TYPE:
        """Start the one-minute alert check; returns the function that stops it."""
        return async_track_time_interval(self.hass, self._async_check_alerts, ALERT_INTERVAL)

    @callback
    def async_add_alert_listener(
        self, listener: Callable[[int, str, dict[str, Any]], None]
    ) -> CALLBACK_TYPE:
        """Call `listener(tank_id, event_type, details)` when an alert starts or ends."""
        self._alert_listeners.append(listener)
        return lambda: self._alert_listeners.remove(listener)

    async def _async_check_alerts(self, _now: datetime | None = None) -> None:
        if not self.data:
            return
        try:
            raw = await self.client.async_get_alerts()
        except ReefabilityError as err:
            _LOGGER.debug("Alert check failed: %s", err)
            return
        changed = False
        tanks = dict(self.data)
        for key, kinds in raw.items():
            tank = tanks.get(_int(key) or -1)
            if tank is None or not isinstance(kinds, dict):
                continue
            fresh = [a for a in tank.alerts if a.get("kind") not in FAST_ALERT_KINDS]
            for kind in FAST_ALERT_KINDS:
                for item in _dicts(kinds.get(kind)):
                    name = str(item.get("name") or "")
                    title = (
                        f"Leak detected: {name}" if kind == "leak" else f"{name} is offline"
                    )
                    fresh.append({"kind": kind, "name": name, "title": title, "since": item.get("since")})
            if any(tank.alert_names(k) != {a["name"] for a in fresh if a["kind"] == k} for k in FAST_ALERT_KINDS):
                tanks[tank.id] = replace(tank, alerts=fresh)
                changed = True
        if changed:
            self.async_set_updated_data(tanks)

    @callback
    def _fire_alert_events(self, tanks: dict[int, Tank]) -> None:
        """Compare with what was seen last and tell the listeners what started or ended."""
        now = {t.id: {k: t.alert_names(k) for k in FAST_ALERT_KINDS} for t in tanks.values()}
        before, self._alerts_seen = self._alerts_seen, now
        if before is None:  # first data after a start: nothing to compare with
            return
        for tank_id, kinds in now.items():
            old = before.get(tank_id)
            if old is None:
                continue
            for kind in FAST_ALERT_KINDS:
                for name in sorted(kinds[kind] - old[kind]):
                    self._tell(tank_id, ALERT_EVENTS[(kind, True)], name)
                for name in sorted(old[kind] - kinds[kind]):
                    self._tell(tank_id, ALERT_EVENTS[(kind, False)], name)

    def _tell(self, tank_id: int, event_type: str, name: str) -> None:
        for listener in list(self._alert_listeners):
            listener(tank_id, event_type, {"name": name})

    @callback
    def async_set_updated_data(self, data: dict[int, Tank]) -> None:
        """Push data in (the alert check) and fire the alert events."""
        self._fire_alert_events(data)
        super().async_set_updated_data(data)

    async def _async_update_data(self) -> dict[int, Tank]:
        try:
            raw = await self.client.async_get_state()
        except ReefabilityAuthError as err:
            raise ConfigEntryAuthFailed("The Reefability token was revoked") from err
        except ReefabilityError as err:
            raise UpdateFailed(f"Reefability is not answering: {err}") from err
        tanks: dict[int, Tank] = {}
        for item in raw:
            tank = Tank.from_api(item)
            if tank is not None:
                tanks[tank.id] = tank
        self._fire_alert_events(tanks)
        return tanks
