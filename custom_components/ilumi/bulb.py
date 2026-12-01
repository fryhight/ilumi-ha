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
import datetime

from .const import (
    ALARM_ACTION_BASE,
    ALARM_SLOTS,
    CLOCK_SYNC_INTERVAL_SECONDS,
    CLOCK_TOLERANCE_SECONDS,
    DOMAIN,
    HARDWARE_MODELS,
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
    delete_alarm,
    delete_all_alarms,
    parse_alarm_answers,
    parse_hardware_type,
    normalize_for_bulb,
    set_daily_alarm,
    start_action_packets,
    describe_notification,
    enable_circadian,
    parse_clock_and_circadian,
    read_command,
    set_date_time,
)

_LOGGER = logging.getLogger(__name__)


_DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def alarms_to_local(parsed: list) -> list[dict]:
    """Turn what the bulb reported (UTC, Sunday=1 mask) into local time and weekdays."""
    now = dt_util.now()
    result = []
    for slot, entry in enumerate(parsed):
        if entry is None:
            continue
        action, hour, minute, mask = entry
        days: set[int] = set()
        local_time = None
        for bit in range(7):
            if not mask & (1 << bit):
                continue
            utc_weekday = (bit - 1) % 7  # bit 0 is Sunday; Monday is 0 here
            today = dt_util.utcnow()
            day = today.date() + datetime.timedelta(
                days=(utc_weekday - today.weekday()) % 7
            )
            utc = datetime.datetime.combine(
                day, datetime.time(hour % 24, minute % 60), tzinfo=datetime.timezone.utc
            )
            local = dt_util.as_local(utc)
            local_time = local
            days.add(local.weekday())
        if local_time is None:
            continue
        result.append(
            {
                "slot": slot,
                "time": f"{local_time:%H:%M}",
                "days": [_DAY_NAMES[d] for d in sorted(days)],
                "action": action,
            }
        )
    return result


class IlumiBulb:
    """One bulb: its address, its key and what is known about its circadian mode."""

    def __init__(
        self, hass: HomeAssistant, manager: IlumiManager, address: str, network_key: int
    ) -> None:
        self.hass = hass
        self.manager = manager
        self.address = address
        self.network_key = network_key
        manager.register_bulb(address, network_key)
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

    # When the clock of the bulb was last set (time.monotonic); None = not yet
    # since Home Assistant started or since the bulb came back.
    last_clock_sync: float | None = None

    def clock_sync_due(self) -> bool:
        """True when the clock was never set in this run, or not for a day."""
        return (
            self.last_clock_sync is None
            or time.monotonic() - self.last_clock_sync > CLOCK_SYNC_INTERVAL_SECONDS
        )

    # What the bulb reported as its alarms (local time); None = not read yet.
    alarms: list[dict] | None = None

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

    async def async_set_alarm(
        self,
        slot: int,
        local_time: "datetime.time",
        weekdays: list[int],
        mode: str,
        rgbw: tuple[int, int, int, int] = (0, 0, 0, 0),
        brightness: int = 255,
    ) -> None:
        """Set a daily alarm that the bulb runs by itself, without Home Assistant.

        local_time is in Home Assistant's time zone and is turned into UTC
        here (the bulb only knows UTC). weekdays are 0 (Monday) to 6 (Sunday).
        mode is "circadian", "colour" or "off". The alarm lives in the bulb.
        """
        if not 0 <= slot < ALARM_SLOTS:
            raise HomeAssistantError(f"Alarm slot must be 0 to {ALARM_SLOTS - 1}")
        if not weekdays:
            raise HomeAssistantError("Choose at least one weekday")
        # For each chosen local weekday find the same moment in UTC; the UTC
        # weekday can differ (local 00:30 is the evening before in UTC).
        now = dt_util.now()
        mask = 0
        utc_time = None
        for weekday in set(weekdays):
            day = now.date() + datetime.timedelta(days=(weekday - now.weekday()) % 7)
            local = dt_util.as_local(
                datetime.datetime.combine(day, local_time, tzinfo=now.tzinfo)
            )
            utc = dt_util.as_utc(local)
            utc_time = utc
            mask |= 1 << ((utc.weekday() + 1) % 7)  # Sunday=1, Monday=2, ...
        assert utc_time is not None
        if mode == "circadian":
            command, payload = CMD_ENABLE_CIRCADIAN, bytes([1])
        elif mode == "off":
            command, payload = CMD_SET_COLOR, bytes([0, 0, 0, 0, 0, 0, 0])
        else:
            r, g, b, w, level = normalize_for_bulb(rgbw, brightness)
            command, payload = CMD_SET_COLOR, bytes([r, g, b, w, level, 0, 0])
        key = self.network_key
        action_idx = ALARM_ACTION_BASE + slot
        packets: list[Packet] = [
            (
                lambda seq: start_action_packets(key, seq, action_idx, command, payload),
                True,
            ),
            (
                lambda seq: set_daily_alarm(
                    key, seq, slot, action_idx, utc_time.hour, utc_time.minute, mask
                ),
                True,
            ),
        ]
        await self.manager.async_send(self.address, packets)
        await self.async_read_alarms()

    async def async_read_alarms(self) -> list[dict] | None:
        """Ask the bulb which alarms it holds and remember them (local time)."""
        key = self.network_key
        packets: list[Packet] = [
            (lambda seq, n=slot: read_command(key, seq, CMD_GET_ALARM_DATA, bytes([n])), True)
            for slot in range(ALARM_SLOTS)
        ]
        answers = await self.manager.async_query(
            self.address, packets, 1.0 + 0.4 * ALARM_SLOTS
        )
        parsed = parse_alarm_answers(answers, ALARM_SLOTS)
        if parsed is None:
            _LOGGER.debug("Alarms of %s could not be read reliably", self.address)
            return None
        self.alarms = alarms_to_local(parsed)
        self._notify()
        return self.alarms

    async def async_clear_alarms(self, slot: int | None = None) -> None:
        """Delete one alarm, or all of them when no slot is given."""
        key = self.network_key
        if slot is None:
            packets: list[Packet] = [(lambda seq: delete_all_alarms(key, seq), True)]
        else:
            packets = [(lambda seq: delete_alarm(key, seq, slot), True)]
        await self.manager.async_send(self.address, packets)
        await self.async_read_alarms()

    async def async_sync_time(self) -> None:
        """Set the clock inside the bulb to the current time."""
        key = self.network_key
        # The time is taken when the packet is sent, not before the connection
        # was made (that took a few seconds and the bulb ended up behind).
        await self.manager.async_send(
            self.address,
            [(lambda seq: set_date_time(key, seq, round(time.time())), True)],
        )
        self.last_clock_sync = time.monotonic()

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
            self.hass.async_create_background_task(self.async_store_start(("circadian",)), "ilumi_async_store_start")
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

    async def async_read_model(self) -> str | None:
        """The shape of the bulb (A19 or BR30) as the bulb reports it, or None.

        None when the bulb does not answer or reports a number that is not
        known. Works through the mesh too.
        """
        key = self.network_key
        answers = await self.manager.async_query(
            self.address,
            [(lambda seq: read_command(key, seq, CMD_GET_HARDWARE_TYPE), True)],
            3.0,
            expect={CMD_GET_HARDWARE_TYPE},
        )
        value = parse_hardware_type(answers)
        model = HARDWARE_MODELS.get(value) if value is not None else None
        if value is not None and model is None:
            _LOGGER.warning(
                "Ilumi bulb %s reports the unknown hardware type %s", self.address, value
            )
        return model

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
        await self.async_read_alarms()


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
