"""What happens around a ring besides the popup.

- a picture from the door station's camera, kept with the ring history
  (Home Assistant's media folder, so the media browser shows it too),
- a notification on the phones from the Home Assistant app, with the quick
  replies as buttons (answer from the lock screen, also away from home),
- an announcement on the house's speakers.

Everything here is optional and off until set in the integration's options,
except the history, which only reads a picture from the door station. Nothing
in here may break a ring: every step catches its own errors.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ANNOUNCE_MESSAGE,
    CONF_ANNOUNCE_PLAYERS,
    CONF_NOTIFY_OPEN,
    CONF_NOTIFY_SERVICES,
    CONF_OPEN_DOOR_ENTITY,
    CONF_SNAPSHOTS,
    DOMAIN,
    EVENT_SNAPSHOT,
    HISTORY_MAX,
    HOUSE_TEXT,
    NOTIFY_ACTION_PREFIX,
    OUTCOME_MISSED,
    PHOTO_RING_WINDOW,
    PHOTOS_PER_RING,
    REPLY_TEXT,
    RING_REPEAT_WINDOW,
)

if TYPE_CHECKING:
    from .device import VtoTalkDevice

_LOGGER = logging.getLogger(__name__)

SNAPSHOT_TIMEOUT = 5
REPLY_KEYS = ("courier", "leave", "coming", "open")
# open the gate only after this check: iOS asks for Face ID / the code first
NEEDS_UNLOCK = ("courier", "open")
# the phone answered: close the popup on the screens at home
CLOSES_CALL = ("courier", "leave", "open")


def house_lang(hass: HomeAssistant) -> str:
    lang = (hass.config.language or "en").split("-")[0].lower()
    return lang if lang in HOUSE_TEXT else "en"


def open_service(entity_id: str) -> tuple[str, str] | None:
    """The service that opens the gate through `entity_id`."""
    domain = entity_id.split(".", 1)[0]
    return {
        "button": ("button", "press"),
        "input_button": ("input_button", "press"),
        "lock": ("lock", "unlock"),
        "script": ("script", "turn_on"),
        "switch": ("switch", "turn_on"),
        "input_boolean": ("input_boolean", "turn_on"),
    }.get(domain)


class RingExtras:
    """Picture, history, phone notification and speakers for one door station."""

    def __init__(self, device: VtoTalkDevice) -> None:
        self.device = device
        self.hass: HomeAssistant = device.hass
        entry = device.entry
        opts = entry.options
        self.notify_services: list[str] = [s.removeprefix("notify.") for s in opts.get(CONF_NOTIFY_SERVICES) or []]
        self.open_door_entity: str = opts.get(CONF_OPEN_DOOR_ENTITY) or ""
        self.announce_players: list[str] = list(opts.get(CONF_ANNOUNCE_PLAYERS) or [])
        self.announce_message: str = (opts.get(CONF_ANNOUNCE_MESSAGE) or "").strip()
        self.snapshots: bool = opts.get(CONF_SNAPSHOTS, True)
        self.open_view: str = notify_open_view(opts.get(CONF_NOTIFY_OPEN))
        # switches restore these (on by default once configured)
        self.notify_on = True
        self.announce_on = True

        self.history: list[dict[str, Any]] = []
        self._store: Store = Store(self.hass, 1, f"{DOMAIN}.history.{entry.entry_id}")
        self._current: dict[str, Any] | None = None
        self._tasks: set[asyncio.Task] = set()
        self._unsub = None
        slug = re.sub(r"[^a-z0-9_]+", "_", (entry.unique_id or entry.entry_id).lower()).strip("_")
        self._folder = slug or "vto"

    # ------------------------------------------------------------ lifecycle

    @property
    def tag(self) -> str:
        return f"{DOMAIN}_{self.device.entry.entry_id}"

    async def async_start(self) -> None:
        try:
            data = await self._store.async_load()
        except Exception:  # noqa: BLE001 - a broken file must not stop the door station
            _LOGGER.warning("Could not read the ring history, starting a new one", exc_info=True)
            data = None
        if isinstance(data, dict) and isinstance(data.get("rings"), list):
            self.history = [r for r in data["rings"] if isinstance(r, dict) and r.get("time")][:HISTORY_MAX]
        self._unsub = self.hass.bus.async_listen("mobile_app_notification_action", self._notification_action)

    async def async_stop(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        for task in list(self._tasks):
            task.cancel()

    def _spawn(self, coro, name: str) -> None:
        task = self.hass.async_create_background_task(coro, f"{DOMAIN} {name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # --------------------------------------------------------------- media

    def _media_root(self) -> tuple[str, Path] | None:
        dirs = self.hass.config.media_dirs or {}
        if not dirs:
            return None
        key = "local" if "local" in dirs else next(iter(dirs))
        return key, Path(dirs[key]) / DOMAIN / self._folder

    def image_path(self, name: str | None) -> Path | None:
        root = self._media_root()
        return root[1] / name if root and name else None

    def image_url(self, name: str | None) -> str | None:
        root = self._media_root()
        if not root or not name:
            return None
        return f"/media/{root[0]}/{DOMAIN}/{self._folder}/{name}"

    async def _take_snapshot(self, when: datetime) -> str | None:
        if not self.snapshots or self.device.http.disabled or self._media_root() is None:
            return None
        try:
            async with asyncio.timeout(SNAPSHOT_TIMEOUT):
                jpeg = await self.device.http.snapshot(self.device.channel)
        except Exception as err:  # noqa: BLE001
            _LOGGER.info("%s: no picture for the ring history: %s", self.device.host, err)
            return None
        return await self._write(dt_util.as_local(when).strftime("%Y%m%d-%H%M%S") + ".jpg", jpeg)

    async def _write(self, name: str, jpeg: bytes) -> str | None:
        path = self.image_path(name)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(jpeg)
            os.replace(tmp, path)

        try:
            await self.hass.async_add_executor_job(write)
        except OSError as err:
            _LOGGER.warning("%s: could not save the ring picture: %s", self.device.host, err)
            return None
        return name

    # ------------------------------------------------------------- history

    def last(self) -> dict[str, Any] | None:
        return self.history[0] if self.history else None

    def public(self, ring: dict[str, Any]) -> dict[str, Any]:
        return {
            "time": ring.get("time"),
            "outcome": ring.get("outcome", OUTCOME_MISSED),
            "by": ring.get("by"),
            "image": self.image_url(ring.get("image")),
            "photos": [self.image_url(p) for p in ring.get("photos") or []],
        }

    def _save(self) -> None:
        self._store.async_delay_save(lambda: {"rings": self.history}, 2)

    async def _prune(self, dropped: list[dict[str, Any]]) -> None:
        names = [n for r in dropped for n in [r.get("image"), *(r.get("photos") or [])] if n]
        paths = [self.image_path(n) for n in names]

        def remove() -> None:
            for path in paths:
                if path is not None:
                    path.unlink(missing_ok=True)

        if paths:
            await self.hass.async_add_executor_job(remove)

    async def clear_history(self) -> None:
        dropped, self.history = self.history, []
        self._current = None
        self._save()
        await self._prune(dropped)
        self.device._refresh()  # noqa: SLF001

    @callback
    def set_outcome(self, outcome: str, by: str | None = None) -> None:
        """What became of the current ring (answered, declined, a reply...)."""
        ring = self._current
        if ring is None:
            return
        ring["outcome"] = outcome
        if by:
            ring["by"] = by
        self._save()
        self.device._refresh()  # noqa: SLF001

    # ---------------------------------------------------------------- ring

    @callback
    def on_ring(self, source: str, repeat: bool = False) -> None:
        now = dt_util.utcnow()
        cur = self._current
        if repeat and cur is not None and now - dt_util.parse_datetime(cur["time"]) < timedelta(seconds=RING_REPEAT_WINDOW):
            return  # the same visitor pressing again
        ring = {"time": now.isoformat(), "outcome": OUTCOME_MISSED, "source": source, "image": None}
        self._current = ring
        self.history.insert(0, ring)
        dropped = self.history[HISTORY_MAX:]
        del self.history[HISTORY_MAX:]
        self._save()
        self.device._refresh()  # noqa: SLF001
        self._spawn(self._after_ring(ring, now, dropped), "ring extras")

    async def _after_ring(self, ring: dict[str, Any], now: datetime, dropped: list[dict[str, Any]]) -> None:
        if self.announce_players and self.announce_on:
            self._spawn(self._announce(), "announcement")
        try:
            await self._prune(dropped)
        except OSError:
            pass
        ring["image"] = await self._take_snapshot(now)
        if ring["image"]:
            self._save()
            self.device._refresh()  # noqa: SLF001
        if self.notify_services and self.notify_on:
            await self._notify(ring)

    # ------------------------------------------------- picture by hand

    async def take_photo(self, by: str | None = None) -> dict[str, Any]:
        """A picture asked for from the popup or a service, kept with the ring it belongs to.

        Works even with the automatic ring pictures switched off: somebody asked
        for this one.
        """
        if self.device.http.disabled:
            raise ServiceValidationError("Pictures need the door station's HTTP API (the 'No HTTP API' option is on)")
        if self._media_root() is None:
            raise ServiceValidationError("Home Assistant has no media folder to keep the picture in")
        try:
            async with asyncio.timeout(SNAPSHOT_TIMEOUT):
                jpeg = await self.device.http.snapshot(self.device.channel)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(f"The door station did not send a picture: {err}") from err
        now = dt_util.utcnow()
        name = await self._write(dt_util.as_local(now).strftime("%Y%m%d-%H%M%S-%f")[:-3] + "-photo.jpg", jpeg)
        if name is None:
            raise HomeAssistantError("Could not save the picture (see the log)")
        ring = self._ring_for_photo(now)
        if ring is not None:
            photos = ring.setdefault("photos", [])
            photos.append(name)
            if len(photos) > PHOTOS_PER_RING:
                old = photos.pop(0)
                await self._prune([{"image": old}])
            if not ring.get("image"):
                ring["image"] = name
                photos.remove(name)
            self._save()
            self.device._refresh()  # noqa: SLF001
        url = self.image_url(name)
        self.hass.bus.async_fire(
            EVENT_SNAPSHOT,
            {"entry_id": self.device.entry.entry_id, "image": url, "ring": ring.get("time") if ring else None, "by": by},
        )
        _LOGGER.info("%s: picture saved: %s", self.device.host, name)
        return {"image": url, "ring": ring.get("time") if ring else None}

    def _ring_for_photo(self, now: datetime) -> dict[str, Any] | None:
        ring = self._current
        if ring is None or not self.history or self.history[0] is not ring:
            return None
        if self.device.call_state != "idle":
            return ring
        started = dt_util.parse_datetime(ring["time"])
        return ring if started and now - started < timedelta(seconds=PHOTO_RING_WINDOW) else None

    # --------------------------------------------------------- notification

    def _action(self, key: str) -> str:
        return f"{NOTIFY_ACTION_PREFIX}_{key.upper()}_{self.device.entry.entry_id}"

    def notification_actions(self) -> list[dict[str, Any]]:
        t = HOUSE_TEXT[house_lang(self.hass)]
        keys = ["courier", "leave", "coming", "open"] if self.open_door_entity else ["leave", "coming"]
        actions = []
        for key in keys:
            action = {"action": self._action(key), "title": t[key]}
            if key in NEEDS_UNLOCK:
                action["authenticationRequired"] = True
            actions.append(action)
        return actions

    def notification_payload(self, ring: dict[str, Any]) -> dict[str, Any]:
        t = HOUSE_TEXT[house_lang(self.hass)]
        when = dt_util.as_local(dt_util.parse_datetime(ring["time"])).strftime("%H:%M")
        data: dict[str, Any] = {
            "tag": self.tag,
            "group": DOMAIN,
            "actions": self.notification_actions(),
            # iOS: show it even in focus modes; Android: wake the screen, own channel
            "push": {"interruption-level": "time-sensitive"},
            "ttl": 0,
            "priority": "high",
            "channel": "Domofon" if house_lang(self.hass) == "pl" else "Doorbell",
        }
        url = self.image_url(ring.get("image"))
        if url:
            data["image"] = url
        if self.open_view:
            # tapping the notification opens the dashboard with the card (and its popup)
            data["clickAction"] = self.open_view  # Android
            data["url"] = self.open_view  # iOS
        return {"title": self.device.entry.title, "message": f"{t['ringing']} ({when})", "data": data}

    async def _notify(self, ring: dict[str, Any]) -> None:
        payload = self.notification_payload(ring)
        for service in self.notify_services:
            if not self.hass.services.has_service("notify", service):
                _LOGGER.warning("%s: notify.%s does not exist (Home Assistant app removed?)", self.device.host, service)
                continue
            try:
                await self.hass.services.async_call("notify", service, payload, blocking=True)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("%s: notify.%s failed: %s", self.device.host, service, err)

    async def clear_notification(self) -> None:
        """Somebody at home answered: take the notification off the phones."""
        if not self.notify_services:
            return
        for service in self.notify_services:
            if self.hass.services.has_service("notify", service):
                try:
                    await self.hass.services.async_call(
                        "notify", service, {"message": "clear_notification", "data": {"tag": self.tag}}, blocking=True
                    )
                except Exception:  # noqa: BLE001
                    pass

    @callback
    def _notification_action(self, event: Event) -> None:
        action = str(event.data.get("action") or "")
        prefix = f"{NOTIFY_ACTION_PREFIX}_"
        suffix = f"_{self.device.entry.entry_id}"
        if not action.startswith(prefix) or not action.endswith(suffix):
            return
        key = action[len(prefix) : -len(suffix)].lower()
        if key not in REPLY_KEYS:
            return
        _LOGGER.info("%s: reply from the phone: %s", self.device.host, key)
        self._spawn(self.reply(key, by="phone"), f"reply {key}")

    # ------------------------------------------------------- quick replies

    async def open_gate(self) -> None:
        svc = open_service(self.open_door_entity) if self.open_door_entity else None
        if svc is None:
            raise HomeAssistantError("No gate entity set in the integration's options")
        await self.hass.services.async_call(svc[0], svc[1], {"entity_id": self.open_door_entity}, blocking=True)

    async def reply(self, key: str, by: str | None = None) -> bool:
        """A quick reply sent from Home Assistant itself (phone notification, service)."""
        if key == "open":
            await self.open_gate()
        else:
            language = self.device.reply_language if self.device.reply_language in REPLY_TEXT else "pl"
            media = self.device.tts_media(REPLY_TEXT[language][key], language)
            if media is None:
                _LOGGER.warning("%s: quick reply %s: Home Assistant has no TTS engine", self.device.host, key)
                return False
            # the gate opens only when the message can be spoken
            if key == "courier":
                await self.open_gate()
            await self.device.play_media(media)
        if self.device.call_state != "idle" and key in CLOSES_CALL:
            self.device.call_action("dismiss", by or "phone")
        self.set_outcome(key, by)
        return True

    # ------------------------------------------------------------ speakers

    async def _announce(self) -> None:
        lang = house_lang(self.hass)
        text = self.announce_message or HOUSE_TEXT[lang]["announce"]
        media = self.device.tts_media(text, lang)
        if media is None:
            _LOGGER.warning("%s: announcement: Home Assistant has no TTS engine", self.device.host)
            return
        from homeassistant.components.media_player import MediaPlayerEntityFeature  # noqa: PLC0415

        for player in self.announce_players:
            state = self.hass.states.get(player)
            if state is None or state.state == "unavailable":
                continue
            data: dict[str, Any] = {
                "entity_id": player,
                "media_content_id": media,
                "media_content_type": "music",
            }
            if int(state.attributes.get("supported_features", 0)) & MediaPlayerEntityFeature.MEDIA_ANNOUNCE:
                data["announce"] = True
            try:
                await self.hass.services.async_call("media_player", "play_media", data, blocking=True)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("%s: announcement on %s failed: %s", self.device.host, player, err)


def notify_open_view(value: Any) -> str:
    """'lovelace/domofon' or a full path; empty keeps the app's own default."""
    view = str(value or "").strip()
    if not view or view.startswith(("http://", "https://", "entityId:", "app://")):
        return view
    return view if view.startswith("/") else f"/{view}"


def media_url_for_tts(engine: str, text: str, code: str | None) -> str:
    return f"media-source://tts/{engine}?message={quote(text)}" + (f"&language={code}" if code else "")
