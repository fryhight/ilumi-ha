"""Config flow for Ilumi Bluetooth bulbs.

The main flow creates the one entry that holds the network key all bulbs
share. Each bulb is then added as a sub-entry of that entry.
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothCallbackMatcher,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
    async_register_callback,
)
from homeassistant.config_entries import (
    ConfigEntry,
    OptionsFlow,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .rhythm import (
    CONF_FADE_MINUTES,
    DEFAULT_FADE_MINUTES,
    STAGE_NAMES,
    option_key,
    parse_colour,
    stage_defaults_for_form,
    stages_from_options,
)
from .const import (
    CONF_ADDRESS,
    CONF_CONNECTIONS,
    CONF_MODEL,
    CONF_NETWORK_KEY,
    CONF_NODE_ID,
    CONF_SETUP,
    DEFAULT_CONNECTIONS,
    DOMAIN,
    HARDWARE_MODELS,
    MAX_CONNECTIONS,
    MODEL_A19,
    PICK_COLORS,
    PICK_RESET_SECONDS,
    RESET_COLOR,
    SERVICE_UUID,
    SETUP_GROUP_ID,
    SUBENTRY_BULB,
)
from .manager import async_get_manager
from .protocol import (
    CMD_GET_HARDWARE_TYPE,
    commission,
    parse_hardware_type,
    read_command,
    set_color,
)

_LOGGER = logging.getLogger(__name__)

_MAC_RE = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")

# Option values that cannot clash with an address.
MANUAL = "manual_entry"
SHOW_ALL = "show_all"
RETRY = "search_again"
# How many devices the "all devices" list shows, strongest signal first.
MAX_ALL_DEVICES = 30
# A bulb's name is in its scan response, which scanners only ask for when
# active scanning is requested. The list is built after this many seconds.
SCAN_SECONDS = 5
COLOUR_TIMEOUT_SECONDS = 20


def looks_like_ilumi(name: str | None) -> bool:
    """Recognise a bulb by its Bluetooth name, the same rule the SDK uses."""
    if not name:
        return False
    return "ilumi" in name.lower() or name.startswith("L0") or name.startswith("Nrdic")


def advertises_service(info: BluetoothServiceInfoBleak) -> bool:
    """True if the device lists the Ilumi GATT service in its advertisement."""
    uuids = getattr(info, "service_uuids", None) or []
    return SERVICE_UUID in [str(u).lower() for u in uuids]


def has_name(info: BluetoothServiceInfoBleak) -> bool:
    """Home Assistant puts the address in place of a name that was not heard."""
    return bool(info.name) and info.name.upper() != info.address.upper()


def _parse_key(raw: str) -> int | None:
    """Accept the key as decimal or 0x-prefixed hex, return None if invalid."""
    text = raw.strip()
    try:
        value = int(text, 0)
    except ValueError:
        try:
            value = int(text, 10)
        except ValueError:
            return None
    return value if 0 <= value <= 0xFFFFFFFF else None


class IlumiConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create the single Ilumi entry with the shared network key."""

    VERSION = 1

    def __init__(self) -> None:
        # Picked once so that a form shown again after an error keeps it.
        self._new_key = str(random.randint(1000, 999999))

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Each bulb is a sub-entry."""
        return {SUBENTRY_BULB: BulbSubentryFlow}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """The settings of the integration."""
        return IlumiOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the network key. All bulbs will share it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            key = _parse_key(user_input[CONF_NETWORK_KEY])
            if key is None:
                errors[CONF_NETWORK_KEY] = "invalid_key"
            elif key == 0:
                errors[CONF_NETWORK_KEY] = "key_zero"
            else:
                return self.async_create_entry(
                    title="Ilumi", data={CONF_NETWORK_KEY: key}
                )
        schema = vol.Schema(
            {vol.Required(CONF_NETWORK_KEY, default=self._new_key): str}
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)


class IlumiOptionsFlow(OptionsFlow):
    """Settings: parallel connections and the day rhythm (stages, colours, fade)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            for name in STAGE_NAMES:
                text = (user_input.get(option_key(name, "colour")) or "").strip()
                if text and parse_colour(text) is None:
                    errors[option_key(name, "colour")] = "invalid_colour"
            if not errors:
                data: dict[str, Any] = {
                    CONF_CONNECTIONS: int(user_input[CONF_CONNECTIONS]),
                    CONF_FADE_MINUTES: int(user_input[CONF_FADE_MINUTES]),
                }
                for name in STAGE_NAMES:
                    data[option_key(name, "offset")] = int(user_input[option_key(name, "offset")])
                    data[option_key(name, "brightness")] = int(
                        user_input[option_key(name, "brightness")]
                    )
                    data[option_key(name, "temperature")] = int(user_input[option_key(name, "temperature")])
                    data[option_key(name, "colour")] = (
                        user_input.get(option_key(name, "colour")) or ""
                    ).strip()
                return self.async_create_entry(data=data)
        options = self.config_entry.options
        current = options.get(CONF_CONNECTIONS, DEFAULT_CONNECTIONS)
        fields: dict[Any, Any] = {
            vol.Required(CONF_CONNECTIONS, default=str(current)): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=str(n), label=str(n))
                        for n in range(1, MAX_CONNECTIONS + 1)
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_FADE_MINUTES,
                default=options.get(CONF_FADE_MINUTES, DEFAULT_FADE_MINUTES),
            ): NumberSelector(
                NumberSelectorConfig(min=0, max=60, step=1, mode=NumberSelectorMode.BOX)
            ),
        }
        for stage in stages_from_options(options):
            shown = stage_defaults_for_form(stage)
            name = stage.name
            fields[vol.Required(option_key(name, "offset"), default=shown["offset"])] = NumberSelector(
                NumberSelectorConfig(min=-360, max=360, step=5, mode=NumberSelectorMode.BOX)
            )
            fields[vol.Required(option_key(name, "brightness"), default=shown["brightness"])] = NumberSelector(
                NumberSelectorConfig(min=1, max=100, step=1, mode=NumberSelectorMode.BOX)
            )
            fields[vol.Required(option_key(name, "temperature"), default=shown["temperature"])] = NumberSelector(
                NumberSelectorConfig(min=0, max=100, step=1, mode=NumberSelectorMode.SLIDER)
            )
            fields[
                vol.Optional(
                    option_key(name, "colour"),
                    description={"suggested_value": options.get(option_key(name, "colour"), "")},
                )
            ] = TextSelector()
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(fields), errors=errors
        )


