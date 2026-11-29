"""The ready-made automations in blueprints/ load and validate as Home Assistant automations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from homeassistant.components.automation.config import async_validate_config_item
from homeassistant.components.blueprint import models, schemas
from homeassistant.core import HomeAssistant
from homeassistant.util import yaml as hass_yaml

BLUEPRINTS = sorted((Path(__file__).parents[1] / "blueprints" / "automation" / "reefability").glob("*.yaml"))

# an entity for every input that has no default
PLACEHOLDERS = {
    "alert": "event.display_tank_alert",
    "overdue_sensor": "sensor.display_tank_tasks_overdue",
    "days_sensor": "sensor.display_tank_calcium_part_days_left",
    "brief": "sensor.display_tank_daily_brief",
    "tts": "tts.home_assistant_cloud",
    "speaker": "media_player.kitchen",
}


def test_all_four_are_there() -> None:
    """Leak, overdue tasks, dosing refill, morning brief."""
    assert [p.name for p in BLUEPRINTS] == [
        "dosing_refill.yaml",
        "leak_alert.yaml",
        "morning_brief.yaml",
        "overdue_tasks.yaml",
    ]


@pytest.mark.parametrize("path", BLUEPRINTS, ids=lambda p: p.name)
async def test_blueprint_is_a_valid_automation(hass: HomeAssistant, path: Path) -> None:
    """Each blueprint parses, and with its inputs filled in it is an automation Home Assistant accepts."""
    data: dict[str, Any] = await hass.async_add_executor_job(hass_yaml.load_yaml, str(path))
    blueprint = models.Blueprint(
        data, expected_domain="automation", path=str(path), schema=schemas.BLUEPRINT_SCHEMA
    )
    assert blueprint.name.startswith("Reefability: ")
    assert path.name in data["blueprint"]["source_url"]
    inputs = {
        key: PLACEHOLDERS[key]
        for key, spec in blueprint.inputs.items()
        if not (isinstance(spec, dict) and "default" in spec)
    }
    filled = models.BlueprintInputs(blueprint, {"use_blueprint": {"path": path.name, "input": inputs}})
    config = filled.async_substitute()
    checked = await async_validate_config_item(hass, "test", {**config, "alias": blueprint.name})
    assert checked is not None
    assert checked.validation_status == "ok", checked.validation_error
