"""Load how players' points came about, a limited number of requests per run.

One request per player and matchday, newest matchdays first, only games the player actually played.
Meant to run at night; after the backlog is done it only picks up new matchdays.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from kb.collectors.kickbase_client import KickbaseClient, KickbaseError
from kb.collectors.models import EventTypes, PlayerCenter
from kb.storage import models as m

log = logging.getLogger(__name__)

NIGHTLY_LIMIT = 200
FINAL_AFTER = timedelta(hours=6)  # points are settled a while after the game


def pending(s: Session, now: datetime) -> list[tuple[str, str, int]]:
    """(player, season, matchday) still to load for the running season, newest matchday first."""
    season = s.scalar(select(func.max(m.Fixture.season)).where(m.Fixture.kickoff <= now))
    if season is None:
        return []
    done = select(m.MatchEvent.player_id, m.MatchEvent.matchday).where(
        m.MatchEvent.season == season
    )
    have = {(p, d) for p, d in s.execute(done)}
    rows = s.execute(
        select(m.MatchPerformance.player_id, m.Fixture.matchday)
        .join(m.Fixture, m.Fixture.match_id == m.MatchPerformance.match_id)
        .where(
            m.Fixture.season == season,
            m.Fixture.kickoff <= now - FINAL_AFTER,
            m.MatchPerformance.points.is_not(None),
        )
        .order_by(m.Fixture.matchday.desc(), m.MatchPerformance.player_id)
    ).all()
    return [(p, season, d) for p, d in dict.fromkeys((p, d) for p, d in rows) if (p, d) not in have]


def load_match_events(
    client: KickbaseClient, factory: sessionmaker[Session], *, limit: int = NIGHTLY_LIMIT, now=None
) -> dict:
    now = now or datetime.now(UTC)
    with factory() as s:
        todo = pending(s, now)
        need_names = s.scalar(select(func.count()).select_from(m.EventType)) == 0
    if not todo:
        return {"loaded": 0, "remaining": 0}
    competition = client.competition_id()
    if need_names:
        types = EventTypes.model_validate(client.event_types())
        with factory.begin() as s:
            for t in types.types:
                stmt = insert(m.EventType).values(id=t.id, name=t.name)
                s.execute(stmt.on_conflict_do_nothing(index_elements=["id"]))
    loaded = failed = 0
    for player_id, season, matchday in todo[:limit]:
        try:
            data = PlayerCenter.model_validate(
                client.player_center(competition, player_id, matchday)
            )
        except KickbaseError as exc:
            log.warning("player %s matchday %s: %s", player_id, matchday, exc)
            failed += 1
            if failed >= 5:  # something is wrong: stop instead of hammering the API
                break
            continue
        with factory.begin() as s:
            stmt = insert(m.MatchEvent).values(
                player_id=player_id,
                season=season,
                matchday=matchday,
                match_id=data.match_id,
                points=data.points,
                events=[[e.type, e.points, e.minute] for e in data.events],
            )
            s.execute(
                stmt.on_conflict_do_nothing(index_elements=["player_id", "season", "matchday"])
            )
        loaded += 1
    return {"loaded": loaded, "failed": failed, "remaining": len(todo) - loaded}
