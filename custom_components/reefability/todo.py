"""The tank's open tasks as a Home Assistant to-do list."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import ReefabilityConfigEntry
from .api import ReefabilityError
from .coordinator import ReefabilityCoordinator, Tank, _int
from .entity import ReefabilityTankEntity, add_tank_entities

try:  # Home Assistant 2025.2+
    from homeassistant.helpers.entity_platform import (
        AddConfigEntryEntitiesCallback as AddEntitiesCallback,
    )
except ImportError:  # pragma: no cover
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

PARALLEL_UPDATES = 1


def task_due(task: dict[str, Any]) -> date | None:
    """A task's due date."""
    try:
        return date.fromisoformat(str(task.get("due"))[:10])
    except (TypeError, ValueError):
        return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReefabilityConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """One to-do list per tank."""
    coordinator = entry.runtime_data.coordinator

    def build(tank: Tank) -> list[tuple[str, Callable[[], TodoListEntity]]]:
        return [(f"{tank.id}_tasks", lambda: TankTodoList(coordinator, tank))]

    entry.async_on_unload(add_tank_entities(coordinator, async_add_entities, build))


class TankTodoList(ReefabilityTankEntity, TodoListEntity):
    """Open tasks. Ticking one off completes it in Reefability; the rest is edited in the app."""

    _attr_translation_key = "tasks"
    _attr_supported_features = TodoListEntityFeature.UPDATE_TODO_ITEM

    def __init__(self, coordinator: ReefabilityCoordinator, tank: Tank) -> None:
        """Initialise."""
        super().__init__(coordinator, tank, "tasks")

    @property
    def todo_items(self) -> list[TodoItem] | None:
        """The open tasks, soonest first."""
        tank = self.tank
        if tank is None:
            return None
        items: list[TodoItem] = []
        for task in tank.open_tasks():
            task_id = _int(task.get("id"))
            if task_id is None:
                continue
            items.append(
                TodoItem(
                    uid=str(task_id),
                    summary=str(task.get("name") or f"Task {task_id}"),
                    status=TodoItemStatus.NEEDS_ACTION,
                    due=task_due(task),
                    description=task.get("description") or None,
                )
            )
        return items

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Complete a task; any other change belongs in the app."""
        if item.status != TodoItemStatus.COMPLETED or not item.uid:
            raise HomeAssistantError(
                translation_domain="reefability", translation_key="task_edit_in_app"
            )
        try:
            await self.coordinator.client.async_complete_task(int(item.uid))
        except (ReefabilityError, ValueError) as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()
