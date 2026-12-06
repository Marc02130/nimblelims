"""Sequence padding width must stay within ten digits.

Create and update accept ``seq_padding_digits`` with only a minimum of one.
The column is a PostgreSQL integer, so a configuration editor can store a
width up to 2147483647. Preview (any signed-in user) and name generation
(sample, project, batch, analysis, and container) then zero-pad to that
width in one string.

These tests are the spec for the cap. They fail while that width is
uncapped. Ten digits still works: seeded templates use 2, 4, 5, and 6.
A width above ten is refused on create and on update, and the row is left
unchanged. Generation and preview must not build a wider pad even when a
row already holds one, and a second read of the width between a check and
the pad must not be able to widen it.

The HTTP create routes for samples, projects, batches, analyses, and
containers are not called here. They do not pad on their own; each calls
one of the helpers exercised below:

- ``POST /samples/`` and accession call ``generate_name_for_sample``
- accession auto-create calls ``generate_name_for_project``
- atomic receive calls ``generate_name_for_sample``
- ``POST /batches`` calls ``generate_name_for_batch``
- ``POST /analyses`` calls ``generate_name_for_analysis``
- container create calls ``generate_name_for_container``
"""
from __future__ import annotations

import tracemalloc
from typing import Callable, Optional
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.name_generation import (
    generate_name,
    generate_name_for_analysis,
    generate_name_for_batch,
    generate_name_for_container,
    generate_name_for_project,
    generate_name_for_sample,
)
from app.core.security import create_access_token
from app.schemas.name_template import NameTemplateCreate, NameTemplateUpdate
from models.name_template import NameTemplate
from models.user import Permission, Role, User
from tests.conftest import _get_or_create, _grant

# Seeded templates use 2, 4, 5, and 6. The cap under test is ten digits.
MAX_SEQ_PADDING_DIGITS = 10
# Largest value a PostgreSQL INTEGER column will store.
POSTGRES_INTEGER_MAX = 2_147_483_647
# Wider than the cap, still inside INTEGER, and large enough that padding
# it is a multi-megabyte allocation. Generation must not build that string.
STORED_BOMB_WIDTH = 2_000_000
# Largest single allocation a safe pad (10 digits) plus the query around
# it may make. The bomb width is three orders of magnitude above this.
MAX_ALLOCATION_BYTES = 250_000

TEMPLATE = "PAD-{SEQ}"


class _PaddingRefused(Exception):
    """Preview or generation rejected a width before building the pad."""
ENTITY_TYPES = ("sample", "project", "batch", "analysis", "container")


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _largest_growth(before: tracemalloc.Snapshot, after: tracemalloc.Snapshot) -> int:
    stats = after.compare_to(before, "lineno")
    if not stats:
        return 0
    return max(stat.size_diff for stat in stats)


def _assert_no_wide_pad(fn: Callable[[], object]) -> Optional[str]:
    """Run ``fn`` and fail if it builds a pad wider than the cap.

    A refusal raised before the pad is success. Building the wide string
    and then raising, truncating, or returning it is failure.
    """
    tracemalloc.start()
    try:
        before = tracemalloc.take_snapshot()
        caught: Optional[BaseException] = None
        result: object = None
        try:
            result = fn()
        except AssertionError:
            raise
        except Exception as exc:
            caught = exc
        after = tracemalloc.take_snapshot()
        largest = _largest_growth(before, after)
        assert largest < MAX_ALLOCATION_BYTES, (
            f"padding allocated {largest} bytes "
            f"(result length {len(result) if isinstance(result, str) else 'n/a'}, "
            f"error {type(caught).__name__ if caught else 'none'})"
        )
        if caught is not None:
            return None
        assert isinstance(result, str)
        assert len(result) <= 64, f"generated name length {len(result)}"
        seq = result.rsplit("-", 1)[-1]
        assert seq.isdigit(), f"sequence suffix missing from name of length {len(result)}"
        assert len(seq) <= MAX_SEQ_PADDING_DIGITS, f"sequence width {len(seq)}"
        return result
    finally:
        tracemalloc.stop()


