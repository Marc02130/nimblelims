"""
Utility functions for generating entity names from configurable templates.

Templates support placeholders:
- {SEQ}: Auto-incrementing sequence per entity type (padded by template.seq_padding_digits)
- {YYYY}: 4-digit year
- {YY}: 2-digit year (e.g. '24' for 2024)
- {MM}: 2-digit month
- {DD}: 2-digit day
- {YYYYMMDD}: Date in YYYYMMDD format
- {CLIENT} / {CLIABV}: Client abbreviation if set, else client name (from linked client); both placeholders are synonyms
- {BATCH}: Batch name (e.g. when generating sample names in batch context)
- {PROJECT}: Project name (e.g. when generating sample names in project context)
"""
from datetime import date, datetime
from typing import Optional, Dict, Any
import re
from sqlalchemy.orm import Session
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from models.name_template import MAX_SEQ_PADDING_DIGITS, NameTemplate
from app.core.lab_time import lab_today
import uuid

# Max length for sequence_key suffix in sequence name (PostgreSQL identifier safe).
SEQ_KEY_MAX_LEN = 50


class SeqPaddingWidthInvalid(ValueError):
    """The active template's {SEQ} padding width is above MAX_SEQ_PADDING_DIGITS."""


def seq_padding_width(template_obj: Any) -> int:
    """Read ``seq_padding_digits`` once and return it, refusing a width above the cap.

    Callers must pad with the returned value, never re-read the attribute.
    """
    width = template_obj.seq_padding_digits or 1
    if width > MAX_SEQ_PADDING_DIGITS:
        raise SeqPaddingWidthInvalid(
            f"seq_padding_digits {width} exceeds the maximum of {MAX_SEQ_PADDING_DIGITS}"
        )
    return max(width, 1)


def _sanitize_sequence_key(key: str) -> Optional[str]:
    """
    Sanitize a string for use as part of a PostgreSQL sequence name.
    Returns alphanumeric + underscore only, truncated to SEQ_KEY_MAX_LEN; or None if empty.
    """
    if not key or not key.strip():
        return None
    # Replace non-alphanumeric with underscore, collapse multiple underscores.
    # ui_schema_ensure_sequence accepts only [a-z0-9_], so the key is lowercase.
    # The visible sample name still uses the project name as written.
    safe = re.sub(r'[^a-zA-Z0-9_]', '_', key.strip())
    safe = re.sub(r'_+', '_', safe).strip('_').lower()
    return safe[:SEQ_KEY_MAX_LEN] if safe else None


def get_active_template(db: Session, entity_type: str) -> Optional[NameTemplate]:
    """Get the active template for an entity type."""
    return db.query(NameTemplate).filter(
        NameTemplate.entity_type == entity_type,
        NameTemplate.active == True
    ).first()


# Entity types that have a name-template sequence (sequence created on first use).
ALLOWED_ENTITY_TYPES_FOR_SEQ = ('sample', 'project', 'batch', 'analysis', 'container')


def _sequence_name(entity_type: str, sequence_key: Optional[str] = None) -> str:
    """Build the PostgreSQL sequence name for entity_type and optional context key."""
    if sequence_key:
        return f'name_template_seq_{entity_type}_{sequence_key}'
    return f'name_template_seq_{entity_type}'


def _ensure_sequence_exists(db: Session, entity_type: str, sequence_key: Optional[str] = None) -> None:
    """
    Create the sequence for entity_type (and optional sequence_key) if it does not exist.
    Sequences are created on first use, not in migrations.
    When sequence_key is set (e.g. project name), the sequence is per-context (e.g. per project for samples).
    """
    if entity_type not in ALLOWED_ENTITY_TYPES_FOR_SEQ:
        return
    safe_key = _sanitize_sequence_key(sequence_key) if sequence_key else None
    sequence_name = _sequence_name(entity_type, safe_key)
    # Sequence name is safe: entity_type from allowed list, safe_key is sanitized alphanumeric + underscore
    # Brief S-UI-5: lims_app has no CREATE on public; use schema_apply SECURITY DEFINER.
    # Run the SECURITY DEFINER call inside a SAVEPOINT: if the function is missing
    # (DB not migrated past 0080) the failed statement would otherwise abort the
    # whole transaction and the CREATE SEQUENCE fallback below could never run.
    try:
        with db.begin_nested():
            db.execute(text("SELECT ui_schema_ensure_sequence(:n)"), {"n": sequence_name})
    except Exception:
        db.execute(text(f"""
            CREATE SEQUENCE IF NOT EXISTS {sequence_name}
            START WITH 1
            INCREMENT BY 1
            NO MINVALUE
            NO MAXVALUE
            CACHE 1
        """))


