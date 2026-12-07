"""
Client Projects router for LIMS Post-MVP
"""
from typing import Optional
import logging
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from sqlalchemy import text, func
from app.database import get_db
from models.client import ClientProject
from models.user import User
from app.schemas.client_project import (
    ClientProjectResponse,
    ClientProjectCreate,
    ClientProjectUpdate,
    ClientProjectListResponse,
)
from app.core.security import get_current_user
from app.core.rbac import require_permission, validate_client_access
from app.core.patch_fields import explicit_updates
from uuid import UUID

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("", response_model=ClientProjectListResponse)
def get_client_projects(
    client_id: Optional[UUID] = Query(None, description="Filter by client ID"),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(10, ge=1, le=100, description="Page size"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get all accessible client projects with optional filtering and pagination.
    Access control is enforced entirely by Row-Level Security (RLS) policies at the database level.
    - Administrators: see all client projects
    - System client users (lab employees): see all active client projects
    - Client users: see only their own client's projects (via RLS)
    """
    
    # Build query - RLS will automatically filter based on client_projects_access policy
    # No Python-level filtering needed - RLS handles all access control
    query = db.query(ClientProject).filter(ClientProject.active == True)
    
    # Apply client_id filter if provided (this is a user-requested filter, not access control)
    if client_id:
        query = query.filter(ClientProject.client_id == client_id)
    
    # Get total count - RLS will automatically filter
    # Use func.count() directly to avoid subquery wrapping that can interfere with RLS
    count_query = db.query(func.count(ClientProject.id)).filter(ClientProject.active == True)
    if client_id:
        count_query = count_query.filter(ClientProject.client_id == client_id)
    total = count_query.scalar()
    
    # Apply pagination
    offset = (page - 1) * size
    client_projects = query.order_by(ClientProject.name).offset(offset).limit(size).all()
    
    # Calculate pages
    pages = (total + size - 1) // size if total > 0 else 0
    
    # Convert to response format
    result = []
    for cp in client_projects:
        result.append(ClientProjectResponse(
            id=cp.id,
            name=cp.name,
            description=cp.description,
            client_id=cp.client_id,
            active=cp.active,
            created_at=cp.created_at,
            created_by=cp.created_by,
            modified_at=cp.modified_at,
            modified_by=cp.modified_by
        ))
    
    return ClientProjectListResponse(
        client_projects=result,
        total=total,
        page=page,
        size=size,
        pages=pages
    )


@router.get("/{client_project_id}", response_model=ClientProjectResponse)
def get_client_project(
    client_project_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get a client project by ID.
    Returns 404 if not found or not accessible.
    """
    client_project = db.query(ClientProject).filter(
        ClientProject.id == client_project_id,
        ClientProject.active == True
    ).first()
    
    if not client_project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Client project not found"
        )
    
    # Validate client access: non-System/Admin users can only view their own client's projects
    # RLS also enforces this, but we add explicit check for API layer validation
    validate_client_access(current_user, client_project.client_id)
    
    return ClientProjectResponse(
        id=client_project.id,
        name=client_project.name,
        description=client_project.description,
        client_id=client_project.client_id,
        active=client_project.active,
        created_at=client_project.created_at,
        created_by=client_project.created_by,
        modified_at=client_project.modified_at,
        modified_by=client_project.modified_by
    )


@router.post("", response_model=ClientProjectResponse, status_code=status.HTTP_201_CREATED)
def create_client_project(
    client_project_data: ClientProjectCreate,
    current_user: User = Depends(require_permission("project:manage")),
    db: Session = Depends(get_db)
):
    """
    Create a new client project.
    Requires project:manage permission.
    Sets audit fields (created_by, modified_by).
    """
    # Verify client exists
    from models.client import Client
    client = db.query(Client).filter(Client.id == client_project_data.client_id).first()
    if not client:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Client not found"
        )
    
    # Validate client access: non-System/Admin users can only create client projects for their own client
    validate_client_access(current_user, client_project_data.client_id)

    # Names are unique per client (uq_client_projects_name_client)
    existing_client_project = db.query(ClientProject).filter(
        ClientProject.client_id == client_project_data.client_id,
        ClientProject.name == client_project_data.name
    ).first()
    if existing_client_project:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Client project name already exists"
        )
    
    # Validate custom_attributes if provided
    validated_custom_attributes = {}
    if client_project_data.custom_attributes:
        from app.core.custom_attributes import validate_custom_attributes
        try:
            validated_custom_attributes = validate_custom_attributes(
                db, "client_projects", client_project_data.custom_attributes
            )
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(e)
            )
    
    new_client_project = ClientProject(
        name=client_project_data.name,
        description=client_project_data.description,
        client_id=client_project_data.client_id,
        custom_attributes=validated_custom_attributes,
        created_by=current_user.id,
        modified_by=current_user.id,
    )
    
    db.add(new_client_project)
    db.commit()
    db.refresh(new_client_project)
    
    return ClientProjectResponse.from_orm(new_client_project)


@router.patch("/{client_project_id}", response_model=ClientProjectResponse)
def update_client_project(
    client_project_id: UUID,
    client_project_data: ClientProjectUpdate,
    current_user: User = Depends(require_permission("project:manage")),
    db: Session = Depends(get_db)
):
    """
    Update a client project (partial update).
    Requires project:manage permission.
    Updates audit fields (modified_by, modified_at).
    """
    client_project = db.query(ClientProject).filter(
        ClientProject.id == client_project_id
    ).first()
    
    if not client_project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Client project not found"
        )
    
    # Validate client access: non-System/Admin users can only update their own client's projects
    validate_client_access(current_user, client_project.client_id)
    
    updates = explicit_updates(client_project_data, client_project, refuse_null={"active"})
    if "name" in updates and updates["name"] != client_project.name:
        existing_client_project = db.query(ClientProject).filter(
            ClientProject.client_id == client_project.client_id,
            ClientProject.name == updates["name"],
            ClientProject.id != client_project.id,
        ).first()
        if existing_client_project:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Client project name already exists"
            )
        client_project.name = updates["name"]
    
    if "description" in updates:
        client_project.description = updates["description"]
    
    if "active" in updates:
        client_project.active = updates["active"]
    
    if "custom_attributes" in updates:
        if updates["custom_attributes"] is None:
            client_project.custom_attributes = None
        else:
            from app.core.custom_attributes import validate_custom_attributes
            try:
                validated_custom_attributes = validate_custom_attributes(
                    db, "client_projects", updates["custom_attributes"]
                )
                client_project.custom_attributes = validated_custom_attributes
            except ValueError as e:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=str(e)
                )
    
    # Update audit fields
    client_project.modified_by = current_user.id
    # modified_at is updated automatically via onupdate in BaseModel
    
    db.commit()
    db.refresh(client_project)
    
    return ClientProjectResponse.from_orm(client_project)


@router.delete("/{client_project_id}", status_code=status.HTTP_200_OK)
def delete_client_project(
    client_project_id: UUID,
    current_user: User = Depends(require_permission("project:manage")),
    db: Session = Depends(get_db)
):
    """
    Soft delete a client project (sets active=False).
    Requires project:manage permission.
    """
    client_project = db.query(ClientProject).filter(
        ClientProject.id == client_project_id
    ).first()
    
    if not client_project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Client project not found"
        )
    
    # Validate client access: non-System/Admin users can only delete their own client's projects
    validate_client_access(current_user, client_project.client_id)
    
    # Soft delete
    client_project.active = False
    client_project.modified_by = current_user.id
    # modified_at is updated automatically via onupdate in BaseModel
    
    db.commit()
    
    return {"message": "Client project deleted successfully"}