class BulbSubentryFlow(ConfigSubentryFlow):
    """Add or edit one bulb, picked from the bulbs in range or typed in."""

    def __init__(self) -> None:
        self._candidates: dict[str, BluetoothServiceInfoBleak] = {}
        self._address: str = ""
        self._default_name: str = ""
        self._scanned = False
        # address -> colour name, for bulbs that were lit up in the list
        self._coloured: dict[str, str] = {}
        self._cancel_reset: Any = None

    def _configured(self) -> set[str]:
        entry = self._get_entry()
        return {
            format_mac(sub.data[CONF_ADDRESS]) for sub in entry.subentries.values()
        }

    def _next_node_id(self) -> int:
        """Node numbers just count up, like in the SDK's enroll.py."""
        entry = self._get_entry()
        used = [sub.data.get(CONF_NODE_ID, 0) for sub in entry.subentries.values()]
        return max(used, default=0) + 1

    def _display_name(self, info: BluetoothServiceInfoBleak) -> str:
        if has_name(info):
            return info.name
        if advertises_service(info):
            return "Ilumi bulb"
        return "no name"

    def _heard(self) -> list[BluetoothServiceInfoBleak]:
        """Everything connectable that Home Assistant hears, strongest first."""
        configured = self._configured()
        infos = [
            info
            for info in async_discovered_service_info(self.hass, connectable=True)
            if format_mac(info.address) not in configured
        ]
        return sorted(infos, key=lambda info: info.rssi, reverse=True)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Pick a bulb from the ones that were heard nearby.

        Bulbs are recognised by their name. If none is recognised, all
        devices that are heard are listed instead, so that the person can see
        what Home Assistant hears and pick the bulb by its address.
        """
        if user_input is not None:
            choice = user_input[CONF_ADDRESS]
            if choice == MANUAL:
                return await self.async_step_manual()
            if choice == SHOW_ALL:
                return await self._async_show_list(show_all=True)
            if choice == RETRY:
                self._scanned = False
                return await self._async_show_list(show_all=False)
            info = self._candidates.get(choice)
            self._address = choice
            if info is not None and has_name(info):
                self._default_name = info.name
            elif info is not None and advertises_service(info):
                self._default_name = "Ilumi"
            else:
                self._default_name = ""
            await self._async_reset_colours(keep=choice)
            return await self.async_step_details()

        return await self._async_show_list(show_all=False)

    async def _async_scan(self) -> None:
        """Ask for active scanning for a few seconds, so that names are heard."""

        def _ignore(_info: BluetoothServiceInfoBleak, _change: Any) -> None:
            """Only the request for active scanning matters, not the data."""

        cancel = async_register_callback(
            self.hass,
            _ignore,
            BluetoothCallbackMatcher(connectable=True),
            BluetoothScanningMode.ACTIVE,
        )
        try:
            await asyncio.sleep(SCAN_SECONDS)
        finally:
            cancel()

    async def _async_show_list(self, show_all: bool) -> SubentryFlowResult:
        if not self._scanned:
            self._scanned = True
            await self._async_scan()
        heard = self._heard()
        _LOGGER.debug("Ilumi: %s connectable devices heard", len(heard))
        by_name = [info for info in heard if looks_like_ilumi(info.name)]
        by_service = [
            info for info in heard if advertises_service(info) and info not in by_name
        ]
        bulbs = by_name + by_service
        unnamed = [info for info in heard if not has_name(info)]
        _LOGGER.debug(
            "Ilumi: %s recognised by name, %s by service, %s without a name",
            len(by_name),
            len(by_service),
            len(unnamed),
        )
        for info in heard:
            if looks_like_ilumi(info.name) or advertises_service(info) or has_name(info):
                _LOGGER.debug(
                    "Ilumi: heard %s name=%r rssi=%s ilumi_service=%s",
                    info.address,
                    info.name,
                    info.rssi,
                    advertises_service(info),
                )
        if show_all:
            shown = heard[:MAX_ALL_DEVICES]
        elif bulbs:
            shown = bulbs
        else:
            # No bulb heard: do not list other devices, offer to search again.
            shown = []
        if not shown and show_all:
            return await self.async_step_manual()
        self._candidates = {info.address: info for info in shown}
        if shown and not show_all:
            await self._async_colour(shown)

        options = [
            SelectOptionDict(
                value=info.address,
                label=f"{self._label_start(info)} "
                f"({info.address}, heard by {self._heard_by(info)})",
            )
            for info in shown
        ]
        if not shown:
            options.append(
                SelectOptionDict(
                    value=RETRY,
                    label="No bulb heard. Reset the bulb and search again",
                )
            )
        if not show_all:
            options.append(
                SelectOptionDict(
                    value=SHOW_ALL,
                    label="Show all Bluetooth devices",
                )
            )
        options.append(
            SelectOptionDict(
                value=MANUAL,
                label="Enter address manually",
            )
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_ADDRESS): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def _async_light(self, address: str, color: tuple[int, ...]) -> None:
        """Set a colour on a bulb that was just reset (network key 0)."""
        manager = await async_get_manager(self.hass)
        await manager.async_send(
            address, [(lambda seq: set_color(0, seq, *color), True)]
        )

    def _heard_by(self, info: BluetoothServiceInfoBleak) -> str:
        """Which Bluetooth adapters and proxies hear this bulb, strongest first."""
        try:
            from homeassistant.components.bluetooth import (
                async_scanner_devices_by_address,
            )

            devices = async_scanner_devices_by_address(
                self.hass, info.address, connectable=True
            )
        except Exception:  # noqa: BLE001 - only a label, never block the list
            return info.source
        heard = sorted(
            devices, key=lambda d: d.advertisement.rssi, reverse=True
        )
        if not heard:
            return info.source
        return ", ".join(
            f"{self._scanner_name(d.scanner)} {d.advertisement.rssi} dBm"
            for d in heard
        )

    def _scanner_name(self, scanner: Any) -> str:
        """The name of a proxy as it is called in Home Assistant, e.g. "Everything Presence Lite 01".

        An ESPHome proxy reports itself by its Bluetooth address (the Wi-Fi
        address plus two) and by a host name that ends in the last three
        bytes of its Wi-Fi address. Both are tried against the connections of
        the devices. Falls back to the scanner's own name.
        """
        try:
            source = format_mac(scanner.source)
            suffix = str(scanner.name).rsplit("-", 1)[-1].lower()
            suffix_ok = len(suffix) == 6 and all(c in "0123456789abcdef" for c in suffix)
            for device in dr.async_get(self.hass).devices:
                for _kind, value in device.connections:
                    plain = value.replace(":", "").lower()
                    if value.lower() == source or (suffix_ok and plain.endswith(suffix)):
                        return device.name_by_user or device.name or scanner.name
        except Exception:  # noqa: BLE001 - only a label
            pass
        return scanner.name

    def _label_start(self, info: BluetoothServiceInfoBleak) -> str:
        """The colour a bulb shows, or its name if it could not be coloured."""
        return self._coloured.get(info.address) or self._display_name(info)

    async def _async_colour(self, shown: list[BluetoothServiceInfoBleak]) -> None:
        """Light every listed bulb in its own colour, one after the other.

        A bulb that does not react (not reset, out of reach) just keeps its
        name in the list.
        """
        await self._async_reset_colours()
        pairs = list(zip(shown, PICK_COLORS))
        tasks = [
            asyncio.ensure_future(self._async_light(info.address, color))
            for info, (_, color) in pairs
        ]
        # Do not let a bulb that is hard to connect to hold the list back:
        # after COLOUR_TIMEOUT_SECONDS the list is shown with the bulbs that
        # did light up coloured and the others by name only.
        await asyncio.wait(tasks, timeout=COLOUR_TIMEOUT_SECONDS)
        for task in tasks:
            if not task.done():
                task.cancel()
        for (info, (name, _)), task in zip(pairs, tasks):
            if task.done() and not task.cancelled() and task.exception() is None:
                self._coloured[info.address] = name
        self._start_reset_timer()

    def _start_reset_timer(self) -> None:
        self._stop_reset_timer()
        if not self._coloured:
            return

        async def _later(_now: Any) -> None:
            self._cancel_reset = None
            await self._async_reset_colours()

        self._cancel_reset = async_call_later(
            self.hass, PICK_RESET_SECONDS, _later
        )

    def _stop_reset_timer(self) -> None:
        if self._cancel_reset is not None:
            self._cancel_reset()
            self._cancel_reset = None

    async def _async_reset_colours(self, keep: str | None = None) -> None:
        """Turn the coloured bulbs white again, except the picked one."""
        for address in list(self._coloured):
            if address == keep:
                continue
            self._coloured.pop(address)
            try:
                await self._async_light(address, RESET_COLOR)
            except HomeAssistantError:
                pass  # best effort

    @callback
    def async_remove(self) -> None:
        """The dialog was closed: turn bulbs that are still coloured white."""
        self._stop_reset_timer()
        if self._coloured:
            self.hass.async_create_task(self._async_reset_colours())

    async def async_step_details(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Name, shape and setup for a bulb that was picked from the list."""
        return await self._async_details("details", user_input, manual=False)

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Address, name, shape and setup typed in by hand."""
        return await self._async_details("manual", user_input, manual=True)

    async def _async_details(
        self, step_id: str, user_input: dict[str, Any] | None, manual: bool
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_address = user_input[CONF_ADDRESS] if manual else self._address
            address = raw_address.strip().upper().replace("-", ":")
            if not _MAC_RE.match(address):
                errors[CONF_ADDRESS] = "invalid_address"
            elif format_mac(address) in self._configured():
                return self.async_abort(reason="already_configured")
            if not errors:
                key = self._get_entry().data[CONF_NETWORK_KEY]
                node_id = self._next_node_id()
                if user_input.get(CONF_SETUP, False):
                    try:
                        await self._async_commission(address, key, node_id)
                    except HomeAssistantError:
                        errors["base"] = "cannot_connect"
                model = MODEL_A19
                if not errors:
                    # The bulb knows its own shape (hardware type 2 = A19,
                    # 3 = BR30), so it is read, not asked. A19 is only the
                    # start value for a bulb that does not answer; the bulb
                    # corrects it when it is first reachable.
                    model = await self._async_detect_model(address, key) or model
                if not errors:
                    self._coloured.clear()
                    return self.async_create_entry(
                        title=user_input[CONF_NAME].strip() or address,
                        data={
                            CONF_ADDRESS: address,
                            CONF_MODEL: model,
                            CONF_NODE_ID: node_id,
                        },
                        unique_id=format_mac(address),
                    )

        fields: dict[Any, Any] = {}
        if manual:
            fields[vol.Required(CONF_ADDRESS)] = str
        fields[vol.Required(CONF_NAME, default=self._default_name)] = str
        fields[vol.Required(CONF_SETUP, default=True)] = bool
        return self.async_show_form(
            step_id=step_id, data_schema=vol.Schema(fields), errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change the name of a bulb (the shape is read from the bulb)."""
        subentry = self._get_reconfigure_subentry()
        if user_input is not None:
            return self.async_update_and_abort(
                self._get_entry(),
                subentry,
                title=user_input[CONF_NAME].strip() or subentry.title,
            )
        schema = vol.Schema({vol.Required(CONF_NAME, default=subentry.title): str})
        return self.async_show_form(step_id="reconfigure", data_schema=schema)

    async def _async_detect_model(self, address: str, key: int) -> str | None:
        """Ask the bulb for its hardware type, None if it does not tell."""
        manager = await async_get_manager(self.hass)
        try:
            answers = await manager.async_query(
                address,
                [(lambda seq: read_command(key, seq, CMD_GET_HARDWARE_TYPE), True)],
                3.0,
                expect={CMD_GET_HARDWARE_TYPE},
            )
        except HomeAssistantError:
            return None
        value = parse_hardware_type(answers)
        return HARDWARE_MODELS.get(value) if value is not None else None

    async def _async_commission(self, address: str, key: int, node_id: int) -> None:
        """Write the network key into a (reset) bulb, then light it up.

        The second packet proves that the key works and shows the person
        that the right bulb was set up: it lights bright white.
        """
        manager = await async_get_manager(self.hass)
        await manager.async_send(
            address,
            [
                (lambda seq: commission(key, seq, node_id, SETUP_GROUP_ID), True),
                (lambda seq: set_color(key, seq, 0, 0, 0, 255, 255), True),
            ],
        )
