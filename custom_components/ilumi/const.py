"""Constants for the Ilumi Bluetooth bulbs integration."""
from __future__ import annotations

DOMAIN = "ilumi"

CONF_ADDRESS = "address"
CONF_NETWORK_KEY = "network_key"
CONF_NODE_ID = "node_id"
CONF_SETUP = "setup"
CONF_MODEL = "model"

SUBENTRY_BULB = "bulb"
MODEL_A19 = "A19"
MODEL_BR30 = "BR30"
MODELS = [MODEL_A19, MODEL_BR30]
# Icon of the light entity per shape. The tall bulb keeps the default icon.
# What the bulb says about itself (command 70). Seen on real bulbs: 2 on
# three A19 bulbs, 3 on a BR30 bulb. Unknown numbers are not interpreted.
HARDWARE_MODELS = {2: MODEL_A19, 3: MODEL_BR30}
MODEL_ICONS = {MODEL_A19: None, MODEL_BR30: "mdi:lightbulb-spot"}

# Taken from PROTOCOL.md of the ilumi-sdk project.
SERVICE_UUID = "f000f0c0-0451-4000-b000-000000000000"
CHAR_UUID = "f000f0c1-0451-4000-b000-000000000000"

# The connection is dropped this long after the last command so that the
# Bluetooth proxy slot is free again for other devices.
IDLE_DISCONNECT_SECONDS = 6
# A bulb clock that differs from the real time by more than this is set again.
CLOCK_TOLERANCE_SECONDS = 120
# How often the clock of a bulb that stays reachable is set again.
CLOCK_SYNC_INTERVAL_SECONDS = 24 * 3600
# Option: how many bulbs may be connected at the same time.
CONF_CONNECTIONS = "connections"
DEFAULT_CONNECTIONS = 1
MAX_CONNECTIONS = 3
# Pause between two packets that belong to one user action.
COMMAND_GAP_SECONDS = 0.3
# Fade time for on/off in milliseconds.
TRANSIT_MS = 300

SEQ_STORAGE_KEY = "ilumi_seq"
SEQ_STORAGE_VERSION = 1

# Group number written into a bulb when it is set up. Nothing in this
# integration uses groups, the SDK's enroll.py uses 1 as well.
SETUP_GROUP_ID = 1

# Place in the bulb where the effect is stored, the SDK uses 4 as well.
EFFECT_SCENE_INDEX = 4
# Place for the day profile (circadian pattern), the SDK uses 1 as well.
CIRCADIAN_SCENE_INDEX = 1
# Pauses while a colour pattern is uploaded in chunks, taken from the SDK.
CHUNK_GAP_SECONDS = 0.05
CHUNK_DONE_SECONDS = 0.5

# A bulb you picked in the list lights up in this colour (R, G, B, W, brightness)
# so that you can see which one it is. A reset bulb obeys key 0.
# Colours shown on the bulbs in the "Add bulb" list, one per bulb, so that the
# person sees which bulb is which. (name, (R, G, B, W, brightness))
PICK_COLORS = [
    ("Red", (255, 0, 0, 0, 255)),
    ("Green", (0, 255, 0, 0, 255)),
    ("Blue", (0, 0, 255, 0, 255)),
    ("Yellow", (255, 255, 0, 0, 255)),
    ("Cyan", (0, 255, 255, 0, 255)),
    ("Magenta", (255, 0, 255, 0, 255)),
    ("Violet", (130, 0, 255, 0, 255)),
]
# If the dialog is left without picking, coloured bulbs turn white after this.
PICK_RESET_SECONDS = 60
RESET_COLOR = (0, 0, 0, 255, 255)

# Colours the bulb's own circadian mode goes through (from the Ilumi SDK).
# Only used to show a colour for the light while the mode runs. The bulb does
# not report its real colour in that mode, so this is an estimate.
CIRCADIAN_DISPLAY_PROFILE: dict[str, tuple[int, int, int]] = {
    "05:30": (0x82, 0x81, 0xFF),
    "11:00": (0xD7, 0xEF, 0xFF),
    "14:00": (0xD8, 0xFF, 0xAA),
    "17:00": (0xBA, 0xFF, 0x4D),
    "20:00": (0xFE, 0xFF, 0x0E),
    "22:00": (0xFF, 0xA7, 0x00),
}
CIRCADIAN_DISPLAY_REFRESH_MINUTES = 5

# Commands the "send_command" service may send. Left out on purpose: erasing
# all user data (20), node and group ids (21, 23, 24, 26), commissioning (58)
# and the config/bootloader command (65), which could lock the bulb out.
LAB_ALLOWED_COMMANDS = frozenset(
    {0, 1, 4, 5, 9, 10, 12, 13, 14, 15, 16, 22, 25, 31, 35, 37, 40, 42, 50, 51, 56, 61, 70, 75, 84}
)

# The action in the bulb that runs at power-up ("default action"), and how
# long to wait after the last colour change before it is written.
START_ACTION_INDEX = 10
START_ACTION_DELAY_SECONDS = 4

# Alarms: slot n (0 to 7) runs the stored action ALARM_ACTION_BASE + n.
ALARM_SLOTS = 8
ALARM_ACTION_BASE = 20
