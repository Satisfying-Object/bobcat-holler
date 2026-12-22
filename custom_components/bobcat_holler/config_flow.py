"""Config flow for Bobcat Holler.

Setup is: scan for the panel (or type its IP) while it waits in "add keypad" mode -> we enroll (we
pick a fresh identity, the panel records it as a new keypad) -> choose whether to store the user
code, which is checked against the panel before anything is stored.  The enrolled identity and
the (encrypted) code are kept in the config entry; every later connection reuses the same keypad
slot.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.components import network
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .const import (
    CONF_ALLOW_PANIC,
    CONF_AUTO_BYPASS_LOW_BATTERY,
    CONF_AUTO_BYPASS_PERIMETER,
    CONF_AUTO_REMOVE_ZONES,
    CONF_CODE,
    CONF_IDENTITY,
    CONF_MOTION_HOLD,
    CONF_NATIVE_NIGHT,
    DEFAULT_MOTION_HOLD,
    DOMAIN,
    ENROLL_TIMEOUT,
    HANDSHAKE_TIMEOUT,
    MOTION_HOLD_MAX,
    REASON_KEYPAD_REMOVED,
    REAUTH_REASON,
)
from .panel import PanelUnavailable, session_validate_code, tcp_probe
from .protocol import HandshakeError, HandshakeTimeout, Session, SessionError, handshake, scan
from .vault import async_drop_key_if_unused, async_get_vault

_LOGGER = logging.getLogger(__name__)

CONF_INTERFACE = "interface"
CONF_PANEL = "panel"
MANUAL_SCHEMA = probatio.Schema({probatio.Required(CONF_HOST): str})
# The alarm code is never shown while it is typed.
CODE_FIELD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
CODE_SCHEMA = probatio.Schema({probatio.Required(CONF_CODE): CODE_FIELD})
CONF_STORE_CODE = "store_code"
RECONFIGURE_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): str,
        probatio.Optional(CONF_STORE_CODE): bool,
        probatio.Optional(CONF_CODE): CODE_FIELD,
    }
)
EMPTY_SCHEMA = probatio.Schema({})
# Bypassing needs the code: with the code typed for each action there is nothing to bypass with.
_NEEDS_STORED_CODE = (CONF_AUTO_BYPASS_LOW_BATTERY, CONF_AUTO_BYPASS_PERIMETER)
_OPTIONS = {
    option: probatio.Optional(option, default=False)
    for option in (
        CONF_AUTO_REMOVE_ZONES,
        CONF_AUTO_BYPASS_LOW_BATTERY,
        CONF_AUTO_BYPASS_PERIMETER,
        CONF_ALLOW_PANIC,
        CONF_NATIVE_NIGHT,
    )
}
# Not a yes/no like the rest: how long a motion zone's Occupancy sensor holds on (seconds).  One
# value for every motion zone, because it covers the detector's sleep window, which is the same
# on each of them; a single sensor that wants its own timing is a template helper's job.
_MOTION_HOLD = probatio.Optional(CONF_MOTION_HOLD, default=DEFAULT_MOTION_HOLD)
MOTION_HOLD_FIELD = NumberSelector(
    NumberSelectorConfig(
        min=0,
        max=MOTION_HOLD_MAX,
        step=10,
        unit_of_measurement="s",
        mode=NumberSelectorMode.BOX,
    )
)
OPTIONS_SCHEMA = probatio.Schema(
    {**{marker: bool for marker in _OPTIONS.values()}, _MOTION_HOLD: MOTION_HOLD_FIELD}
)
OPTIONS_SCHEMA_NO_CODE = probatio.Schema(
    {
        **{marker: bool for option, marker in _OPTIONS.items() if option not in _NEEDS_STORED_CODE},
        _MOTION_HOLD: MOTION_HOLD_FIELD,
    }
)


def new_identity() -> bytes:
    """A fresh 6-byte keypad identity (shown on the panel like a MAC address)."""
    raw = bytearray(os.urandom(6))
    raw[0] = (raw[0] & 0xFC) | 0x02
    return bytes(raw)


def normalize_host(value: str) -> str | None:
    """The panel speaks IPv4 only; return the canonical dotted quad or ``None``."""
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except ValueError:
        return None


def error_key(err: Exception, *, enrolling: bool = False) -> str:
    """Map a connection failure to a translated form error."""
    if isinstance(err, HandshakeTimeout):
        return "enroll_timeout" if enrolling else "no_answer"
    if isinstance(err, HandshakeError | SessionError | OSError):
        return "cannot_connect"
    return "unknown"


def default_title(host: str) -> str:
    return f"Alarm panel ({host})"


def moved_title(entry: ConfigEntry, host: str) -> str:
    """The entry title for a new address: follow it unless the user renamed the entry."""
    if entry.title == default_title(entry.data[CONF_HOST]):
        return default_title(host)
    return entry.title


async def connect_enrolled(host: str, identity: bytes) -> Session:
    """Open a verification session for an already-enrolled identity."""
    bind = await handshake(identity, panel_ip=host, fixed_port=True, timeout=HANDSHAKE_TIMEOUT)
    session = Session(host, bind, keepalive_interval=None)
    await session.connect()
    return session


class BobcatHollerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Bobcat Holler."""

    VERSION = 1

    @staticmethod
    def async_get_options_flow(config_entry: ConfigEntry) -> BobcatHollerOptionsFlow:
        return BobcatHollerOptionsFlow()

    def __init__(self) -> None:
        self._host: str | None = None
        self._identity: bytes | None = None
        self._session: Session | None = None
        self._enroll_task: asyncio.Task[None] | None = None
        self._scan_task: asyncio.Task[None] | None = None
        self._local_ip: str | None = None  # the interface the scan goes out on
        self._networks: list[str] = []
        self._found: list[str] = []  # addresses of the panels the scan found
        self._no_network = False

    # ---- lifecycle ----------------------------------------------------------------------
    @callback
    def async_remove(self) -> None:
        """The flow ended (finished, aborted or dismissed): release what it holds."""
        for task in (self._enroll_task, self._scan_task):
            if task is not None and not task.done():
                task.cancel()
        self._close_session_soon()

    def _close_session_soon(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            self.hass.async_create_background_task(session.close(), "bobcat_holler.flow_close")

    async def _close_session(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            await session.close()

    # ---- user: scan for the panel, or type its address ---------------------------------
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["scan", "manual"])

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if self._no_network:
            errors["base"] = "no_network"
            self._no_network = False
        if user_input is not None:
            host = normalize_host(user_input[CONF_HOST])
            if host is None:
                errors["base"] = "invalid_host"
            else:
                self._async_abort_entries_match({CONF_HOST: host})
                if not await tcp_probe(host):
                    errors["base"] = "cannot_connect"
                else:
                    self._host = host
                    return await self.async_step_enroll({})
        return self.async_show_form(
            step_id="manual",
            data_schema=self.add_suggested_values_to_schema(MANUAL_SCHEMA, user_input),
            errors=errors,
        )

    # ---- scan: list the panels that are waiting for a new keypad -------------------------
    async def _async_scan(self) -> None:
        assert self._local_ip is not None
        self._found = await scan(self._local_ip, timeout=ENROLL_TIMEOUT)

    async def async_step_scan(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Search the local network.  The panel only answers a new keypad while it is in keypad
        enrollment mode; the search never answers, so nothing is enrolled by it."""
        if self._scan_task is None:
            ips = [
                str(ip)
                for ip in await network.async_get_enabled_source_ips(self.hass)
                if ip.version == 4 and not ip.is_loopback and not ip.is_link_local
            ]
            if not ips:
                self._no_network = True
                return await self.async_step_manual()
            if self._local_ip not in ips:
                if len(ips) > 1:  # the search has to go out on one of them
                    self._networks = ips
                    return await self.async_step_scan_network()
                self._local_ip = ips[0]
            self._scan_task = self.hass.async_create_task(self._async_scan())
        if not self._scan_task.done():
            return self.async_show_progress(
                step_id="scan", progress_action="scan", progress_task=self._scan_task
            )
        return self.async_show_progress_done(next_step_id="scan_done")

    async def async_step_scan_network(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None and user_input.get(CONF_INTERFACE) in self._networks:
            self._local_ip = user_input[CONF_INTERFACE]
            return await self.async_step_scan()
        return self.async_show_form(
            step_id="scan_network",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_INTERFACE, default=self._networks[0]): SelectSelector(
                        SelectSelectorConfig(options=self._networks)
                    )
                }
            ),
        )

    async def async_step_scan_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        task, self._scan_task = self._scan_task, None
        assert task is not None
        try:
            task.result()
        except asyncio.CancelledError:
            return self.async_abort(reason="cancelled")
        except Exception:  # OSError: the network is unusable; anything else is a bug
            _LOGGER.exception("Panel scan failed")
            self._found = []
        configured = {e.data[CONF_HOST] for e in self._async_current_entries(include_ignore=False)}
        found = [ip for ip in self._found if ip not in configured]
        if self._found and not found:
            return self.async_abort(reason="already_configured")
        self._found = found
        if not found:
            return await self.async_step_scan_failed()
        return await self.async_step_select_panel()

    async def async_step_scan_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="scan_failed", menu_options=["scan", "manual"])

    async def async_step_select_panel(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None and user_input.get(CONF_PANEL) in self._found:
            self._host = user_input[CONF_PANEL]
            self._async_abort_entries_match({CONF_HOST: self._host})
            return await self.async_step_enroll({})
        return self.async_show_form(
            step_id="select_panel",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_PANEL, default=self._found[0]): SelectSelector(
                        SelectSelectorConfig(options=self._found)
                    )
                }
            ),
        )

    # ---- enroll: become a keypad --------------------------------------------------------
    async def _async_enroll(self) -> None:
        assert self._host is not None
        identity = new_identity()
        bind = await handshake(
            identity,
            panel_ip=self._host,
            local_ip=self._local_ip,
            enrollment=True,
            timeout=ENROLL_TIMEOUT,
        )
        session = Session(self._host, bind, keepalive_interval=30)
        try:
            await session.connect()
        except BaseException:  # includes cancellation: never leave a half-open session behind
            await session.close()
            raise
        self._identity, self._session = identity, session

    async def async_step_enroll(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._enroll_task is None:
            if user_input is None:
                return self.async_show_form(
                    step_id="enroll",
                    data_schema=EMPTY_SCHEMA,
                    description_placeholders={"host": self._host or ""},
                )
            self._enroll_task = self.hass.async_create_task(self._async_enroll())
        if not self._enroll_task.done():
            return self.async_show_progress(
                step_id="enroll", progress_action="enroll", progress_task=self._enroll_task
            )
        return self.async_show_progress_done(next_step_id="enroll_done")

    async def async_step_enroll_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        task, self._enroll_task = self._enroll_task, None
        assert task is not None
        try:
            task.result()
        except asyncio.CancelledError:
            return self.async_abort(reason="cancelled")
        except Exception as err:  # mapped to a translated error below
            if not isinstance(err, HandshakeError | SessionError | OSError):
                _LOGGER.exception("Unexpected error while enrolling")
            return self.async_show_form(
                step_id="enroll",
                data_schema=EMPTY_SCHEMA,
                description_placeholders={"host": self._host or ""},
                errors={"base": error_key(err, enrolling=True)},
            )
        if self.source == SOURCE_REAUTH:
            if CONF_CODE not in self._get_reauth_entry().data:
                return await self._async_finish(None)  # nothing stored, so nothing to ask for
            return await self.async_step_code()
        return await self.async_step_storage()

    # ---- storage: keep the code, or ask for it each time -------------------------------
    async def async_step_storage(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="storage", menu_options=["code", "no_code"])

    async def async_step_no_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The user will type the code for each action: nothing is stored."""
        return await self._async_finish(None)

    # ---- code: prove we have the user code ---------------------------------------------
    async def _live_session(self) -> Session:
        """The enrollment session, or a fresh one if the panel dropped it while the user typed."""
        if self._session is not None and self._session.connected:
            return self._session
        await self._close_session()
        assert self._host is not None and self._identity is not None
        self._session = await connect_enrolled(self._host, self._identity)
        return self._session

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            code = user_input[CONF_CODE].strip()
            try:
                session = await self._live_session()
                valid = await session_validate_code(session, code)
            except ValueError:
                errors["base"] = "invalid_code_format"
            except (HandshakeError, SessionError, OSError) as err:
                errors["base"] = error_key(err)
            else:
                if valid:
                    return await self._async_finish(code)
                errors["base"] = "invalid_code"
        return self.async_show_form(
            step_id="code",
            data_schema=CODE_SCHEMA,
            errors=errors,
        )

    async def _async_finish(self, code: str | None) -> ConfigFlowResult:
        assert self._host is not None and self._identity is not None
        await self._close_session()
        data: dict[str, Any] = {CONF_HOST: self._host, CONF_IDENTITY: self._identity.hex()}
        if code is not None:
            data[CONF_CODE] = (await async_get_vault(self.hass)).encrypt(code)
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=data)
        await self.async_set_unique_id(self._identity.hex())
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=default_title(self._host), data=data)

    # ---- reauth: the stored code or keypad entry stopped working -----------------------
    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        self._host = entry_data[CONF_HOST]
        self._identity = bytes.fromhex(entry_data[CONF_IDENTITY])
        if entry_data.get(REAUTH_REASON) == REASON_KEYPAD_REMOVED:
            # The only thing that can fix a removed keypad entry is enrolling again, so don't
            # make the user choose; "enter the code again" could not work.
            return await self.async_step_reauth_enroll()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="reauth_confirm", menu_options=["reauth_code", "reauth_enroll"]
        )

    async def async_step_reauth_enroll(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        # A new identity replaces the old one; the entry (and its unique id) is kept.
        return await self.async_step_enroll()

    async def async_step_reauth_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        assert self._host is not None and self._identity is not None
        if user_input is not None:
            code = user_input[CONF_CODE].strip()
            try:
                valid = await self._verify_code(self._host, self._identity, code)
            except ValueError:
                errors["base"] = "invalid_code_format"
            except (HandshakeError, SessionError, OSError) as err:
                errors["base"] = error_key(err)
            else:
                if valid:
                    token = (await async_get_vault(self.hass)).encrypt(code)
                    return self.async_update_reload_and_abort(
                        self._get_reauth_entry(), data_updates={CONF_CODE: token}
                    )
                errors["base"] = "invalid_code"
        return self.async_show_form(step_id="reauth_code", data_schema=CODE_SCHEMA, errors=errors)

    async def _verify_code(self, host: str, identity: bytes, code: str) -> bool:
        session = await connect_enrolled(host, identity)
        try:
            return await session_validate_code(session, code)
        finally:
            await session.close()

    # ---- reconfigure: new address and/or new code --------------------------------------
    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """A device with the panel's MAC address showed up at an address: follow the panel.

        Only panels already set up are matched (their MAC is registered on the device), so this
        never offers a new panel.  The new address is accepted only if it answers the keypad
        handshake for that entry's identity, so a host that merely claims the MAC is not adopted.
        """
        host = normalize_host(discovery_info.ip)
        mac = dr.format_mac(discovery_info.macaddress)
        devices = dr.async_get(self.hass)
        for entry in self._async_current_entries(include_ignore=False):
            if (
                devices.async_get_device_by_connection(
                    (dr.CONNECTION_NETWORK_MAC, mac), entry.entry_id
                )
                is None
            ):
                continue
            if host is None:
                return self.async_abort(reason="cannot_connect")
            if entry.data[CONF_HOST] == host:
                return self.async_abort(reason="already_configured")
            try:
                identity = bytes.fromhex(entry.data[CONF_IDENTITY])
            except ValueError:
                return self.async_abort(reason="cannot_connect")
            # The handshake needs no secret, so any host can answer it.  The one thing an
            # impostor cannot do is make the real panel go quiet: follow a "move" only when the
            # panel is NOT answering at the address we have.
            if await self._panel_answers_at_old_address(entry, identity):
                return self.async_abort(reason="panel_still_reachable")
            try:
                await (await connect_enrolled(host, identity)).close()
            except HandshakeError, SessionError, OSError:
                return self.async_abort(reason="cannot_connect")
            _LOGGER.info("The panel moved from %s to %s; updating", entry.data[CONF_HOST], host)
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"panel_moved_{entry.entry_id}",
                config_entry_id=entry.entry_id,
                is_fixable=False,
                is_persistent=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key="panel_moved",
                translation_placeholders={"old": entry.data[CONF_HOST], "new": host},
            )
            return self.async_update_reload_and_abort(
                entry,
                title=moved_title(entry, host),
                data_updates={CONF_HOST: host},
                reason="address_updated",
            )
        return self.async_abort(reason="no_devices_found")

    async def _panel_answers_at_old_address(self, entry: ConfigEntry, identity: bytes) -> bool:
        """Is the panel still there, at the address the entry has?"""
        if entry.state is ConfigEntryState.LOADED:
            client = entry.runtime_data.client
            if client.status.connected:
                return True  # we are talking to it right now
        try:
            await (await connect_enrolled(entry.data[CONF_HOST], identity)).close()
        except HandshakeError, SessionError, OSError:
            return False
        return True

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        has_code = CONF_CODE in entry.data
        errors: dict[str, str] = {}
        if user_input is not None:
            host = normalize_host(user_input[CONF_HOST])
            store = bool(user_input.get(CONF_STORE_CODE, has_code))
            code = (user_input.get(CONF_CODE) or "").strip() if store else ""
            if host is None:
                errors["base"] = "invalid_host"
            elif store and not code and not has_code:
                errors["base"] = "code_required"  # storing needs a code to store
            else:
                try:
                    identity = bytes.fromhex(entry.data[CONF_IDENTITY])
                    # Reuse the live session when the host is not changing.  Opening a
                    # second session on the same identity slot kicks the running client.
                    runtime = getattr(entry, "runtime_data", None)
                    live_client = (
                        runtime.client
                        if runtime is not None and host == entry.data[CONF_HOST]
                        else None
                    )
                    if code:
                        if live_client is not None:
                            try:
                                valid = await live_client.async_validate_code(code, typed=False)
                            except PanelUnavailable:
                                valid = await self._verify_code(host, identity, code)
                        else:
                            valid = await self._verify_code(host, identity, code)
                    else:
                        # No code to check; confirm the host responds — skip when the
                        # live client already proves it.
                        if live_client is None:
                            await (await connect_enrolled(host, identity)).close()
                        valid = True
                except ValueError:
                    errors["base"] = "invalid_code_format"
                except (HandshakeError, SessionError, OSError) as err:
                    errors["base"] = error_key(err)
                else:
                    if valid:
                        if not store:  # forget the stored code: it is typed for each action now
                            kept = {k: v for k, v in entry.data.items() if k != CONF_CODE}
                            result = self.async_update_reload_and_abort(
                                entry,
                                title=moved_title(entry, host),
                                data={**kept, CONF_HOST: host},
                            )
                            # Now nothing may hold a code: remove the key too, right away
                            # (the reload could fail if the panel is unreachable).
                            await async_drop_key_if_unused(self.hass)
                            return result
                        updates: dict[str, Any] = {CONF_HOST: host}
                        if code:
                            updates[CONF_CODE] = (await async_get_vault(self.hass)).encrypt(code)
                        return self.async_update_reload_and_abort(
                            entry, title=moved_title(entry, host), data_updates=updates
                        )
                    errors["base"] = "invalid_code"
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                RECONFIGURE_SCHEMA,
                user_input or {CONF_HOST: entry.data[CONF_HOST], CONF_STORE_CODE: has_code},
            ),
            errors=errors,
        )


class BobcatHollerOptionsFlow(OptionsFlowWithReload):
    """Options; the entry reloads when they change."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if CONF_CODE not in self.config_entry.data:
            return await self.async_step_init_no_code(user_input)
        return self._options_step("init", OPTIONS_SCHEMA, user_input)

    async def async_step_init_no_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The same options without the ones that need a stored code, and a text that says so."""
        return self._options_step("init_no_code", OPTIONS_SCHEMA_NO_CODE, user_input)

    def _options_step(
        self, step_id: str, schema: probatio.Schema, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, self.config_entry.options),
        )
