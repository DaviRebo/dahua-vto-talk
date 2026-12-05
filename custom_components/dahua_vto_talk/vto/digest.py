"""HTTP/RTSP Digest authentication (RFC 2617), as Dahua devices speak it.

Dahua uses two flavours:

* RTSP: ``Digest realm="Login to <id>", nonce="..."`` -- no qop. The nonce is
  only valid on the TCP connection that received it (measured on a
  VTO2202F: answering the challenge on a new connection gives 401 again).
* HTTP CGI: ``Digest realm="...", qop="auth", nonce="...", opaque="..."``.

Both are handled here.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field

_PARAM_RE = re.compile(r'(\w+)\s*=\s*(?:"([^"]*)"|([^\s,]+))')


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()  # noqa: S324 - protocol


def _hasher(algorithm: str):
    """MD5 (older firmware) or SHA-256 (RFC 7616, newer Dahua firmware)."""
    alg = algorithm.upper().replace("-SESS", "")
    if alg in ("SHA-256", "SHA256"):
        return lambda text: hashlib.sha256(text.encode("utf-8")).hexdigest()
    return _md5


def parse_challenge(header: str) -> tuple[str, dict[str, str]]:
    """Return (scheme, params) from a WWW-Authenticate header value."""
    header = header.strip()
    scheme, _, rest = header.partition(" ")
    params = {m.group(1).lower(): (m.group(2) if m.group(2) is not None else m.group(3)) for m in _PARAM_RE.finditer(rest)}
    return scheme.lower(), params


def pick_challenge(values: list[str]) -> str | None:
    """Prefer a Digest challenge when a server sends several headers.

    Newer Dahua firmware can offer both SHA-256 and MD5 Digest; MD5 is
    preferred because every Dahua device verifies it, then SHA-256.
    """
    digests = [v for v in values if v.lower().startswith("digest")]
    for value in digests:
        if parse_challenge(value)[1].get("algorithm", "MD5").upper().startswith("MD5"):
            return value
    if digests:
        return digests[0]
    return values[0] if values else None


def challenge_algorithm(value: str) -> str:
    scheme, params = parse_challenge(value)
    return "BASIC" if scheme == "basic" else params.get("algorithm", "MD5").upper()


def order_challenges(values: list[str], prefer: str | None = None) -> list[str]:
    """All usable challenges, best first: the one that worked before, MD5, then the rest.

    Some firmware (VTO 4.800) offers MD5 and SHA-256 but takes only one of them,
    so the caller tries the next one when the first is refused.
    """
    digests = [v for v in values if v.lower().startswith("digest")]
    if not digests:
        return values[:1]

    def rank(value: str) -> int:
        algo = challenge_algorithm(value)
        if prefer and algo == prefer:
            return 0
        return 1 if algo.startswith("MD5") else 2

    return sorted(digests, key=rank)


def describe_challenges(values: list[str]) -> str:
    """For the log: scheme, realm, algorithm and qop, no nonces."""
    out = []
    for value in values:
        scheme, params = parse_challenge(value)
        bits = [scheme]
        for key in ("realm", "algorithm", "qop", "stale"):
            if key in params:
                bits.append(f"{key}={params[key]}")
        if "opaque" in params:
            bits.append("opaque")
        out.append(" ".join(bits))
    return "; ".join(out) or "none"


@dataclass
class DigestAuth:
    """Builds Authorization headers for one challenge, counting nonce use."""

    username: str
    password: str
    scheme: str = "digest"
    params: dict[str, str] = field(default_factory=dict)
    _nc: int = 0

    @classmethod
    def from_header(cls, username: str, password: str, header: str) -> DigestAuth:
        scheme, params = parse_challenge(header)
        return cls(username, password, scheme, params)

    def authorization(self, method: str, uri: str) -> str:
        """The value of the Authorization header for this request."""
        if self.scheme == "basic":
            import base64  # noqa: PLC0415

            token = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
            return f"Basic {token}"

        realm = self.params.get("realm", "")
        nonce = self.params.get("nonce", "")
        algorithm = self.params.get("algorithm", "MD5")
        h = _hasher(algorithm)
        ha1 = h(f"{self.username}:{realm}:{self.password}")
        cnonce_sess = None
        if algorithm.upper().endswith("-SESS"):
            cnonce_sess = os.urandom(8).hex()
            ha1 = h(f"{ha1}:{nonce}:{cnonce_sess}")
        ha2 = h(f"{method}:{uri}")

        qop_raw = self.params.get("qop")
        if qop_raw:
            return self._http_authorization(h, ha1, ha2, realm, nonce, uri, qop_raw, algorithm, cnonce_sess)
        parts = [
            f'username="{self.username}"',
            f'realm="{realm}"',
            f'nonce="{nonce}"',
            f'uri="{uri}"',
        ]
        if qop_raw:
            qops = [q.strip() for q in qop_raw.split(",")]
            qop = "auth" if "auth" in qops else qops[0]
            self._nc += 1
            nc = f"{self._nc:08x}"
            cnonce = cnonce_sess or os.urandom(8).hex()
            response = h(f"{ha1}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}")
            parts += [f'response="{response}"', f"qop={qop}", f"nc={nc}", f'cnonce="{cnonce}"']
        else:
            response = h(f"{ha1}:{nonce}:{ha2}")
            parts.append(f'response="{response}"')
        if "opaque" in self.params:
            parts.append(f'opaque="{self.params["opaque"]}"')
        if "algorithm" in self.params:
            parts.append(f"algorithm={algorithm}")
        return "Digest " + ", ".join(parts)

    def _http_authorization(self, h, ha1, ha2, realm, nonce, uri, qop_raw, algorithm, cnonce_sess) -> str:
        """HTTP CGI (qop) flavour, written exactly the way curl writes it.

        Firmware 4.7/4.8 (VTO2111D-P-S3, VTO2211G-WP-S2) refused the RFC-valid
        ``qop=auth, nc=...`` form with a bare 401 but accepts curl's: no spaces,
        ``qop="auth"`` quoted, 32-hex cnonce, this field order. Older firmware
        takes both.
        """
        qops = [q.strip() for q in qop_raw.split(",")]
        qop = "auth" if "auth" in qops else qops[0]
        self._nc += 1
        nc = f"{self._nc:08x}"
        cnonce = cnonce_sess or os.urandom(16).hex()
        response = h(f"{ha1}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}")
        parts = [
            f'username="{self.username}"',
            f'realm="{realm}"',
            f'nonce="{nonce}"',
            f'uri="{uri}"',
            f'cnonce="{cnonce}"',
            f"nc={nc}",
        ]
        if "algorithm" in self.params:
            parts.append(f"algorithm={algorithm}")
        parts += [f'response="{response}"', f'qop="{qop}"']
        if "opaque" in self.params:
            parts.append(f'opaque="{self.params["opaque"]}"')
        return "Digest " + ",".join(parts)
