"""
Admin router for name templates management
"""
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from sqlalchemy import and_
from app.database import get_db
from models.name_template import NameTemplate
from models.user import User, Role
from app.schemas.name_template import (
    NameTemplateResponse,
    NameTemplateCreate,
    NameTemplateUpdate,
    NameTemplateListResponse,
)
from app.schemas._instants import APIModel as BaseModel
from app.core.security import get_current_user
from app.core.rbac import require_config_edit
from app.core.patch_fields import explicit_updates
from app.core.lab_time import LabTimezoneInvalid
from app.core.name_generation import (
    SeqPaddingWidthInvalid,
    fill_date_placeholders,
    seq_padding_width,
    template_calendar,
)
from uuid import UUID
from datetime import datetime

router = APIRouter(prefix="/admin/name-templates", tags=["name-templates"])


def is_administrator(user: User, db: Session) -> bool:
    """Helper function to check if user is an administrator"""
    try:
        if hasattr(user, 'role') and user.role is not None:
            return user.role.name == "Administrator"
    except (AttributeError, Exception):
        pass
    
    # If role is not loaded, query it
    role = db.query(Role).filter(Role.id == user.role_id).first()
    return role.name == "Administrator" if role else False


@router.get("", response_model=NameTemplateListResponse)
def get_name_templates(
    entity_type: Optional[str] = Query(None, description="Filter by entity type"),
    active: Optional[bool] = Query(None, description="Filter by active status"),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(10, ge=1, le=100, description="Page size"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get name templates with filtering and pagination.
    Requires config:edit permission for full access, others can view active templates.
    """
    query = db.query(NameTemplate)
    
    # Apply filters
    if entity_type:
        query = query.filter(NameTemplate.entity_type == entity_type.lower())
    
    if active is not None:
        query = query.filter(NameTemplate.active == active)
    else:
        # By default, show active templates to non-admins
        if not is_administrator(current_user, db):
            query = query.filter(NameTemplate.active == True)
    
    # Get total count
    total = query.count()
    
    # Apply pagination
    offset = (page - 1) * size
    templates = query.order_by(
        NameTemplate.entity_type,
        NameTemplate.created_at.desc()
    ).offset(offset).limit(size).all()
    
    # Calculate pages
    pages = (total + size - 1) // size
    
    return NameTemplateListResponse(
        templates=[NameTemplateResponse.model_validate(t) for t in templates],
        total=total,
        page=page,
        size=size,
        pages=pages
    )


@router.post("", response_model=NameTemplateResponse, status_code=status.HTTP_201_CREATED)
def create_name_template(
    template_data: NameTemplateCreate,
    current_user: User = Depends(require_config_edit),
    db: Session = Depends(get_db)
):
    """
    Create a new name template.
    Requires config:edit permission.
    """
    # Check if there's already an active template for this entity_type
    if template_data.active:
        existing_active = db.query(NameTemplate).filter(
            and_(
                NameTemplate.entity_type == template_data.entity_type,
                NameTemplate.active == True
            )
        ).first()
        
        if existing_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"An active template already exists for entity type '{template_data.entity_type}'. Deactivate it first or update the existing template."
            )
    
    new_template = NameTemplate(
        entity_type=template_data.entity_type,
        template=template_data.template,
        description=template_data.description,
        active=template_data.active,
        seq_padding_digits=template_data.seq_padding_digits,
        created_by=current_user.id,
        modified_by=current_user.id,
    )
    
    db.add(new_template)
    db.commit()
    db.refresh(new_template)
    
    return NameTemplateResponse.model_validate(new_template)


class NamePreviewResponse(BaseModel):
    """Response schema for name preview"""
    preview: str


@router.get("/preview", response_model=NamePreviewResponse)
def preview_generated_name(
    entity_type: str = Query(..., description="Entity type (sample, project, batch, analysis, container)"),
    client_id: Optional[str] = Query(None, description="Client ID for {CLIENT} placeholder (uses abbreviation if set)"),
    reference_date: Optional[str] = Query(None, description="Reference date in YYYY-MM-DD format for date placeholders"),
    batch_name: Optional[str] = Query(None, description="Batch name for {BATCH} placeholder"),
    project_name: Optional[str] = Query(None, description="Project name for {PROJECT} placeholder"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Preview a generated name without consuming a sequence number.
    This endpoint generates a preview of what the name would look like,
    but does not actually increment the sequence.
    """
    try:
        # Validate entity_type
        allowed_types = ['sample', 'project', 'batch', 'analysis', 'container']
        entity_type_lower = entity_type.lower() if entity_type else ''
        if not entity_type or entity_type_lower not in allowed_types:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"entity_type must be one of: {', '.join(allowed_types)}"
            )
        
        # Parse client_id if provided (handle empty strings)
        parsed_client_id = None
        if client_id and client_id.strip():
            try:
                parsed_client_id = UUID(client_id.strip())
            except (ValueError, TypeError):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="client_id must be a valid UUID"
                )
        
        # Parse reference_date if provided (handle empty strings)
        ref_date = None
        if reference_date and reference_date.strip():
            try:
                ref_date = datetime.strptime(reference_date.strip(), '%Y-%m-%d')
            except ValueError:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="reference_date must be in YYYY-MM-DD format"
                )
        
        # Get client abbreviation or name if client_id provided
        client_name = None
        if parsed_client_id:
            from models.client import Client
            client = db.query(Client).filter(Client.id == parsed_client_id).first()
            if not client:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Client not found"
                )
            client_name = getattr(client, 'abbreviation', None) or client.name
        
        # Generate preview (this will use the current sequence value but not increment it)
        # We'll use a special preview mode that doesn't consume sequences
        from app.core.name_generation import get_active_template
        template_obj = get_active_template(db, entity_type_lower)
        
        if not template_obj:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No active template found for entity type '{entity_type}'"
            )
        
        template = template_obj.template
        padding = 1
        if '{SEQ}' in template:
            try:
                padding = seq_padding_width(template_obj)
            except SeqPaddingWidthInvalid as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Active template for entity type '{entity_type_lower}' is invalid: {exc}. Update the template.",
                )
        day = template_calendar(db, ref_date)

        # Build replacement dictionary (without consuming sequence)
        replacements = fill_date_placeholders(template, day)
        # Sequence placeholder - use next value for preview, pad with template.seq_padding_digits
        if '{SEQ}' in template:
            from sqlalchemy import text
            sequence_name = f'name_template_seq_{entity_type_lower}'
            try:
                result = db.execute(text("""
                    SELECT last_value 
                    FROM pg_sequences 
                    WHERE schemaname = 'public' AND sequencename = :seq_name
                """), {'seq_name': sequence_name})
                row = result.first()
                if row:
                    seq = row[0] + 1
                else:
                    seq = 1
            except Exception:
                seq = 1
            replacements['{SEQ}'] = str(seq).zfill(padding)
        
        # Client placeholder (abbreviation or name); {CLIENT} and {CLIABV} are synonyms
        if '{CLIENT}' in template or '{CLIABV}' in template:
            if client_name:
                client_code = client_name.upper().replace(' ', '').replace('-', '')[:10]
                replacements['{CLIENT}'] = client_code
                replacements['{CLIABV}'] = client_code
            else:
                replacements['{CLIENT}'] = 'UNKNOWN'
                replacements['{CLIABV}'] = 'UNKNOWN'
        
        # Batch placeholder
        if '{BATCH}' in template:
            replacements['{BATCH}'] = (batch_name and batch_name.strip()) or 'UNKNOWN'
        
        # Project placeholder
        if '{PROJECT}' in template:
            replacements['{PROJECT}'] = (project_name and project_name.strip()) or 'UNKNOWN'
        
        # Apply replacements
        preview = template
        for placeholder, value in replacements.items():
            preview = preview.replace(placeholder, value)
        
        # Ensure preview is always a string (never None)
        if not preview:
            preview = "PREVIEW_ERROR"
        
        return NamePreviewResponse(preview=preview)
    except HTTPException:
        raise
    except LabTimezoneInvalid:
        raise
    except Exception as e:
        # Log unexpected errors and return a generic error
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"Error generating name preview: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error generating preview: {str(e)}"
        )


