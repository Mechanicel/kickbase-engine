"""Thin layer over the unofficial Kickbase API v4.

The only place with Kickbase API knowledge. Returns raw JSON for now; an optional
`on_response` hook lets callers store every response unchanged (layer "raw").
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Self

import httpx

BASE_URL = "https://api.kickbase.com"
log = logging.getLogger(__name__)

# (Endpunkt, Parameter, HTTP-Status, JSON) -> None
ResponseHook = Callable[[str, dict[str, Any], int, Any], None]


class KickbaseError(Exception):
    pass


class KickbaseAuthError(KickbaseError):
    pass


class KickbaseUnknownOutcome(KickbaseError):
    """A changing request got no clear answer: it may or may not have happened. Never retry."""


class KickbaseClient:
    def __init__(
        self,
        email: str,
        password: str,
        league_id: str,
        *,
        min_interval: float = 1.0,
        max_retries: int = 3,
        on_response: ResponseHook | None = None,
        transport: httpx.BaseTransport | None = None,
        base_url: str = BASE_URL,
    ) -> None:
        self._email = email
        self._password = password
        self.league_id = league_id
        self._min_interval = min_interval
        self._max_retries = max_retries
        self._on_response = on_response
        self._http = httpx.Client(
            base_url=base_url,
            timeout=20.0,
            headers={"Accept": "application/json", "User-Agent": "kickbase-engine/0.0"},
            transport=transport,
        )
        self._token: str | None = None
        self._token_expires: datetime | None = None
        self._last_call = 0.0
        self.user_id: str | None = None
        self.user_name: str | None = None

    # --- Lifecycle ----------------------------------------------------
    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- Auth ---------------------------------------------------------
    def login(self) -> None:
        """One login attempt. Abort immediately on 401 (repeated attempts risk a lockout)."""
        self._throttle()
        resp = self._http.post(
            "/v4/user/login",
            json={"em": self._email, "pass": self._password, "loy": False, "rep": {}},
        )
        if resp.status_code in (401, 403):
            raise KickbaseAuthError("Login rejected (check credentials, do not retry)")
        resp.raise_for_status()
        data = resp.json()
        token = data.get("tkn") or data.get("token")  # docs contradict each other; real: tkn
        if not token:
            raise KickbaseAuthError("Login-Antwort ohne Token")
        self._token = token
        self._token_expires = _parse_dt(data.get("tknex"))
        user = data.get("u") or {}
        self.user_id = str(user["id"]) if user.get("id") is not None else None
        self.user_name = user.get("name")

    def _ensure_token(self) -> None:
        if self._token is None or self._expired():
            self.login()

    def _expired(self) -> bool:
        if self._token_expires is None:
            return False
        return (self._token_expires - datetime.now(UTC)).total_seconds() < 300

    # --- HTTP ---------------------------------------------------------
    def _throttle(self) -> None:
        wait = self._min_interval - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def get(self, path: str, **params: Any) -> Any:
        self._ensure_token()
        relogged = False
        for attempt in range(self._max_retries + 1):
            self._throttle()
            resp = self._http.get(
                path, params=params or None, headers={"Authorization": f"Bearer {self._token}"}
            )
            if resp.status_code == 401 and not relogged:
                relogged = True
                self.login()
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                delay = float(resp.headers.get("Retry-After", 2 ** (attempt + 1)))
                log.warning("%s -> %s, waiting %.0fs", path, resp.status_code, delay)
                time.sleep(delay)
                continue
            if resp.status_code >= 400:
                raise KickbaseError(f"GET {path} -> {resp.status_code}")
            data = resp.json()
            if self._on_response:
                self._on_response(path, params, resp.status_code, data)
            return data
        raise KickbaseError(f"GET {path}: too many retries")

    # --- Changing requests (real actions) --------------------------------
    def _send(self, method: str, path: str, body: dict | None = None) -> Any:
        """One attempt, no retry: repeating a bid or sale could do it twice."""
        self._ensure_token()
        self._throttle()
        try:
            resp = self._http.request(
                method, path, json=body, headers={"Authorization": f"Bearer {self._token}"}
            )
        except httpx.HTTPError as exc:
            raise KickbaseUnknownOutcome(f"{method} {path}: {type(exc).__name__}") from exc
        if resp.status_code >= 500:
            raise KickbaseUnknownOutcome(f"{method} {path} -> {resp.status_code}")
        if resp.status_code >= 400:
            raise KickbaseError(f"{method} {path} -> {resp.status_code}: {resp.text[:200]}")
        try:
            return resp.json()
        except ValueError:
            return {}

    def place_bid(self, player_id: str, price: int) -> Any:
        return self._send(
            "POST", f"/v4/leagues/{self.league_id}/market/{player_id}/offers", {"price": price}
        )

    def withdraw_bid(self, player_id: str, offer_id: str) -> Any:
        return self._send(
            "DELETE", f"/v4/leagues/{self.league_id}/market/{player_id}/offers/{offer_id}"
        )

    def set_lineup(self, formation: str, player_ids: list[str]) -> Any:
        """Players ordered by slot: goalkeeper, defenders, midfielders, forwards (tested 20 Dec)."""
        return self._send(
            "POST",
            f"/v4/leagues/{self.league_id}/lineup",
            {"type": formation, "players": player_ids},
        )

    def sell_to_kickbase(self, player_id: str) -> Any:
        return self._send("POST", f"/v4/leagues/{self.league_id}/market/{player_id}/sell")

    # --- Endpoints (raw JSON; models follow once responses have been inspected) --
    def leagues(self) -> Any:
        return self.get("/v4/leagues")

    def league_me(self) -> Any:
        return self.get(f"/v4/leagues/{self.league_id}/me")

    def budget(self) -> Any:
        return self.get(f"/v4/leagues/{self.league_id}/me/budget")

    def market(self) -> Any:
        return self.get(f"/v4/leagues/{self.league_id}/market")

    def player(self, player_id: str) -> Any:
        return self.get(f"/v4/leagues/{self.league_id}/players/{player_id}")

    def market_value_history(self, player_id: str, timeframe: int = 92) -> Any:
        return self.get(f"/v4/leagues/{self.league_id}/players/{player_id}/marketValue/{timeframe}")

    def performance(self, player_id: str) -> Any:
        return self.get(f"/v4/leagues/{self.league_id}/players/{player_id}/performance")

    def squad(self, manager_id: str) -> Any:
        return self.get(f"/v4/leagues/{self.league_id}/managers/{manager_id}/squad")

    def me_user_id(self) -> str:
        """Own manager ID (taken from the login response, no extra call)."""
        self._ensure_token()
        if self.user_id is None:
            raise KickbaseAuthError("Login response without user id")
        return self.user_id

    def activities(self, start: int = 0) -> Any:
        """League activity feed, 25 entries per page, newest first; `start` is the offset."""
        return self.get(f"/v4/leagues/{self.league_id}/activitiesFeed", start=start)

    def competition_id(self) -> str:
        """The competition (e.g. a Bundesliga) the configured league plays in."""
        for league in self.leagues().get("lins", []):
            if str(league.get("i")) == str(self.league_id):
                return str(league["cpi"])
        raise KickbaseError("league not found")

    def player_center(self, competition_id: str, player_id: str, matchday: int) -> Any:
        return self.get(
            f"/v4/competitions/{competition_id}/playercenter/{player_id}",
            dayNumber=matchday,
            leagueId=self.league_id,
        )

    def event_types(self) -> Any:
        return self.get("/v4/live/eventtypes")

    def ranking(self) -> Any:
        return self.get(f"/v4/leagues/{self.league_id}/ranking")


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
