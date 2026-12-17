from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from kb.storage.models import RawResponse


def raw_hook(factory: sessionmaker[Session]) -> Callable[[str, dict[str, Any], int, Any], None]:
    """Hook for KickbaseClient: stores every response unchanged, before any parsing."""

    def hook(endpoint: str, params: dict[str, Any], status: int, body: Any) -> None:
        with factory.begin() as s:
            s.add(RawResponse(endpoint=endpoint, params=params, status=status, body=body))

    return hook
