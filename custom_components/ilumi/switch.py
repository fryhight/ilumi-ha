"""Switch for the "always circadian" wish of an Ilumi bulb, and the shared device info."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_point_in_time, async_track_time_change
from homeassistant.util import dt as dt_util
from homeassistant.helpers.device_registry import (
    CONNECTION_BLUETOOTH,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .bulb import IlumiBulb, async_get_bulb
from .const import CONF_ADDRESS, CONF_MODEL, CONF_NETWORK_KEY, DOMAIN, MODEL_A19
from .manager import IlumiManager

_LOGGER = logging.getLogger(__name__)

# Home Assistant is given a minute after its start before the bulbs are written.
RHYTHM_START_DELAY_SECONDS = 60


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one circadian switch per bulb sub-entry."""
    manager: IlumiManager = hass.data[DOMAIN]["manager"]
    for subentry_id, subentry in entry.subentries.items():
        bulb = async_get_bulb(
            hass,
            manager,
            subentry.data[CONF_ADDRESS],
            entry.data[CONF_NETWORK_KEY],
        )
        async_add_entities(
            [
                IlumiAlwaysCircadianSwitch(subentry, bulb),
                IlumiDayRhythmSwitch(subentry, bulb),
            ],
            config_subentry_id=subentry_id,
        )


def bulb_device_info(subentry: ConfigSubentry) -> DeviceInfo:
    """The device a bulb's entities belong to, the same one the light uses."""
    address: str = subentry.data[CONF_ADDRESS]
    return DeviceInfo(
        identifiers={(DOMAIN, address)},
        connections={(CONNECTION_BLUETOOTH, address)},
        manufacturer="Ilumi",
        model=subentry.data.get(CONF_MODEL, MODEL_A19),
        name=subentry.title,
    )


class IlumiAlwaysCircadianSwitch(SwitchEntity, RestoreEntity):
    """On: the bulb returns to its circadian mode after a power cut and when
    the light is turned on again. A colour that is set stays until then.

    Off: the bulb gets its last colour back after a power cut.
    """

    _attr_has_entity_name = True
    _attr_name = "Always circadian"
    _attr_icon = "mdi:update"
    _attr_should_poll = False

    def __init__(self, subentry: ConfigSubentry, bulb: IlumiBulb) -> None:
        self._bulb = bulb
        self._attr_unique_id = (
            f"{format_mac(subentry.data[CONF_ADDRESS])}_circadian_always"
        )
        self._attr_device_info = bulb_device_info(subentry)

    @property
    def is_on(self) -> bool:
        return self._bulb.always

    async def async_added_to_hass(self) -> None:
        """Restore the last wish. Without one, the default is on."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in (STATE_ON, "off"):
            self._bulb.async_set_always(last.state == STATE_ON)
        self.async_on_remove(self._bulb.async_add_listener(self.async_write_ha_state))

    async def async_turn_on(self, **kwargs: Any) -> None:
        if self._bulb.rhythm:
            await self._bulb.async_end_rhythm()  # the two exclude each other
        self._bulb.async_set_always(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._bulb.async_set_always(False)


class IlumiDayRhythmSwitch(SwitchEntity, RestoreEntity):
    """On: the bulb runs four stages through the day by itself (Energize, Focus,
    Relax, Sleep), timed by the sun. They are stored as alarms inside the bulb,
    so they keep running without Home Assistant and after a power cut.

    Home Assistant moves the alarms when the sun has moved more than 10 minutes,
    and sets the power-up colour of the bulb to the stage that runs now.
    """

    _attr_has_entity_name = True
    _attr_name = "Day rhythm"
    _attr_icon = "mdi:weather-sunset"
    _attr_should_poll = False

    def __init__(self, subentry: ConfigSubentry, bulb: IlumiBulb) -> None:
        self._bulb = bulb
        self._attr_unique_id = f"{format_mac(subentry.data[CONF_ADDRESS])}_day_rhythm"
        self._attr_device_info = bulb_device_info(subentry)
        self._unsub_stage = None

    @property
    def is_on(self) -> bool:
        return self._bulb.rhythm

    async def async_added_to_hass(self) -> None:
        """Restore the last wish and start the timers (default: off)."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state == STATE_ON:
            self._bulb.async_set_rhythm(True)
        self.async_on_remove(self._bulb.async_add_listener(self.async_write_ha_state))
        # A full update once a night: the sun times have moved a little.
        self.async_on_remove(
            async_track_time_change(self.hass, self._async_nightly, hour=3, minute=10, second=0)
        )
        self.async_on_remove(self._async_cancel_stage_timer)
        if self._bulb.rhythm:
            self._async_schedule_next_stage()
            self.hass.async_create_background_task(
                self._async_update(delay=RHYTHM_START_DELAY_SECONDS), "ilumi_rhythm_start"
            )

    @callback
    def _async_cancel_stage_timer(self) -> None:
        if self._unsub_stage is not None:
            self._unsub_stage()
            self._unsub_stage = None

    @callback
    def _async_schedule_next_stage(self) -> None:
        """Wake up at the next stage change to set the power-up colour."""
        self._async_cancel_stage_timer()
        now = dt_util.now()
        upcoming = [
            t
            for day in (now.date(), now.date() + timedelta(days=1))
            for t in self._bulb.rhythm_times(day)
            if t > now + timedelta(seconds=5)
        ]
        if not upcoming:
            return
        self._unsub_stage = async_track_point_in_time(
            self.hass, self._async_stage_changed, min(upcoming) + timedelta(seconds=20)
        )

    async def _async_stage_changed(self, _now) -> None:
        self._unsub_stage = None
        self._async_schedule_next_stage()
        if self._bulb.rhythm:
            await self._async_update(only_start=True)

    async def _async_nightly(self, _now) -> None:
        if self._bulb.rhythm:
            self._async_schedule_next_stage()
            await self._async_update()

    async def _async_update(self, only_start: bool = False, delay: float = 0) -> None:
        """Write the stages and the power-up colour; a bulb that is away waits
        until it is seen again (the light entity does it then)."""
        if delay:
            await asyncio.sleep(delay)
        try:
            await self._bulb.async_apply_rhythm(only_start=only_start)
        except HomeAssistantError as err:
            _LOGGER.debug("Day rhythm of %s not updated: %s", self._bulb.address, err)

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._bulb.async_set_rhythm(True)
        self._async_schedule_next_stage()
        try:
            await self._bulb.async_sync_time()
            await self._bulb.async_set_circadian(False)  # the bulb's own curve would fight the stages
            await self._bulb.async_show_stage()  # the colour first, writing the alarms takes about half a minute
            await self._bulb.async_apply_rhythm(force=True)
        except HomeAssistantError as err:
            raise HomeAssistantError(f"The bulb could not be reached: {err}") from err

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._async_cancel_stage_timer()
        await self._bulb.async_end_rhythm()
