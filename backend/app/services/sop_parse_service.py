"""
SOPParseService — creates and manages SOP parse jobs.

Background task flow:
    1. POST /sop-parse: create job (status=pending), kick off background task
    2. Background task: set status=processing → call the configured AI provider
       (same provider selection and client as the configuring agent; see
       resolve_sop_parse_llm)
    3. On success: set status=complete, store result JSONB
    4. On failure: set status=failed, store error_message
    5. GET /sop-parse/:id: poll status

The extraction prompt produces:
    {
      "template_definition": TemplateDefinition dict,
      "parser_config": ParserConfig dict,
      "worklist_config": WorklistConfig dict
    }

Background tasks use their own sessions (app.database.background_session) to
avoid sharing a session with the HTTP request that spawned them (per design doc
decision); each carries the requesting user's RLS context.
"""
from __future__ import annotations

import json
import uuid
from typing import Optional

import logging

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.services.configuring_agent_crypto import (
    ENV_KEY_NAMES,
    MissingProviderKey,
    resolve_provider_key,
)
from app.services.configuring_agent_llm import BadReply, ProviderError, complete, redact_ids
from app.repositories.flexible_experiment_repository import (
    SopParseJobRepository,
    InstrumentParserRepository,
    RobotWorklistConfigRepository,
)
from models.experiment import ExperimentTemplate
from models.flexible_experiment import SopParseJob, SopParseJobStatus

# Without stored configuring-agent settings, the first provider whose env key is
# set is used, in this order (Anthropic first: it was SOP parse's only provider).
ENV_PROVIDER_ORDER = ("anthropic", "openai", "xai")
DEFAULT_MODELS = {
    "anthropic": "claude-opus-4-5-20251101",
    "openai": "gpt-4.1",
    "xai": "grok-4",
}
NO_KEY_MESSAGE = (
    "No AI provider key is configured for SOP parse. Pick a provider and model under "
    "Configuring agent settings, or set ANTHROPIC_API_KEY, OPENAI_API_KEY, or XAI_API_KEY "
    "on the backend."
)


class NoProviderKey(Exception):
    pass


def resolve_sop_parse_llm(settings) -> tuple[str, str, str]:
    """(provider, model, key) for SOP parse.

    1. Configuring-agent settings with a provider: that provider only, with its
       stored key or its own env var. Never another vendor's key. Model: the
       stored model, else SOP_PARSE_MODEL, else DEFAULT_MODELS[provider].
    2. Else SOP_PARSE_PROVIDER if set, else the first of ENV_PROVIDER_ORDER
       whose env key is set. Model: SOP_PARSE_MODEL, else DEFAULT_MODELS.
    No key: NoProviderKey with a message naming the variables.
    """
    import os

    provider = getattr(settings, "agent_provider", None) if settings is not None else None
    model = getattr(settings, "agent_model", None) if settings is not None else None
    if provider:
        if provider not in ENV_KEY_NAMES:
            raise NoProviderKey(f"Configuring agent provider {provider!r} is not one of anthropic, openai, or xai.")
        try:
            key = resolve_provider_key(provider, settings.key_ciphertext)
        except MissingProviderKey as exc:
            raise NoProviderKey(
                f"No key configured for {provider}. Set it under Configuring agent settings "
                f"or set {exc.env_name} on the backend. SOP parse will not use another provider's key."
            ) from exc
        model = model or (os.getenv("SOP_PARSE_MODEL") or "").strip() or DEFAULT_MODELS[provider]
        return provider, model, key

    wanted = (os.getenv("SOP_PARSE_PROVIDER") or "").strip().lower()
    order = (wanted,) if wanted else ENV_PROVIDER_ORDER
    for name in order:
        if name not in ENV_KEY_NAMES:
            raise NoProviderKey(f"SOP_PARSE_PROVIDER must be one of anthropic, openai, or xai. {NO_KEY_MESSAGE}")
        key = (os.getenv(ENV_KEY_NAMES[name]) or "").strip()
        if key:
            model = (os.getenv("SOP_PARSE_MODEL") or "").strip() or DEFAULT_MODELS[name]
            return name, model, key
    raise NoProviderKey(NO_KEY_MESSAGE)


def _read_agent_settings(db, client_id):
    """The uploader's client's configuring-agent settings, or None when absent
    or hidden by RLS. Another client's settings (and key) are never read."""
    from models.configuring_agent import ConfiguringAgentSettings

    if client_id is None:
        return None
    row = (
        db.query(ConfiguringAgentSettings)
        .filter(ConfiguringAgentSettings.client_id == client_id)
        .first()
    )
    if row is None:
        return None
    return {"agent_provider": row.agent_provider, "agent_model": row.agent_model,
            "key_ciphertext": row.key_ciphertext}


class _Settings:
    def __init__(self, d):
        self.agent_provider = d.get("agent_provider")
        self.agent_model = d.get("agent_model")
        self.key_ciphertext = d.get("key_ciphertext")


