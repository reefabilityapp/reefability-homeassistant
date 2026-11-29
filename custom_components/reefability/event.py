"""Alert events: a leak or a device going offline, for automations that must react at once."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback

from . import ReefabilityConfigEntry
from .coordinator import ALERT_EVENTS, ReefabilityCoordinator, Tank
from .entity import ReefabilityTankEntity, add_tank_entities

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
    """One alert event entity per tank."""
    coordinator = entry.runtime_data.coordinator

    def build(tank: Tank) -> list[tuple[str, Callable[[], EventEntity]]]:
        return [(f"{tank.id}_alert", lambda: TankAlertEvent(coordinator, tank))]

    entry.async_on_unload(add_tank_entities(coordinator, async_add_entities, build))


class TankAlertEvent(ReefabilityTankEntity, EventEntity):
    """Fires leak_detected, leak_cleared, device_offline and device_online."""

    _attr_translation_key = "alert"
    _attr_event_types = sorted(set(ALERT_EVENTS.values()))

    def __init__(self, coordinator: ReefabilityCoordinator, tank: Tank) -> None:
        """Initialise."""
        super().__init__(coordinator, tank, "alert")

    async def async_added_to_hass(self) -> None:
        """Listen for alerts that start or end."""
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_alert_listener(self._on_alert))

    @callback
    def _on_alert(self, tank_id: int, event_type: str, details: dict[str, Any]) -> None:
        if tank_id != self.tank_id:
            return
        self._trigger_event(event_type, details)
        self.async_write_ha_state()
