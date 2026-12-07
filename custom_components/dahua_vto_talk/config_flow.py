"""Config and options flow."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_ANNOUNCE_MESSAGE,
    CONF_NOTIFY_OPEN,
    CONF_ANNOUNCE_PLAYERS,
    CONF_CANCEL_CALL_ENTITY,
    CONF_NO_HTTP_API,
    CONF_NOTIFY_SERVICES,
    CONF_ONVIF_PASSWORD,
    CONF_ONVIF_USERNAME,
    CONF_OPEN_DOOR_ENTITY,
    CONF_SNAPSHOTS,
    CONF_RING_ENTITY,
    CONF_RING_TIMEOUT,
    DEFAULT_RING_TIMEOUT,
    CONF_CHANNEL,
    CONF_FORCE_CODEC,
    CONF_HTTP_PORT,
    CONF_L16_LITTLE_ENDIAN,
    CONF_PACKET_BYTES,
    CONF_RESTORE_CODEC,
    CONF_FIX_SUB_STREAM,
    CONF_RTSP_PORT,
    CONF_SETUP_RECEIVE_AUDIO,
    CONF_SUBTYPE,
    CONF_WATCHDOG_INTERVAL,
    CONF_ZERO_TIMESTAMP,
    DEFAULT_CHANNEL,
    DEFAULT_HTTP_PORT,
    DEFAULT_PACKET_BYTES,
    DEFAULT_RTSP_PORT,
    DEFAULT_WATCHDOG_INTERVAL,
    DOMAIN,
    rtsp_login,
)
from .vto.http_api import DahuaAuthError, DahuaHttp, DahuaHttpError
from .vto.rtsp import AuthError, BackchannelSession, RtspError
from .vto.sdp import find_backchannel

_LOGGER = logging.getLogger(__name__)


def _user_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
            vol.Required(CONF_USERNAME, default=defaults.get(CONF_USERNAME, "admin")): str,
            vol.Required(CONF_PASSWORD, default=defaults.get(CONF_PASSWORD, "")): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
            vol.Optional(
                CONF_ONVIF_USERNAME, description={"suggested_value": defaults.get(CONF_ONVIF_USERNAME) or None}
            ): str,
            vol.Optional(
                CONF_ONVIF_PASSWORD, description={"suggested_value": defaults.get(CONF_ONVIF_PASSWORD) or None}
            ): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
            vol.Optional(CONF_NO_HTTP_API, default=bool(defaults.get(CONF_NO_HTTP_API, False))): bool,
            vol.Required(CONF_RTSP_PORT, default=defaults.get(CONF_RTSP_PORT, DEFAULT_RTSP_PORT)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=65535)
            ),
            vol.Required(CONF_HTTP_PORT, default=defaults.get(CONF_HTTP_PORT, DEFAULT_HTTP_PORT)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=65535)
            ),
            vol.Required(CONF_CHANNEL, default=defaults.get(CONF_CHANNEL, DEFAULT_CHANNEL)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=16)
            ),
        }
    )


def _clean(data: dict[str, Any]) -> dict[str, Any]:
    """Empty ONVIF fields are stored as "" (= use the main login)."""
    data = dict(data)
    data[CONF_NO_HTTP_API] = bool(data.get(CONF_NO_HTTP_API, False))
    data[CONF_ONVIF_USERNAME] = (data.get(CONF_ONVIF_USERNAME) or "").strip()
    data[CONF_ONVIF_PASSWORD] = data.get(CONF_ONVIF_PASSWORD) or "" if data[CONF_ONVIF_USERNAME] else ""
    return data


async def validate(hass, data: dict[str, Any]) -> tuple[dict[str, str], dict[str, Any]]:
    """Return (errors, info). Info has serial/model/backchannel when it works."""
    errors: dict[str, str] = {}
    info: dict[str, Any] = {}
    rtsp_user, rtsp_pass = rtsp_login(data)
    separate = rtsp_user != data[CONF_USERNAME] or rtsp_pass != data[CONF_PASSWORD]
    session = BackchannelSession(
        data[CONF_HOST], data[CONF_RTSP_PORT], rtsp_user, rtsp_pass, channel=data[CONF_CHANNEL]
    )
    try:
        medias = await session.describe_only()
    except AuthError as err:
        _LOGGER.warning("RTSP login to %s refused (%s login): %s", data[CONF_HOST], "ONVIF" if separate else "main", err)
        errors["base"] = "invalid_onvif_auth" if separate else "invalid_auth"
        if separate:
            return errors, info
        # The talk URL ends with proto=Onvif; on some firmware that URL checks
        # the separate ONVIF user list. If the plain URL accepts the same login,
        # tell the user to add a matching ONVIF user instead of "wrong password".
        plain = BackchannelSession(
            data[CONF_HOST], data[CONF_RTSP_PORT], data[CONF_USERNAME], data[CONF_PASSWORD],
            url=f"rtsp://{data[CONF_HOST]}:{data[CONF_RTSP_PORT]}/cam/realmonitor?channel={data[CONF_CHANNEL]}&subtype=0",
        )
        try:
            await plain.describe_only()
        except (RtspError, OSError, TimeoutError):
            pass
        else:
            _LOGGER.warning(
                "%s accepts this login on the plain RTSP URL but not on proto=Onvif: "
                "add an ONVIF user with the same name and password on the door station",
                data[CONF_HOST],
            )
            errors["base"] = "onvif_auth"
        return errors, info
    except (RtspError, OSError, TimeoutError) as err:
        _LOGGER.debug("RTSP check failed: %s", err)
        errors["base"] = "cannot_connect"
        return errors, info
    back = find_backchannel(medias)
    if back is None:
        errors["base"] = "no_backchannel"
        return errors, info
    info["backchannel"] = back.describe()
    if data.get(CONF_NO_HTTP_API):
        _LOGGER.info("%s added without the HTTP API: talking only, codec set on the door station", data[CONF_HOST])
        return errors, info

    http = DahuaHttp(
        async_get_clientsession(hass, verify_ssl=False),
        data[CONF_HOST],
        data[CONF_HTTP_PORT],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
    )
    try:
        info["serial"] = await http.get_serial()
        info["model"] = await http.get_device_type()
    except DahuaAuthError as err:
        _LOGGER.warning(
            "HTTP login to %s refused (the RTSP login worked%s): %s",
            data[CONF_HOST], " with the separate ONVIF user" if separate else "", err,
        )
        errors["base"] = "http_auth"
    except DahuaHttpError as err:
        # Talking works without HTTP; only codec keeping needs it.
        _LOGGER.warning("HTTP API of %s not reachable (%s); codec keeping will not work", data[CONF_HOST], err)
    return errors, info


class VtoTalkConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a door station."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _clean(user_input)
            errors, info = await validate(self.hass, user_input)
            if not errors:
                unique = info.get("serial") or f"{user_input[CONF_HOST]}:{user_input[CONF_CHANNEL]}"
                await self.async_set_unique_id(unique)
                self._abort_if_unique_id_configured(updates={CONF_HOST: user_input[CONF_HOST]})
                model = info.get("model") or "VTO"
                return self.async_create_entry(title=f"{model} ({user_input[CONF_HOST]})", data=user_input)
        return self.async_show_form(
            step_id="user", data_schema=_user_schema(user_input or {}), errors=errors
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _clean(user_input)
            errors, _info = await validate(self.hass, user_input)
            if not errors:
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(
            step_id="reconfigure", data_schema=_user_schema(user_input or dict(entry.data)), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return VtoTalkOptionsFlow()


class VtoTalkOptionsFlow(OptionsFlow):
    """Tuning knobs, mostly for experimenting at the door."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            user_input[CONF_PACKET_BYTES] = int(user_input[CONF_PACKET_BYTES])
            user_input[CONF_SUBTYPE] = int(user_input[CONF_SUBTYPE])
            if not user_input.get(CONF_CANCEL_CALL_ENTITY):
                user_input[CONF_CANCEL_CALL_ENTITY] = ""
            if not user_input.get(CONF_RING_ENTITY):
                user_input[CONF_RING_ENTITY] = ""
            for key in (CONF_NOTIFY_SERVICES, CONF_ANNOUNCE_PLAYERS):
                user_input[key] = list(user_input.get(key) or [])
            for key in (CONF_OPEN_DOOR_ENTITY, CONF_ANNOUNCE_MESSAGE, CONF_NOTIFY_OPEN):
                user_input[key] = user_input.get(key) or ""
            return self.async_create_entry(data=user_input)
        o = self.config_entry.options
        phones = sorted(
            f"notify.{svc}" for svc in self.hass.services.async_services_for_domain("notify") if svc.startswith("mobile_app_")
        )
        for svc in o.get(CONF_NOTIFY_SERVICES) or []:
            if svc not in phones:
                phones.append(svc)
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_RING_ENTITY,
                    description={"suggested_value": o.get(CONF_RING_ENTITY) or None},
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["binary_sensor", "event", "input_boolean", "switch", "sensor"])
                ),
                vol.Required(CONF_RING_TIMEOUT, default=o.get(CONF_RING_TIMEOUT, DEFAULT_RING_TIMEOUT)): vol.All(
                    vol.Coerce(int), vol.Range(min=10, max=600)
                ),
                vol.Optional(
                    CONF_NOTIFY_SERVICES, description={"suggested_value": o.get(CONF_NOTIFY_SERVICES) or []}
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=phones, multiple=True, custom_value=True, mode=selector.SelectSelectorMode.DROPDOWN
                    )
                ),
                vol.Optional(
                    CONF_NOTIFY_OPEN, description={"suggested_value": o.get(CONF_NOTIFY_OPEN) or None}
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_OPEN_DOOR_ENTITY, description={"suggested_value": o.get(CONF_OPEN_DOOR_ENTITY) or None}
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["button", "input_button", "lock", "script", "switch"])
                ),
                vol.Optional(
                    CONF_ANNOUNCE_PLAYERS, description={"suggested_value": o.get(CONF_ANNOUNCE_PLAYERS) or []}
                ): selector.EntitySelector(selector.EntitySelectorConfig(domain="media_player", multiple=True)),
                vol.Optional(
                    CONF_ANNOUNCE_MESSAGE, description={"suggested_value": o.get(CONF_ANNOUNCE_MESSAGE) or None}
                ): selector.TextSelector(),
                vol.Required(CONF_SNAPSHOTS, default=o.get(CONF_SNAPSHOTS, True)): bool,
                vol.Required(CONF_FORCE_CODEC, default=o.get(CONF_FORCE_CODEC, True)): bool,
                vol.Required(CONF_RESTORE_CODEC, default=o.get(CONF_RESTORE_CODEC, False)): bool,
                vol.Required(CONF_FIX_SUB_STREAM, default=o.get(CONF_FIX_SUB_STREAM, True)): bool,
                vol.Required(
                    CONF_WATCHDOG_INTERVAL, default=o.get(CONF_WATCHDOG_INTERVAL, DEFAULT_WATCHDOG_INTERVAL)
                ): vol.All(vol.Coerce(int), vol.Range(min=10, max=3600)),
                vol.Optional(
                    CONF_CANCEL_CALL_ENTITY,
                    description={"suggested_value": o.get(CONF_CANCEL_CALL_ENTITY) or None},
                ): selector.EntitySelector(selector.EntitySelectorConfig(domain=["button", "input_button", "script"])),
                vol.Required(CONF_PACKET_BYTES, default=str(o.get(CONF_PACKET_BYTES, DEFAULT_PACKET_BYTES))): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=["1024", "512", "320", "160"], mode=selector.SelectSelectorMode.DROPDOWN)
                ),
                vol.Required(CONF_ZERO_TIMESTAMP, default=o.get(CONF_ZERO_TIMESTAMP, True)): bool,
                vol.Required(CONF_L16_LITTLE_ENDIAN, default=o.get(CONF_L16_LITTLE_ENDIAN, False)): bool,
                vol.Required(CONF_SETUP_RECEIVE_AUDIO, default=o.get(CONF_SETUP_RECEIVE_AUDIO, False)): bool,
                vol.Required(CONF_SUBTYPE, default=str(o.get(CONF_SUBTYPE, 0))): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=["0", "1"], mode=selector.SelectSelectorMode.DROPDOWN)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
