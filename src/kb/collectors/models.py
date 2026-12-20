"""pydantic models of the Kickbase v4 responses (only the fields we need).

API field names are abbreviations; they are mapped to readable names via aliases. Unknown fields
are ignored. If Kickbase changes a response shape, validation fails right here.
Meaning of the abbreviations is derived from sample responses (guesses are marked).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _int_str(v: object) -> str:
    return str(v)


Id = Annotated[str, BeforeValidator(_int_str)]


class _Model(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore", frozen=True)


class LeagueRef(_Model):
    id: Id = Field(alias="i")
    name: str = Field(alias="n")


class Budget(_Model):
    budget: int = Field(alias="b")  # aktuelles Budget
    # "pbas", "bs": meaning unclear, deliberately not adopted


class MarketItem(_Model):
    """Player on the league transfer market."""

    player_id: Id = Field(alias="i")
    first_name: str = Field("", alias="fn")
    last_name: str = Field(alias="n")
    team_id: Id = Field(alias="tid")
    position: int = Field(alias="pos")  # 1 TW, 2 AB, 3 MF, 4 ST (Vermutung)
    status: int = Field(alias="st")  # 0 = fit; sonst verletzt/gesperrt/... (Vermutung)
    market_value: int = Field(alias="mv")
    mv_trend: int = Field(alias="mvt")  # 1 = steigend, 2 = fallend (Vermutung)
    mv_change_day: int = Field(
        alias="tfhmvt"
    )  # change vs. previous day (confirmed against history)
    price: int = Field(alias="prc")
    expires_in_s: int = Field(alias="exs")
    offer_count: int = Field(0, alias="ofc")
    own_bid: int | None = Field(None, alias="uop")  # our open offer (seen in a real test)
    own_offer_id: Id | None = Field(None, alias="uoid")
    start_prob: int | None = Field(
        None, alias="prob"
    )  # Vermutung: Einsatz-/Startwahrscheinlichkeit


class Market(_Model):
    items: list[MarketItem] = Field(alias="it")
    mv_update_at: datetime = Field(alias="mvud")  # next market value update (UTC)
    matchday: int = Field(alias="day")
    season: str = Field(alias="sn")


class MarketValuePoint(_Model):
    day: date
    market_value: float

    @classmethod
    def from_raw(cls, dt: int, mv: float) -> MarketValuePoint:
        return cls(day=date(1970, 1, 1) + timedelta(days=dt), market_value=mv)


class MarketValueHistory(_Model):
    points: list[MarketValuePoint]
    low: float
    high: float

    @classmethod
    def parse(cls, raw: dict) -> MarketValueHistory:
        pts = [MarketValuePoint.from_raw(p["dt"], p["mv"]) for p in raw["it"]]
        return cls(points=pts, low=raw["lmv"], high=raw["hmv"])


class MatchPerformance(_Model):
    match_id: Id = Field(alias="mi")
    matchday: int = Field(alias="day")
    points: int | None = Field(None, alias="p")  # missing if not played/not yet played
    minutes: str | None = Field(None, alias="mp")  # z. B. "92'"
    kickoff: datetime = Field(alias="md")
    home_id: Id = Field(alias="t1")
    away_id: Id = Field(alias="t2")
    home_goals: int | None = Field(None, alias="t1g")
    away_goals: int | None = Field(None, alias="t2g")
    team_id: Id | None = Field(None, alias="pt")


class Competition(_Model):
    competition_id: Id = Field(alias="sid")
    season: str = Field(alias="ti")
    name: str = Field(alias="n")
    matches: list[MatchPerformance] = Field(alias="ph")


class PlayerPerformance(_Model):
    competitions: list[Competition] = Field(alias="it")

    def current(self, season_label: str) -> list[MatchPerformance]:
        """Games of a season, e.g. '2026/2027' (label as in the API)."""
        return [m for c in self.competitions if c.season == season_label for m in c.matches]


def utc_now() -> datetime:
    return datetime.now(UTC)


class RankedManager(_Model):
    manager_id: Id = Field(alias="i")
    name: str = Field(alias="n")


class Ranking(_Model):
    managers: list[RankedManager] = Field(alias="us")
    matchday: int = Field(alias="day")


class SquadPlayer(_Model):
    player_id: Id = Field(alias="pi")
    last_name: str = Field(alias="pn")
    team_id: Id = Field(alias="tid")
    position: int = Field(alias="pos")
    status: int = Field(alias="st")
    points: int = Field(0, alias="p")  # Gesamtpunkte
    avg_points: int = Field(0, alias="ap")
    market_value: int = Field(alias="mv")
    mv_change_day: int = Field(0, alias="tfhmvt")
    lineup_slot: int | None = Field(
        None, alias="lo"
    )  # 0 = goalkeeper, then DEF, MID, FWD; None = not in lineup
    mv_gain_loss: int | None = Field(None, alias="mvgl")  # Vermutung: Gewinn/Verlust seit Kauf


class Squad(_Model):
    manager_id: Id = Field(alias="u")
    manager_name: str = Field(alias="unm")
    players: list[SquadPlayer] = Field(alias="it")


class PlayerDetails(_Model):
    """Player details: team name, status list and start probability (fields we did not use before)."""

    player_id: Id = Field(alias="i")
    team_id: Id = Field(alias="tid")
    team_name: str = Field("", alias="tn")
    status: int = Field(alias="st")
    status_list: list[int] = Field(default_factory=list, alias="stl")
    start_prob: int | None = Field(
        None, alias="prob"
    )  # guess: starting-eleven probability, 1 (likely) .. 5
    mc: int | None = Field(None)  # meaning unknown, kept in `extra`
    cv: int | None = Field(None)  # meaning unknown (close to the market value), kept in `extra`


class Activity(_Model):
    """One entry of the league activities feed (type 15 = transfer, 3 = player put on the market, ...)."""

    occurred_at: datetime = Field(alias="dt")
    type: int = Field(alias="t")
    data: dict = Field(default_factory=dict)

    def transfer(self) -> dict | None:
        """Transfer details if this is a purchase (data.t == 1) or a sale (data.t == 2)."""
        if self.type != 15:
            return None
        kind = {1: "buy", 2: "sell"}.get(self.data.get("t"))
        who = self.data.get("byr") if kind == "buy" else self.data.get("slr")
        if kind is None or who is None or "pi" not in self.data or "trp" not in self.data:
            return None
        return {
            "kind": kind,
            "manager_name": who,
            "player_id": str(self.data["pi"]),
            "player_name": self.data.get("pn", ""),
            "team_id": str(self.data["tid"]) if "tid" in self.data else None,
            "price": int(self.data["trp"]),
        }


class ActivityFeed(_Model):
    activities: list[Activity] = Field(alias="af")


class PointEvent(_Model):
    type: int = Field(alias="eti")
    points: int = Field(0, alias="p")
    minute: int | None = Field(None, alias="mt")


class PlayerCenter(_Model):
    """A player's match: total points and the events they came from."""

    match_id: Id | None = Field(None, alias="mi")
    points: int | None = Field(None, alias="p")
    events: list[PointEvent] = Field(default_factory=list)


class EventTypeName(_Model):
    id: int = Field(alias="i")
    name: str = Field(alias="ti")


class EventTypes(_Model):
    types: list[EventTypeName] = Field(alias="it")