def get_next_sequence(db: Session, entity_type: str, sequence_key: Optional[str] = None) -> int:
    """
    Get the next sequence number for an entity type, optionally scoped by sequence_key.
    When sequence_key is provided (e.g. resolved "name without {SEQ}" like project name),
    the sequence is per-context so e.g. each project gets its own sample sequence (01, 02, ...).
    Creates the sequence if it does not exist (lazy creation), then uses nextval.
    """
    safe_key = _sanitize_sequence_key(sequence_key) if sequence_key else None
    _ensure_sequence_exists(db, entity_type, safe_key)
    sequence_name = _sequence_name(entity_type, safe_key)
    result = db.execute(text(f"SELECT nextval('{sequence_name}')"))
    return result.scalar()


def check_name_uniqueness(db: Session, entity_type: str, name: str) -> bool:
    """
    Check if a generated name is unique for the entity type.
    
    Args:
        db: Database session
        entity_type: Type of entity (sample, project, batch, analysis, container)
        name: Generated name to check
    
    Returns:
        True if name is unique, False otherwise
    """
    # Map entity types to their model classes and table names
    entity_models = {
        'sample': ('Sample', 'samples'),
        'project': ('Project', 'projects'),
        'batch': ('Batch', 'batches'),
        'analysis': ('Analysis', 'analyses'),
        'container': ('Container', 'containers'),
    }
    
    if entity_type not in entity_models:
        return True  # Unknown entity type, assume unique
    
    table_name = entity_models[entity_type][1]
    # Check if name exists in the table
    result = db.execute(
        text(f"SELECT COUNT(*) FROM {table_name} WHERE name = :name"),
        {'name': name}
    )
    count = result.scalar()
    return count == 0


def template_calendar(db: Session, reference: Optional[date] = None) -> date:
    """Day for ``{YYYY}``, ``{YY}``, ``{MM}``, ``{DD}``, and ``{YYYYMMDD}``.

    An explicit date wins, including the year/month/day on a datetime the
    caller chose. When the caller omits it, the day is today in the lab
    timezone, not the process clock.
    """
    if reference is None:
        return lab_today(db)
    if isinstance(reference, datetime):
        return reference.date()
    return reference


def fill_date_placeholders(template: str, day: date) -> Dict[str, str]:
    """Date-token replacements present in ``template``."""
    replacements: Dict[str, str] = {}
    if '{YYYY}' in template:
        replacements['{YYYY}'] = str(day.year)
    if '{YY}' in template:
        replacements['{YY}'] = str(day.year % 100).zfill(2)
    if '{MM}' in template:
        replacements['{MM}'] = f"{day.month:02d}"
    if '{DD}' in template:
        replacements['{DD}'] = f"{day.day:02d}"
    if '{YYYYMMDD}' in template:
        replacements['{YYYYMMDD}'] = day.strftime('%Y%m%d')
    return replacements


def generate_name(
    db: Session,
    entity_type: str,
    client_name: Optional[str] = None,
    reference_date: Optional[date] = None,
    max_retries: int = 10,
    **kwargs
) -> str:
    """
    Generate a unique name for an entity using the configured template.
    
    Args:
        db: Database session
        entity_type: Type of entity (sample, project, batch, analysis, container)
        client_name: Optional client name/code for {CLIENT} placeholder
        reference_date: Optional date for date placeholders (defaults to the lab's today)
        max_retries: Maximum number of retries if name is not unique
        **kwargs: Additional context for template placeholders
    
    Returns:
        Generated unique name string
    
    Raises:
        ValueError: If no active template found for entity_type
        RuntimeError: If unable to generate unique name after max_retries
        SeqPaddingWidthInvalid: If the active template's {SEQ} padding is above the cap
    """
    template_obj = get_active_template(db, entity_type)
    if not template_obj:
        # Fallback to UUID if no template
        return str(uuid.uuid4())
    
    template = template_obj.template
    seq_padding_digits = seq_padding_width(template_obj) if '{SEQ}' in template else 1
    day = template_calendar(db, reference_date)

    # Retry loop for uniqueness
    for attempt in range(max_retries):
        # Build replacement dictionary (non-SEQ first so we can compute sequence_key from "name without SEQ")
        replacements: Dict[str, str] = fill_date_placeholders(template, day)
        
        # Client placeholder (client_name is typically client.abbreviation or client.name from caller)
        # {CLIENT} and {CLIABV} are synonyms (CLIABV = client abbreviation)
        if '{CLIENT}' in template or '{CLIABV}' in template:
            if client_name:
                client_code = client_name.upper().replace(' ', '').replace('-', '')[:10]
                replacements['{CLIENT}'] = client_code
                replacements['{CLIABV}'] = client_code
            else:
                replacements['{CLIENT}'] = 'UNKNOWN'
                replacements['{CLIABV}'] = 'UNKNOWN'
        
        # Batch placeholder (e.g. sample names in batch context)
        if '{BATCH}' in template:
            batch_name = kwargs.get('batch_name') or kwargs.get('BATCH')
            replacements['{BATCH}'] = (batch_name and str(batch_name).strip()) or 'UNKNOWN'
        
        # Project placeholder (e.g. sample names in project context)
        if '{PROJECT}' in template:
            project_name = kwargs.get('project_name') or kwargs.get('PROJECT')
            replacements['{PROJECT}'] = (project_name and str(project_name).strip()) or 'UNKNOWN'
        
        # Sequence placeholder: scope by "name without SEQ" so e.g. each project gets its own sequence (01, 02, ...)
        if '{SEQ}' in template:
            # Compute sequence_key = resolved template with {SEQ} removed (e.g. "UTC2600001-" for {PROJECT}-{SEQ})
            prefix = template
            for ph, val in replacements.items():
                prefix = prefix.replace(ph, val)
            prefix = prefix.replace('{SEQ}', '').strip()
            sequence_key = _sanitize_sequence_key(prefix) if prefix else None
            seq = get_next_sequence(db, entity_type, sequence_key=sequence_key)
            formatted_seq = str(seq).zfill(seq_padding_digits)
            replacements['{SEQ}'] = formatted_seq
        
        # Apply replacements
        result = template
        for placeholder, value in replacements.items():
            result = result.replace(placeholder, value)
        
        # Apply any additional kwargs replacements
        for key, value in kwargs.items():
            placeholder = f'{{{key.upper()}}}'
            if placeholder in result:
                result = result.replace(placeholder, str(value))
        
        # Check uniqueness
        if check_name_uniqueness(db, entity_type, result):
            return result
        
        # If not unique and we have SEQ, try again with next sequence
        if '{SEQ}' in template:
            continue
    
    # If we exhausted retries, fallback to UUID
    return str(uuid.uuid4())


