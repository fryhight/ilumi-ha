"""The day rhythm: four stages (Energize, Focus, Relax, Sleep) kept in the bulb.

This is how the old Ilumi app did its "circadian suggestion": it wrote four
daily alarms into the bulb, each one switching the bulb to a stage colour.
The bulb runs them with its own clock, with or without Home Assistant.

Here the times of the stages follow the sun instead of a wake-up time, and
Home Assistant moves them when the sun moves more than a few minutes. The
functions in this file only calculate; nothing here talks to a bulb.
"""
from __future__ import annotations

from dataclasses import dataclass
import datetime

# Stages do not change when the sun moves less than this (flash wear, and
# nobody sees a few minutes).
MOVE_TOLERANCE_MINUTES = 10


@dataclass(frozen=True)
class Stage:
    """One stage: when it starts and what the bulb shows."""

    name: str
    rgbw: tuple[int, int, int, int]
    brightness: int  # 0 to 255
    anchor: str  # "sunrise" or "sunset"
    offset_minutes: int
    temperature: int = 100  # 100 clear white to 0 deepest warm, see colour_for_temperature


# One colour temperature scale from 100 (clear white) down to 0 (deepest warm,
# a dark orange). The anchor colours were chosen by looking at them on the
# bulbs; in between, the colour is mixed linearly. 100 is the Day colour.
TEMPERATURE_CURVE: tuple[tuple[int, tuple[int, int, int, int]], ...] = (
    (0, (255, 70, 0, 60)),
    (20, (255, 100, 0, 160)),
    (40, (255, 110, 0, 200)),
    (90, (100, 80, 55, 255)),
    (100, (90, 90, 60, 255)),
)


def colour_for_temperature(temperature: float) -> tuple[int, int, int, int]:
    """The "r, g, b, w" colour for a temperature from 0 to 100 (clamped)."""
    temperature = max(0.0, min(100.0, float(temperature)))
    for (t0, c0), (t1, c1) in zip(TEMPERATURE_CURVE, TEMPERATURE_CURVE[1:]):
        if temperature <= t1:
            f = (temperature - t0) / (t1 - t0)
            return tuple(round(a + (b - a) * f) for a, b in zip(c0, c1))  # type: ignore[return-value]
    return TEMPERATURE_CURVE[-1][1]


# Brightness is 0 to 255 (191 is 75 %, 128 is 50 %).
DEFAULT_STAGES: tuple[Stage, ...] = (
    Stage("morning", colour_for_temperature(90), 191, "dawn", 0, 90),
    Stage("day", colour_for_temperature(100), 255, "sunrise", 30, 100),
    Stage("evening", colour_for_temperature(40), 191, "sunset", 0, 40),
    Stage("night", colour_for_temperature(20), 128, "sunset", 120, 20),
)
STAGE_NAMES: tuple[str, ...] = tuple(s.name for s in DEFAULT_STAGES)
# Kept for code that only needs the list; the real list can come from the options.
STAGES = DEFAULT_STAGES

# How long the bulb fades from one stage to the next.
DEFAULT_FADE_MINUTES = 15

# Option keys, e.g. "morning_offset", "day_brightness", "evening_colour".
CONF_FADE_MINUTES = "fade_minutes"


def option_key(stage: str, field: str) -> str:
    """Name of the option of one stage ("offset", "brightness", "temperature" or "colour")."""
    return f"{stage}_{field}"


def parse_colour(text: str) -> tuple[int, int, int, int] | None:
    """"r, g, b, w" (each 0 to 255) as a tuple, or None if it does not fit."""
    try:
        parts = [int(p) for p in str(text).replace(";", ",").split(",")]
    except ValueError:
        return None
    if len(parts) != 4 or any(not 0 <= p <= 255 for p in parts):
        return None
    return (parts[0], parts[1], parts[2], parts[3])


