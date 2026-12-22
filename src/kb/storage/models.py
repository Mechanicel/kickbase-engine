"""Data model: raw -> core -> derived (see playbook). Each layer can be rebuilt from the previous one."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


# --- raw ---------------------------------------------------------------
class RawResponse(Base):
    __tablename__ = "raw_response"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    endpoint: Mapped[str] = mapped_column(Text)
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[int] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    body: Mapped[dict | list] = mapped_column(JSONB)

    __table_args__ = (Index("ix_raw_response_endpoint_fetched", "endpoint", "fetched_at"),)


# --- core --------------------------------------------------------------
class Player(Base):
    __tablename__ = "player"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    first_name: Mapped[str] = mapped_column(Text, default="")
    last_name: Mapped[str] = mapped_column(Text)
    team_id: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)
    status: Mapped[int] = mapped_column(Integer)  # 0 = fit
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TradeAction(Base):
    """Append-only log of what the planner would do (dry run). Rows are never replaced.

    status: planned -> sending -> done | failed | unknown; dropped (no longer in the plan), skipped
    (did not fit when it was to be sent), withdrawn (bid taken back), passed (a planned bid that
    was looked at shortly before the offer ended and not placed, see trading/late_bids.py).
    """

    __tablename__ = "trade_action"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    day: Mapped[date] = mapped_column(Date)
    manager_id: Mapped[str] = mapped_column(ForeignKey("manager.id"))
    kind: Mapped[str] = mapped_column(Text)  # buy | sell
    player_id: Mapped[str] = mapped_column(Text)
    amount: Mapped[int] = mapped_column(BigInteger)  # bid, or expected sale proceeds
    expected_gain: Mapped[float] = mapped_column(Float)
    mode: Mapped[str] = mapped_column(Text)  # dry_run | live
    status: Mapped[str] = mapped_column(Text)  # see above
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    outcome: Mapped[dict | None] = mapped_column(JSONB)

    __table_args__ = (
        Index("uq_trade_action", "manager_id", "day", "kind", "player_id", unique=True),
    )


class AppSetting(Base):
    """Global switches, e.g. the trading kill switch."""

    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB)


class LeagueEvent(Base):
    """Every entry of the league activity feed, unchanged (deduplicated by a content hash)."""

    __tablename__ = "league_event"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_hash: Mapped[str] = mapped_column(Text, unique=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    type: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict] = mapped_column(JSONB)


class LeagueTransfer(Base):
    """Purchases and sales parsed from the feed. player_id has no foreign key: sold players may be unknown."""

    __tablename__ = "league_transfer"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_hash: Mapped[str] = mapped_column(Text, unique=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    kind: Mapped[str] = mapped_column(Text)  # buy | sell
    manager_name: Mapped[str] = mapped_column(Text)
    player_id: Mapped[str] = mapped_column(Text, index=True)
    player_name: Mapped[str] = mapped_column(Text, default="")
    team_id: Mapped[str | None] = mapped_column(Text)
    price: Mapped[int] = mapped_column(BigInteger)


class MatchEvent(Base):
    """How a player's points of one matchday came about."""

    __tablename__ = "match_event"

    player_id: Mapped[str] = mapped_column(ForeignKey("player.id"), primary_key=True)
    season: Mapped[str] = mapped_column(Text, primary_key=True)
    matchday: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[str | None] = mapped_column(Text)
    points: Mapped[int | None] = mapped_column(Integer)
    events: Mapped[list] = mapped_column(JSONB)  # [[event type, points, minute], ...]
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EventType(Base):
    __tablename__ = "event_type"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(Text)


class Team(Base):
    __tablename__ = "team"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)