def _replace_active(
    db: Session,
    user: User,
    entity_type: str,
    width: int,
) -> NameTemplate:
    db.query(NameTemplate).filter(
        NameTemplate.entity_type == entity_type,
        NameTemplate.active.is_(True),
    ).update({NameTemplate.active: False}, synchronize_session=False)
    row = NameTemplate(
        id=uuid4(),
        entity_type=entity_type,
        template=TEMPLATE,
        description="padding cap",
        active=True,
        seq_padding_digits=width,
        created_by=user.id,
        modified_by=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _configuration_editor_token(db: Session, client_id) -> str:
    """A Configuration Editor holds config:edit and is not an Administrator."""
    role = _get_or_create(
        db, Role, "Configuration Editor", "config:edit without administrator"
    )
    perm = _get_or_create(db, Permission, "config:edit", "Edit configuration")
    _grant(db, role, [perm])
    user = User(
        name="Configuration Editor",
        username=f"config-editor-{uuid4().hex[:8]}",
        email=f"config-editor-{uuid4().hex[:8]}@example.com",
        password_hash="not-a-password",
        role_id=role.id,
        client_id=client_id,
        must_change_password=False,
        active=True,
    )
    db.add(user)
    db.commit()
    return create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": "Configuration Editor",
            "permissions": ["config:edit"],
        }
    )


class _ChangingWidth:
    """First read returns a legal width. Every later read returns the bomb.

    A check that accepts the first read and then pads with a fresh read
    builds the bomb. Capturing the width once, or checking the same value
    that is padded, does not.
    """

    template = TEMPLATE

    def __init__(self) -> None:
        self.reads = 0

    @property
    def seq_padding_digits(self) -> int:
        self.reads += 1
        if self.reads == 1:
            return MAX_SEQ_PADDING_DIGITS
        return STORED_BOMB_WIDTH


class TestSchemaCap:
    @pytest.mark.parametrize(
        "width",
        [MAX_SEQ_PADDING_DIGITS + 1, POSTGRES_INTEGER_MAX, POSTGRES_INTEGER_MAX + 1],
    )
    def test_create_schema_rejects_width_above_cap(self, width: int) -> None:
        with pytest.raises(ValidationError):
            NameTemplateCreate(
                entity_type="sample",
                template=TEMPLATE,
                active=False,
                seq_padding_digits=width,
            )

    @pytest.mark.parametrize(
        "width",
        [MAX_SEQ_PADDING_DIGITS + 1, POSTGRES_INTEGER_MAX, POSTGRES_INTEGER_MAX + 1],
    )
    def test_update_schema_rejects_width_above_cap(self, width: int) -> None:
        with pytest.raises(ValidationError):
            NameTemplateUpdate(seq_padding_digits=width)

    def test_create_schema_rejects_zero(self) -> None:
        with pytest.raises(ValidationError):
            NameTemplateCreate(
                entity_type="sample",
                template=TEMPLATE,
                seq_padding_digits=0,
            )

    def test_create_schema_accepts_cap(self) -> None:
        created = NameTemplateCreate(
            entity_type="sample",
            template=TEMPLATE,
            active=False,
            seq_padding_digits=MAX_SEQ_PADDING_DIGITS,
        )
        assert created.seq_padding_digits == MAX_SEQ_PADDING_DIGITS

    def test_update_schema_accepts_cap(self) -> None:
        updated = NameTemplateUpdate(seq_padding_digits=MAX_SEQ_PADDING_DIGITS)
        assert updated.seq_padding_digits == MAX_SEQ_PADDING_DIGITS


