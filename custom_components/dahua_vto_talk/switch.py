"""Switches: keep the VTO's audio at G.711A in the background; courier autopilot."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_OFF, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .device import VtoTalkDevice
from .entity import VtoTalkEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([KeepCodecSwitch(entry.runtime_data), CourierAutoSwitch(entry.runtime_data)])


class KeepCodecSwitch(VtoTalkEntity, SwitchEntity, RestoreEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:shield-sync"

    def __init__(self, device: VtoTalkDevice) -> None:
        super().__init__(device, "keep_codec")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        self.device.keep_codec = not (last is not None and last.state == STATE_OFF)

    @property
    def is_on(self) -> bool:
        return self.device.keep_codec

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.device.keep_codec = True
        self.async_write_ha_state()
        await self.device._watchdog()  # noqa: SLF001

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.device.keep_codec = False
        self.async_write_ha_state()


class CourierAutoSwitch(VtoTalkEntity, SwitchEntity, RestoreEntity):
    """On: every ring is answered at the gate with "please leave the parcel at the door".

    Meant to be switched by automations (a parcel-tracking integration says a
    courier comes today, nobody is home, ...). It never opens the gate.
    """

    _attr_icon = "mdi:package-variant-closed-check"

    def __init__(self, device: VtoTalkDevice) -> None:
        super().__init__(device, "courier_auto")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        self.device.courier_auto = last is not None and last.state == "on"

    @property
    def is_on(self) -> bool:
        return self.device.courier_auto

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"last_answered": self.device.courier_auto_last}

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.device.courier_auto = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.device.courier_auto = False
        self.async_write_ha_state()
