"""Ilumi Bluetooth bulbs, controlled locally through Home Assistant's Bluetooth stack.

One config entry holds the network key that all bulbs share. Every bulb is a
sub-entry of that entry and shows up as its own device.
"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import entity_registry as er

from .const import CONF_ADDRESS, CONF_CONNECTIONS, DEFAULT_CONNECTIONS, DOMAIN
from .manager import async_get_manager

PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.SWITCH,
    Platform.BUTTON,
    Platform.SENSOR,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the Ilumi entry. The manager with the BLE connection is shared."""
    if CONF_ADDRESS in entry.data:
        # Version 0.2 and 0.3 made one entry per bulb. Those cannot be
        # converted without knowing the shared key, so they have to be added again.
        raise ConfigEntryError(
            "This is an entry from an older version, one entry per bulb. "
            "Delete it and add the Ilumi integration again, then add the bulb under it."
        )
    manager = await async_get_manager(hass)
    manager.set_connections(entry.options.get(CONF_CONNECTIONS, DEFAULT_CONNECTIONS))
    # The day rhythm settings (stage colours, times, fade); the bulbs read them from here.
    hass.data.setdefault(DOMAIN, {})["rhythm_options"] = dict(entry.options)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    _async_remove_old_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def _async_remove_old_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the entities that version 0.10 dropped (Always circadian, Start
    circadian, Alarms), so they do not stay behind as "unavailable"."""
    registry = er.async_get(hass)
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.unique_id.endswith(("_circadian_always", "_start_circadian", "_alarms")):
            registry.async_remove(item.entity_id)


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when a bulb is added, changed or removed."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload, and drop the shared manager with the last entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        others = [
            e
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.entry_id != entry.entry_id
        ]
        if not others:
            hass.data.get(DOMAIN, {}).pop("bulbs", None)
            manager = hass.data.get(DOMAIN, {}).pop("manager", None)
            if manager is not None:
                await manager.async_shutdown()
    return unloaded
