"""The few Dahua CGI calls this integration needs, over aiohttp with Digest."""

from __future__ import annotations

import asyncio
import logging
import re
import ssl
import time
from collections.abc import AsyncIterator
from urllib.parse import quote

import aiohttp
from yarl import URL

from .digest import DigestAuth, challenge_algorithm, describe_challenges, order_challenges, parse_challenge

_LOGGER = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=10)
REDIRECTS = (301, 302, 303, 307, 308)

_LEGACY_SSL: ssl.SSLContext | None = None


def legacy_ssl_context() -> ssl.SSLContext:
    """TLS for door stations on the local network: no certificate check, old TLS allowed.

    Some VTOs (VTO2211G-WP, fw 4.700/4.8xx, "Auto Redirect to HTTPS") answer port
    80 with a redirect to 443, where their TLS stack only speaks old versions and
    weak ciphers that OpenSSL 3 refuses by default. ``ssl=False`` only skips the
    certificate check, so build a context that also allows the old protocol.
    Built once; it loads no certificates. (Reported with a patch in issue #3.)
    """
    global _LEGACY_SSL  # noqa: PLW0603
    if _LEGACY_SSL is None:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
            ctx.set_ciphers("ALL:@SECLEVEL=0")
        except (ValueError, ssl.SSLError):
            _LOGGER.debug("This OpenSSL keeps its own TLS minimum", exc_info=True)
        ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
        _LEGACY_SSL = ctx
    return _LEGACY_SSL

# Encoder settings that make the VTO offer a G.711A talk track (rroller/dahua:
# "Set the main stream's audio to G.711A at 8 kHz ... With PCM (L16) at 16 kHz
# the call connected and nothing was heard at the door").
WANTED_COMPRESSION = "G.711A"
WANTED_FREQUENCY = "8000"


class DahuaHttpError(Exception):
    """A CGI call failed."""


class DahuaAuthError(DahuaHttpError):
    """Wrong user name or password (or the account is locked)."""


def parse_table(text: str) -> dict[str, str]:
    """``table.Encode[0].MainFormat[0].Audio.Compression=PCM`` -> dict."""
    result: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if sep:
            result[key.strip()] = value.strip()
    return result


def audio_key(fmt: str, index: int, channel_index: int, field: str) -> str:
    return f"table.Encode[{channel_index}].{fmt}[{index}].Audio.{field}"


