"""Sensor that shows the alarms a bulb holds."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .bulb import IlumiBulb, async_get_bulb
from .const import CONF_ADDRESS, CONF_NETWORK_KEY, DOMAIN
from .manager import IlumiManager
from .rhythm import STAGE_NAMES
from .switch import bulb_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one alarm sensor per bulb sub-entry."""
    manager: IlumiManager = hass.data[DOMAIN]["manager"]
    for subentry_id, subentry in entry.subentries.items():
        bulb = async_get_bulb(
            hass,
            manager,
            subentry.data[CONF_ADDRESS],
            entry.data[CONF_NETWORK_KEY],
        )
        async_add_entities(
            [IlumiAlarmsSensor(subentry, bulb), IlumiRhythmStageSensor(subentry, bulb)],
            config_subentry_id=subentry_id,
        )


def _days_text(days: list[str]) -> str:
    if len(days) == 7:
        return "daily"
    return ",".join(days)


class IlumiAlarmsSensor(SensorEntity):
    """State: the alarms in one line, e.g. "15:36 daily; 06:30 mon,tue".

    "none" when the bulb holds no alarm, "unknown" until they were read.
    Slots and action numbers are in the attribute "alarms".
    """

    _attr_has_entity_name = True
    _attr_name = "Alarms"
    _attr_icon = "mdi:alarm"
    _attr_should_poll = False

    def __init__(self, subentry: ConfigSubentry, bulb: IlumiBulb) -> None:
        self._bulb = bulb
        self._attr_unique_id = f"{format_mac(subentry.data[CONF_ADDRESS])}_alarms"
        self._attr_device_info = bulb_device_info(subentry)

    @property
    def native_value(self) -> str | None:
        alarms = self._bulb.alarms
        if alarms is None:
            return None
        if not alarms:
            return "none"
        return "; ".join(f"{a['time']} {_days_text(a['days'])}" for a in alarms)[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"alarms": self._bulb.alarms or []}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._bulb.async_add_listener(self.async_write_ha_state))


class IlumiRhythmStageSensor(SensorEntity):
    """The stage of the day rhythm that runs now: morning, day, evening or night.

    "off" while the Day rhythm switch of the bulb is off. The state follows the
    sun times, whatever the bulb itself shows (a colour set by hand stays
    until the next stage).
    """

    _attr_has_entity_name = True
    _attr_name = "Day stage"
    _attr_icon = "mdi:weather-sunset"
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [*STAGE_NAMES, "off"]

    def __init__(self, subentry: ConfigSubentry, bulb: IlumiBulb) -> None:
        self._bulb = bulb
        self._attr_unique_id = f"{format_mac(subentry.data[CONF_ADDRESS])}_day_stage"
        self._attr_device_info = bulb_device_info(subentry)

    @property
    def native_value(self) -> str:
        if not self._bulb.rhythm:
            return "off"
        index, _rgbw, _brightness = self._bulb.rhythm_stage_now()
        return STAGE_NAMES[index]

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._bulb.async_add_listener(self.async_write_ha_state))
        self.async_on_remove(
            async_track_time_interval(self.hass, self._async_tick, timedelta(minutes=1))
        )

    @callback
    def _async_tick(self, _now) -> None:
        """Once a minute: the stage may have changed (a callback, not a lambda:
        a plain lambda would run in a worker thread)."""
        self.async_write_ha_state()
