"""Light platform for Ilumi Bluetooth bulbs."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
import re
from typing import Any

import voluptuous as vol

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_RGBW_COLOR,
    ATTR_TRANSITION,
    EFFECT_OFF,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothCallbackMatcher
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import (
    CONNECTION_BLUETOOTH,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity

from .const import (
    ALARM_SLOTS,
    LAB_ALLOWED_COMMANDS,
    CIRCADIAN_DISPLAY_PROFILE,
    CIRCADIAN_DISPLAY_REFRESH_MINUTES,
    CIRCADIAN_SCENE_INDEX,
    CONF_ADDRESS,
    CONF_MODEL,
    CONF_NETWORK_KEY,
    DOMAIN,
    EFFECT_SCENE_INDEX,
    MODEL_A19,
    MODEL_ICONS,
)
from .bulb import IlumiBulb, async_get_bulb
from .effects import EFFECT_CANDLE, EFFECT_LIST, EFFECT_NAMES, EFFECTS
from .manager import IlumiManager, Packet
from .protocol import (
    chunked_message,
    describe_notification,
    pack_header,
    set_color_smooth,
    circadian_colour_at,
    candle_mode,
    circadian_frames,
    normalize_for_bulb,
    pattern_packets,
    proxy_message,
    set_color,
    start_pattern,
)

_LOGGER = logging.getLogger(__name__)

# What a bulb shows when it gets power: bright white, no startup animation
# once it is set up. Home Assistant adopts "on" when the bulb comes back, so
# Adaptive Lighting sees an "on" light. The integration also sends the last
# known colour; white is only used for a bulb that never had one.
POWER_UP_RGBW = (0, 0, 0, 255)
POWER_UP_BRIGHTNESS = 255

# Home Assistant only calls our advertisement callback when an advertisement
# differs from the previous one, so a bulb that comes back with the same data
# would never be noticed. This check asks directly instead.
PRESENCE_CHECK_SECONDS = 15


PARALLEL_UPDATES = 0  # commands to different bulbs may run at the same time

SERVICE_SYNC_TIME = "sync_time"
SERVICE_SET_CIRCADIAN = "set_circadian"
SERVICE_UPLOAD_PROFILE = "upload_day_profile"
SERVICE_READ_STATUS = "read_status"
SERVICE_SET_ALARM = "set_alarm"
SERVICE_CLEAR_ALARMS = "clear_alarms"
ATTR_ENABLED = "enabled"
ATTR_PROFILE = "profile"
_COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    """Convert "RRGGBB" or "#RRGGBB" to an (r, g, b) tuple."""
    match = _COLOR_RE.match(str(value).strip())
    if match is None:
        raise vol.Invalid(f"{value!r} is not a colour like FFA700")
    number = int(match.group(1), 16)
    return (number >> 16) & 255, (number >> 8) & 255, number & 255


_PROFILE_POINT = vol.Schema(
    {
        vol.Required("time"): cv.time,
        vol.Required("color"): vol.All(cv.string, _hex_to_rgb),
    }
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one light per bulb sub-entry."""
    manager: IlumiManager = hass.data[DOMAIN]["manager"]
    for subentry_id, subentry in entry.subentries.items():
        bulb = async_get_bulb(
            hass,
            manager,
            subentry.data[CONF_ADDRESS],
            entry.data[CONF_NETWORK_KEY],
        )
        async_add_entities(
            [IlumiLight(manager, entry, subentry, bulb)],
            config_subentry_id=subentry_id,
        )

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        SERVICE_SYNC_TIME, {}, "async_sync_time"
    )
    platform.async_register_entity_service(
        SERVICE_READ_STATUS, {}, "async_read_status"
    )
    platform.async_register_entity_service(
        SERVICE_SET_CIRCADIAN,
        {vol.Required(ATTR_ENABLED): cv.boolean},
        "async_set_circadian",
    )
    platform.async_register_entity_service(
        "send_command",
        {
            vol.Required("command"): vol.All(
                vol.Coerce(int), vol.In(sorted(LAB_ALLOWED_COMMANDS))
            ),
            vol.Optional("payload", default=""): cv.string,
            vol.Optional("chunked", default=False): cv.boolean,
            vol.Optional("wait", default=2.0): vol.All(
                vol.Coerce(float), vol.Range(min=0, max=10)
            ),
        },
        "async_send_command",
        supports_response=SupportsResponse.ONLY,
    )
    platform.async_register_entity_service(
        "send_via_proxy",
        {
            vol.Required("target_address"): cv.string,
            vol.Optional("command"): vol.All(
                vol.Coerce(int), vol.In(sorted(LAB_ALLOWED_COMMANDS))
            ),
            vol.Optional("payload", default=""): cv.string,
            vol.Optional("rgb_color", default=(255, 255, 255)): vol.All(
                vol.ExactSequence((cv.byte, cv.byte, cv.byte)), vol.Coerce(tuple)
            ),
            vol.Optional("brightness", default=255): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=255)
            ),
            vol.Optional("wait", default=3.0): vol.All(
                vol.Coerce(float), vol.Range(min=0, max=10)
            ),
        },
        "async_send_via_proxy",
        supports_response=SupportsResponse.ONLY,
    )
    platform.async_register_entity_service(
        SERVICE_SET_ALARM,
        {
            vol.Required("time"): cv.time,
            vol.Optional("slot", default=0): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=ALARM_SLOTS - 1)
            ),
            vol.Optional("days", default=list(_WEEKDAYS)): vol.All(
                cv.ensure_list, [vol.In(list(_WEEKDAYS))], vol.Length(min=1)
            ),
            vol.Optional("mode", default="circadian"): vol.In(
                ["circadian", "colour", "off"]
            ),
            vol.Optional("rgb_color"): vol.All(
                vol.ExactSequence((cv.byte, cv.byte, cv.byte)), vol.Coerce(tuple)
            ),
            vol.Optional("brightness", default=255): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=255)
            ),
        },
        "async_set_alarm",
    )
    platform.async_register_entity_service(
        SERVICE_CLEAR_ALARMS,
        {
            vol.Optional("slot"): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=ALARM_SLOTS - 1)
            )
        },
        "async_clear_alarms",
    )
    platform.async_register_entity_service(
        SERVICE_UPLOAD_PROFILE,
        {
            vol.Required(ATTR_PROFILE): vol.All(
                cv.ensure_list, [_PROFILE_POINT], vol.Length(min=1, max=24)
            )
        },
        "async_upload_day_profile",
    )