# Structured extraction prompt
_EXTRACTION_SYSTEM_PROMPT = """You are a LIMS configuration assistant. You will be given the text content of
a laboratory Standard Operating Procedure (SOP) document and an example instrument
output file. Extract the following information and return it as a single JSON object.

Return ONLY valid JSON with this structure:
{
  "template_definition": {
    "experiment_name": "string",
    "description": "string or null",
    "protocol_steps": ["string", ...],
    "plate_layout": {
      "plate_type": "96 or 384",
      "wells": {
        "A1": {"condition": "sample", "role": "unknown"},
        ...
      }
    },
    "transfer_steps": [
      {
        "step": 1,
        "source_plate": "string or null",
        "source_well": "string or null",
        "dest_plate": "string or null",
        "dest_well": "string or null",
        "volume_ul": number or null,
        "mandatory_review": true
      }
    ],
    "result_columns": [
      {"name": "string", "data_type": "string|float|integer|boolean", "unit": "string or null"}
    ],
    "acceptance_criteria": "string or null",
    "mandatory_review_count": number
  },
  "parser_config": {
    "columns": [
      {"source_col": "string", "field_name": "string", "data_type": "string", "unit": "string or null"}
    ],
    "well_col": "string or null",
    "skip_rows": number
  },
  "worklist_config": {
    "steps": [
      {
        "step": 1,
        "source_plate": "string or null",
        "source_well_col": "string or null",
        "dest_plate": "string or null",
        "dest_well_col": "string or null",
        "volume_col": "string or null",
        "mandatory_review": true
      }
    ]
  }
}

Set mandatory_review=true for ALL fields that affect robot behavior (volumes,
positions, source/destination plates). The mandatory_review_count in template_definition
should be the total count of transfer_steps where mandatory_review=true.
If information is not present in the SOP, use null for optional fields and empty
arrays for lists. Do not invent information that is not in the SOP."""


logger = logging.getLogger(__name__)


