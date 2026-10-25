"""Cloudflare Access authentication for the web API.

The server is meant to sit behind a Cloudflare Tunnel with Cloudflare Access
in front of it. Access authenticates the user (email allowlist) and forwards
every request with a signed JWT in the ``Cf-Access-Jwt-Assertion`` header
(also set as the ``CF_Authorization`` cookie). The middleware here verifies
that token itself, so a misconfigured tunnel, or a device that reaches the
port directly, still gets a 401: the server trusts nobody by default.

Configuration is by environment variable:

- ``PFRULES_ACCESS_TEAM_DOMAIN``: the Zero Trust team domain, e.g.
  ``https://myteam.cloudflareaccess.com``. Its ``/cdn-cgi/access/certs``
  endpoint publishes the signing keys (JWKS), and it is the token issuer.
- ``PFRULES_ACCESS_AUD``: the Access application's Audience (AUD) tag.

With either unset the middleware is off and every request is anonymous.
That is the local development mode; the server logs a warning at startup when
it binds to anything but localhost in that state.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass

import httpx
import jwt
from fastapi import Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

JWT_HEADER = "Cf-Access-Jwt-Assertion"
JWT_COOKIE = "CF_Authorization"
EMAIL_HEADER = "Cf-Access-Authenticated-User-Email"

# Keys are refetched this often even without a key-id miss, so a rotated key
# that keeps its id is picked up.
KEYS_TTL_SECONDS = 6 * 3600


@dataclass
class AccessConfig:
    team_domain: str
    aud: str

    @property
    def certs_url(self) -> str:
        return f"{self.team_domain.rstrip('/')}/cdn-cgi/access/certs"

    @property
    def issuer(self) -> str:
        return self.team_domain.rstrip("/")

    @classmethod
    def from_env(cls) -> "AccessConfig | None":
        """The configuration from the environment, or None when auth is off."""
        team = os.environ.get("PFRULES_ACCESS_TEAM_DOMAIN", "").strip()
        aud = os.environ.get("PFRULES_ACCESS_AUD", "").strip()
        if not team or not aud:
            return None
        if not team.startswith("http"):
            team = f"https://{team}"
        return cls(team_domain=team, aud=aud)


class AccessVerifier:
    """Verifies Cloudflare Access JWTs against the team's published keys.

    ``fetch_keys`` returns the JWKS document (``{"keys": [...]}``); tests pass
    their own. Keys are cached; a token whose key id is unknown triggers one
    refetch before it is rejected.
    """

    def __init__(self, config: AccessConfig, fetch_keys=None):
        self.config = config
        self._fetch_keys = fetch_keys or self._fetch_keys_http
        self._keys: dict[str, object] = {}
        self._fetched_at = 0.0
        self._lock = threading.Lock()

    def _fetch_keys_http(self) -> dict:
        response = httpx.get(self.config.certs_url, timeout=10)
        response.raise_for_status()
        return response.json()

    def _refresh(self) -> None:
        document = self._fetch_keys()
        keys = {}
        for entry in document.get("keys", []):
            kid = entry.get("kid")
            if kid:
                keys[kid] = jwt.PyJWK(entry).key
        with self._lock:
            self._keys = keys
            self._fetched_at = time.monotonic()
        logger.info("Loaded %d Cloudflare Access signing key(s)", len(keys))

    def _key_for(self, kid: str):
        stale = time.monotonic() - self._fetched_at > KEYS_TTL_SECONDS
        if kid not in self._keys or stale:
            self._refresh()
        return self._keys.get(kid)

    def verify(self, token: str) -> dict:
        """The token's claims. Raises ``jwt.PyJWTError`` when it is not valid."""
        header = jwt.get_unverified_header(token)
        kid = header.get("kid", "")
        key = self._key_for(kid)
        if key is None:
            raise jwt.InvalidKeyError(f"unknown key id {kid!r}")
        return jwt.decode(
            token,
            key=key,
            algorithms=["RS256"],
            audience=self.config.aud,
            issuer=self.config.issuer,
            options={"require": ["exp", "iat", "aud", "iss"]},
        )


def token_from_request(request: Request) -> str | None:
    """The Access JWT a request carries, from the header or the cookie."""
    token = request.headers.get(JWT_HEADER)
    if token:
        return token
    return request.cookies.get(JWT_COOKIE)


def user_of(request: Request) -> str | None:
    """The verified user email the middleware attached, or None when auth is off."""
    return getattr(request.state, "user", None)


def install(app, verifier: AccessVerifier | None) -> None:
    """Add the authentication middleware to ``app``.

    With ``verifier`` None, requests are anonymous and ``request.state.user``
    is None. Otherwise every path (the SPA included; Cloudflare sends the
    token on page loads too) must carry a valid token, or gets a 401.
    """

    @app.middleware("http")
    async def access_auth(request: Request, call_next):
        request.state.user = None
        if verifier is None:
            return await call_next(request)
        token = token_from_request(request)
        if not token:
            return JSONResponse({"detail": "Not signed in"}, status_code=401)
        try:
            claims = verifier.verify(token)
        except jwt.PyJWTError as e:
            logger.info("Rejected Access token: %s", e)
            return JSONResponse({"detail": "Session expired or invalid; reload to sign in"}, status_code=401)
        except Exception as e:  # key fetch failed: refuse rather than let through
            logger.error("Could not verify Access token: %s", e)
            return JSONResponse({"detail": "Authentication unavailable"}, status_code=503)
        request.state.user = claims.get("email") or request.headers.get(EMAIL_HEADER) or claims.get("sub")
        return await call_next(request)