# Wait this long after a power-up before asking the bulb for its alarms.
ALARM_READ_DELAY_SECONDS = 10

_WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


class IlumiLight(LightEntity, RestoreEntity):
    """An Ilumi bulb. State is assumed, the bulb cannot be read back cheaply."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_color_mode = ColorMode.RGBW
    _attr_supported_color_modes = {ColorMode.RGBW}
    _attr_supported_features = LightEntityFeature.EFFECT | LightEntityFeature.TRANSITION
    _attr_effect_list = EFFECT_LIST

    def __init__(
        self,
        manager: IlumiManager,
        entry: ConfigEntry,
        subentry: ConfigSubentry,
        bulb: IlumiBulb,
    ) -> None:
        self._manager = manager
        self._bulb = bulb
        self._entry = entry
        self._subentry = subentry
        self._model_checked = False
        self._syncing_clock = False
        self._known_always = bulb.always
        self._address: str = subentry.data[CONF_ADDRESS]
        self._network_key: int = entry.data[CONF_NETWORK_KEY]
        model: str = subentry.data.get(CONF_MODEL, MODEL_A19)
        self._attr_unique_id = format_mac(self._address)
        self._attr_icon = MODEL_ICONS.get(model)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._address)},
            connections={(CONNECTION_BLUETOOTH, self._address)},
            manufacturer="Ilumi",
            model=model,
            name=subentry.title,
        )
        self._attr_is_on = False
        self._attr_effect: str | None = None
        self._want_effect: str | None = None
        self._attr_brightness = 255
        self._attr_rgbw_color = (255, 255, 255, 0)
        # What the user asked for most recently. The attributes above only
        # change once the bulb was really sent the command.
        self._want_on = False
        self._want_transition = 0.0
        self._want_brightness = 255
        self._want_rgbw: tuple[int, int, int, int] = (255, 255, 255, 0)
        self._attr_available = True
        self._generation = 0
        self._lock = asyncio.Lock()

    async def async_added_to_hass(self) -> None:
        """Restore the last known state."""
        await super().async_added_to_hass()
        self._attr_available = bluetooth.async_address_present(
            self.hass, self._address, connectable=True
        )
        self.async_on_remove(
            bluetooth.async_track_unavailable(
                self.hass, self._async_bulb_gone, self._address, connectable=True
            )
        )
        self.async_on_remove(
            bluetooth.async_register_callback(
                self.hass,
                self._async_bulb_seen,
                BluetoothCallbackMatcher(address=self._address, connectable=True),
                bluetooth.BluetoothScanningMode.ACTIVE,
            )
        )
        self.async_on_remove(
            async_track_time_interval(
                self.hass,
                self._async_check_presence,
                timedelta(seconds=PRESENCE_CHECK_SECONDS),
            )
        )
        self._known_always = self._bulb.always
        self.async_on_remove(self._bulb.async_add_listener(self._async_bulb_changed))
        self.async_on_remove(
            async_track_time_interval(
                self.hass,
                callback(lambda _now: self._async_show_circadian()),
                timedelta(minutes=CIRCADIAN_DISPLAY_REFRESH_MINUTES),
            )
        )
        last = await self.async_get_last_state()
        if last is None:
            return
        self._attr_is_on = last.state == STATE_ON
        brightness = last.attributes.get(ATTR_BRIGHTNESS)
        if brightness is not None:
            self._attr_brightness = int(brightness)
        rgbw = last.attributes.get(ATTR_RGBW_COLOR)
        if rgbw:
            self._attr_rgbw_color = tuple(int(v) for v in rgbw)  # type: ignore[assignment]
        self._want_on = self._attr_is_on
        self._want_brightness = self._attr_brightness
        self._want_rgbw = self._attr_rgbw_color  # type: ignore[assignment]

    @callback
    def _async_bulb_changed(self) -> None:
        """The shared bulb state changed: follow it."""
        if self._bulb.always != self._known_always:
            self._known_always = self._bulb.always
            self._async_teach_start(
                bool(self._attr_is_on),
                self._attr_effect,
                self._attr_rgbw_color,
                self._attr_brightness or 255,
            )
        self._async_show_circadian()
        if getattr(self, "entity_id", None):
            self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The alarms the bulb holds (local time), once they have been read."""
        alarms = self._bulb.alarms
        if alarms is None:
            return {}
        return {
            "alarms": alarms
            or "none",
        }

    @callback
    def _async_show_circadian(self) -> None:
        """While the bulb's circadian mode runs, show its colour for this time of day.

        The bulb does not report its real colour in that mode, so this is an
        estimate from the standard profile.
        """
        if self._bulb.rhythm:
            return  # the day rhythm shows the colour of its stage, not the estimate
        if not (self._bulb.circadian and self._attr_is_on and self._attr_available):
            return
        local = dt_util.now()
        seconds = local.hour * 3600 + local.minute * 60 + local.second
        r, g, b = circadian_colour_at(CIRCADIAN_DISPLAY_PROFILE, seconds)
        self._attr_rgbw_color = (r, g, b, 0)
        self._attr_brightness = 255
        self._attr_effect = None
        self.async_write_ha_state()

    @callback
    def _async_check_presence(self, _now: datetime) -> None:
        """Safety net next to the two callbacks: ask whether the bulb is heard."""
        if (
            self._attr_available
            and not self._syncing_clock
            and self._bulb.clock_sync_due()
        ):
            self._syncing_clock = True
            self.hass.async_create_background_task(self._async_sync_clock(), "ilumi_async_sync_clock")
        if self._attr_available and not self._model_checked:
            self._model_checked = True
            self.hass.async_create_background_task(self._async_check_model(), "ilumi_async_check_model")
        present = bluetooth.async_address_present(
            self.hass, self._address, connectable=True
        )
        if present:
            if not self._attr_available:
                self._async_bulb_seen(None, None)
            return
        # Not heard by any proxy: maybe another bulb hears it (mesh).
        if self._manager.relay_for(self._address) is not None:
            if not self._attr_available:
                _LOGGER.debug("Ilumi bulb %s is reached through the mesh", self._address)
                self._attr_available = True
                self.async_write_ha_state()
            return
        if self._attr_available:
            self._async_bulb_gone(None)
        else:
            self.hass.async_create_background_task(self._manager.async_find_relay(self._address), "ilumi_async_find_relay")

    async def _async_sync_clock(self) -> None:
        """Set the clock of the bulb (it drifts a few seconds a day)."""
        try:
            await self._bulb.async_sync_time()
        except HomeAssistantError as err:
            _LOGGER.debug("Clock sync of %s failed: %s", self._address, err)
        finally:
            self._syncing_clock = False

    async def _async_check_model(self) -> None:
        """Take the shape (A19 or BR30) from the bulb itself, once.

        The bulb reports its hardware type. When that differs from what was
        chosen at setup, the setup is corrected (the icon and the model of
        the device follow after the integration reloads).
        """
        try:
            model = await self._bulb.async_read_model()
        except HomeAssistantError as err:
            _LOGGER.debug("Could not read the shape of %s: %s", self._address, err)
            self._model_checked = False  # try again at the next check
            return
        if model is None or model == self._subentry.data.get(CONF_MODEL):
            return
        _LOGGER.info(
            "Ilumi bulb %s is a %s (was set up as %s), correcting",
            self._address,
            model,
            self._subentry.data.get(CONF_MODEL),
        )
        self.hass.config_entries.async_update_subentry(
            self._entry,
            self._subentry,
            data={**self._subentry.data, CONF_MODEL: model},
        )

    @callback
    def _async_bulb_gone(self, _info: Any) -> None:
        """No advertisements any more: the bulb lost power or is out of range."""
        if self._attr_available:
            if self._manager.relay_for(self._address) is not None:
                return  # still reached through the mesh
            _LOGGER.debug("Ilumi bulb %s is no longer seen", self._address)
            self._attr_available = False
            self.async_write_ha_state()
            self.hass.async_create_background_task(self._manager.async_find_relay(self._address), "ilumi_async_find_relay")

    @callback
    def _async_bulb_seen(self, _info: Any, _change: Any) -> None:
        """First advertisement after the bulb was gone: it just got power.

        A bulb that starts up is on and bright white, whatever it showed
        before. Home Assistant takes over "on" and sends the colour and
        brightness the bulb had before it lost power, as soon as the
        connection is up. Adaptive Lighting then corrects it to the current
        value of the day. A bulb that has never been used starts with white.
        """
        if self._attr_available:
            return
        self._bulb.last_clock_sync = None  # a bulb that was off gets its clock checked
        _LOGGER.debug(
            "Ilumi bulb %s is back (always circadian: %s)",
            self._address,
            self._bulb.always,
        )
        self._attr_available = True
        self._attr_is_on = True
        self._attr_effect = None
        self._want_effect = None
        self._want_on = True
        if self._bulb.rhythm:
            # The bulb keeps its stage alarms itself. It starts in the colour of
            # the last stage that was written, which may be an old one: the
            # colour of the running stage is sent as soon as possible.
            self._async_take_stage_colour()
            self.async_write_ha_state()
            self.hass.async_create_background_task(self._async_rhythm_after_power_up(), "ilumi_async_rhythm_after_power_up")
            return
        if self._bulb.always:
            # The bulb's own circadian mode takes over, after a check of its clock.
            self.async_write_ha_state()
            self._async_show_circadian()
            self.hass.async_create_background_task(self._async_circadian_after_power_up(), "ilumi_async_circadian_after_power_up")
            return
        # The colour and brightness attributes keep their last "on" values,
        # also while the bulb was off, so they are what the bulb showed last.
        if self._attr_rgbw_color is None or self._attr_brightness is None:
            self._attr_rgbw_color = POWER_UP_RGBW
            self._attr_brightness = POWER_UP_BRIGHTNESS
        self._want_rgbw = self._attr_rgbw_color  # type: ignore[assignment]
        self._want_brightness = self._attr_brightness
        self.async_write_ha_state()
        self.hass.async_create_background_task(self._async_restore_after_power_up(), "ilumi_async_restore_after_power_up")
    async def _async_read_alarms_later(self, delay: float) -> None:
        """Read the alarms of the bulb a little later (the bulb may be away)."""
        await asyncio.sleep(delay)
        try:
            await self._bulb.async_read_alarms()
        except HomeAssistantError as err:
            _LOGGER.debug("Could not read the alarms of %s: %s", self._address, err)

    @callback
    def _async_take_stage_colour(self) -> None:
        """Show and want the colour of the stage that runs now (day rhythm)."""
        _index, rgbw, brightness = self._bulb.rhythm_stage_now()
        self._attr_rgbw_color = rgbw
        self._attr_brightness = brightness
        self._want_rgbw = rgbw
        self._want_brightness = brightness

    async def _async_rhythm_after_power_up(self) -> None:
        """Give a bulb that just got power the stage colour, clock and stages."""
        try:
            # First the colour, so an old power-up colour is only seen briefly.
            # A colour the user picks in the meantime wins.
            await self._async_sync()
        except HomeAssistantError as err:
            _LOGGER.debug(
                "Could not send the stage colour to %s: %s", self._address, err
            )
        try:
            await self._bulb.async_sync_time()
            await self._bulb.async_apply_rhythm()
        except HomeAssistantError as err:
            _LOGGER.debug(
                "Could not update the day rhythm of %s: %s", self._address, err
            )

    async def _async_circadian_after_power_up(self) -> None:
        """Bring back the circadian mode of a bulb that just got power."""
        try:
            await self._bulb.async_ensure_circadian()
        except HomeAssistantError as err:
            _LOGGER.debug(
                "Could not start the circadian mode of %s: %s", self._address, err
            )
        await self._async_read_alarms_later(ALARM_READ_DELAY_SECONDS)

    async def _async_restore_after_power_up(self) -> None:
        """Send the last colour to a bulb that just got power."""
        try:
            await self._async_sync()
        except HomeAssistantError as err:
            # The bulb may not be connectable yet. It stays on white then.
            _LOGGER.debug(
                "Could not restore the last colour of %s: %s", self._address, err
            )
        await self._async_read_alarms_later(ALARM_READ_DELAY_SECONDS)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on, optionally with colour and brightness."""
        self._want_transition = float(kwargs.get(ATTR_TRANSITION) or 0)
        if ATTR_BRIGHTNESS in kwargs:
            self._want_brightness = int(kwargs[ATTR_BRIGHTNESS])
        if ATTR_RGBW_COLOR in kwargs:
            self._want_rgbw = tuple(int(v) for v in kwargs[ATTR_RGBW_COLOR])  # type: ignore[assignment]
            # A new colour ends a running effect.
            self._want_effect = None
        if ATTR_EFFECT in kwargs:
            effect = kwargs[ATTR_EFFECT]
            self._want_effect = (
                None if effect in (None, EFFECT_OFF) else str(effect)
            )
        self._want_on = True
        if kwargs.keys() & {ATTR_BRIGHTNESS, ATTR_RGBW_COLOR, ATTR_EFFECT}:
            # A colour, brightness or effect ends the bulb's circadian mode.
            self._bulb.async_set_known_circadian(False)
        elif self._bulb.rhythm:
            # Plain "on" with the day rhythm: the colour of the running stage.
            self._want_effect = None
            self._async_take_stage_colour()
        elif self._bulb.always:
            # Plain "on" with "always circadian": the bulb does its rhythm.
            self._attr_is_on = True
            self._attr_effect = None
            self._want_effect = None
            await self._bulb.async_turn_on_circadian()
            self._async_show_circadian()
            return
        await self._async_sync()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off."""
        self._want_transition = float(kwargs.get(ATTR_TRANSITION) or 0)
        self._want_on = False
        self._want_effect = None
        await self._async_sync()

    async def _async_sync(self) -> None:
        """Bring the bulb to the wanted state.

        Dragging a slider fires many calls in a row. Every call bumps a
        generation counter, and calls that were overtaken while waiting
        for the lock simply return, so the bulb only gets the latest value.
        """
        self._generation += 1
        generation = self._generation
        async with self._lock:
            if generation != self._generation:
                return
            want_on = self._want_on
            rgbw = self._want_rgbw
            brightness = self._want_brightness
            key = self._network_key

            # Colour and brightness alone switch the bulb on, like the SDK's own
            # scripts do. A separate TURN_ON made the bulb flash its default
            # white before the colour arrived. Off is brightness 0 for the
            # same reason, so on and off use the same command.
            effect = self._want_effect if want_on else None
            if effect is not None and effect != EFFECT_CANDLE and effect not in EFFECT_NAMES:
                _LOGGER.warning("Unknown effect %s ignored", effect)
                effect = self._want_effect = None
            if want_on:
                r, g, b, w, level = normalize_for_bulb(rgbw, brightness)
            else:
                r, g, b, w, level = 0, 0, 0, 0, 0
            transition_ms = int(self._want_transition * 1000)
            self._want_transition = 0.0
            if effect is None and transition_ms > 0:
                packets: list[Packet] = [
                    (
                        lambda seq: set_color_smooth(
                            key, seq, r, g, b, w, level, transition_ms
                        ),
                        True,
                    )
                ]
            elif effect is None:
                packets = [
                    (lambda seq: set_color(key, seq, r, g, b, w, level), True)
                ]
            elif effect == EFFECT_CANDLE:
                packets = [
                    (lambda seq: candle_mode(key, seq, r, g, b, w, level), True)
                ]
            else:
                frames = EFFECTS[EFFECT_NAMES[effect]]
                scale = brightness
                packets = [
                    (
                        lambda seq: pattern_packets(
                            key, seq, EFFECT_SCENE_INDEX, frames, scale
                        ),
                        True,
                    ),
                    (lambda seq: start_pattern(key, seq, EFFECT_SCENE_INDEX), True),
                ]

            try:
                await self._manager.async_send(self._address, packets)
            except HomeAssistantError:
                self._want_on = bool(self._attr_is_on)
                self._want_brightness = self._attr_brightness or 255
                self._want_rgbw = self._attr_rgbw_color  # type: ignore[assignment]
                self._want_effect = self._attr_effect
                raise

            self._attr_is_on = want_on
            self._attr_effect = effect
            if want_on:
                self._attr_rgbw_color = rgbw
                self._attr_brightness = brightness
            self.async_write_ha_state()
        self._async_teach_start(want_on, effect, rgbw, brightness, transition_ms / 1000)

    @callback
    def _async_teach_start(
        self, want_on: bool, effect, rgbw, brightness, wait: float = 0.0
    ) -> None:
        """Let the bulb remember its power-up behaviour itself.

        With "always circadian" it starts its circadian mode, otherwise it
        starts with the colour that was set last, without a white flash.
        With the day rhythm the integration sets the power-up colour itself
        (the colour of the running stage), so nothing is written here.
        """
        if self._bulb.rhythm:
            return
        if self._bulb.always:
            kind: tuple = ("circadian",)
        elif want_on and effect is None:
            kind = ("colour", tuple(rgbw), int(brightness))
        else:
            return
        self.hass.async_create_background_task(self._bulb.async_store_start(kind, wait), "ilumi_async_store_start")
    async def async_sync_time(self) -> None:
        """Set the clock inside the bulb to the current time."""
        await self._bulb.async_sync_time()

    async def async_set_circadian(self, enabled: bool) -> None:
        """Switch the circadian mode of the bulb itself on or off."""
        await self._bulb.async_set_circadian(enabled)

    async def async_upload_day_profile(self, profile: list[dict[str, Any]]) -> None:
        """Store a colour profile for the whole day in the bulb and start it.

        The bulb fades from point to point and repeats every 24 hours. It
        starts at the current time of day. A power loss restarts the pattern
        from the point it was started with, so upload it again after that.
        """
        key = self._network_key
        by_time = {
            f"{point['time'].hour:02d}:{point['time'].minute:02d}": point["color"]
            for point in profile
        }
        local = dt_util.now()
        now_seconds = local.hour * 3600 + local.minute * 60 + local.second
        start, frames = circadian_frames(by_time, now_seconds)
        r, g, b = start
        packets: list[Packet] = [
            (lambda seq: set_color(key, seq, r, g, b, 0, 255), True),
            (
                lambda seq: pattern_packets(
                    key, seq, CIRCADIAN_SCENE_INDEX, frames, 255, 255, 1
                ),
                True,
            ),
        ]
        await self._manager.async_send(self._address, packets)
        self._bulb.async_set_known_circadian(False)
        self._attr_is_on = True
        self._want_on = True
        self._attr_effect = None
        self._want_effect = None
        self.async_write_ha_state()

    async def async_send_command(
        self, command: int, payload: str, chunked: bool, wait: float
    ) -> dict[str, Any]:
        """For experiments: send one command and return what the bulb answers.

        payload is hex. chunked sends it as data chunks, which the bulb needs
        for messages longer than 20 bytes.
        """
        try:
            data = bytes.fromhex(payload.replace(" ", ""))
        except ValueError as err:
            raise HomeAssistantError(f"Payload is not hex: {err}") from err
        key = self._network_key
        if chunked:
            factory = lambda seq: chunked_message(key, seq, command, data)
        else:
            factory = lambda seq: pack_header(key, seq, command) + data
        answers = await self._manager.async_query(
            self._address, [(factory, True)], wait
        )
        return {
            "sent": f"command {command} payload {data.hex() or '-'}",
            "answers": [describe_notification(a) for a in answers],
        }

    async def async_send_via_proxy(
        self,
        target_address: str,
        rgb_color: tuple[int, int, int],
        brightness: int,
        wait: float,
        command: int | None = None,
        payload: str = "",
    ) -> dict[str, Any]:
        """Experiment: send a command to another bulb through this bulb (mesh).

        Without command a colour is set. With command (and hex payload) any
        allowed command is passed on, e.g. 16 to read the colour.
        """
        key = self._network_key
        r, g, b = rgb_color
        try:
            data = bytes.fromhex(payload.replace(" ", ""))
        except ValueError as err:
            raise HomeAssistantError(f"Payload is not hex: {err}") from err

        def _inner(seq: int) -> bytes:
            inner_seq = (seq + 2 * 40) & 0xFE
            if command is None:
                return set_color(key, inner_seq, r, g, b, 0, brightness)
            return pack_header(key, inner_seq, command) + data

        try:
            factory = lambda seq: proxy_message(
                key, seq, target_address.upper(), _inner(seq)
            )
            answers = await self._manager.async_query(
                self._address, [(factory, True)], wait
            )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        return {
            "sent": (
                f"command {command} payload {data.hex() or '-'}"
                if command is not None
                else f"colour {r},{g},{b} brightness {brightness}"
            )
            + f" to {target_address} via {self._address}",
            "answers": [describe_notification(a) for a in answers],
        }

    async def async_set_alarm(
        self,
        time: Any,
        slot: int,
        days: list[str],
        mode: str,
        brightness: int,
        rgb_color: tuple[int, int, int] | None = None,
    ) -> None:
        """Set a daily alarm inside the bulb (time in Home Assistant's time zone)."""
        r, g, b = rgb_color or (255, 255, 255)
        await self._bulb.async_set_alarm(
            slot,
            time,
            [_WEEKDAYS[d] for d in days],
            mode,
            (r, g, b, 0),
            brightness,
        )

    async def async_clear_alarms(self, slot: int | None = None) -> None:
        """Delete one alarm of the bulb, or all of them."""
        await self._bulb.async_clear_alarms(slot)

    async def async_read_status(self) -> None:
        """Ask the bulb what it knows and show the answers as a notification."""
        await self._bulb.async_read_status()