class DahuaHttp:
    """Minimal CGI client. One instance per door station."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        username: str,
        password: str,
        *,
        https: bool = False,
        disabled: bool = False,
    ) -> None:
        # turned off in the integration's settings: every call fails at once,
        # without a single request to the door station
        self.disabled = disabled
        self._session = session
        # port 443 can only mean HTTPS
        https = https or port == 443
        self._base = f"{'https' if https else 'http'}://{host}:{port}"
        self._answered = False  # one request went through (the base is final)
        self._username = username
        self._password = password
        self._auth: DigestAuth | None = None
        self._auth_algo = ""
        self._fresh = False  # self._auth was built from a challenge in this request
        self._prefer: str | None = None  # the algorithm the door station took last time
        self._lock = asyncio.Lock()

    async def _request(self, method: str, path: str, *, binary: bool = False, **kwargs) -> tuple[int, str | bytes]:
        if self.disabled:
            raise DahuaHttpError("the HTTP API is turned off in the integration's settings")
        url = self._base + path
        base_headers = {k: v for k, v in (kwargs.pop("headers", {}) or {}).items() if k != "Authorization"}
        tried: list[str] = []  # algorithms refused in this request
        last_exchange: tuple = ("", {}, {})
        offered: list[str] = []  # last challenges seen
        for _attempt in range(5):
            headers = dict(base_headers)
            if self._auth is not None:
                headers["Authorization"] = self._auth.authorization(method, path)
            try:
                # encoded=True: send the path exactly as signed. Dahua compares
                # the Digest uri with the raw request line, and the brackets
                # in setConfig keys must stay as they are.
                async with self._session.request(
                    method,
                    URL(url, encoded=True),
                    headers=headers,
                    timeout=TIMEOUT,
                    ssl=self._ssl,
                    allow_redirects=False,
                    **kwargs,
                ) as response:
                    if response.status in REDIRECTS and self._follow(response.headers.get("Location", "")):
                        url = self._base + path
                        continue
                    text = await response.read() if binary and response.status == 200 else await response.text(errors="replace")
                    if response.status != 401:
                        self._answered = True
                        if self._auth is not None and response.status < 400:
                            self._prefer = self._auth_algo
                        # the next request reuses this nonce: if the door station
                        # calls it stale, that is not a refused password
                        self._fresh = False
                        return response.status, text
                    values = response.headers.getall("WWW-Authenticate", [])
                    sent_auth = headers.get("Authorization", "")
                    # for the log: what went out and what came back, never the hash
                    last_exchange = (
                        re.sub(r'response="[^"]*"', 'response="…"', sent_auth),
                        {k: v for k, v in response.headers.items() if k.lower() != "set-cookie"},
                        {k: v for k, v in response.request_info.headers.items() if k.lower() != "authorization"},
                    )
            except (aiohttp.ClientError, TimeoutError) as err:
                raise DahuaHttpError(f"{method} {path}: {err}") from err

            sent = self._auth is not None
            # stale=TRUE: the password was right, only the nonce is used up. Dahua
            # nonces are single-use (each answer closes the connection), so the
            # second request on a nonce always gets this: take the new one.
            stale = any(parse_challenge(v)[1].get("stale", "").lower() == "true" for v in values)
            if sent and (stale or (self._auth_algo not in tried and not self._fresh)):
                # an old nonce: the answer carries a new challenge, try again with it
                pass
            elif sent:
                tried.append(self._auth_algo)
            self._fresh = False
            if values:
                offered = values
                nxt = next((v for v in order_challenges(values, self._prefer) if challenge_algorithm(v) not in tried), None)
                if nxt is not None:
                    self._auth = DigestAuth.from_header(self._username, self._password, nxt)
                    self._auth_algo = challenge_algorithm(nxt)
                    self._fresh = True
                    continue
            elif sent and not offered:
                # an old Authorization refused without a challenge: start over
                self._auth = None
                continue
            elif offered and any(challenge_algorithm(v) not in tried for v in order_challenges(offered, self._prefer)):
                # refused without a new challenge (VTO 4.800): ask again for a fresh one
                self._auth = None
                continue
            _LOGGER.warning(
                "%s %s refused with 401 by %s; challenges offered: %s; tried: %s",
                method, path.split("?", 1)[0], self._base, describe_challenges(offered or values), tried or "nothing",
            )
            _LOGGER.warning(
                "Details of the refused login to %s: sent %s; other request headers %s; answer headers %s",
                self._base, last_exchange[0] or "no Authorization", last_exchange[2], last_exchange[1],
            )
            self._auth = None
            raise DahuaAuthError("the door station refused the user name or password")
        raise DahuaAuthError("unauthorized")

    @property
    def _ssl(self) -> ssl.SSLContext | bool:
        return legacy_ssl_context() if self._base.startswith("https://") else False

    def _follow(self, location: str) -> bool:
        """A redirect (e.g. "Auto Redirect to HTTPS"): move the base there for good."""
        target = URL(location)
        if not target.is_absolute() or target.scheme not in ("http", "https") or not target.host:
            return False
        base = f"{target.scheme}://{target.host}:{target.port}"
        if base == self._base:
            return False
        _LOGGER.info("%s redirects the HTTP API to %s; using that from now on", self._base, base)
        self._base = base
        self._auth = None  # a new address means a new challenge
        return True

    async def get(self, path: str) -> str:
        status, text = await self._request("GET", path)
        if status != 200:
            raise DahuaHttpError(f"GET {path} answered {status}: {text.strip()[:80]}")
        if text.strip().lower().startswith("error"):
            raise DahuaHttpError(f"GET {path} answered: {text.strip()[:80]}")
        return text

    async def snapshot(self, channel: int = 1) -> bytes:
        """A JPEG from the door station's own camera."""
        status, body = await self._request("GET", f"/cgi-bin/snapshot.cgi?channel={channel}", binary=True)
        if status != 200 or not isinstance(body, bytes) or not body.startswith(b"\xff\xd8"):
            raise DahuaHttpError(f"snapshot answered {status}")
        return body

    async def get_config(self, name: str) -> dict[str, str]:
        return parse_table(await self.get(f"/cgi-bin/configManager.cgi?action=getConfig&name={name}"))

    async def set_config(self, values: dict[str, str]) -> None:
        query = "&".join(f"{k}={quote(str(v), safe='.[]')}" for k, v in values.items())
        text = await self.get(f"/cgi-bin/configManager.cgi?action=setConfig&{query}")
        if "ok" not in text.strip().lower():
            raise DahuaHttpError(f"setConfig did not answer OK: {text.strip()[:80]}")

    async def get_serial(self) -> str | None:
        try:
            text = await self.get("/cgi-bin/magicBox.cgi?action=getSerialNo")
        except DahuaAuthError:
            raise
        except DahuaHttpError:
            return None
        return parse_table(text).get("sn") or None

    async def get_device_type(self) -> str | None:
        try:
            text = await self.get("/cgi-bin/magicBox.cgi?action=getDeviceType")
        except DahuaAuthError:
            raise
        except DahuaHttpError:
            return None
        return parse_table(text).get("type") or None

    # ----------------------------------------------------------- audio codec

    async def read_audio_codec(self, channel_index: int = 0, fmt: str = "MainFormat", index: int = 0) -> tuple[str, str]:
        table = await self.get_config("Encode")
        return (
            table.get(audio_key(fmt, index, channel_index, "Compression"), "?"),
            table.get(audio_key(fmt, index, channel_index, "Frequency"), "?"),
        )

    async def write_audio_codec(
        self,
        compression: str = WANTED_COMPRESSION,
        frequency: str = WANTED_FREQUENCY,
        channel_index: int = 0,
        targets: tuple[tuple[str, int], ...] = (("MainFormat", 0),),
    ) -> None:
        values: dict[str, str] = {}
        for fmt, index in targets:
            values[f"Encode[{channel_index}].{fmt}[{index}].Audio.Compression"] = compression
            values[f"Encode[{channel_index}].{fmt}[{index}].Audio.Frequency"] = frequency
        await self.set_config(values)

    # ------------------------------------------------------------- postAudio

    async def post_audio(self, audio: bytes, content_type: str, byte_rate: int, channel: int = 1) -> None:
        """Push a clip to audio.cgi postAudio, paced at the speaker's speed.

        Content-Length is declared (a chunked body would be played as noise)
        and the clip is sent whole: a push abandoned half way has been seen
        to hang a VTO2000A (rroller/dahua #177). On some firmware
        (VTO2211G-WP-S2) this path accepts everything and plays nothing; the
        RTSP backchannel is the one to use there.
        """
        path = f"/cgi-bin/audio.cgi?action=postAudio&httptype=singlepart&channel={channel}"
        chunk = max(1, byte_rate // 25)

        async def body() -> AsyncIterator[bytes]:
            started = time.monotonic()
            sent = 0
            while sent < len(audio):
                piece = audio[sent : sent + chunk]
                yield piece
                sent += len(piece)
                ahead = sent / byte_rate - (time.monotonic() - started)
                if ahead > 0:
                    await asyncio.sleep(ahead)

        # get a fresh challenge (and any redirect) first so the long POST is
        # not wasted on a 401 or a redirect
        if self._auth is None or not self._answered:
            await self.get_device_type()
        headers = {"Content-Type": content_type, "Content-Length": str(len(audio))}
        if self._auth is not None:
            headers["Authorization"] = self._auth.authorization("POST", path)
        timeout = aiohttp.ClientTimeout(total=len(audio) / byte_rate * 3 + 20)
        try:
            async with self._session.post(
                URL(self._base + path, encoded=True),
                data=body(),
                headers=headers,
                timeout=timeout,
                ssl=self._ssl,
                allow_redirects=False,
            ) as response:
                if response.status == 401:
                    raise DahuaAuthError("postAudio refused the credentials")
                text = (await response.text(errors="replace")).strip()
                if text.lower().startswith("error"):
                    raise DahuaHttpError(f"postAudio answered {text[:80]}")
        except (aiohttp.ServerDisconnectedError, aiohttp.ClientPayloadError):
            # postAudio often sends no response at all and just closes
            _LOGGER.debug("postAudio closed without an answer (normal for Dahua)")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise DahuaHttpError(f"postAudio: {err}") from err
