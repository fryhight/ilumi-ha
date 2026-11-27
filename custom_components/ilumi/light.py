"""Light platform for Ilumi Bluetooth bulbs."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
import re
import time
from typing import Any

import voluptuous as vol

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_RGBW_COLOR,
    EFFECT_OFF,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.components import bluetooth, persistent_notification
from homeassistant.components.bluetooth import BluetoothCallbackMatcher
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, callback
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
    CIRCADIAN_SCENE_INDEX,
    CLOCK_TOLERANCE_SECONDS,
    CONF_ADDRESS,
    CONF_MODEL,
    CONF_NETWORK_KEY,
    CONF_POWER_UP_MODE,
    DEFAULT_POWER_UP_MODE,
    DOMAIN,
    EFFECT_SCENE_INDEX,
    MODEL_A19,
    MODEL_ICONS,
    POWER_UP_CIRCADIAN,
    POWER_UP_NOTHING,
)
from .effects import EFFECT_CANDLE, EFFECT_LIST, EFFECT_NAMES, EFFECTS
from .manager import IlumiManager, Packet
from .protocol import (
    CMD_ENABLE_CIRCADIAN,
    CMD_GET_ALARM_DATA,
    CMD_GET_BULB_COLOR,
    CMD_GET_DATE_TIME,
    CMD_GET_DEVICE_INFO,
    CMD_GET_HARDWARE_TYPE,
    candle_mode,
    circadian_frames,
    describe_notification,
    enable_circadian,
    normalize_for_bulb,
    parse_clock_and_circadian,
    pattern_packets,
    read_command,
    set_color,
    set_date_time,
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
        async_add_entities(
            [IlumiLight(manager, entry, subentry)], config_subentry_id=subentry_id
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
        SERVICE_UPLOAD_PROFILE,
        {
            vol.Required(ATTR_PROFILE): vol.All(
                cv.ensure_list, [_PROFILE_POINT], vol.Length(min=1, max=24)
            )
        },
        "async_upload_day_profile",
    )


class IlumiLight(LightEntity, RestoreEntity):
    """An Ilumi bulb. State is assumed, the bulb cannot be read back cheaply."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_color_mode = ColorMode.RGBW
    _attr_supported_color_modes = {ColorMode.RGBW}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = EFFECT_LIST

    def __init__(
        self, manager: IlumiManager, entry: ConfigEntry, subentry: ConfigSubentry
    ) -> None:
        self._manager = manager
        self._address: str = subentry.data[CONF_ADDRESS]
        self._network_key: int = entry.data[CONF_NETWORK_KEY]
        self._power_up_mode: str = entry.options.get(
            CONF_POWER_UP_MODE, DEFAULT_POWER_UP_MODE
        )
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
    def _async_check_presence(self, _now: datetime) -> None:
        """Safety net next to the two callbacks: ask whether the bulb is heard."""
        present = bluetooth.async_address_present(
            self.hass, self._address, connectable=True
        )
        if present and not self._attr_available:
            self._async_bulb_seen(None, None)
        elif not present and self._attr_available:
            self._async_bulb_gone(None)

    @callback
    def _async_bulb_gone(self, _info: Any) -> None:
        """No advertisements any more: the bulb lost power or is out of range."""
        if self._attr_available:
            _LOGGER.debug("Ilumi bulb %s is no longer seen", self._address)
            self._attr_available = False
            self.async_write_ha_state()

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
        _LOGGER.debug(
            "Ilumi bulb %s is back (power-up mode: %s)",
            self._address,
            self._power_up_mode,
        )
        self._attr_available = True
        self._attr_is_on = True
        self._attr_effect = None
        self._want_effect = None
        self._want_on = True
        if self._power_up_mode == POWER_UP_NOTHING:
            # The bulb is left as it starts, bright white.
            self._attr_rgbw_color = POWER_UP_RGBW
            self._attr_brightness = POWER_UP_BRIGHTNESS
            self._want_rgbw = POWER_UP_RGBW
            self._want_brightness = POWER_UP_BRIGHTNESS
            self.async_write_ha_state()
            return
        if self._power_up_mode == POWER_UP_CIRCADIAN:
            # The bulb's own circadian mode takes over, after its clock is set.
            self.async_write_ha_state()
            self.hass.async_create_task(self._async_start_circadian_after_power_up())
            return
        # The colour and brightness attributes keep their last "on" values,
        # also while the bulb was off, so they are what the bulb showed last.
        if self._attr_rgbw_color is None or self._attr_brightness is None:
            self._attr_rgbw_color = POWER_UP_RGBW
            self._attr_brightness = POWER_UP_BRIGHTNESS
        self._want_rgbw = self._attr_rgbw_color  # type: ignore[assignment]
        self._want_brightness = self._attr_brightness
        self.async_write_ha_state()
        self.hass.async_create_task(self._async_restore_after_power_up())

    async def _async_start_circadian_after_power_up(self) -> None:
        """Start the circadian mode of a bulb that just got power.

        The bulb is asked first. Its clock is only set when it is off by more
        than a couple of minutes (or cannot be read), and the circadian mode
        is only switched on when it is not on already.
        """
        key = self._network_key
        try:
            packets: list[Packet] = [
                (lambda seq: read_command(key, seq, CMD_GET_DATE_TIME), True),
                (lambda seq: read_command(key, seq, CMD_ENABLE_CIRCADIAN), True),
            ]
            answers = await self._manager.async_query(
                self._address,
                packets,
                3.0,
                expect={CMD_GET_DATE_TIME, CMD_ENABLE_CIRCADIAN},
            )
            circadian, clock = parse_clock_and_circadian(answers)
            clock_ok = (
                clock is not None
                and abs(clock - int(time.time())) <= CLOCK_TOLERANCE_SECONDS
            )
            _LOGGER.debug(
                "Ilumi bulb %s: clock %s (%s), circadian %s",
                self._address,
                clock,
                "ok" if clock_ok else "will be set",
                circadian,
            )
            if not clock_ok:
                await self.async_sync_time()
            if circadian is not True:
                await self.async_set_circadian(True)
        except HomeAssistantError as err:
            _LOGGER.debug(
                "Could not start the circadian mode of %s: %s", self._address, err
            )

    async def _async_restore_after_power_up(self) -> None:
        """Send the last colour to a bulb that just got power."""
        try:
            await self._async_sync()
        except HomeAssistantError as err:
            # The bulb may not be connectable yet. It stays on white then.
            _LOGGER.debug(
                "Could not restore the last colour of %s: %s", self._address, err
            )

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on, optionally with colour and brightness."""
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
        await self._async_sync()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off."""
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
            if effect is None:
                packets: list[Packet] = [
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

    async def async_sync_time(self) -> None:
        """Set the clock inside the bulb to the current time."""
        key = self._network_key
        now = int(time.time())
        await self._manager.async_send(
            self._address, [(lambda seq: set_date_time(key, seq, now), True)]
        )

    async def async_set_circadian(self, enabled: bool) -> None:
        """Switch the circadian mode of the bulb itself on or off."""
        key = self._network_key
        await self._manager.async_send(
            self._address, [(lambda seq: enable_circadian(key, seq, enabled), True)]
        )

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
        self._attr_is_on = True
        self._want_on = True
        self._attr_effect = None
        self._want_effect = None
        self.async_write_ha_state()

    async def async_read_status(self) -> None:
        """Ask the bulb what it knows and show the answers as a notification.

        Read only. It shows the model number, firmware, current colour, whether
        the circadian mode is on, and the bulb's clock. Run it before and after
        a power cut to see whether the clock keeps running (a battery).
        """
        key = self._network_key
        commands = [
            (CMD_GET_DEVICE_INFO, b""),
            (CMD_GET_BULB_COLOR, b""),
            (CMD_ENABLE_CIRCADIAN, b""),
            (CMD_GET_DATE_TIME, b""),
            (CMD_GET_HARDWARE_TYPE, b""),
            (CMD_GET_ALARM_DATA, b"\x00"),
        ]
        packets: list[Packet] = [
            (lambda seq, c=command, p=payload: read_command(key, seq, c, p), True)
            for command, payload in commands
        ]
        answers = await self._manager.async_query(self._address, packets, 4.0)
        lines = [describe_notification(a) for a in answers] or ["no answer from the bulb"]
        report = "\n".join(f"- {line}" for line in lines)
        _LOGGER.info("Status of Ilumi bulb %s:\n%s", self._address, report)
        persistent_notification.async_create(
            self.hass,
            f"Time of this reading: {dt_util.now():%Y-%m-%d %H:%M:%S}\n\n{report}",
            title=f"Ilumi status {self._address}",
            notification_id=f"ilumi_status_{self._address}",
        )