@router.get("/{template_id}", response_model=NameTemplateResponse)
def get_name_template(
    template_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get a specific name template by ID.
    """
    template = db.query(NameTemplate).filter(NameTemplate.id == template_id).first()
    
    if not template:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Name template not found"
        )
    
    # Non-admins can only see active templates
    if not is_administrator(current_user, db) and not template.active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Name template not found"
        )
    
    return NameTemplateResponse.model_validate(template)


@router.patch("/{template_id}", response_model=NameTemplateResponse)
def update_name_template(
    template_id: UUID,
    template_data: NameTemplateUpdate,
    current_user: User = Depends(require_config_edit),
    db: Session = Depends(get_db)
):
    """
    Update a name template.
    Requires config:edit permission.
    """
    template = db.query(NameTemplate).filter(NameTemplate.id == template_id).first()
    
    if not template:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Name template not found"
        )
    
    updates = explicit_updates(template_data, template)
    # Check for unique constraint if activating or changing entity_type
    new_entity_type = updates["entity_type"] if "entity_type" in updates else template.entity_type
    new_active = updates["active"] if "active" in updates else template.active
    
    if new_active and (new_entity_type != template.entity_type or (template_data.active is not None and not template.active)):
        # Check if there's another active template for this entity_type
        existing_active = db.query(NameTemplate).filter(
            and_(
                NameTemplate.entity_type == new_entity_type,
                NameTemplate.active == True,
                NameTemplate.id != template_id
            )
        ).first()
        
        if existing_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"An active template already exists for entity type '{new_entity_type}'. Deactivate it first."
            )
    
    if "entity_type" in updates:
        template.entity_type = updates["entity_type"]
    if "template" in updates:
        template.template = updates["template"]
    if "description" in updates:
        template.description = updates["description"]
    if "active" in updates:
        template.active = updates["active"]
    if "seq_padding_digits" in updates:
        template.seq_padding_digits = updates["seq_padding_digits"]
    
    template.modified_by = current_user.id
    db.commit()
    db.refresh(template)
    
    return NameTemplateResponse.model_validate(template)


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_name_template(
    template_id: UUID,
    current_user: User = Depends(require_config_edit),
    db: Session = Depends(get_db)
):
    """
    Soft delete a name template (sets active=false).
    Requires config:edit permission.
    """
    template = db.query(NameTemplate).filter(NameTemplate.id == template_id).first()
    
    if not template:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Name template not found"
        )
    
    template.active = False
    template.modified_by = current_user.id
    db.commit()
    
    return None

