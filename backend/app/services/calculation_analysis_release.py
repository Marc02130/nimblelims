"""Releasing an analysis (Marc, 2026-12-01).

``analyses.released_on`` and ``analyses.released_by`` are both null or both
set. Only an Admin releases an analysis. The database clock and that Admin
are what get stored. A client does not send either value. Releasing is not a
new analysis version. A later committed change that increments the version
clears both. Activate does not look at this release.

This is not the catalog release in ``calculation_release``. That module
records a pinned catalog version. This one releases an analysis so its
calculations may run.
"""
from __future__ import annotations

from typing import Any, Dict, Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.agent_context import refuse_in_agent_context
from app.services.calculation_config_service import is_lab_admin, lock_analysis, refuse
from models.analysis import Analysis
from models.user import User


NOT_RELEASED = (
    "This analysis is not released. An Admin releases the analysis before its "
    "calculations run. Nothing was written."
)


def require_released(db: Session, analysis_id: UUID) -> None:
    """Refuse a calculation while ``released_on`` is null. Writes nothing."""
    released_on = db.execute(
        select(Analysis.released_on).where(Analysis.id == analysis_id)
    ).scalar_one()
    if released_on is None:
        raise refuse("analysis_not_released", NOT_RELEASED)


def release_analysis(db: Session, user: User, analysis_id: UUID, body: Optional[Any] = None) -> Dict[str, Any]:
    """Set both release columns. An empty body is the whole request."""
    refuse_in_agent_context("Releasing an analysis")
    if not is_lab_admin(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "admin_required",
                "message": "Only a user with the Admin role can release an analysis.",
            },
        )
    if body not in (None, {}):
        if not isinstance(body, dict):
            raise refuse("request_invalid", "Releasing an analysis takes no body.")
        unknown = ", ".join(sorted(str(key) for key in body))
        raise refuse(
            "unknown_field",
            f"Releasing an analysis takes no fields. It does not accept: {unknown}.",
        )
    analysis = lock_analysis(db, analysis_id)
    db.execute(text("SELECT set_config('lims.analysis_release', 'on', true)"))
    db.execute(
        text(
            "UPDATE analyses SET released_on = now(), released_by = :actor, modified_by = :actor "
            "WHERE id = :id"
        ),
        {"actor": user.id, "id": analysis.id},
    )
    db.commit()
    released_on, released_by, version = db.execute(
        select(Analysis.released_on, Analysis.released_by, Analysis.version).where(Analysis.id == analysis_id)
    ).one()
    return {
        "analysis_id": analysis_id,
        "released_on": released_on,
        "released_by": released_by,
        "version": version,
    }
