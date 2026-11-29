"""Reading and summary sensors for Reefability tanks."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfPower, UnitOfTemperature, UnitOfTime, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.util import slugify

from . import ReefabilityConfigEntry
from .const import KNOWN_READINGS
from .coordinator import ReefabilityCoordinator, Tank, _int, _num
from .entity import ReefabilityTankEntity, add_tank_entities

try:  # Home Assistant 2025.2+
    from homeassistant.helpers.entity_platform import (
        AddConfigEntryEntitiesCallback as AddEntitiesCallback,
    )
except ImportError:  # pragma: no cover
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

PARALLEL_UPDATES = 0

_PH_CLASS: SensorDeviceClass | None = getattr(SensorDeviceClass, "PH", None)

_UNITS: dict[str, tuple[str | None, SensorDeviceClass | None]] = {
    "°f": (UnitOfTemperature.FAHRENHEIT, SensorDeviceClass.TEMPERATURE),
    "f": (UnitOfTemperature.FAHRENHEIT, SensorDeviceClass.TEMPERATURE),
    "°c": (UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE),
    "c": (UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE),
    "ppm": ("ppm", None),
    "ppb": ("ppb", None),
    "ppt": ("ppt", None),
    "dkh": ("dKH", None),
    "sg": ("SG", None),
    "mv": ("mV", None),
    "meq/l": ("meq/L", None),
    "mg/l": ("mg/L", None),
    "%": (PERCENTAGE, None),
}


def map_unit(
    unit: str | None, name: str
) -> tuple[str | None, SensorDeviceClass | None]:
    """Map the API's unit to a Home Assistant unit and device class."""
    raw = (unit or "").strip()
    low = raw.lower()
    if low in _UNITS:
        return _UNITS[low]
    if low == "ph" or (not low and name.lower() == "ph"):
        return None, _PH_CLASS
    return (raw or None), None


def truncate(value: Any, dec: Any) -> float | int | None:
    """Cut a value to `dec` digits without ever rounding it up (8.0794 -> 8.07)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite():
        return None
    if not isinstance(dec, int) or isinstance(dec, bool) or dec < 0 or dec > 6:
        return float(number)
    cut = number.quantize(Decimal(1).scaleb(-dec), rounding=ROUND_DOWN)
    return int(cut) if dec == 0 else float(cut)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReefabilityConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add sensors for every tank, and for readings that show up later."""
    coordinator = entry.runtime_data.coordinator

    def build(tank: Tank) -> list[tuple[str, Callable[[], SensorEntity]]]:
        out: list[tuple[str, Callable[[], SensorEntity]]] = []
        for description in SUMMARY_SENSORS:
            out.append(
                (
                    f"{tank.id}_{description.key}",
                    lambda d=description: SummarySensor(coordinator, tank, d),
                )
            )
        for name, reading in tank.readings.items():
            out.append(
                (
                    f"{tank.id}_{reading_key(name)}",
                    lambda n=name, r=reading: ReadingSensor(coordinator, tank, n, r),
                )
            )
        # 0.2: power, equipment, dosing and the daily brief (only what the tank really has)
        if _int(tank.power.get("devices")):
            out.append((f"{tank.id}_power", lambda: TankPowerSensor(coordinator, tank)))
        for item in tank.equipment:
            item_id = _int(item.get("id"))
            # a sensor only for a device that reports its draw; rated-only devices are listed on the tank's sensor
            if item_id is not None and item.get("measured_at"):
                out.append(
                    (
                        f"{tank.id}_equipment_{item_id}_power",
                        lambda i=item_id, n=_label(item): EquipmentPowerSensor(coordinator, tank, i, n),
                    )
                )
        for plan in tank.dosing:
            plan_id = _int(plan.get("id"))
            if plan_id is None:
                continue
            for description in DOSING_SENSORS:
                out.append(
                    (
                        f"{tank.id}_dosing_{plan_id}_{description.key}",
                        lambda i=plan_id, n=_label(plan), d=description: DosingSensor(coordinator, tank, i, n, d),
                    )
                )
        if tank.brief:
            out.append((f"{tank.id}_brief", lambda: BriefSensor(coordinator, tank)))
        return out

    entry.async_on_unload(add_tank_entities(coordinator, async_add_entities, build))


def reading_key(name: str) -> str:
    """Stable key for one reading name."""
    return f"reading_{slugify(name)}"


