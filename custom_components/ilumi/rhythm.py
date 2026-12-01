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


# Colours were chosen by looking at them on the bulbs: warm-neutral, never red.
# Brightness is 0 to 255 (178 is 70 %).
DEFAULT_STAGES: tuple[Stage, ...] = (
    Stage("morning", (100, 80, 55, 255), 178, "dawn", 0),
    Stage("day", (90, 90, 60, 255), 255, "sunrise", 30),
    Stage("evening", (255, 110, 0, 200), 204, "sunset", 0),
    Stage("night", (255, 100, 0, 160), 153, "sunset", 180),
)
STAGE_NAMES: tuple[str, ...] = tuple(s.name for s in DEFAULT_STAGES)
# Kept for code that only needs the list; the real list can come from the options.
STAGES = DEFAULT_STAGES

# How long the bulb fades from one stage to the next.
DEFAULT_FADE_MINUTES = 15

# Option keys, e.g. "morning_offset", "day_brightness", "evening_colour".
CONF_FADE_MINUTES = "fade_minutes"


def option_key(stage: str, field: str) -> str:
    """Name of the option of one stage ("offset", "brightness" or "colour")."""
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
    ("r,g,b,w") can be changed. A wrong value falls back to the default.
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
        colour = options.get(option_key(stage.name, "colour"))
        rgbw = parse_colour(colour) if colour is not None else None
        result.append(
            Stage(
                stage.name,
                rgbw or stage.rgbw,
                max(1, min(255, brightness)),
                stage.anchor,
                offset,
            )
        )
    return tuple(result)


def stage_defaults_for_form(stage: Stage) -> dict:
    """What the options form shows for a stage."""
    return {
        "offset": stage.offset_minutes,
        "brightness": round(stage.brightness * 100 / 255),
        "colour": ", ".join(str(c) for c in stage.rgbw),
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
