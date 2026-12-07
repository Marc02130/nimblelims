"""
FastAPI application for NimbleLims
"""
from contextlib import asynccontextmanager

from sqlalchemy.exc import IntegrityError, OperationalError
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import validate_security_config
from app.core.lab_time import (
    LAB_TIMEZONE_INVALID,
    LAB_TIMEZONE_UNSET,
    LabTimezoneInvalid,
    LabTimezoneUnset,
    require_lab_timezone_on_startup,
)
from app.services.calculation_runtime import note_calculation_runtime_on_startup
from app.routers import auth, samples, tests, containers, batches, results, aliquots, lists, projects, analyses, analytes, units, users, roles, permissions, clients, test_batteries, client_projects, custom_attributes, help, admin, sequences, workflows, experiments, lims_runs, sop_parse, lims_run_checklists, dose_response, field_definitions, eln_processes, eln_process_definitions, entries, sample_journey, instrument_catalog, instrument_ops, data_parsers, asked_for, work_orders, sample_type_transitions, ui_schema, config_schema, configuring_agent, reagents, lab_settings, result_entries, calculation_config
import logging

# S3: refuse missing/default JWT secret unless explicit local insecure flags.
# The lab zone is checked in the lifespan, after Alembic, so importing this
# module does not need lab_settings to exist yet.
validate_security_config()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
    ]
)
logger = logging.getLogger(__name__)
logger.info("=== FASTAPI APPLICATION STARTING ===")

# Database schema is managed by Alembic migrations ONLY
# Run migrations: docker exec lims-backend python run_migrations.py


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    # start.sh migrates, then uvicorn loads this app. The check runs here,
    # not at import, so the table can be created first.
    require_lab_timezone_on_startup()
    # CALC-REQ-4 / 4a. A mismatch is logged. The process stays up so
    # dose-response POST /fit is unchanged. Calculation calls re-check.
    note_calculation_runtime_on_startup()
    yield


app = FastAPI(
    title="NimbleLIMS API",
    description="NimbleLIMS API",
    version="1.0.0",
    redirect_slashes=False,  # Don't redirect URLs with/without trailing slashes
    lifespan=_lifespan,
)

# Request logging middleware (S4: never log bodies — passwords / PII)
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
import sys

class LoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Method + path only; do not read body or Authorization
        print(f"=== REQUEST: {request.method} {request.url.path} ===", file=sys.stderr, flush=True)
        logger.info("REQUEST %s %s", request.method, request.url.path)
        response = await call_next(request)
        print(f"=== RESPONSE: {response.status_code} ===", file=sys.stderr, flush=True)
        logger.info("RESPONSE %s %s -> %s", request.method, request.url.path, response.status_code)
        return response

app.add_middleware(LoggingMiddleware)

# Body size cap. Added after LoggingMiddleware so it runs outside every
# layer that reads the body; CORS stays outside it so a 413 keeps CORS headers.
from app.core.request_limits import RequestBodyLimitMiddleware

app.add_middleware(RequestBodyLimitMiddleware)

# CORS middleware (credentials required for P4 cookie AuthN)
from app.core.config import CORS_ORIGINS

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
logger.info("Registering routers...")
app.include_router(auth.router, prefix="/auth", tags=["authentication"])
app.include_router(samples.router, prefix="/samples", tags=["samples"])
app.include_router(tests.router, prefix="/tests", tags=["tests"])
app.include_router(containers.router, prefix="/containers", tags=["containers"])
app.include_router(batches.router, prefix="/batches", tags=["batches"])
app.include_router(results.router, prefix="/results", tags=["results"])
app.include_router(aliquots.router, prefix="/aliquots", tags=["aliquots"])
app.include_router(lists.router, prefix="/lists", tags=["lists"])
app.include_router(projects.router, prefix="/projects", tags=["projects"])
app.include_router(analyses.router, prefix="/analyses", tags=["analyses"])
app.include_router(analytes.router, prefix="/analytes", tags=["analytes"])
app.include_router(units.router, prefix="/units", tags=["units"])
app.include_router(instrument_catalog.instrument_types_router, prefix="/v1")
app.include_router(instrument_catalog.instruments_router, prefix="/v1")
app.include_router(instrument_catalog.cro_sources_router, prefix="/v1")
app.include_router(instrument_ops.schedules_router, prefix="/v1")
app.include_router(instrument_ops.events_router, prefix="/v1")
app.include_router(instrument_ops.downtime_router, prefix="/v1")
app.include_router(instrument_ops.uses_router, prefix="/v1")
app.include_router(instrument_ops.experiment_instruments_router, prefix="/v1")
app.include_router(reagents.vendors_router, prefix="/v1")
app.include_router(reagents.reagents_router, prefix="/v1")
app.include_router(reagents.reagent_vendors_router, prefix="/v1")
app.include_router(reagents.reagent_lots_router, prefix="/v1")
app.include_router(reagents.reagent_uses_router, prefix="/v1")
app.include_router(reagents.experiment_reagents_router, prefix="/v1")
app.include_router(data_parsers.router, prefix="/v1")
app.include_router(users.router, prefix="/users", tags=["users"])
app.include_router(roles.router, prefix="/roles", tags=["roles"])
app.include_router(permissions.router, prefix="/permissions", tags=["permissions"])
app.include_router(clients.router, prefix="/clients", tags=["clients"])
app.include_router(test_batteries.router, prefix="/test-batteries", tags=["test-batteries"])
app.include_router(client_projects.router, prefix="/client-projects", tags=["client-projects"])
app.include_router(custom_attributes.router, tags=["custom-attributes"])
app.include_router(field_definitions.router, tags=["field-definitions"])
app.include_router(help.router, prefix="/help", tags=["help"])
app.include_router(admin.router, tags=["admin"])
app.include_router(config_schema.router)
app.include_router(workflows.workflow_templates_router, prefix="/admin")
app.include_router(workflows.workflows_router, prefix="/workflows")
app.include_router(sequences.router, tags=["admin"])
# Nginx proxies /api/* to backend with /api stripped, so use /v1 to match /api/v1/experiments -> /v1/experiments
app.include_router(experiments.experiment_templates_router, prefix="/v1")
app.include_router(experiments.experiments_router, prefix="/v1")
app.include_router(lims_runs.router, prefix="/v1")
app.include_router(sop_parse.router, prefix="/v1")
app.include_router(lims_run_checklists.router, prefix="/v1")
app.include_router(eln_processes.router, prefix="/v1")
app.include_router(asked_for.router, prefix="/v1")
app.include_router(work_orders.routing_map_router, prefix="/v1")
app.include_router(work_orders.work_orders_router, prefix="/v1")
app.include_router(work_orders.step_types_router, prefix="/v1")
app.include_router(eln_process_definitions.router, prefix="/v1")
app.include_router(entries.router, prefix="/v1")
app.include_router(sample_type_transitions.router, prefix="/v1")
app.include_router(ui_schema.router, prefix="/v1")
app.include_router(configuring_agent.router, prefix="/v1")
app.include_router(lab_settings.router)
app.include_router(sample_journey.router, prefix="/v1")
app.include_router(dose_response.router, prefix="/v1")
app.include_router(result_entries.router, prefix="/v1")
app.include_router(calculation_config.router)
logger.info("All routers registered")