class TestWriteApiCap:
    def test_configuration_editor_create_rejects_width_above_cap(
        self,
        client: TestClient,
        db_session: Session,
        test_org,
    ) -> None:
        token = _configuration_editor_token(db_session, test_org.id)
        before = db_session.query(NameTemplate).count()
        response = client.post(
            "/admin/name-templates",
            json={
                "entity_type": "analysis",
                "template": TEMPLATE,
                "active": False,
                "seq_padding_digits": POSTGRES_INTEGER_MAX,
            },
            headers=_headers(token),
        )
        assert response.status_code == 422, response.text[:500]
        assert db_session.query(NameTemplate).count() == before
        stored = (
            db_session.query(NameTemplate)
            .filter(NameTemplate.seq_padding_digits > MAX_SEQ_PADDING_DIGITS)
            .count()
        )
        assert stored == 0

    def test_configuration_editor_create_rejects_eleven_digits(
        self,
        client: TestClient,
        db_session: Session,
        test_org,
    ) -> None:
        token = _configuration_editor_token(db_session, test_org.id)
        before = db_session.query(NameTemplate).count()
        response = client.post(
            "/admin/name-templates",
            json={
                "entity_type": "batch",
                "template": TEMPLATE,
                "active": False,
                "seq_padding_digits": MAX_SEQ_PADDING_DIGITS + 1,
            },
            headers=_headers(token),
        )
        assert response.status_code == 422, response.text[:500]
        assert db_session.query(NameTemplate).count() == before

    def test_update_rejects_width_above_cap_and_leaves_the_row(
        self,
        client: TestClient,
        db_session: Session,
        test_admin_user,
        admin_token: str,
    ) -> None:
        row = NameTemplate(
            id=uuid4(),
            entity_type="container",
            template=TEMPLATE,
            active=False,
            seq_padding_digits=4,
            created_by=test_admin_user.id,
            modified_by=test_admin_user.id,
        )
        db_session.add(row)
        db_session.commit()

        for width in (MAX_SEQ_PADDING_DIGITS + 1, POSTGRES_INTEGER_MAX):
            response = client.patch(
                f"/admin/name-templates/{row.id}",
                json={"seq_padding_digits": width},
                headers=_headers(admin_token),
            )
            assert response.status_code == 422, response.text[:500]
            db_session.refresh(row)
            assert row.seq_padding_digits == 4

    def test_client_role_cannot_store_a_width(
        self,
        client: TestClient,
        client_user_token: str,
    ) -> None:
        response = client.post(
            "/admin/name-templates",
            json={
                "entity_type": "sample",
                "template": TEMPLATE,
                "active": False,
                "seq_padding_digits": POSTGRES_INTEGER_MAX,
            },
            headers=_headers(client_user_token),
        )
        assert response.status_code == 403

    def test_create_accepts_cap(
        self,
        client: TestClient,
        admin_token: str,
    ) -> None:
        response = client.post(
            "/admin/name-templates",
            json={
                "entity_type": "project",
                "template": TEMPLATE,
                "active": False,
                "seq_padding_digits": MAX_SEQ_PADDING_DIGITS,
            },
            headers=_headers(admin_token),
        )
        assert response.status_code == 201, response.text[:500]
        assert response.json()["seq_padding_digits"] == MAX_SEQ_PADDING_DIGITS

    def test_update_accepts_cap(
        self,
        client: TestClient,
        db_session: Session,
        test_admin_user,
        admin_token: str,
    ) -> None:
        row = NameTemplate(
            id=uuid4(),
            entity_type="sample",
            template=TEMPLATE,
            active=False,
            seq_padding_digits=4,
            created_by=test_admin_user.id,
            modified_by=test_admin_user.id,
        )
        db_session.add(row)
        db_session.commit()
        response = client.patch(
            f"/admin/name-templates/{row.id}",
            json={"seq_padding_digits": MAX_SEQ_PADDING_DIGITS},
            headers=_headers(admin_token),
        )
        assert response.status_code == 200, response.text[:500]
        db_session.refresh(row)
        assert row.seq_padding_digits == MAX_SEQ_PADDING_DIGITS


