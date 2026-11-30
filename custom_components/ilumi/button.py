"""Buttons of an Ilumi bulb: start circadian, set clock, read status."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .bulb import IlumiBulb, async_get_bulb
from .const import CONF_ADDRESS, CONF_NETWORK_KEY, DOMAIN
from .manager import IlumiManager
from .switch import bulb_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the buttons of every bulb sub-entry."""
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
                IlumiStartCircadianButton(subentry, bulb),
                IlumiSetClockButton(subentry, bulb),
                IlumiReadStatusButton(subentry, bulb),
            ],
            config_subentry_id=subentry_id,
        )


class _IlumiButton(ButtonEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, subentry: ConfigSubentry, bulb: IlumiBulb, key: str) -> None:
        self._bulb = bulb
        self._attr_unique_id = f"{format_mac(subentry.data[CONF_ADDRESS])}_{key}"
        self._attr_device_info = bulb_device_info(subentry)


class IlumiStartCircadianButton(_IlumiButton):
    """Start the bulb's own circadian mode now (the clock is checked first)."""

    _attr_name = "Start circadian"
    _attr_icon = "mdi:theme-light-dark"

    def __init__(self, subentry: ConfigSubentry, bulb: IlumiBulb) -> None:
        super().__init__(subentry, bulb, "start_circadian")

    async def async_press(self) -> None:
        await self._bulb.async_turn_on_circadian()


class IlumiSetClockButton(_IlumiButton):
    """Set the clock inside the bulb to the current time."""

    _attr_name = "Set clock"
    _attr_icon = "mdi:clock-edit-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, subentry: ConfigSubentry, bulb: IlumiBulb) -> None:
        super().__init__(subentry, bulb, "set_clock")

    async def async_press(self) -> None:
        await self._bulb.async_sync_time()


class IlumiReadStatusButton(_IlumiButton):
    """Read model, colour, circadian state and clock; the answer is a notification."""

    _attr_name = "Read status"
    _attr_icon = "mdi:text-box-search-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, subentry: ConfigSubentry, bulb: IlumiBulb) -> None:
        super().__init__(subentry, bulb, "read_status")

    async def async_press(self) -> None:
        await self._bulb.async_read_status()