def stages_from_options(options: dict | None) -> tuple[Stage, ...]:
    """The stages with the changes from the options applied to the defaults.

    The name and the sun event (dawn, sunrise, sunset) of a stage are fixed;
    offset (minutes from that event), brightness (percent) and colour
    temperature (100 clear white to 0 deepest warm) can be changed. A colour
    "r,g,b,w" in the options replaces the temperature (for experts). A wrong value falls back to the default.
    """
    options = options or {}
    result = []
    for stage in DEFAULT_STAGES:
        offset = options.get(option_key(stage.name, "offset"), stage.offset_minutes)
        try:
            offset = int(offset)
        except (TypeError, ValueError):
            offset = stage.offset_minutes
        percent = options.get(option_key(stage.name, "brightness"))
        try:
            brightness = round(float(percent) * 255 / 100) if percent is not None else stage.brightness
        except (TypeError, ValueError):
            brightness = stage.brightness
        temperature = options.get(option_key(stage.name, "temperature"), stage.temperature)
        try:
            temperature = max(0, min(100, int(temperature)))
        except (TypeError, ValueError):
            temperature = stage.temperature
        colour = options.get(option_key(stage.name, "colour"))
        rgbw = parse_colour(colour) if colour else None
        result.append(
            Stage(
                stage.name,
                rgbw or colour_for_temperature(temperature),
                max(1, min(255, brightness)),
                stage.anchor,
                offset,
                temperature,
            )
        )
    return tuple(result)


def stage_defaults_for_form(stage: Stage) -> dict:
    """What the options form shows for a stage."""
    return {
        "offset": stage.offset_minutes,
        "brightness": round(stage.brightness * 100 / 255),
        "temperature": stage.temperature,
    }


# Used when Home Assistant has no sun data (no home location, polar day).
FALLBACK_TIMES: tuple[datetime.time, ...] = (
    datetime.time(7, 15),
    datetime.time(8, 15),
    datetime.time(17, 30),
    datetime.time(20, 30),
)


def stage_times(
    day: datetime.date,
    tzinfo: datetime.tzinfo,
    sun: dict[str, datetime.datetime | None],
    stages: tuple[Stage, ...] = DEFAULT_STAGES,
) -> list[datetime.datetime]:
    """Local start time of every stage on the given day (same order as stages).

    sun holds the sun's events of that day ("dawn", "sunrise", "sunset").
    If one that is needed is missing, the fixed fallback times are used for
    all four stages, so the stages never end up in a strange order.
    """
    if any(sun.get(stage.anchor) is None for stage in stages):
        return [datetime.datetime.combine(day, t, tzinfo=tzinfo) for t in FALLBACK_TIMES]
    return [
        sun[stage.anchor].astimezone(tzinfo) + datetime.timedelta(minutes=stage.offset_minutes)
        for stage in stages
    ]


def current_stage(times: list[datetime.datetime], now: datetime.datetime) -> int:
    """Index of the stage that is running at "now".

    Before the first stage of the day the night stage (the last one) is still
    running.
    """
    index = len(times) - 1
    for i, start in enumerate(times):
        if start <= now:
            index = i
    return index


def minutes_between(a: datetime.time, b: datetime.time) -> int:
    """Shortest distance between two clock times in minutes (around midnight too)."""
    diff = abs((a.hour * 60 + a.minute) - (b.hour * 60 + b.minute))
    return min(diff, 1440 - diff)


def alarms_match(
    wanted: list[datetime.datetime], alarms: list[dict] | None
) -> bool:
    """True when the bulb already holds all stage alarms within the tolerance.

    alarms is what the bulb reported (see IlumiBulb.alarms): a list of dicts
    with "slot", "time" ("HH:MM", local) and "days". Only the first slots
    matter; one that is missing or off by more than the tolerance means the
    stages must be written again.
    """
    if alarms is None:
        return False
    by_slot = {a["slot"]: a for a in alarms}
    for slot, start in enumerate(wanted):
        alarm = by_slot.get(slot)
        if alarm is None or len(alarm.get("days", [])) != 7:
            return False
        hour, minute = (int(x) for x in alarm["time"].split(":"))
        if minutes_between(datetime.time(hour, minute), start.time()) > MOVE_TOLERANCE_MINUTES:
            return False
    return True


def times_match(
    wanted: list[datetime.datetime], written: list[str] | None
) -> bool:
    """True when the times last written to the bulb are still close enough.

    written holds the start times (ISO text) that were last sent to the bulb.
    Only the time of day counts, and a move of up to the tolerance is ignored.
    """
    if not written or len(written) != len(wanted):
        return False
    for start, text in zip(wanted, written):
        try:
            before = datetime.datetime.fromisoformat(text).time()
        except ValueError:
            return False
        if minutes_between(before, start.time()) > MOVE_TOLERANCE_MINUTES:
            return False
    return True
