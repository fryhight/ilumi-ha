"""Tests for the pure day rhythm calculations (no Home Assistant needed)."""
import datetime
import importlib.util
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

_path = Path(__file__).parent.parent / "custom_components" / "ilumi" / "rhythm.py"
_spec = importlib.util.spec_from_file_location("rhythm", _path)
rhythm = importlib.util.module_from_spec(_spec)
sys.modules["rhythm"] = rhythm
_spec.loader.exec_module(rhythm)

BERLIN = ZoneInfo("Europe/Berlin")
DAY = datetime.date(2026, 12, 2)
SUN = {
    "dawn": datetime.datetime(2026, 12, 2, 6, 34, tzinfo=datetime.timezone.utc),
    "sunrise": datetime.datetime(2026, 12, 2, 7, 15, tzinfo=datetime.timezone.utc),
    "sunset": datetime.datetime(2026, 12, 2, 15, 12, tzinfo=datetime.timezone.utc),
}


def test_stage_times_follow_the_sun():
    times = rhythm.stage_times(DAY, BERLIN, SUN)
    assert [t.strftime("%H:%M") for t in times] == ["07:34", "08:45", "16:12", "18:12"]


def test_fallback_without_sun():
    times = rhythm.stage_times(DAY, BERLIN, {**SUN, "dawn": None})
    assert [t.strftime("%H:%M") for t in times] == ["07:15", "08:15", "17:30", "20:30"]


def test_current_stage_before_sunrise_is_sleep():
    times = rhythm.stage_times(DAY, BERLIN, SUN)
    early = datetime.datetime(2026, 12, 2, 5, 0, tzinfo=BERLIN)
    assert rhythm.current_stage(times, early) == 3


def test_current_stage_during_the_day():
    times = rhythm.stage_times(DAY, BERLIN, SUN)
    at = lambda h, m: datetime.datetime(2026, 12, 2, h, m, tzinfo=BERLIN)
    assert rhythm.current_stage(times, at(7, 40)) == 0
    assert rhythm.current_stage(times, at(12, 0)) == 1
    assert rhythm.current_stage(times, at(16, 30)) == 2
    assert rhythm.current_stage(times, at(23, 0)) == 3


def test_minutes_between_wraps_midnight():
    t = datetime.time
    assert rhythm.minutes_between(t(23, 55), t(0, 5)) == 10
    assert rhythm.minutes_between(t(8, 0), t(8, 0)) == 0


def _alarms(times, shift=0, drop=None):
    out = []
    for slot, start in enumerate(times):
        if slot == drop:
            continue
        moved = start + datetime.timedelta(minutes=shift if slot == 0 else 0)
        out.append({"slot": slot, "time": moved.strftime("%H:%M"), "days": list(range(7))})
    return out


def test_alarms_match_within_ten_minutes():
    times = rhythm.stage_times(DAY, BERLIN, SUN)
    assert rhythm.alarms_match(times, _alarms(times))
    assert rhythm.alarms_match(times, _alarms(times, shift=10))
    assert not rhythm.alarms_match(times, _alarms(times, shift=11))
    assert not rhythm.alarms_match(times, _alarms(times, drop=2))
    assert not rhythm.alarms_match(times, None)


def test_alarm_not_every_day_does_not_match():
    times = rhythm.stage_times(DAY, BERLIN, SUN)
    alarms = _alarms(times)
    alarms[1]["days"] = [0, 1, 2]
    assert not rhythm.alarms_match(times, alarms)


def test_default_stage_names_and_colours():
    names = [s.name for s in rhythm.DEFAULT_STAGES]
    assert names == ["morning", "day", "evening", "night"]
    assert rhythm.DEFAULT_STAGES[0].rgbw == (100, 80, 55, 255)
    assert rhythm.DEFAULT_STAGES[0].brightness == 191  # 75 %


def test_options_change_a_stage():
    stages = rhythm.stages_from_options(
        {"day_offset": 60, "day_brightness": 50, "evening_colour": "255, 120, 10, 190"}
    )
    assert stages[1].offset_minutes == 60
    assert stages[1].brightness == 128
    assert stages[2].rgbw == (255, 120, 10, 190)
    # untouched stages keep their defaults
    assert stages[0] == rhythm.DEFAULT_STAGES[0]


def test_wrong_options_fall_back_to_defaults():
    stages = rhythm.stages_from_options(
        {"day_offset": "abc", "day_brightness": "x", "night_colour": "300, 0, 0, 0"}
    )
    assert stages[1] == rhythm.DEFAULT_STAGES[1]
    assert stages[3] == rhythm.DEFAULT_STAGES[3]


def test_parse_colour():
    assert rhythm.parse_colour("1, 2, 3, 4") == (1, 2, 3, 4)
    assert rhythm.parse_colour("1;2;3;4") == (1, 2, 3, 4)
    assert rhythm.parse_colour("1,2,3") is None
    assert rhythm.parse_colour("a,b,c,d") is None
    assert rhythm.parse_colour("0,0,0,256") is None


def test_stage_times_use_options():
    stages = rhythm.stages_from_options({"day_offset": 60})
    times = rhythm.stage_times(DAY, BERLIN, SUN, stages)
    assert times[1].strftime("%H:%M") == "09:15"


def test_temperature_curve_hits_the_default_colours():
    assert rhythm.colour_for_temperature(100) == (90, 90, 60, 255)
    assert rhythm.colour_for_temperature(90) == (100, 80, 55, 255)
    assert rhythm.colour_for_temperature(40) == (255, 110, 0, 200)
    assert rhythm.colour_for_temperature(20) == (255, 100, 0, 160)
    assert rhythm.colour_for_temperature(0) == (255, 70, 0, 60)
    assert rhythm.colour_for_temperature(-5) == rhythm.colour_for_temperature(0)
    assert rhythm.colour_for_temperature(250) == rhythm.colour_for_temperature(100)


def test_temperature_option_and_own_colour():
    stages = rhythm.stages_from_options({"day_temperature": 70})
    assert stages[1].rgbw == rhythm.colour_for_temperature(70)
    stages = rhythm.stages_from_options({"day_temperature": 70, "day_colour": "1, 2, 3, 4"})
    assert stages[1].rgbw == (1, 2, 3, 4)
    stages = rhythm.stages_from_options({"day_colour": ""})
    assert stages[1].rgbw == (90, 90, 60, 255)


def test_default_brightness_percent():
    percent = [round(s.brightness * 100 / 255) for s in rhythm.DEFAULT_STAGES]
    assert percent == [75, 100, 75, 50]


def test_defaults_are_the_four_known_stages():
    assert [(s.name, s.offset_minutes) for s in rhythm.DEFAULT_STAGES] == [
        ("morning", 0), ("day", 30), ("evening", 0), ("night", 120)
    ]


def test_times_match_uses_the_last_written_times():
    times = rhythm.stage_times(DAY, BERLIN, SUN)
    written = [t.isoformat() for t in times]
    assert rhythm.times_match(times, written)
    later = [t + datetime.timedelta(minutes=8) for t in times]
    assert rhythm.times_match(later, written)
    much_later = [t + datetime.timedelta(minutes=12) for t in times]
    assert not rhythm.times_match(much_later, written)
    assert not rhythm.times_match(times, None)
    assert not rhythm.times_match(times, written[:3])
