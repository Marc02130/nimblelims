"""Client reads of instrument parser definitions must be refused.

A signed-in Client (sample read, no config:edit) must not receive parser
configuration, linked analyses, instrument or CRO names, or setup-file
metadata. The same user, connected as lims_app, must not see those rows.
A non-administrator with config:edit must still be able to read the parser
that was requested.

These assertions fail while the read routes accept any signed-in user and
while the row policies on data_parsers, parser_analyses, and
parser_setup_files are always true.

Not covered here: POST /v1/data-parsers/validate-config only echoes the
caller's body. POST /v1/data-parsers/test and the parser write routes already
require config:edit. Run import reads a stored parser only after
experiment:manage, which the Client role does not have.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.core.bootstrap_roles import TEST_APP_PASSWORD
from app.core.lab_time import publish_lab_zone
from app.core.security import get_password_hash
from app.database import get_db
from app.main import app

# Obvious placeholder. Not a credential from any environment.
LOGIN_PASSWORD = "placeholder"

MARKER_A = "optical_density_marker_a"
MARKER_B = "optical_density_marker_b"
INSTRUMENT_NAME = "bench-reader-secret"
CRO_NAME = "cro-export-secret"
SETUP_FILENAME = "method-plate-map.csv"
SETUP_BODY = b"well,od\nA1,1.25\n"


def _config(marker: str) -> str:
    return (
        '{"schema_version":"1","delimiter":",","encoding":"utf-8",'
        '"skip_rows":0,"header_row":0,"columns":[{"source_col":"OD",'
        f'"field_name":"{marker}","data_type":"float"}}]}}'
    )


def _login(http: TestClient, username: str) -> dict:
    response = http.post(
        "/auth/login",
        json={"username": username, "password": LOGIN_PASSWORD},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _grants(conn) -> set:
    rows = conn.execute(
        text(
            """
            SELECT table_name, privilege_type
            FROM information_schema.role_table_grants
            WHERE grantee = 'lims_app' AND table_schema = 'public'
            """
        )
    ).all()
    return {(row[0], row[1]) for row in rows}


def _as_lims_app(app_engine, user_id: str, sql: str, params: dict | None = None):
    with app_engine.connect() as conn:
        who = conn.execute(
            text(
                """
                SELECT current_user, rolsuper, rolbypassrls
                FROM pg_roles WHERE rolname = current_user
                """
            )
        ).one()
        assert tuple(who) == ("lims_app", False, False)
        conn.execute(
            text("SELECT set_config('app.current_user_id', :user_id, true)"),
            {"user_id": user_id},
        )
        return conn.execute(text(sql), params or {}).all()


@pytest.fixture
def parser_world(migrated_engine):
    """Parsers on the migrated database, read through lims_app."""
    url = migrated_engine.url.render_as_string(hide_password=False)
    admin = create_engine(url, poolclass=NullPool)
    tag = uuid.uuid4().hex[:8]
    ids = {
        "client_org": uuid.uuid4(),
        "client_user": uuid.uuid4(),
        "editor": uuid.uuid4(),
        "analysis_a": uuid.uuid4(),
        "analysis_b": uuid.uuid4(),
        "instrument": uuid.uuid4(),
        "cro": uuid.uuid4(),
        "parser_a": uuid.uuid4(),
        "parser_b": uuid.uuid4(),
        "setup": uuid.uuid4(),
    }
    password_hash = get_password_hash(LOGIN_PASSWORD)
    extra_grants: set = set()
    with admin.begin() as conn:
        before = _grants(conn)
        conn.execute(
            text(
                "GRANT SELECT, INSERT, UPDATE, DELETE "
                "ON ALL TABLES IN SCHEMA public TO lims_app"
            )
        )
        extra_grants = _grants(conn) - before
        conn.execute(
            text(
                "UPDATE lab_settings SET timezone = 'UTC' "
                "WHERE id = 'b1a16ae0-0000-4000-8000-000000000001'"
            )
        )
        client_role = conn.execute(
            text("SELECT id FROM roles WHERE name = 'Client'")
        ).scalar_one()
        editor_role = conn.execute(
            text("SELECT id FROM roles WHERE name = 'Configuration Editor'")
        ).scalar_one()
        client_perms = {
            row[0]
            for row in conn.execute(
                text(
                    """
                    SELECT p.name
                    FROM permissions p
                    JOIN role_permissions rp ON rp.permission_id = p.id
                    WHERE rp.role_id = :role_id
                    """
                ),
                {"role_id": client_role},
            ).all()
        }
        editor_perms = {
            row[0]
            for row in conn.execute(
                text(
                    """
                    SELECT p.name
                    FROM permissions p
                    JOIN role_permissions rp ON rp.permission_id = p.id
                    WHERE rp.role_id = :role_id
                    """
                ),
                {"role_id": editor_role},
            ).all()
        }
        assert "config:edit" not in client_perms
        assert "sample:read" in client_perms
        assert "config:edit" in editor_perms
        assert "Administrator" != conn.execute(
            text("SELECT name FROM roles WHERE id = :role_id"),
            {"role_id": editor_role},
        ).scalar_one()
        type_id = conn.execute(
            text("SELECT id FROM list_entries WHERE name = 'Plate reader' LIMIT 1")
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO clients (id, name, active, billing_info) "
                "VALUES (:id, :name, true, '{}')"
            ),
            {"id": ids["client_org"], "name": f"Portal {tag}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO users (
                    id, name, username, email, password_hash, role_id, client_id,
                    active, must_change_password
                ) VALUES
                (
                    :client_id, :client_name, :client_username, :client_email,
                    :password_hash, :client_role, :org, true, false
                ),
                (
                    :editor_id, :editor_name, :editor_username, :editor_email,
                    :password_hash, :editor_role, :org, true, false
                )
                """
            ),
            {
                "client_id": ids["client_user"],
                "client_name": f"Portal reader {tag}",
                "client_username": f"portal_{tag}",
                "client_email": f"portal_{tag}@example.com",
                "editor_id": ids["editor"],
                "editor_name": f"Config editor {tag}",
                "editor_username": f"editor_{tag}",
                "editor_email": f"editor_{tag}@example.com",
                "password_hash": password_hash,
                "client_role": client_role,
                "editor_role": editor_role,
                "org": ids["client_org"],
            },
        )
        for key, label in (
            ("analysis_a", f"Assay A {tag}"),
            ("analysis_b", f"Assay B {tag}"),
        ):
            conn.execute(
                text(
                    "INSERT INTO analyses (id, name, active, created_by, modified_by) "
                    "VALUES (:id, :name, true, :user_id, :user_id)"
                ),
                {"id": ids[key], "name": label, "user_id": ids["editor"]},
            )
        conn.execute(
            text(
                "INSERT INTO instruments ("
                "id, name, instrument_type_id, status, active, "
                "maintenance_tracked, created_by, modified_by"
                ") VALUES ("
                ":id, :name, :type_id, 'in_service', true, false, :user_id, :user_id"
                ")"
            ),
            {
                "id": ids["instrument"],
                "name": f"{INSTRUMENT_NAME}-{tag}",
                "type_id": type_id,
                "user_id": ids["editor"],
            },
        )
        conn.execute(
            text(
                "INSERT INTO cro_sources (id, name, active, created_by, modified_by) "
                "VALUES (:id, :name, true, :user_id, :user_id)"
            ),
            {
                "id": ids["cro"],
                "name": f"{CRO_NAME}-{tag}",
                "user_id": ids["editor"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO data_parsers (
                    id, name, parser_config, instrument_id, version_group_id,
                    version, active, created_by, modified_by
                ) VALUES (
                    :id, :name, CAST(:config AS jsonb), :instrument_id, :id,
                    1, true, :user_id, :user_id
                )
                """
            ),
            {
                "id": ids["parser_a"],
                "name": f"Parser A {tag}",
                "config": _config(MARKER_A),
                "instrument_id": ids["instrument"],
                "user_id": ids["editor"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO data_parsers (
                    id, name, parser_config, cro_source_id, version_group_id,
                    version, active, created_by, modified_by
                ) VALUES (
                    :id, :name, CAST(:config AS jsonb), :cro_id, :id,
                    1, false, :user_id, :user_id
                )
                """
            ),
            {
                "id": ids["parser_b"],
                "name": f"Parser B {tag}",
                "config": _config(MARKER_B),
                "cro_id": ids["cro"],
                "user_id": ids["editor"],
            },
        )
        conn.execute(
            text(
                "INSERT INTO parser_analyses (parser_id, analysis_id, is_default) "
                "VALUES (:parser_a, :analysis_a, true), (:parser_b, :analysis_b, true)"
            ),
            {
                "parser_a": ids["parser_a"],
                "analysis_a": ids["analysis_a"],
                "parser_b": ids["parser_b"],
                "analysis_b": ids["analysis_b"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO parser_setup_files (
                    id, parser_id, role, filename, content_type, size_bytes, content,
                    created_by
                ) VALUES (
                    :id, :parser_id, 'example', :filename, 'text/csv', :size, :content,
                    :user_id
                )
                """
            ),
            {
                "id": ids["setup"],
                "parser_id": ids["parser_a"],
                "filename": f"{tag}-{SETUP_FILENAME}",
                "size": len(SETUP_BODY),
                "content": SETUP_BODY,
                "user_id": ids["editor"],
            },
        )

    app_engine = create_engine(
        migrated_engine.url.set(
            username="lims_app", password=TEST_APP_PASSWORD
        ).render_as_string(hide_password=False),
        poolclass=NullPool,
    )
    app_session = sessionmaker(bind=app_engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = app_session()
        try:
            who = db.execute(
                text(
                    """
                    SELECT current_user, rolsuper, rolbypassrls
                    FROM pg_roles WHERE rolname = current_user
                    """
                )
            ).one()
            assert tuple(who) == ("lims_app", False, False)
            publish_lab_zone(db)
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    world = {
        "ids": ids,
        "tag": tag,
        "client_username": f"portal_{tag}",
        "editor_username": f"editor_{tag}",
        "app_engine": app_engine,
    }
    try:
        with TestClient(app) as http:
            world["http"] = http
            yield world
    finally:
        app.dependency_overrides.pop(get_db, None)
        app_engine.dispose()
        with admin.begin() as conn:
            conn.execute(
                text("DELETE FROM login_throttle WHERE username_normalized LIKE :name"),
                {"name": f"%{tag}%"},
            )
            conn.execute(
                text("DELETE FROM parser_setup_files WHERE id = :setup"),
                {"setup": ids["setup"]},
            )
            conn.execute(
                text("DELETE FROM parser_analyses WHERE parser_id IN (:parser_a, :parser_b)"),
                {"parser_a": ids["parser_a"], "parser_b": ids["parser_b"]},
            )
            conn.execute(
                text("DELETE FROM data_parsers WHERE id IN (:parser_a, :parser_b)"),
                {"parser_a": ids["parser_a"], "parser_b": ids["parser_b"]},
            )
            conn.execute(
                text("DELETE FROM instruments WHERE id = :instrument"),
                {"instrument": ids["instrument"]},
            )
            conn.execute(
                text("DELETE FROM cro_sources WHERE id = :cro"),
                {"cro": ids["cro"]},
            )
            conn.execute(
                text("DELETE FROM analyses WHERE id IN (:analysis_a, :analysis_b)"),
                {"analysis_a": ids["analysis_a"], "analysis_b": ids["analysis_b"]},
            )
            conn.execute(
                text("DELETE FROM users WHERE id IN (:client_user, :editor)"),
                {"client_user": ids["client_user"], "editor": ids["editor"]},
            )
            conn.execute(
                text("DELETE FROM clients WHERE id = :client_org"),
                {"client_org": ids["client_org"]},
            )
            for table_name, privilege in sorted(extra_grants):
                conn.execute(
                    text(f"REVOKE {privilege} ON TABLE {table_name} FROM lims_app")
                )
        admin.dispose()


def test_anonymous_parser_read_is_unauthorized(parser_world):
    http = parser_world["http"]
    parser_id = parser_world["ids"]["parser_a"]
    listing = http.get("/v1/data-parsers")
    detail = http.get(f"/v1/data-parsers/{parser_id}")
    files = http.get(f"/v1/data-parsers/{parser_id}/setup-files")
    assert listing.status_code == 401
    assert detail.status_code == 401
    assert files.status_code == 401
    assert MARKER_A not in listing.text


def test_client_cannot_create_parser(parser_world):
    http = parser_world["http"]
    headers = _login(http, parser_world["client_username"])
    response = http.post(
        "/v1/data-parsers",
        headers=headers,
        json={
            "name": f"smuggled-{parser_world['tag']}",
            "instrument_id": str(parser_world["ids"]["instrument"]),
            "parser_config": {
                "schema_version": "1",
                "columns": [
                    {
                        "source_col": "OD",
                        "field_name": "smuggled",
                        "data_type": "float",
                    }
                ],
            },
            "analyses": [
                {
                    "analysis_id": str(parser_world["ids"]["analysis_a"]),
                    "is_default": True,
                }
            ],
        },
    )
    assert response.status_code == 403, response.text


def test_client_http_cannot_read_parser_definitions(parser_world):
    http = parser_world["http"]
    headers = _login(http, parser_world["client_username"])
    parser_a = parser_world["ids"]["parser_a"]
    parser_b = parser_world["ids"]["parser_b"]
    analysis_a = parser_world["ids"]["analysis_a"]

    responses = {
        "list": http.get("/v1/data-parsers", headers=headers),
        "list_inactive": http.get(
            "/v1/data-parsers",
            headers=headers,
            params={"active_only": False},
        ),
        "list_by_analysis": http.get(
            "/v1/data-parsers",
            headers=headers,
            params={"analysis_id": str(analysis_a)},
        ),
        "detail_active": http.get(f"/v1/data-parsers/{parser_a}", headers=headers),
        "detail_inactive": http.get(f"/v1/data-parsers/{parser_b}", headers=headers),
        "setup_files": http.get(
            f"/v1/data-parsers/{parser_a}/setup-files", headers=headers
        ),
    }
    tag = parser_world["tag"]
    sensitive = (
        MARKER_A,
        MARKER_B,
        f"{tag}-{SETUP_FILENAME}",
        str(analysis_a),
        str(parser_world["ids"]["analysis_b"]),
    )
    leaked = {}
    for name, response in responses.items():
        if response.status_code != 403 or any(item in response.text for item in sensitive):
            leaked[name] = {"status": response.status_code, "body": response.text}
    assert leaked == {}


def test_config_editor_http_reads_the_requested_parser(parser_world):
    http = parser_world["http"]
    headers = _login(http, parser_world["editor_username"])
    ids = parser_world["ids"]
    tag = parser_world["tag"]

    listing = http.get("/v1/data-parsers", headers=headers)
    assert listing.status_code == 200, listing.text
    listed = {row["id"]: row for row in listing.json()}
    assert str(ids["parser_a"]) in listed
    assert str(ids["parser_b"]) not in listed
    visible = listed[str(ids["parser_a"])]
    assert visible["parser_config"]["columns"][0]["field_name"] == MARKER_A
    assert visible["instrument_name"] == f"{INSTRUMENT_NAME}-{tag}"
    assert str(ids["analysis_a"]) in [str(item) for item in visible["analysis_ids"]]
    assert MARKER_B not in listing.text

    including_inactive = http.get(
        "/v1/data-parsers", headers=headers, params={"active_only": False}
    )
    assert including_inactive.status_code == 200, including_inactive.text
    inactive_ids = {row["id"] for row in including_inactive.json()}
    assert str(ids["parser_a"]) in inactive_ids
    assert str(ids["parser_b"]) in inactive_ids

    detail_a = http.get(f"/v1/data-parsers/{ids['parser_a']}", headers=headers)
    assert detail_a.status_code == 200, detail_a.text
    body_a = detail_a.json()
    assert body_a["id"] == str(ids["parser_a"])
    assert body_a["parser_config"]["columns"][0]["field_name"] == MARKER_A
    assert MARKER_B not in detail_a.text

    detail_b = http.get(f"/v1/data-parsers/{ids['parser_b']}", headers=headers)
    assert detail_b.status_code == 200, detail_b.text
    body_b = detail_b.json()
    assert body_b["id"] == str(ids["parser_b"])
    assert body_b["parser_config"]["columns"][0]["field_name"] == MARKER_B
    assert body_b["cro_source_name"] == f"{CRO_NAME}-{tag}"
    assert MARKER_A not in detail_b.text

    files = http.get(
        f"/v1/data-parsers/{ids['parser_a']}/setup-files", headers=headers
    )
    assert files.status_code == 200, files.text
    assert files.json()[0]["filename"] == f"{tag}-{SETUP_FILENAME}"
    assert files.json()[0]["parser_id"] == str(ids["parser_a"])


def test_lims_app_client_select_hides_parser_rows(parser_world):
    ids = parser_world["ids"]
    user_id = str(ids["client_user"])
    params = {"parser_a": ids["parser_a"], "parser_b": ids["parser_b"]}
    parsers = _as_lims_app(
        parser_world["app_engine"],
        user_id,
        """
        SELECT parser_config::text
        FROM data_parsers
        WHERE id IN (CAST(:parser_a AS uuid), CAST(:parser_b AS uuid))
        """,
        params,
    )
    links = _as_lims_app(
        parser_world["app_engine"],
        user_id,
        """
        SELECT analysis_id::text
        FROM parser_analyses
        WHERE parser_id IN (CAST(:parser_a AS uuid), CAST(:parser_b AS uuid))
        """,
        params,
    )
    files = _as_lims_app(
        parser_world["app_engine"],
        user_id,
        """
        SELECT filename, convert_from(content, 'UTF8')
        FROM parser_setup_files
        WHERE parser_id = CAST(:parser_a AS uuid)
        """,
        params,
    )
    assert {"parsers": parsers, "links": links, "files": files} == {
        "parsers": [],
        "links": [],
        "files": [],
    }


def test_lims_app_config_editor_select_returns_parser_rows(parser_world):
    ids = parser_world["ids"]
    user_id = str(ids["editor"])
    params = {"parser_a": ids["parser_a"], "parser_b": ids["parser_b"]}
    parsers = _as_lims_app(
        parser_world["app_engine"],
        user_id,
        """
        SELECT id::text, parser_config::text
        FROM data_parsers
        WHERE id IN (CAST(:parser_a AS uuid), CAST(:parser_b AS uuid))
        ORDER BY name
        """,
        params,
    )
    links = _as_lims_app(
        parser_world["app_engine"],
        user_id,
        """
        SELECT parser_id::text, analysis_id::text
        FROM parser_analyses
        WHERE parser_id IN (CAST(:parser_a AS uuid), CAST(:parser_b AS uuid))
        """,
        params,
    )
    files = _as_lims_app(
        parser_world["app_engine"],
        user_id,
        """
        SELECT parser_id::text, filename, convert_from(content, 'UTF8')
        FROM parser_setup_files
        WHERE parser_id = CAST(:parser_a AS uuid)
        """,
        params,
    )
    assert len(parsers) == 2
    configs = {row[0]: row[1] for row in parsers}
    assert MARKER_A in configs[str(ids["parser_a"])]
    assert MARKER_B in configs[str(ids["parser_b"])]
    assert {row[0] for row in links} == {str(ids["parser_a"]), str(ids["parser_b"])}
    assert files[0][0] == str(ids["parser_a"])
    assert files[0][1] == f"{parser_world['tag']}-{SETUP_FILENAME}"
    assert files[0][2] == SETUP_BODY.decode("utf-8")