class PlayerDaily(Base):
    """Daily snapshot of player details (status and start probability change over time)."""

    __tablename__ = "player_daily"

    player_id: Mapped[str] = mapped_column(ForeignKey("player.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    status: Mapped[int] = mapped_column(Integer)
    status_list: Mapped[list] = mapped_column(JSONB, default=list)
    start_prob: Mapped[int | None] = mapped_column(Integer)
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)  # fields with unclear meaning (mc, cv)


class MarketValueDaily(Base):
    __tablename__ = "market_value_daily"

    player_id: Mapped[str] = mapped_column(ForeignKey("player.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    market_value: Mapped[int] = mapped_column(BigInteger)
    change_day: Mapped[int | None] = mapped_column(
        BigInteger
    )  # vs. previous day, computed from history


class Fixture(Base):
    __tablename__ = "fixture"

    match_id: Mapped[str] = mapped_column(Text, primary_key=True)
    season: Mapped[str] = mapped_column(Text)
    matchday: Mapped[int] = mapped_column(Integer)
    home_id: Mapped[str] = mapped_column(Text)
    away_id: Mapped[str] = mapped_column(Text)
    kickoff: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    home_goals: Mapped[int | None] = mapped_column(Integer)
    away_goals: Mapped[int | None] = mapped_column(Integer)


class MatchPerformance(Base):
    __tablename__ = "match_performance"

    player_id: Mapped[str] = mapped_column(ForeignKey("player.id"), primary_key=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("fixture.match_id"), primary_key=True)
    points: Mapped[int | None] = mapped_column(Integer)  # NULL = did not play / not yet played
    minutes: Mapped[str | None] = mapped_column(Text)  # Rohtext wie "92'"
    team_id: Mapped[str | None] = mapped_column(Text)


class MarketListing(Base):
    """Observation: the player was on the market at fetched_at."""

    __tablename__ = "market_listing"

    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    player_id: Mapped[str] = mapped_column(ForeignKey("player.id"), primary_key=True)
    price: Mapped[int] = mapped_column(BigInteger)
    market_value: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    offer_count: Mapped[int] = mapped_column(Integer, default=0)
    start_prob: Mapped[int | None] = mapped_column(Integer)


class MyBudget(Base):
    __tablename__ = "my_budget"

    manager_id: Mapped[str] = mapped_column(ForeignKey("manager.id"), primary_key=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    budget: Mapped[int] = mapped_column(BigInteger)


class Manager(Base):
    __tablename__ = "manager"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    is_me: Mapped[bool] = mapped_column(Boolean, default=False)


class AppUser(Base):
    """A person who may log in to the web UI (identified by their Kickbase manager id)."""

    __tablename__ = "app_user"

    manager_id: Mapped[str] = mapped_column(ForeignKey("manager.id"), primary_key=True)
    kickbase_email: Mapped[str] = mapped_column(Text)
    # Fernet-encrypted Kickbase password, only stored if the user consented (needed for scheduled runs)
    credentials_enc: Mapped[str | None] = mapped_column(Text)
    consent_store_credentials: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_trade_enabled: Mapped[bool] = mapped_column(Boolean, default=False)  # per-user switch
    auto_trade_consent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )  # risk accepted
    auto_lineup_enabled: Mapped[bool] = mapped_column(Boolean, default=False)  # per-user switch
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # set when a stored password was rejected; no further automatic attempts until the next login
    credentials_failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SquadSnapshot(Base):
    """Squad of a manager (including your own) per day."""

    __tablename__ = "squad_snapshot"

    snapshot_date: Mapped[date] = mapped_column(Date, primary_key=True)
    manager_id: Mapped[str] = mapped_column(ForeignKey("manager.id"), primary_key=True)
    player_id: Mapped[str] = mapped_column(ForeignKey("player.id"), primary_key=True)
    market_value: Mapped[int] = mapped_column(BigInteger)
    points: Mapped[int] = mapped_column(Integer, default=0)
    avg_points: Mapped[int] = mapped_column(Integer, default=0)
    mv_gain_loss: Mapped[int | None] = mapped_column(BigInteger)
    lineup_slot: Mapped[int | None] = mapped_column(
        Integer
    )  # slot in the manager's lineup, NULL = not in it


# --- derived -----------------------------------------------------------
class FeaturesDaily(Base):
    __tablename__ = "features_daily"

    player_id: Mapped[str] = mapped_column(ForeignKey("player.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    features: Mapped[dict] = mapped_column(JSONB)


class Prediction(Base):
    __tablename__ = "prediction"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    model_version: Mapped[str] = mapped_column(Text)
    player_id: Mapped[str] = mapped_column(ForeignKey("player.id"))
    made_on: Mapped[date] = mapped_column(Date)
    target: Mapped[str] = mapped_column(Text)  # z. B. "market_value_pct", "points"
    horizon_days: Mapped[int] = mapped_column(Integer)
    value: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_prediction_player_made", "player_id", "made_on"),
        Index(
            "uq_prediction",
            "model_version",
            "player_id",
            "made_on",
            "target",
            "horizon_days",
            unique=True,
        ),
    )


class Recommendation(Base):
    __tablename__ = "recommendation"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    day: Mapped[date] = mapped_column(Date)
    action: Mapped[str] = mapped_column(Text)  # buy | sell | lineup
    player_id: Mapped[str | None] = mapped_column(ForeignKey("player.id"))
    rationale: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)  # e.g. bid, lineup
    outcome: Mapped[dict | None] = mapped_column(JSONB)  # later result
    manager_id: Mapped[str | None] = mapped_column(ForeignKey("manager.id"))  # NULL = league-wide
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("uq_recommendation", "day", "manager_id", "action", "player_id", unique=True),
    )
