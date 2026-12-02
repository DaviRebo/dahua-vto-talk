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
    device: VtoTalkDevice = entry.runtime_data
    entities = [KeepCodecSwitch(device), CourierAutoSwitch(device)]
    # only when set in the options: no dead switches for everybody else
    if device.extras.notify_services:
        entities.append(ExtrasSwitch(device, "notify_phone", "notify_on", "mdi:cellphone-message"))
    if device.extras.announce_players:
        entities.append(ExtrasSwitch(device, "announce", "announce_on", "mdi:speaker-message"))
    async_add_entities(entities)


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


class ExtrasSwitch(VtoTalkEntity, SwitchEntity, RestoreEntity):
    """Phone notifications / announcement on speakers for a ring, on or off (e.g. at night)."""

    def __init__(self, device: VtoTalkDevice, key: str, attr: str, icon: str) -> None:
        super().__init__(device, key)
        self._flag = attr
        self._attr_icon = icon

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        setattr(self.device.extras, self._flag, not (last is not None and last.state == STATE_OFF))

    @property
    def is_on(self) -> bool:
        return getattr(self.device.extras, self._flag)

    async def async_turn_on(self, **kwargs: Any) -> None:
        setattr(self.device.extras, self._flag, True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        setattr(self.device.extras, self._flag, False)
        self.async_write_ha_state()
