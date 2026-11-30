"""Switch for the circadian mode of an Ilumi bulb."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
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
            [IlumiCircadianSwitch(subentry, bulb), IlumiAlwaysCircadianSwitch(subentry, bulb)], config_subentry_id=subentry_id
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


class IlumiCircadianSwitch(SwitchEntity, RestoreEntity):
    """On: the bulb runs its own circadian mode right now.

    Setting a colour switches it off. The state is the last one that was set
    or read from the bulb, the bulb is not polled.
    """

    _attr_has_entity_name = True
    _attr_name = "Circadian mode"
    _attr_icon = "mdi:theme-light-dark"
    _attr_should_poll = False

    def __init__(self, subentry: ConfigSubentry, bulb: IlumiBulb) -> None:
        self._bulb = bulb
        self._attr_unique_id = f"{format_mac(subentry.data[CONF_ADDRESS])}_circadian"
        self._attr_device_info = bulb_device_info(subentry)

    @property
    def is_on(self) -> bool:
        return self._bulb.circadian

    async def async_added_to_hass(self) -> None:
        """Restore the last state and follow the shared bulb object."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None:
            self._bulb.async_set_known_circadian(last.state == STATE_ON)
        self.async_on_remove(self._bulb.async_add_listener(self.async_write_ha_state))

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Check the clock of the bulb, set it if needed, start the mode."""
        await self._bulb.async_turn_on_circadian()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch the bulb's circadian mode off."""
        await self._bulb.async_set_circadian(False)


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
        self._bulb.async_set_always(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._bulb.async_set_always(False)
