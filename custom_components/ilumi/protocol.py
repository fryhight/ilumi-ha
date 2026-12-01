"""Packet builders for the Ilumi BLE protocol.

Pure Python, no Home Assistant imports, so it can be tested on its own.
Layout (see PROTOCOL.md of the ilumi-sdk project):

    bytes 0-3  network key, uint32 little endian, plaintext
    byte  4    sequence number (even, +2 per command, wraps at 256)
    byte  5    command type
    bytes 6..  payload

Single packets are at most 13 bytes. Only the colour pattern upload is longer
than one 20 byte write and is split into chunks (see pattern_packets).
"""
from __future__ import annotations

from datetime import datetime, timezone
import struct
import time

CMD_SET_COLOR = 0
CMD_TURN_ON = 4
CMD_TURN_OFF = 5
CMD_SET_COLOR_PATTERN = 7
CMD_START_COLOR_PATTERN = 8
CMD_SET_DAILY_ALARM = 9
CMD_SET_DATE_TIME = 12
CMD_GET_DATE_TIME = 13
CMD_DELETE_ALARM = 14
CMD_DELETE_ALL_ALARMS = 15
CMD_GET_BULB_COLOR = 16
CMD_CANDLE_MODE = 35
CMD_SET_COLOR_SMOOTH = 37
CMD_GET_DEVICE_INFO = 40
CMD_ENABLE_CIRCADIAN = 42
CMD_ADD_ACTION = 50
CMD_SET_DEFAULT_ACTION_IDX = 56
CMD_GET_HARDWARE_TYPE = 70
CMD_GET_ALARM_DATA = 75
CMD_DATA_CHUNK = 52
CMD_COMMISSION_WITH_ID = 58
CMD_PROXY_MSG = 28


def commission(new_key: int, seq: int, node_id: int, group_id: int) -> bytes:
    """COMMISSION_WITH_ID: give a bulb its network key, node id and group.

    Exactly what the SDK's commission() sends: the header already carries
    the NEW key, and the payload is key (uint32), node id and group id
    (uint16 each).
    """
    return pack_header(new_key, seq, CMD_COMMISSION_WITH_ID) + struct.pack(
        "<IHH", new_key & 0xFFFFFFFF, node_id & 0xFFFF, group_id & 0xFFFF
    )


def _clamp(value: int) -> int:
    return max(0, min(255, int(value)))


def pack_header(network_key: int, seq: int, command: int) -> bytes:
    """Return the 6-byte header."""
    return struct.pack("<IBB", network_key & 0xFFFFFFFF, seq & 0xFF, command)


def turn_on(network_key: int, seq: int, delay_ms: int = 0, transit_ms: int = 0) -> bytes:
    """TURN_ON with optional delay and fade-in (milliseconds)."""
    return pack_header(network_key, seq, CMD_TURN_ON) + struct.pack(
        "<HH", delay_ms, transit_ms
    )


def turn_off(network_key: int, seq: int, delay_ms: int = 0, transit_ms: int = 0) -> bytes:
    """TURN_OFF with optional delay and fade-out (milliseconds)."""
    return pack_header(network_key, seq, CMD_TURN_OFF) + struct.pack(
        "<HH", delay_ms, transit_ms
    )


def set_color(
    network_key: int, seq: int, r: int, g: int, b: int, w: int, brightness: int
) -> bytes:
    """SET_COLOR (fast variant, meant to be written without response)."""
    return pack_header(network_key, seq, CMD_SET_COLOR) + struct.pack(
        "<7B", _clamp(r), _clamp(g), _clamp(b), _clamp(w), _clamp(brightness), 0, 0
    )


def candle_mode(
    network_key: int, seq: int, r: int, g: int, b: int, w: int, brightness: int
) -> bytes:
    """CANDLE_MODE: flickering light in the given colour."""
    return pack_header(network_key, seq, CMD_CANDLE_MODE) + struct.pack(
        "<7B", _clamp(r), _clamp(g), _clamp(b), _clamp(w), _clamp(brightness), 0, 0
    )


def set_color_smooth(
    network_key: int,
    seq: int,
    r: int,
    g: int,
    b: int,
    w: int,
    brightness: int,
    duration_ms: int,
) -> bytes:
    """SET_COLOR_SMOOTH: fade to a colour over a time (tried on a real bulb).

    The time is sent in milliseconds up to 65 seconds, above that in seconds.
    """
    return pack_header(network_key, seq, CMD_SET_COLOR_SMOOTH) + smooth_payload(
        r, g, b, w, brightness, duration_ms
    )