class SOPParseService:
    """Creates SOP parse jobs and exposes the background task runner."""

    def __init__(self, db: Session, current_user=None) -> None:
        self.db = db
        self.current_user = current_user
        self.repo = SopParseJobRepository(db)

    def _user_id(self) -> Optional[uuid.UUID]:
        return self.current_user.id if self.current_user else None

    def resolve_llm(self) -> tuple[str, str, str]:
        """(provider, model, key) for the uploader's client, bound at upload and
        handed to the background task. No key: 400 before a job is created."""
        client_id = self.current_user.client_id if self.current_user else None
        settings = _read_agent_settings(self.db, client_id)
        try:
            return resolve_sop_parse_llm(_Settings(settings) if settings else None)
        except NoProviderKey as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=redact_ids(f"Could not read the AI provider key: {exc}"),
            ) from exc

    def create_job(
        self,
        sop_filename: Optional[str],
        instrument_filename: Optional[str],
        template_id: Optional[uuid.UUID] = None,
    ) -> SopParseJob:
        """Create a new pending job. Raises 409 if a pending job exists for the template."""
        if template_id:
            existing = self.repo.get_pending_for_template(template_id)
            if existing:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"A parse job is already pending or processing for this template "
                        f"(job id: {existing.id}). Wait for it to complete before submitting a new one."
                    ),
                )
        job = self.repo.create(
            sop_filename=sop_filename,
            instrument_filename=instrument_filename,
            created_by=self._user_id(),
        )
        self.db.flush()
        self.db.refresh(job)
        self.db.commit()
        return job

    def get_job(self, job_id: uuid.UUID) -> SopParseJob:
        job = self.repo.get_by_id(job_id)
        if not job:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Parse job not found")
        return job

    def apply_job(self, job_id: uuid.UUID) -> dict:
        """
        Apply a completed SOP parse job by creating:
          - ExperimentTemplate (with template_definition from result)
          - InstrumentParser    (with parser_config from result)
          - RobotWorklistConfig (with worklist_config from result, if present)

        Links the job's experiment_template_id FK to the new template.
        Raises 404 if job not found, 409 if already applied, 422 if not complete.

        Returns a dict with {job_id, experiment_template_id, instrument_parser_id,
        robot_worklist_config_id}.
        """
        job = self.get_job(job_id)

        if job.status != SopParseJobStatus.complete:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Job status is '{job.status}' — only complete jobs can be applied.",
            )
        if job.experiment_template_id is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Job has already been applied "
                    f"(experiment_template_id={job.experiment_template_id})."
                ),
            )

        result = job.result or {}
        template_def = result.get("template_definition") or {}
        parser_cfg = result.get("parser_config") or {}
        worklist_cfg = result.get("worklist_config") or {}

        experiment_name = template_def.get("experiment_name") or (
            f"SOP Import — {job.sop_filename or job_id}"
        )
        description = template_def.get("description")
        user_id = self._user_id()

        # Create ExperimentTemplate
        template = ExperimentTemplate(
            name=experiment_name,
            description=description,
            template_definition=template_def,
            created_by=user_id,
            modified_by=user_id,
        )
        self.db.add(template)
        self.db.flush()  # get template.id

        # P1: template-scoped parsers removed. SOP may still extract parser_config
        # for review, but Data parsers are configured separately (analysis × instrument|CRO).
        parser = None
        _ = parser_cfg  # retained in job.result for future data-parser draft

        # Create RobotWorklistConfig (only if worklist steps present)
        worklist_config_id: Optional[uuid.UUID] = None
        steps = worklist_cfg.get("steps") or []
        if steps:
            worklist_repo = RobotWorklistConfigRepository(self.db)
            worklist = worklist_repo.create(
                template_id=template.id,
                name=f"{experiment_name} — worklist",
                description=f"Auto-generated from SOP parse job {job_id}",
                worklist_config=worklist_cfg,
                created_by=user_id,
            )
            self.db.flush()
            worklist_config_id = worklist.id

        # Link job → template
        job.experiment_template_id = template.id
        self.db.flush()
        self.db.commit()
        self.db.refresh(template)

        return {
            "job_id": job.id,
            "experiment_template_id": template.id,
            "instrument_parser_id": None,  # P1: use /v1/data-parsers instead
            "robot_worklist_config_id": worklist_config_id,
        }

    @staticmethod
    def run_extraction_background(
        job_id: uuid.UUID,
        sop_text: str,
        instrument_text: str,
        user_id: Optional[uuid.UUID] = None,
        client_id: Optional[uuid.UUID] = None,
        session_factory=None,
        llm: Optional[tuple[str, str, str]] = None,
    ) -> None:
        """
        Background task: call Claude API, parse result, update job status.

        Uses two short-lived DB sessions to avoid holding a connection open
        during the model call (which can take minutes):
          Session 1: mark job as processing, then release connection.
          [model call — no DB connection held]
          Session 2: write result (complete or failed), then release connection.

        Both sessions carry the requesting user's RLS context (user_id and
        client_id captured at request time), so the task can only see and
        write that client's jobs. No user: fail closed, touch nothing.

        llm is the (provider, model, key) the upload request resolved for its
        client. Without it, only that client's settings are read here.
        """
        from app.database import MissingRlsContext, background_session

        agent_settings = None
        # ── Session 1: mark processing ──────────────────────────────────────
        try:
            with background_session(user_id, client_id, session_factory) as db:
                try:
                    repo = SopParseJobRepository(db)
                    job = repo.get_by_id(job_id)
                    if not job:
                        return
                    repo.mark_processing(job)
                    if llm is None:
                        try:
                            agent_settings = _read_agent_settings(db, client_id)
                        except Exception:  # noqa: BLE001 - unreadable settings: use env keys
                            agent_settings = None
                    db.commit()
                except Exception:
                    db.rollback()
                    return
        except MissingRlsContext:
            logger.error("SOP parse job %s started without a user; not run", job_id)
            return
        except Exception:  # noqa: BLE001 - no DB: nothing to mark; job stays pending
            logger.exception("SOP parse job %s: could not open its session", job_id)
            return

        # ── Model call — no DB connection held ───────────────────────────────
        error_message: Optional[str] = None
        result: Optional[dict] = None

        try:
            provider, model, api_key = llm or resolve_sop_parse_llm(
                _Settings(agent_settings) if agent_settings else None)
        except NoProviderKey as e:
            error_message = str(e)
        except Exception as e:  # noqa: BLE001 - e.g. undecryptable stored key
            error_message = redact_ids(f"Could not read the AI provider key: {e}")
        else:
            user_message = (
                f"SOP content:\n\n{sop_text}\n\n"
                f"Example instrument output:\n\n{instrument_text}"
            )
            try:
                raw_text = (complete(provider, model, api_key,
                                     _EXTRACTION_SYSTEM_PROMPT, user_message) or "").strip()
                # Strip markdown code fences if the model wrapped in ```json
                if raw_text.startswith("```"):
                    raw_text = raw_text.split("\n", 1)[1]
                    raw_text = raw_text.rsplit("```", 1)[0]
                result = json.loads(raw_text)
                if not isinstance(result, dict):
                    raise ValueError("expected a JSON object")
            except BadReply as e:
                error_message = f"The model returned malformed JSON: {e.message}"
            except ProviderError as e:  # message already redacted (#164)
                error_message = f"AI provider error ({provider}): {e.message}"
            except (json.JSONDecodeError, ValueError, KeyError) as e:
                error_message = f"The model returned malformed JSON: {e}"
            except Exception as e:  # noqa: BLE001
                error_message = redact_ids(f"Unexpected error: {e}")

        # ── Session 2: write result ──────────────────────────────────────────
        try:
            with background_session(user_id, client_id, session_factory) as db:
                try:
                    repo = SopParseJobRepository(db)
                    job = repo.get_by_id(job_id)
                    if not job:
                        return
                    if error_message:
                        repo.mark_failed(job, error_message)
                    else:
                        repo.mark_complete(job, result)
                    db.commit()
                except Exception:
                    db.rollback()
        except Exception:  # noqa: BLE001
            logger.exception("SOP parse job %s: could not save its result", job_id)
