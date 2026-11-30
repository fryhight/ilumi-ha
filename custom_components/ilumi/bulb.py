"""What is shared by the entities of one Ilumi bulb.

A bulb has a light, a switch for its circadian mode and two buttons. They
all talk to the bulb through this object, so the commands and the known
state of the bulb are in one place.
"""
from __future__ import annotations

from collections.abc import Callable
import logging
import time

from homeassistant.components import persistent_notification
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

import asyncio

from .const import (
    CLOCK_TOLERANCE_SECONDS,
    DOMAIN,
    START_ACTION_DELAY_SECONDS,
    START_ACTION_INDEX,
)
from .manager import IlumiManager, Packet
from .protocol import (
    CMD_ENABLE_CIRCADIAN,
    CMD_GET_ALARM_DATA,
    CMD_GET_BULB_COLOR,
    CMD_GET_DATE_TIME,
    CMD_GET_DEVICE_INFO,
    CMD_GET_HARDWARE_TYPE,
    CMD_SET_COLOR,
    default_action,
    normalize_for_bulb,
    start_action_packets,
    describe_notification,
    enable_circadian,
    parse_clock_and_circadian,
    read_command,
    set_date_time,
)

_LOGGER = logging.getLogger(__name__)


class IlumiBulb:
    """One bulb: its address, its key and what is known about its circadian mode."""

    def __init__(
        self, hass: HomeAssistant, manager: IlumiManager, address: str, network_key: int
    ) -> None:
        self.hass = hass
        self.manager = manager
        self.address = address
        self.network_key = network_key
        # The circadian mode is "wanted" when the user switched it on. It is
        # also what the integration brings back after a power cut.
        self.circadian = False
        # "Always circadian": after a power cut, and when the light is turned
        # on again, the bulb goes back into its circadian mode.
        self.always = True
        self._listeners: list[Callable[[], None]] = []
        # What the bulb starts with after a power cut, as far as we know.
        self._start_kind: tuple | None = None
        self._start_generation = 0

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call listener whenever the known circadian state changes."""
        self._listeners.append(listener)

        @callback
        def _remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _remove

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    @callback
    def async_set_known_circadian(self, value: bool) -> None:
        """Remember the state without sending anything (restore, or read back)."""
        if self.circadian != value:
            self.circadian = value
            self._notify()

    @callback
    def async_set_always(self, value: bool) -> None:
        """Remember the "always circadian" wish (nothing is sent to the bulb)."""
        if self.always != value:
            self.always = value
            self._notify()

    async def async_store_start(self, kind: tuple, extra_delay: float = 0.0) -> None:
        """Teach the bulb what to do at power-up, after a short pause.

        kind is ("circadian",) or ("colour", (r, g, b, w), brightness). A
        slider fires many changes, so the write waits until it was quiet for
        a few seconds. Nothing is sent when the bulb already has this.
        """
        if kind == self._start_kind:
            return
        self._start_generation += 1
        generation = self._start_generation
        await asyncio.sleep(START_ACTION_DELAY_SECONDS + extra_delay)
        if generation != self._start_generation:
            return
        key = self.network_key
        if kind[0] == "circadian":
            command, payload = CMD_ENABLE_CIRCADIAN, bytes([1])
        else:
            r, g, b, w, level = normalize_for_bulb(kind[1], kind[2])
            command, payload = CMD_SET_COLOR, bytes([r, g, b, w, level, 0, 0])
        packets: list[Packet] = [
            (
                lambda seq: start_action_packets(
                    key, seq, START_ACTION_INDEX, command, payload
                ),
                True,
            ),
            (lambda seq: default_action(key, seq, START_ACTION_INDEX), True),
        ]
        try:
            await self.manager.async_send(self.address, packets)
        except HomeAssistantError as err:
            _LOGGER.debug("Could not store the start action of %s: %s", self.address, err)
            return
        self._start_kind = kind

    async def async_sync_time(self) -> None:
        """Set the clock inside the bulb to the current time."""
        key = self.network_key
        now = int(time.time())
        await self.manager.async_send(
            self.address, [(lambda seq: set_date_time(key, seq, now), True)]
        )

    async def async_set_circadian(self, enabled: bool) -> None:
        """Switch the circadian mode of the bulb itself on or off."""
        key = self.network_key
        await self.manager.async_send(
            self.address, [(lambda seq: enable_circadian(key, seq, enabled), True)]
        )
        self.async_set_known_circadian(enabled)

    async def async_turn_on_circadian(self) -> None:
        """The switch was turned on: set the clock if needed, then start the mode."""
        await self.async_ensure_circadian()

    async def async_ensure_circadian(self) -> None:
        """Make sure the bulb runs its circadian mode with a correct clock.

        The bulb is asked first. Its clock is only set when it is off by more
        than a couple of minutes (or cannot be read), and the circadian mode
        is only switched on when it is not on already.
        """
        key = self.network_key
        packets: list[Packet] = [
            (lambda seq: read_command(key, seq, CMD_GET_DATE_TIME), True),
            (lambda seq: read_command(key, seq, CMD_ENABLE_CIRCADIAN), True),
        ]
        answers = await self.manager.async_query(
            self.address,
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
            self.address,
            clock,
            "ok" if clock_ok else "will be set",
            circadian,
        )
        if not clock_ok:
            await self.async_sync_time()
        if circadian is not True:
            await self.async_set_circadian(True)
        else:
            self.async_set_known_circadian(True)
        if self.always:
            # Teach the bulb to start its circadian mode by itself.
            self.hass.async_create_task(self.async_store_start(("circadian",)))

    async def async_read_circadian(self) -> None:
        """Ask the bulb whether its circadian mode is on, and remember the answer."""
        key = self.network_key
        packets: list[Packet] = [
            (lambda seq: read_command(key, seq, CMD_ENABLE_CIRCADIAN), True)
        ]
        answers = await self.manager.async_query(
            self.address, packets, 3.0, expect={CMD_ENABLE_CIRCADIAN}
        )
        circadian, _clock = parse_clock_and_circadian(answers)
        if circadian is not None:
            self.async_set_known_circadian(circadian)

    async def async_read_status(self) -> None:
        """Ask the bulb what it knows and show the answers as a notification.

        Read only: model number, firmware, current colour, whether the
        circadian mode is on, and the bulb's clock.
        """
        key = self.network_key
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
        answers = await self.manager.async_query(self.address, packets, 4.0)
        lines = [describe_notification(a) for a in answers] or [
            "no answer from the bulb"
        ]
        report = "\n".join(f"- {line}" for line in lines)
        _LOGGER.info("Status of Ilumi bulb %s:\n%s", self.address, report)
        persistent_notification.async_create(
            self.hass,
            f"Time of this reading: {dt_util.now():%Y-%m-%d %H:%M:%S}\n\n{report}",
            title=f"Ilumi status {self.address}",
            notification_id=f"ilumi_status_{self.address}",
        )
        circadian, _clock = parse_clock_and_circadian(answers)
        if circadian is not None:
            self.async_set_known_circadian(circadian)


def async_get_bulb(
    hass: HomeAssistant, manager: IlumiManager, address: str, network_key: int
) -> IlumiBulb:
    """Return the shared object of a bulb, creating it on first use."""
    bulbs: dict[str, IlumiBulb] = hass.data.setdefault(DOMAIN, {}).setdefault(
        "bulbs", {}
    )
    if address not in bulbs:
        bulbs[address] = IlumiBulb(hass, manager, address, network_key)
    return bulbs[address]