@app.get("/")
async def root():
    print("ROOT ENDPOINT HIT", file=sys.stderr, flush=True)
    return {"message": "NimbleLims API"}

@app.exception_handler(LabTimezoneInvalid)
async def _lab_timezone_invalid(_request: Request, exc: LabTimezoneInvalid):
    """A saved zone that went bad while the API is up. PATCH can still repair it."""
    from fastapi.responses import JSONResponse

    return JSONResponse(
        status_code=503,
        content={"detail": {"code": LAB_TIMEZONE_INVALID, "message": str(exc)}},
    )


@app.exception_handler(LabTimezoneUnset)
async def _lab_timezone_unset(_request: Request, exc: LabTimezoneUnset):
    """No saved zone. Login and PATCH /v1/lab-settings still run."""
    from fastapi.responses import JSONResponse

    return JSONResponse(
        status_code=503,
        content={"detail": {"code": LAB_TIMEZONE_UNSET, "message": str(exc)}},
    )


@app.exception_handler(IntegrityError)
async def _unique_violation_is_409(request: Request, exc: IntegrityError):
    """Fallback: any unhandled unique violation is a 409, never a 500."""
    from fastapi.responses import JSONResponse
    from app.core.db_errors import unique_conflict

    error = unique_conflict(exc)
    return JSONResponse(status_code=error.status_code, content={"detail": error.detail})


@app.exception_handler(OperationalError)
async def _lock_timeout_is_409(request: Request, exc: OperationalError):
    """A lock wait that hit lock_timeout is a 409 the caller can retry, never a 500.

    Waits on a lims_runs row are ``run_busy``; any other row is ``row_busy``.
    Other operational errors (connection lost, a slow query cut off by
    statement_timeout) are not a busy row and stay a 500.
    """
    from fastapi.responses import JSONResponse
    from app.core.db_errors import is_lock_timeout

    if not is_lock_timeout(exc):
        raise exc
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    where = f"{getattr(diag, 'context', '') or ''} {getattr(diag, 'message_primary', '') or ''}"
    if '"lims_runs"' in where:
        code, message = "run_busy", "Another change to this run is in progress. Wait for it to finish, then try again."
    else:
        code, message = "row_busy", "Another change to this record is in progress. Wait for it to finish, then try again."
    return JSONResponse(status_code=409, content={"detail": {"code": code, "message": message}})


@app.get("/health")
async def health_check():
    import sys
    print("=" * 50, file=sys.stderr, flush=True)
    print("HEALTH CHECK ENDPOINT CALLED", file=sys.stderr, flush=True)
    print("=" * 50, file=sys.stderr, flush=True)
    return {"status": "healthy"}

@app.get("/test-log")
async def test_log():
    import sys
    import os
    sys.stderr.write("=" * 50 + "\n")
    sys.stderr.write("TEST LOG ENDPOINT CALLED - IF YOU SEE THIS, LOGGING WORKS\n")
    sys.stderr.write("=" * 50 + "\n")
    sys.stderr.flush()
    # Also write to a file to be absolutely sure
    with open("/tmp/backend-test.log", "a") as f:
        f.write("TEST ENDPOINT CALLED\n")
        f.flush()
    return {"message": "Check docker logs - you should see the message above"}

@app.post("/test-login")
async def test_login_endpoint():
    import sys
    sys.stderr.write("=" * 50 + "\n")
    sys.stderr.write("TEST LOGIN ENDPOINT HIT\n")
    sys.stderr.write("=" * 50 + "\n")
    sys.stderr.flush()
    return {"test": "login endpoint works"}