def generate_name_for_sample(
    db: Session,
    project_id: Optional[str] = None,
    received_date: Optional[datetime] = None,
    batch_id: Optional[str] = None,
    batch_name: Optional[str] = None,
    **kwargs
) -> str:
    """
    Generate a name for a sample, optionally using project's client, project name, and batch name.
    
    Args:
        db: Database session
        project_id: Optional project ID to get client (abbreviation or name) and project name for {PROJECT}
        received_date: Optional received date to use for date placeholders
        batch_id: Optional batch ID to resolve batch name for {BATCH}
        batch_name: Optional batch name for {BATCH} (used if batch_id not provided)
        **kwargs: Additional context for template placeholders
    
    Returns:
        Generated sample name
    """
    client_name = None
    project_name = None
    if project_id:
        from models.project import Project
        project = db.query(Project).filter(Project.id == project_id).first()
        if project:
            if project.client:
                # Prefer client abbreviation (CLIABV) for {CLIENT}, else client name
                client_name = getattr(project.client, 'abbreviation', None) or project.client.name
            project_name = project.name
    if project_name is not None:
        kwargs = {**kwargs, 'project_name': project_name}
    
    # Resolve batch name for {BATCH} if batch_id given
    if batch_id and not batch_name:
        from models.batch import Batch
        batch = db.query(Batch).filter(Batch.id == batch_id).first()
        if batch:
            batch_name = batch.name
    if batch_name is not None:
        kwargs = {**kwargs, 'batch_name': batch_name}
    
    return generate_name(
        db, 
        'sample', 
        client_name=client_name, 
        reference_date=received_date,
        **kwargs
    )


def generate_name_for_project(
    db: Session,
    client_id: Optional[str] = None,
    start_date: Optional[datetime] = None,
    **kwargs
) -> str:
    """
    Generate a name for a project, optionally using client.
    
    Args:
        db: Database session
        client_id: Optional client ID to get client name from
        start_date: Optional start date to use for date placeholders
        **kwargs: Additional context for template placeholders
    
    Returns:
        Generated project name
    """
    client_name = None
    if client_id:
        from models.client import Client
        client = db.query(Client).filter(Client.id == client_id).first()
        if client:
            client_name = getattr(client, 'abbreviation', None) or client.name
    
    return generate_name(
        db, 
        'project', 
        client_name=client_name,
        reference_date=start_date,
        **kwargs
    )


def generate_name_for_batch(
    db: Session,
    start_date: Optional[datetime] = None,
    **kwargs
) -> str:
    """
    Generate a name for a batch.
    
    Args:
        db: Database session
        start_date: Optional start date to use for date placeholders
        **kwargs: Additional context for template placeholders
    
    Returns:
        Generated batch name
    """
    return generate_name(db, 'batch', reference_date=start_date, **kwargs)


def generate_name_for_analysis(
    db: Session,
    **kwargs
) -> str:
    """
    Generate a name for an analysis.
    
    Args:
        db: Database session
        **kwargs: Additional context for template placeholders
    
    Returns:
        Generated analysis name
    """
    return generate_name(db, 'analysis', **kwargs)


def generate_name_for_container(
    db: Session,
    **kwargs
) -> str:
    """
    Generate a name for a container.
    
    Args:
        db: Database session
        **kwargs: Additional context for template placeholders
    
    Returns:
        Generated container name
    """
    return generate_name(db, 'container', **kwargs)