class ReadingSensor(ReefabilityTankEntity, SensorEntity):
    """The latest value of one parameter on one tank."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: ReefabilityCoordinator,
        tank: Tank,
        name: str,
        reading: dict[str, Any],
    ) -> None:
        """Initialise from the first reading seen."""
        super().__init__(coordinator, tank, reading_key(name))
        self.reading_name = name
        if name in KNOWN_READINGS:
            self._attr_translation_key = KNOWN_READINGS[name]
        else:
            self._attr_name = name
        unit, device_class = map_unit(reading.get("unit"), name)
        self._attr_device_class = device_class
        self._fixed_unit = unit
        dec = reading.get("dec")
        if isinstance(dec, int) and not isinstance(dec, bool) and 0 <= dec <= 6:
            self._attr_suggested_display_precision = dec

    @property
    def reading(self) -> dict[str, Any] | None:
        """This parameter in the latest poll."""
        tank = self.tank
        return tank.readings.get(self.reading_name) if tank else None

    @property
    def available(self) -> bool:
        """Unavailable when the reading is no longer reported."""
        reading = self.reading
        return (
            super().available
            and reading is not None
            and truncate(reading.get("value"), reading.get("dec")) is not None
        )

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Unit; temperature follows what the API reports now (°F or °C)."""
        reading = self.reading
        if (
            reading is not None
            and self._attr_device_class == SensorDeviceClass.TEMPERATURE
        ):
            unit, device_class = map_unit(reading.get("unit"), self.reading_name)
            if device_class == SensorDeviceClass.TEMPERATURE:
                return unit
        return self._fixed_unit

    @property
    def native_value(self) -> float | int | None:
        """The value, cut to the reading's digits (never rounded up)."""
        reading = self.reading
        if reading is None:
            return None
        return truncate(reading.get("value"), reading.get("dec"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Status, ideal range and where the reading came from."""
        reading = self.reading or {}
        return {
            "status": reading.get("status"),
            "ideal_low": reading.get("lo"),
            "ideal_high": reading.get("hi"),
            "ideal_range_source": reading.get("range"),
            "measured_at": reading.get("at"),
            "source": reading.get("source"),
            # the newest reading was flagged suspect in Reefability (Check probe): the value above is the newest
            # trustworthy one, the suspect one is here so an automation can react to it
            "check_probe": bool(reading.get("check_probe")),
            "suspect_value": reading.get("suspect_value"),
            "suspect_at": reading.get("suspect_at"),
        }


@dataclass(frozen=True, kw_only=True)
class SummarySensorDescription(SensorEntityDescription):
    """A per-tank count."""

    value_fn: Callable[[Tank], int | None]
    attrs_fn: Callable[[Tank], dict[str, Any]]


def _task_list(tank: Tank, overdue: bool) -> dict[str, Any]:
    items = [
        {
            "id": t.get("id"),
            "name": t.get("name"),
            "due": t.get("due"),
        }
        for t in tank.task_items
        if bool(t.get("overdue")) is overdue
    ]
    return {"tasks": items}


SUMMARY_SENSORS: tuple[SummarySensorDescription, ...] = (
    SummarySensorDescription(
        key="tasks_today",
        translation_key="tasks_today",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda t: t.tasks_today,
        attrs_fn=lambda t: _task_list(t, overdue=False),
    ),
    SummarySensorDescription(
        key="tasks_overdue",
        translation_key="tasks_overdue",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda t: t.tasks_overdue,
        attrs_fn=lambda t: _task_list(t, overdue=True),
    ),
    SummarySensorDescription(
        key="out_of_range_count",
        translation_key="out_of_range_count",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda t: (
            t.out_of_range
            if t.out_of_range is not None
            else len(t.out_of_range_names())
        ),
        attrs_fn=lambda t: {"readings": t.out_of_range_names()},
    ),
)


class SummarySensor(ReefabilityTankEntity, SensorEntity):
    """Tasks due today, tasks overdue, readings out of range."""

    entity_description: SummarySensorDescription

    def __init__(
        self,
        coordinator: ReefabilityCoordinator,
        tank: Tank,
        description: SummarySensorDescription,
    ) -> None:
        """Initialise."""
        super().__init__(coordinator, tank, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> int | None:
        """The count."""
        tank = self.tank
        return self.entity_description.value_fn(tank) if tank else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Task names (the API lists at most five) or the reading names."""
        tank = self.tank
        return self.entity_description.attrs_fn(tank) if tank else None


def _label(item: dict[str, Any]) -> str:
    return str(item.get("name") or "Device").strip() or "Device"


class TankPowerSensor(ReefabilityTankEntity, SensorEntity):
    """What the tank's equipment draws right now.

    A fresh reading where a device reports one, else its rating (a heater without a
    reading counts for a third of its rating, because it cycles). `estimated` says
    whether any rating went into the number; `measured_watts` is the measured part.
    """

    _attr_translation_key = "power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: ReefabilityCoordinator, tank: Tank) -> None:
        """Initialise."""
        super().__init__(coordinator, tank, "power")

    @property
    def native_value(self) -> float | None:
        """Watts."""
        tank = self.tank
        return _num(tank.power.get("watts")) if tank else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """How much of it is measured, and the devices counted by their rating."""
        tank = self.tank
        if tank is None:
            return None
        return {
            "measured_watts": _num(tank.power.get("measured_watts")),
            "estimated": bool(tank.power.get("estimated")),
            "devices": _int(tank.power.get("devices")),
            "measured_devices": _int(tank.power.get("measured_devices")),
            "rated_devices": [
                {"name": _label(e), "rated_watts": _num(e.get("rated_watts"))}
                for e in tank.equipment
                if e.get("watts") is None and e.get("rated_watts") is not None
            ],
        }


class EquipmentPowerSensor(ReefabilityTankEntity, SensorEntity):
    """The measured draw of one device (a controller outlet, a smart plug, a light)."""

    _attr_translation_key = "equipment_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, coordinator: ReefabilityCoordinator, tank: Tank, item_id: int, name: str
    ) -> None:
        """Initialise."""
        super().__init__(coordinator, tank, f"equipment_{item_id}_power")
        self.item_id = item_id
        self._attr_translation_placeholders = {"name": name}

    @property
    def item(self) -> dict[str, Any] | None:
        """This device in the latest poll."""
        tank = self.tank
        return tank.equipment_item(self.item_id) if tank else None

    @property
    def available(self) -> bool:
        """Unavailable once the device is retired or removed."""
        return super().available and self.item is not None

    @property
    def native_value(self) -> float | None:
        """Watts from the last 3 hours; unknown when the reading is older."""
        item = self.item
        return _num(item.get("watts")) if item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Rating, peak and where the device sits."""
        item = self.item
        if item is None:
            return None
        return {
            "rated_watts": _num(item.get("rated_watts")),
            "peak_watts": _num(item.get("peak_watts")),
            "measured_at": item.get("measured_at"),
            "category": item.get("category"),
            "brand": item.get("brand"),
            "controller": item.get("controller"),
        }


@dataclass(frozen=True, kw_only=True)
class DosingSensorDescription(SensorEntityDescription):
    """One number of a dosing product."""

    value_fn: Callable[[dict[str, Any]], float | int | None]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]]


DOSING_SENSORS: tuple[DosingSensorDescription, ...] = (
    DosingSensorDescription(
        key="left",
        translation_key="dosing_left",
        device_class=SensorDeviceClass.VOLUME_STORAGE,
        native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _num(d.get("left_ml")),
        attrs_fn=lambda d: {
            "container_ml": _num(d.get("container_ml")),
            "planned_ml_per_day": _num(d.get("planned_ml_per_day")),
            "brand": d.get("brand"),
            "parameter": d.get("parameter"),
        },
    ),
    DosingSensorDescription(
        key="days_left",
        translation_key="dosing_days_left",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.DAYS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _int(d.get("days_left")),
        attrs_fn=lambda d: {
            "left_ml": _num(d.get("left_ml")),
            "planned_ml_per_day": _num(d.get("planned_ml_per_day")),
        },
    ),
    DosingSensorDescription(
        key="given_today",
        translation_key="dosing_given_today",
        device_class=SensorDeviceClass.VOLUME,
        native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        value_fn=lambda d: _num(d.get("given_today_ml")),
        attrs_fn=lambda d: {
            "planned_ml_per_day": _num(d.get("planned_ml_per_day")),
            "ml_per_dose": _num(d.get("ml_per_dose")),
            "doses_per_day": _int(d.get("doses_per_day")),
            "done_today": bool(d.get("done_today")),
            "by_pump": bool(d.get("by_pump")),
        },
    ),
)


class DosingSensor(ReefabilityTankEntity, SensorEntity):
    """What is left of a dosing product, for how many days, and what went in today."""

    entity_description: DosingSensorDescription

    def __init__(
        self,
        coordinator: ReefabilityCoordinator,
        tank: Tank,
        plan_id: int,
        name: str,
        description: DosingSensorDescription,
    ) -> None:
        """Initialise."""
        super().__init__(coordinator, tank, f"dosing_{plan_id}_{description.key}")
        self.plan_id = plan_id
        self.entity_description = description
        self._attr_translation_placeholders = {"name": name}

    @property
    def plan(self) -> dict[str, Any] | None:
        """This product in the latest poll."""
        tank = self.tank
        return tank.dosing_item(self.plan_id) if tank else None

    @property
    def available(self) -> bool:
        """Unavailable once the product is switched off or removed."""
        return super().available and self.plan is not None

    @property
    def native_value(self) -> float | int | None:
        """The number."""
        plan = self.plan
        return self.entity_description.value_fn(plan) if plan else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The plan behind the number."""
        plan = self.plan
        return self.entity_description.attrs_fn(plan) if plan else None


class BriefSensor(ReefabilityTankEntity, SensorEntity):
    """Today's Reef Brief: the headline as the state, the full text for a speaker."""

    _attr_translation_key = "brief"

    def __init__(self, coordinator: ReefabilityCoordinator, tank: Tank) -> None:
        """Initialise."""
        super().__init__(coordinator, tank, "brief")

    @property
    def native_value(self) -> str | None:
        """The headline (a state holds at most 255 characters)."""
        tank = self.tank
        title = (tank.brief.get("title") if tank else None) or None
        return str(title)[:255] if title else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The summary line, the full text and the day it is for."""
        tank = self.tank
        if tank is None:
            return None
        return {
            "summary": tank.brief.get("summary"),
            "text": tank.brief.get("text"),
            "date": tank.brief.get("date"),
            "language": tank.brief.get("lang"),
        }
