"""Review of past recommendations: what did the player's value do, and would the bid have won?

Results are written to `recommendation.outcome` and filled in step by step (after 1 day, after 3
days), so this job can run every day. Nothing is fetched from Kickbase.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from kb.storage import models as m

HORIZONS = (1, 3)


def evaluate(
    action: str,
    as_of: date,
    payload: dict,
    values: dict[date, float],
    buys: list[tuple[datetime, int, str]],
    created_at: datetime,
) -> dict:
    """Pure evaluation of one buy or sell recommendation.

    values: market value per day of this player. buys: (time, price, buyer) of purchases of this
    player. Only what is already known is filled in.
    """
    out: dict = {"as_of": as_of.isoformat()}
    base = values.get(as_of)
    if not base:
        return out
    for h in HORIZONS:
        later = values.get(as_of + timedelta(days=h))
        if later is None:
            continue
        change = later / base - 1
        res = {"value": later, "change": change}
        if action == "buy":
            res["right"] = change > 0
            if payload.get("bid"):
                res["net_gain"] = later - payload["bid"]  # had the bid won and the player been sold
        else:
            res["right"] = change < 0
            res["avoided_loss"] = base - later  # positive: selling in time would have saved money
        out[f"d{h}"] = res

    if action == "buy" and payload.get("bid"):
        end = payload.get("expires_at")
        end_at = datetime.fromisoformat(end) if end else created_at + timedelta(days=2)
        sold = [
            (at, price, who)
            for at, price, who in buys
            if created_at <= at <= end_at + timedelta(hours=1)
        ]
        if sold:
            _, price, who = min(sold)
            out["market"] = {
                "bought_for": price,
                "buyer": who,
                "bid_would_have_won": payload["bid"] >= price,
            }
    return out


def review(s: Session) -> int:
    """Fill the outcome of all buy/sell recommendations and planned trades. Returns rows changed."""
    recs = list(
        s.scalars(
            select(m.Recommendation).where(
                m.Recommendation.action.in_(["buy", "sell"]),
                m.Recommendation.player_id.is_not(None),
            )
        )
    ) + list(
        s.scalars(
            select(m.TradeAction).where(
                m.TradeAction.status != "dropped", m.TradeAction.kind != "withdraw"
            )
        )
    )
    if not recs:
        return 0
    ids = {r.player_id for r in recs}
    values: dict[str, dict[date, float]] = defaultdict(dict)
    for pid, day, v in s.execute(
        select(
            m.MarketValueDaily.player_id, m.MarketValueDaily.day, m.MarketValueDaily.market_value
        ).where(m.MarketValueDaily.player_id.in_(ids), m.MarketValueDaily.market_value > 0)
    ):
        values[pid][day] = float(v)
    buys: dict[str, list[tuple[datetime, int, str]]] = defaultdict(list)
    for pid, at, price, who in s.execute(
        select(
            m.LeagueTransfer.player_id,
            m.LeagueTransfer.occurred_at,
            m.LeagueTransfer.price,
            m.LeagueTransfer.manager_name,
        ).where(m.LeagueTransfer.kind == "buy", m.LeagueTransfer.player_id.in_(ids))
    ):
        buys[pid].append((at, price, who))

    changed = 0
    for r in recs:
        is_trade = isinstance(r, m.TradeAction)
        payload = r.details if is_trade else r.payload
        action = r.kind if is_trade else r.action
        # older rows have no value day stored; the last run of a day is the evening one
        as_of = date.fromisoformat(payload["as_of"]) if payload.get("as_of") else r.day
        out = evaluate(
            action,
            as_of,
            payload,
            values.get(r.player_id, {}),
            buys.get(r.player_id, []),
            r.created_at,
        )
        if out != r.outcome:
            r.outcome = out
            changed += 1
    return changed


def summarize(rows: list[tuple[str, dict | None]], horizon: int) -> dict:
    """Totals per action for one horizon from (action, outcome) pairs."""
    key = f"d{horizon}"
    out: dict = {}
    for action in ("buy", "sell"):
        res = [o[key] for a, o in rows if a == action and o and key in o]
        money = "net_gain" if action == "buy" else "avoided_loss"
        amounts = [x[money] for x in res if money in x]
        out[action] = {
            "n": len(res),
            "right": sum(x["right"] for x in res),
            "money": sum(amounts) if amounts else None,
        }
    bids = [
        o["market"]["bid_would_have_won"] for a, o in rows if a == "buy" and o and "market" in o
    ]
    out["bids"] = {"contested": len(bids), "would_have_won": sum(bids)}
    return out
