"""Send the planned sales and withdrawals to Kickbase. Only for users whose switches all allow it.

Planned bids are not sent here: `late_bids.py` places them shortly before their offer ends.

Safety: every action is claimed in the database before it is sent and is sent at most once; market
and squad are read again right before; withdrawals run before sales; an unclear answer switches the
user off until they look at it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from kb.collectors.kickbase_client import (
    KickbaseAuthError,
    KickbaseClient,
    KickbaseError,
    KickbaseUnknownOutcome,
)
from kb.collectors.models import Market, Squad
from kb.settings import Settings
from kb.storage import models as m
from kb.trading import switches

log = logging.getLogger(__name__)

FRESH = timedelta(minutes=15)  # only actions from the planning run just before
MAX_ACTIONS_PER_RUN = 10  # circuit breaker against a broken plan, not a trading rule
MIN_VALUE_VS_PLAN = 0.95


def user_client(settings: Settings, user: m.AppUser) -> KickbaseClient:
    if switches.is_collector(settings, user):
        password = settings.kickbase_password.get_secret_value()
    else:
        key = settings.app_encryption_key.get_secret_value().encode()
        password = Fernet(key).decrypt(user.credentials_enc.encode()).decode()
    return KickbaseClient(
        user.kickbase_email,
        password,
        settings.kickbase_league_id,
        base_url=settings.kickbase_base_url,
        min_interval=1.5,
    )


def _finish(
    factory: sessionmaker[Session], action_id: int, status: str, note: str, response=None
) -> None:
    with factory.begin() as s:
        row = s.get(m.TradeAction, action_id)
        row.status = status
        row.details = {**row.details, "result": note, "response": response}


def _claim(factory: sessionmaker[Session], action_id: int) -> bool:
    """planned -> sending, exactly once even if two runs overlap."""
    with factory.begin() as s:
        stmt = (
            update(m.TradeAction)
            .where(m.TradeAction.id == action_id, m.TradeAction.status == "planned")
            .values(status="sending", mode="live")
            .returning(m.TradeAction.id)
        )
        return s.execute(stmt).first() is not None


def _mark_withdrawn(factory: sessionmaker[Session], manager_id: str, player_id: str) -> None:
    """The bid no longer ties up money and is not placed again the same day."""
    with factory.begin() as s:
        s.execute(
            update(m.TradeAction)
            .where(
                m.TradeAction.manager_id == manager_id,
                m.TradeAction.kind == "buy",
                m.TradeAction.player_id == player_id,
                m.TradeAction.status == "done",
            )
            .values(status="withdrawn")
        )


def execute_user(
    factory: sessionmaker[Session],
    settings: Settings,
    manager_id: str,
    *,
    now: datetime | None = None,
    make_client: Callable[[Settings, m.AppUser], KickbaseClient] = user_client,
) -> dict[str, int]:
    now = now or datetime.now(UTC)
    counts = {"done": 0, "skipped": 0, "failed": 0, "unknown": 0}
    with factory() as s:
        user = s.get(m.AppUser, manager_id)
        if switches.blockers(s, settings, user):
            return {}
        verified = switches.verified_kinds(s)
        rows = [
            (r.id, r.kind, r.player_id, r.amount, r.details)
            for r in s.scalars(
                select(m.TradeAction).where(
                    m.TradeAction.manager_id == manager_id,
                    m.TradeAction.status == "planned",
                    m.TradeAction.kind.in_(["sell", "withdraw"]),  # bids: see late_bids.py
                )
            )
            if ("buy" if r.kind == "withdraw" else r.kind)
            in verified  # bid and withdrawal were tested together
            and not r.details.get("for_bid")  # a sale that makes room waits for its bid
            and r.details.get("planned_at")
            and now - datetime.fromisoformat(r.details["planned_at"]) <= FRESH
        ]
    if not rows:
        return counts
    if len(rows) > MAX_ACTIONS_PER_RUN:
        log.error(
            "manager %s: %d actions planned, more than the safety limit, nothing sent",
            manager_id,
            len(rows),
        )
        return counts
    order = {"withdraw": 0, "sell": 1}  # free tied money, then raise money
    rows.sort(key=lambda r: (order[r[1]], r[0]))

    try:
        client = make_client(settings, user)
        client.login()
    except (KickbaseAuthError, InvalidToken):
        with factory.begin() as s:
            s.get(m.AppUser, manager_id).credentials_failed_at = now
        log.warning("manager %s: login rejected, automatic trading stops", manager_id)
        return counts
    try:
        for action_id, kind, pid, amount, _details in rows:
            with factory() as s:  # the stop button must work in the middle of a run
                if switches.blockers(s, settings, s.get(m.AppUser, manager_id)):
                    break
            if kind == "withdraw":
                market = Market.model_validate(client.market())
                offer = next((i for i in market.items if i.player_id == pid), None)
                problem = None
                if offer is None or offer.own_bid is None:
                    problem = "no open bid of ours on this player"
                elif offer.own_bid != amount:
                    problem = "the bid was changed by hand, left alone"
            else:
                squad = Squad.model_validate(client.squad(manager_id))
                player = next((p for p in squad.players if p.player_id == pid), None)
                problem = None
                if player is None:
                    problem = "player no longer in the squad"
                elif player.market_value < MIN_VALUE_VS_PLAN * amount:
                    problem = "value dropped since planning"
            if problem:
                counts["skipped"] += 1
                _finish(factory, action_id, "skipped", problem)
                continue
            if not _claim(factory, action_id):
                continue
            try:
                if kind == "sell":
                    response = client.sell_to_kickbase(pid)
                else:
                    response = client.withdraw_bid(pid, offer.own_offer_id)
                    after = Market.model_validate(client.market())
                    if any(i.player_id == pid and i.own_bid for i in after.items):
                        raise KickbaseUnknownOutcome("the bid is still shown after withdrawing it")
            except KickbaseUnknownOutcome as exc:
                _finish(factory, action_id, "unknown", str(exc))
                with factory.begin() as s:
                    s.get(m.AppUser, manager_id).auto_trade_enabled = False
                log.error("manager %s: unclear result, switch turned off: %s", manager_id, exc)
                counts["unknown"] += 1
                break
            except KickbaseError as exc:
                _finish(factory, action_id, "failed", str(exc))
                counts["failed"] += 1
                continue
            _finish(factory, action_id, "done", "sent", response)
            if kind == "withdraw":
                _mark_withdrawn(factory, manager_id, pid)
            counts["done"] += 1
    finally:
        client.close()
    return counts


def execute_all(factory: sessionmaker[Session], settings: Settings) -> dict[str, dict]:
    with factory() as s:
        ids = list(s.scalars(select(m.AppUser.manager_id)))
    out = {}
    for manager_id in ids:
        try:
            if result := execute_user(factory, settings, manager_id):
                out[manager_id] = result
        except Exception:
            log.exception("execution failed for manager %s", manager_id)
    return out
