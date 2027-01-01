"""Feed entries: key without the fields that change, duplicates removed

The key of a feed entry used to cover all of its data. Two kinds of fields change while the entry
stays the same: image file names (Kickbase renames them) and `mv` of "player put on the market"
(always the market value of today). Every change stored the entry again, and a transfer with it.

This migration gives every stored entry the new key (the same as `repo.event_hash` from now on)
and keeps only the first copy of each entry and of each transfer. It cannot be undone: the removed
copies are gone.

Revision ID: 0012
Revises: 0011
"""

import hashlib
import json
from datetime import UTC

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

VOLATILE_EVENT_KEYS = frozenset({"pim", "tim", "uim", "mv"})


def stable_key(occurred_at, type_: int, data: dict) -> str:
    """A copy of `kb.storage.repo.event_hash` as it is at this revision (migrations stay as written)."""
    stable = {k: v for k, v in data.items() if k not in VOLATILE_EVENT_KEYS}
    at = occurred_at.astimezone(UTC).isoformat()
    raw = json.dumps([at, type_, stable], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode()).hexdigest()


def first_copies(rows: list[tuple[int, str]]) -> tuple[dict[int, str], list[int]]:
    """rows: (id, new key) in id order. Returns {id to keep: key} and the ids of the later copies."""
    keep: dict[int, str] = {}
    seen: set[str] = set()
    drop: list[int] = []
    for id_, key in rows:
        if key in seen:
            drop.append(id_)
        else:
            seen.add(key)
            keep[id_] = key
    return keep, drop


def rekey(conn) -> dict[str, int]:
    """Give events and transfers the new key and remove later copies. Returns what was done."""
    events = conn.execute(
        sa.text("select id, event_hash, occurred_at, type, data from league_event order by id")
    ).all()
    new_of_old = {old: stable_key(at, type_, data) for _, old, at, type_, data in events}
    keep_events, drop_events = first_copies([(id_, new_of_old[old]) for id_, old, *_ in events])

    transfers = conn.execute(
        sa.text("select id, event_hash from league_transfer order by id")
    ).all()
    # a transfer carries the key of its feed entry; one without an entry is left as it is
    known = [(id_, new_of_old[old]) for id_, old in transfers if old in new_of_old]
    keep_transfers, drop_transfers = first_copies(known)

    for table, keep, drop in (
        ("league_event", keep_events, drop_events),
        ("league_transfer", keep_transfers, drop_transfers),
    ):
        if drop:
            conn.execute(sa.text(f"delete from {table} where id = any(:ids)"), {"ids": drop})
        if keep:
            conn.execute(
                sa.text(
                    f"update {table} set event_hash = :key where id = :id and event_hash <> :key"
                ),
                [{"id": id_, "key": key} for id_, key in keep.items()],
            )
    return {
        "events_kept": len(keep_events),
        "events_removed": len(drop_events),
        "transfers_kept": len(keep_transfers),
        "transfers_removed": len(drop_transfers),
        "transfers_without_entry": len(transfers) - len(known),
    }


def upgrade() -> None:
    print(f"0012: {rekey(op.get_bind())}")


def downgrade() -> None:
    """Nothing to restore: the old key would only bring the duplicates back."""