def smooth_payload(
    r: int, g: int, b: int, w: int, brightness: int, duration_ms: int
) -> bytes:
    """The payload of SET_COLOR_SMOOTH (without the 6 byte header)."""
    duration_ms = max(0, int(duration_ms))
    if duration_ms < 65535:
        value, unit = duration_ms, 0
    else:
        value, unit = min(65535, duration_ms // 1000), 1
    return struct.pack(
        "<HB7B", value, unit, _clamp(r), _clamp(g), _clamp(b), _clamp(w), _clamp(brightness), 0, 0
    )


def start_pattern(network_key: int, seq: int, scene_idx: int) -> bytes:
    """START_COLOR_PATTERN for a pattern that is already stored in the bulb."""
    return pack_header(network_key, seq, CMD_START_COLOR_PATTERN) + struct.pack(
        "<B", scene_idx
    )


def pattern_packets(
    network_key: int,
    seq: int,
    scene_idx: int,
    frames,
    brightness_scale: int = 255,
    repeatable: int = 255,
    start_now: int = 1,
) -> list[bytes]:
    """Upload a colour pattern (a list of frames) and return the packets to write.

    Same layout as the SDK's set_color_pattern. The whole message is longer
    than 20 bytes, so it travels as DATA_CHUNK packets: each carries the
    total length, its offset and 10 bytes of the message (zero padded). The
    packets use consecutive sequence numbers, seq, seq+2, ... : the first
    one is for the message itself, the others for its chunks.

    brightness_scale (0-255) dims every frame, 255 leaves them as they are.
    """
    frame_bytes = bytearray()
    for f in frames:
        level = _clamp(f.get("brightness", 255) * _clamp(brightness_scale) // 255)
        frame_bytes += struct.pack(
            "<6B",
            _clamp(f.get("r", 0)),
            _clamp(f.get("g", 0)),
            _clamp(f.get("b", 0)),
            _clamp(f.get("w", 0)),
            level,
            0,
        )
        frame_bytes += struct.pack(
            "<IIBBBB", f.get("sustain_ms", 500), f.get("transit_ms", 100), 0, 0, 0, 0
        )
    header = pack_header(network_key, seq, CMD_SET_COLOR_PATTERN)
    scene = struct.pack(
        "<HBBBBB", 13 + len(frame_bytes), scene_idx, len(frames), repeatable, scene_idx, start_now
    )
    message = header + scene + bytes(frame_bytes)
    packets = []
    for number, offset in enumerate(range(0, len(message), 10), start=1):
        chunk = message[offset : offset + 10].ljust(10, b"\0")
        packets.append(
            pack_header(network_key, seq + 2 * number, CMD_DATA_CHUNK)
            + struct.pack("<HH10s", len(message), offset, chunk)
        )
    return packets


def chunked_message(network_key: int, seq: int, command: int, payload: bytes) -> list[bytes]:
    """Any command as DATA_CHUNK packets (same layout as pattern_packets)."""
    message = pack_header(network_key, seq, command) + payload
    packets = []
    for number, offset in enumerate(range(0, len(message), 10), start=1):
        chunk = message[offset : offset + 10].ljust(10, b"\0")
        packets.append(
            pack_header(network_key, seq + 2 * number, CMD_DATA_CHUNK)
            + struct.pack("<HH10s", len(message), offset, chunk)
        )
    return packets


def start_action_packets(
    network_key: int, seq: int, action_idx: int, command: int, payload: bytes
) -> list[bytes]:
    """Store an action that the bulb runs by itself at power-up.

    The action holds one complete command: a 6-byte header (key, sequence
    number and command, here zero except for the command) and its payload.
    Found out on a real bulb. Without the header the bulb ran the action
    wrongly and stayed dark. Returns the chunk packets for the upload.
    """
    inner = bytes(5) + bytes([command]) + payload
    action = struct.pack("<BBHBBH", action_idx, 0xFF, 0, 0, 0, len(inner)) + inner
    return chunked_message(network_key, seq, CMD_ADD_ACTION, action)


def to_bcd(value: int) -> int:
    """Binary coded decimal: 14 becomes 0x14. The bulb reads alarm times so."""
    return ((value // 10) << 4) | (value % 10)


def set_daily_alarm(
    network_key: int,
    seq: int,
    alarm_idx: int,
    action_idx: int,
    hour_utc: int,
    minute_utc: int,
    days_mask: int,
) -> bytes:
    """SET_DAILY_ALARM: run a stored action every day at a time of the bulb's clock.

    The time is UTC (the bulb's clock) as binary coded decimal; the plain
    number format was tested on a real bulb and never fires. Days mask:
    Sunday=1, Monday=2, Tuesday=4, ... Saturday=64, 127 for every day.
    """
    return pack_header(network_key, seq, CMD_SET_DAILY_ALARM) + bytes(
        [
            alarm_idx & 0xFF,
            action_idx & 0xFF,
            to_bcd(hour_utc),
            to_bcd(minute_utc),
            days_mask & 0x7F,
        ]
    )


def delete_alarm(network_key: int, seq: int, alarm_idx: int) -> bytes:
    """DELETE_ALARM: remove one alarm."""
    return pack_header(network_key, seq, CMD_DELETE_ALARM) + bytes([alarm_idx & 0xFF])


def delete_all_alarms(network_key: int, seq: int) -> bytes:
    """DELETE_ALL_ALARMS: remove every alarm."""
    return pack_header(network_key, seq, CMD_DELETE_ALL_ALARMS)


def default_action(network_key: int, seq: int, action_idx: int) -> bytes:
    """SET_DEFAULT_ACTION_IDX: the action to run at power-up (0xFF: none)."""
    return pack_header(network_key, seq, CMD_SET_DEFAULT_ACTION_IDX) + bytes([action_idx])


def normalize_for_bulb(rgbw, brightness):
    """Turn Home Assistant's rgbw tuple plus brightness into bulb values.

    Home Assistant lets the colour sliders scale the colour values themselves
    (dark red = small red value). The bulb ignores that size and only looks
    at its brightness byte, so the size is moved into that byte instead.
    Returns (r, g, b, w, level), with the largest colour channel at 255.
    """
    r, g, b, w = (_clamp(c) for c in rgbw)
    scale = max(r, g, b, w)
    if scale == 0:
        return 0, 0, 0, 0, 0
    r, g, b, w = ((c * 255 + scale // 2) // scale for c in (r, g, b, w))
    level = max(1, min(255, (_clamp(brightness) * scale + 127) // 255))
    return r, g, b, w, level


def set_date_time(network_key: int, seq: int, timestamp: int) -> bytes:
    """SET_DATE_TIME: set the clock inside the bulb (Unix time, UTC)."""
    return pack_header(network_key, seq, CMD_SET_DATE_TIME) + struct.pack(
        "<I", int(timestamp) & 0xFFFFFFFF
    )


def enable_circadian(network_key: int, seq: int, enabled: bool) -> bytes:
    """ENABLE_CIRCADIAN: switch the bulb's own circadian mode on or off."""
    return pack_header(network_key, seq, CMD_ENABLE_CIRCADIAN) + struct.pack(
        "<B", 1 if enabled else 0
    )


def circadian_frames(profile: dict[str, tuple[int, int, int]], now_seconds: int):
    """Turn a day profile into the frames of a repeating 24 hour pattern.

    profile maps "HH:MM" to an (r, g, b) colour. Same logic as the SDK's
    upload_circadian_profile: the list starts at "now", so the bulb fades
    towards the next point of the day first and then goes round the clock.
    Returns (start_colour, frames). start_colour is the colour that applies
    at "now". Every frame fades for as long as it takes to reach its point
    from the one before.

    The SDK's pattern is shorter than a day by the time that has passed since
    the current point, so its loop would start a little earlier every day.
    Here the last frame therefore holds its colour for that time, which makes
    the whole loop exactly 24 hours.
    """
    if not profile:
        raise ValueError("The profile is empty")
    day = 24 * 3600
    points = []
    for key in sorted(profile):
        hours, minutes = key.split(":")
        points.append((int(hours) * 3600 + int(minutes) * 60, profile[key]))
    current = -1
    for index, (at, _colour) in enumerate(points):
        if at <= now_seconds:
            current = index
        else:
            break
    if current == -1:
        current = len(points) - 1  # before the first point: the last one of yesterday
    count = len(points)
    frames = []
    for step in range(count):
        index = (current + 1 + step) % count
        at, (r, g, b) = points[index]
        if step == 0:
            start = now_seconds
        else:
            start = points[(index - 1) % count][0]
        duration = at - start if at > start else day - start + at
        frames.append(
            {
                "r": r,
                "g": g,
                "b": b,
                "w": 0,
                "brightness": 255,
                "sustain_ms": 0,
                "transit_ms": duration * 1000,
            }
        )
    frames[-1]["sustain_ms"] = ((now_seconds - points[current][0]) % day) * 1000
    return points[current][1], frames


def circadian_colour_at(
    profile: dict[str, tuple[int, int, int]], now_seconds: float
) -> tuple[int, int, int]:
    """The (r, g, b) colour of a day profile at a time of day, fading between points."""
    day = 24 * 3600
    points = []
    for key in sorted(profile):
        hours, minutes = key.split(":")
        points.append((int(hours) * 3600 + int(minutes) * 60, profile[key]))
    now = now_seconds % day
    before = points[-1]
    after = points[0]
    for index, point in enumerate(points):
        if point[0] <= now:
            before = point
            after = points[(index + 1) % len(points)]
    start = before[0]
    end = after[0]
    span = (end - start) % day or day
    passed = (now - start) % day
    fraction = min(1.0, passed / span)
    return tuple(
        int(round(a + (b - a) * fraction)) for a, b in zip(before[1], after[1])
    )  # type: ignore[return-value]


def read_command(network_key: int, seq: int, command: int, payload: bytes = b"") -> bytes:
    """A command that only asks the bulb for something (header plus payload)."""
    return pack_header(network_key, seq, command) + payload


def describe_notification(data: bytes) -> str:
    """Turn an answer of a bulb into one readable line.

    Only the answers the SDK documents are decoded. Everything else is shown
    as hex, so that its layout can be worked out from a real bulb.
    """
    if len(data) < 4:
        return f"short answer: {data.hex()}"
    command = data[0]
    raw = data.hex()
    try:
        if command == CMD_GET_DEVICE_INFO and len(data) >= 14:
            fw, boot, commission, model, reset, ble = struct.unpack("<HHBBHH", data[4:14])
            return (
                f"device info: firmware {fw}, bootloader {boot}, commission status "
                f"{commission}, MODEL NUMBER {model}, reset reason {reset}, "
                f"BLE stack {ble}  [{raw}]"
            )
        if command == CMD_GET_BULB_COLOR and len(data) >= 9:
            r, g, b, w, level = data[4:9]
            return f"colour: r={r} g={g} b={b} w={w} brightness={level}  [{raw}]"
        if command == CMD_GET_DATE_TIME and len(data) >= 8:
            stamp = struct.unpack("<I", data[4:8])[0]
            shown = datetime.fromtimestamp(stamp, timezone.utc)
            off = stamp - int(time.time())
            return (
                f"clock: {shown:%Y-%m-%d %H:%M:%S} UTC, {off:+d} s compared with "
                f"the real time  [{raw}]"
            )
        if command == CMD_ENABLE_CIRCADIAN:
            if len(data) >= 5:
                return f"circadian mode: {'on' if data[4] else 'off'}  [{raw}]"
            return f"circadian mode: the answer carries no on/off value  [{raw}]"
        if command == CMD_GET_HARDWARE_TYPE and len(data) >= 6:
            value = struct.unpack("<H", data[4:6])[0]
            return f"hardware type: {value}  [{raw}]"
        if command == CMD_GET_ALARM_DATA and len(data) >= 8:
            if data[4:8] == bytes.fromhex("efbeadde"):
                return f"alarm memory: empty (deadbeef)  [{raw}]"
            return f"alarm memory: {data[4:].hex()}  [{raw}]"
    except struct.error:
        pass
    return f"command {command}: {raw}"


def parse_clock_and_circadian(answers):
    """Pick the bulb's clock and circadian state out of its answers.

    Returns (circadian_on, clock). Each is None when no usable answer came.
    The clock layout (seconds since 1970 as a uint32 right after the 4 byte
    answer header) is a guess until it is seen on a real bulb; a value that
    is not a plausible date is treated as no answer.
    """
    circadian = None
    clock = None
    for data in answers:
        if len(data) >= 5 and data[0] == CMD_ENABLE_CIRCADIAN:
            circadian = bool(data[4])
        elif len(data) >= 8 and data[0] == CMD_GET_DATE_TIME:
            stamp = struct.unpack("<I", data[4:8])[0]
            if 946_684_800 <= stamp <= 4_102_444_800:  # years 2000 to 2100
                clock = stamp
    return circadian, clock


def from_bcd(value: int) -> int:
    """Binary coded decimal back to a number: 0x14 becomes 14."""
    return ((value >> 4) * 10) + (value & 0x0F)


def parse_alarm_answers(answers, slots: int):
    """Turn the answers to GET_ALARM_DATA (one request per slot, in order).

    Returns a list with one entry per slot: None for an empty slot, else
    (action_idx, hour_utc, minute_utc, days_mask). An empty slot answers with
    command 75 (deadbeef); a used slot with command 66 (16 bytes, the alarm
    is at bytes 4, 5, 8, 9 and 13 of the answer) followed by command 67.
    Layout read from a real bulb: kind 02, action, minute and hour as BCD in
    UTC, days mask. Returns None when the answers do not fit the slots.
    """
    found = []
    for data in answers:
        if not data:
            continue
        if data[0] == CMD_GET_ALARM_DATA:
            found.append(None)
        elif data[0] == 66 and len(data) >= 18:
            found.append(
                (data[9], from_bcd(data[13]), from_bcd(data[12]), data[17] & 0x7F)
            )
    return found if len(found) == slots else None


def proxy_message(
    network_key: int, seq: int, target_address: str, inner: bytes
) -> list[bytes]:
    """PROXY_MSG (28): ask the connected bulb to pass one command on through
    the Bluetooth mesh to the bulb with this address.

    Layout from the SDK (send_proxy_message): ttl/service type (47 for inner
    messages up to 17 bytes, else 15), number of addresses, length of
    address plus inner message (uint16), the address (little endian) and the
    complete inner message with its own 6-byte header. The whole message is
    sent as data chunks. Experimental: the SDK notes that mesh routing is
    unreliable.
    """
    mac = bytes(int(part, 16) for part in target_address.split(":"))[::-1]
    if len(mac) != 6:
        raise ValueError(f"Not a Bluetooth address: {target_address}")
    ttl = 47 if len(inner) <= 17 else 15
    payload = struct.pack("<BBH", ttl, 1, 6 + len(inner)) + mac + inner
    return chunked_message(network_key, seq, CMD_PROXY_MSG, payload)


def _mac_bytes(address: str) -> bytes:
    """Bluetooth address as the bulbs send it: little endian."""
    return bytes(int(part, 16) for part in address.split(":"))[::-1]


def unwrap_proxy_answer(data: bytes, target: str) -> bytes | None:
    """The answer of a bulb that was reached through another bulb (mesh).

    The connected bulb passes the answer on as command 28: ttl, number of
    addresses, the address of the answering bulb (little endian), length,
    then the answer itself as command number plus payload. Returns the answer
    in the layout of a direct answer (command, 0, length, payload), or None
    when it is not an answer of this bulb.
    """
    if len(data) < 11 or data[0] != CMD_PROXY_MSG:
        return None
    if data[2:8] != _mac_bytes(target):
        return None
    length = struct.unpack("<H", data[8:10])[0]
    inner = data[10 : 10 + length]
    if not inner:
        return None
    payload = inner[1:]
    return bytes([inner[0], 0]) + struct.pack("<H", len(payload)) + payload


def parse_neighbours(answers) -> dict[str, tuple[int, int]]:
    """The mesh neighbours a bulb reports (command 31): address -> (hops, rssi)."""
    result: dict[str, tuple[int, int]] = {}
    for data in answers:
        if len(data) < 4 or data[0] != 31:
            continue
        size = struct.unpack("<H", data[2:4])[0]
        body = data[4 : 4 + size]
        for offset in range(0, len(body) - 7, 8):
            entry = body[offset : offset + 8]
            address = ":".join(f"{b:02X}" for b in entry[0:6][::-1])
            result[address] = (entry[6], struct.unpack("b", entry[7:8])[0])
    return result


def parse_hardware_type(answers) -> int | None:
    """The hardware type a bulb reports (command 70), or None."""
    for data in answers:
        if len(data) >= 6 and data[0] == CMD_GET_HARDWARE_TYPE:
            return struct.unpack("<H", data[4:6])[0]
    return None
