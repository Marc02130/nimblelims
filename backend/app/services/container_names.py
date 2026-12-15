"""Container names are unique only among containers the caller can read."""
from __future__ import annotations

from typing import Iterable, List, Optional
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from models.container import Container


def taken_container_names(
    db: Session,
    names: Iterable[str],
    client_id: Optional[UUID],
    exclude_id: Optional[UUID] = None,
) -> List[str]:
    """Return the names another readable container of this client already uses.

    There is no unique index on ``containers.name``: ``containers_select``
    hides containers whose samples the caller cannot reach, and a conflict on
    one of those would confirm its name. The lookup runs under RLS, so it
    compares against exactly the rows the caller can read. Each name's
    advisory lock holds until commit, so concurrent saves of one name are
    checked one after another. Locks are taken in sorted order so two writers
    with overlapping names cannot deadlock.
    """
    wanted = sorted({n for n in names if n})
    if not wanted:
        return []
    for name in wanted:
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"containers.name:{name}"},
        )
    stmt = select(Container.name).where(
        Container.name.in_(wanted),
        Container.client_id.is_not_distinct_from(client_id),
    )
    if exclude_id is not None:
        stmt = stmt.where(Container.id != exclude_id)
    return sorted(set(db.execute(stmt).scalars().all()))