class TestPreviewAndGenerationCap:
    def test_signed_in_client_preview_does_not_pad_a_stored_bomb(
        self,
        client: TestClient,
        db_session: Session,
        test_admin_user,
        client_user_token: str,
    ) -> None:
        _replace_active(db_session, test_admin_user, "sample", STORED_BOMB_WIDTH)

        def preview() -> str:
            response = client.get(
                "/admin/name-templates/preview",
                params={"entity_type": "sample"},
                headers=_headers(client_user_token),
            )
            assert response.status_code != 403, response.text[:500]
            if response.status_code != 200:
                raise _PaddingRefused(response.status_code)
            return response.json()["preview"]

        _assert_no_wide_pad(preview)

    def test_preview_second_read_cannot_widen_the_pad(
        self,
        client: TestClient,
        client_user_token: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        changing = _ChangingWidth()
        monkeypatch.setattr(
            "app.core.name_generation.get_active_template",
            lambda db, entity_type: changing,
        )

        def preview() -> str:
            response = client.get(
                "/admin/name-templates/preview",
                params={"entity_type": "sample"},
                headers=_headers(client_user_token),
            )
            assert response.status_code != 403, response.text[:500]
            if response.status_code != 200:
                raise _PaddingRefused(response.status_code)
            return response.json()["preview"]

        _assert_no_wide_pad(preview)

    @pytest.mark.parametrize("entity_type", ENTITY_TYPES)
    def test_generate_name_does_not_pad_a_stored_bomb(
        self,
        db_session: Session,
        test_admin_user,
        entity_type: str,
    ) -> None:
        _replace_active(db_session, test_admin_user, entity_type, STORED_BOMB_WIDTH)
        _assert_no_wide_pad(lambda: generate_name(db_session, entity_type))

    def test_generate_name_second_read_cannot_widen_the_pad(
        self,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Uniqueness retry reads the width again. The second read is the bomb."""
        changing = _ChangingWidth()
        seen = {"calls": 0}

        def collide_once(db: Session, entity_type: str, name: str) -> bool:
            seen["calls"] += 1
            return seen["calls"] > 1

        monkeypatch.setattr(
            "app.core.name_generation.get_active_template",
            lambda db, entity_type: changing,
        )
        monkeypatch.setattr(
            "app.core.name_generation.check_name_uniqueness",
            collide_once,
        )
        _assert_no_wide_pad(lambda: generate_name(db_session, "sample"))
        assert seen["calls"] >= 1

    def test_sample_project_batch_analysis_container_helpers_do_not_pad_a_stored_bomb(
        self,
        db_session: Session,
        test_admin_user,
    ) -> None:
        helpers = (
            ("sample", generate_name_for_sample),
            ("project", generate_name_for_project),
            ("batch", generate_name_for_batch),
            ("analysis", generate_name_for_analysis),
            ("container", generate_name_for_container),
        )
        for entity_type, helper in helpers:
            _replace_active(db_session, test_admin_user, entity_type, STORED_BOMB_WIDTH)
            _assert_no_wide_pad(lambda helper=helper: helper(db_session))

    def test_ten_digit_pad_still_generates(
        self,
        db_session: Session,
        test_admin_user,
    ) -> None:
        _replace_active(db_session, test_admin_user, "sample", MAX_SEQ_PADDING_DIGITS)
        name = generate_name(db_session, "sample")
        seq = name.rsplit("-", 1)[-1]
        assert seq.isdigit()
        assert len(seq) == MAX_SEQ_PADDING_DIGITS

    def test_ten_digit_pad_still_previews_for_a_client(
        self,
        client: TestClient,
        db_session: Session,
        test_admin_user,
        client_user_token: str,
    ) -> None:
        _replace_active(db_session, test_admin_user, "project", MAX_SEQ_PADDING_DIGITS)
        response = client.get(
            "/admin/name-templates/preview",
            params={"entity_type": "project"},
            headers=_headers(client_user_token),
        )
        assert response.status_code == 200, response.text[:500]
        seq = response.json()["preview"].rsplit("-", 1)[-1]
        assert seq.isdigit()
        assert len(seq) == MAX_SEQ_PADDING_DIGITS
