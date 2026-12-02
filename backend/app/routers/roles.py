"""
Roles and permissions router for NimbleLims
"""
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from app.database import get_db
from models.user import User, Role, Permission, role_permissions
from app.schemas.user import (
    RoleResponse,
    RoleWithPermissionsResponse,
    RoleCreate,
    RoleUpdate,
    RolePermissionsUpdate,
    PermissionResponse,
    PermissionCreate,
    PermissionUpdate,
)
from app.core.security import get_current_user
from app.core.rbac import (
    ADMINISTRATOR_ROLE_NAME,
    refuse_permissions_not_held,
    require_any_permission,
    require_role_manage,
)
from app.core.patch_fields import explicit_updates
from uuid import UUID

router = APIRouter()


def _locked_role(db: Session, role_id: UUID) -> Role:
    """Load and row-lock the role so checks and the write see the same row."""
    role = (
        db.query(Role)
        .filter(Role.id == role_id)
        .with_for_update()
        .populate_existing()
        .first()
    )
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found"
        )
    return role


def _refuse_own_role(role: Role, current_user: User) -> None:
    if role.id == current_user.role_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot change your own role"
        )


# Roles endpoints
@router.get("", response_model=List[RoleResponse])
def get_roles(
    current_user: User = Depends(require_any_permission(["user:manage", "config:edit"])),
    db: Session = Depends(get_db)
):
    """
    Get all active roles.
    Requires user:manage or config:edit (S13).
    """
    roles = db.query(Role).filter(Role.active == True).order_by(Role.name).all()
    return [RoleResponse.from_orm(role) for role in roles]


@router.post("", response_model=RoleResponse, status_code=status.HTTP_201_CREATED)
def create_role(
    role_data: RoleCreate,
    current_user: User = Depends(require_role_manage),
    db: Session = Depends(get_db)
):
    """
    Create a new role.
    Requires role:manage permission.
    """
    # Check for unique name
    existing_role = db.query(Role).filter(Role.name == role_data.name).first()
    if existing_role:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Role name already exists"
        )
    
    new_role = Role(
        name=role_data.name,
        description=role_data.description,
        created_by=current_user.id,
        modified_by=current_user.id,
    )
    
    db.add(new_role)
    db.commit()
    db.refresh(new_role)
    
    return RoleResponse.from_orm(new_role)


@router.patch("/{role_id}", response_model=RoleResponse)
def update_role(
    role_id: UUID,
    role_data: RoleUpdate,
    current_user: User = Depends(require_role_manage),
    db: Session = Depends(get_db)
):
    """
    Update a role.
    Requires role:manage permission. The caller's own role cannot be changed,
    and the Administrator role name can be neither renamed nor taken.
    """
    role = _locked_role(db, role_id)
    _refuse_own_role(role, current_user)
    
    updates = explicit_updates(role_data, role, refuse_null={"active"})
    if "name" in updates and updates["name"] != role.name:
        if ADMINISTRATOR_ROLE_NAME in (role.name, updates["name"]):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"The {ADMINISTRATOR_ROLE_NAME} role name cannot be changed or reused"
            )
        existing_role = db.query(Role).filter(Role.name == updates["name"]).first()
        if existing_role:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Role name already exists"
            )
        role.name = updates["name"]
    
    if "description" in updates:
        role.description = updates["description"]
    
    if "active" in updates:
        role.active = updates["active"]
    
    role.modified_by = current_user.id
    db.commit()
    db.refresh(role)
    
    return RoleResponse.from_orm(role)


@router.delete("/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_role(
    role_id: UUID,
    current_user: User = Depends(require_role_manage),
    db: Session = Depends(get_db)
):
    """
    Soft delete a role.
    Requires role:manage permission. The caller's own role cannot be deleted.
    Fails if role is assigned to any users.
    """
    role = _locked_role(db, role_id)
    _refuse_own_role(role, current_user)
    
    # Check if role is assigned to any users
    users_with_role = db.query(User).filter(User.role_id == role_id, User.active == True).count()
    if users_with_role > 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot delete role: {users_with_role} user(s) are assigned to this role"
        )
    
    role.active = False
    role.modified_by = current_user.id
    db.commit()
    
    return None


@router.get("/{role_id}/permissions", response_model=List[PermissionResponse])
def get_role_permissions(
    role_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get all permissions for a role.
    """
    role = db.query(Role).filter(Role.id == role_id).first()
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found"
        )
    
    permissions = db.query(Permission).join(role_permissions).filter(
        role_permissions.c.role_id == role_id,
        Permission.active == True
    ).all()
    
    return [PermissionResponse.from_orm(perm) for perm in permissions]


@router.put("/{role_id}/permissions", response_model=List[PermissionResponse])
def update_role_permissions(
    role_id: UUID,
    permissions_data: RolePermissionsUpdate,
    current_user: User = Depends(require_role_manage),
    db: Session = Depends(get_db)
):
    """
    Replace the permissions of a role.
    Requires role:manage permission. The caller's own role cannot be changed,
    and every permission in the body must already be held by the caller.

    The configuring agent calls this function directly, so the own-role and
    held-permission checks live here rather than only in the route dependency.
    """
    role = _locked_role(db, role_id)
    _refuse_own_role(role, current_user)
    
    requested_ids = list(dict.fromkeys(permissions_data.permission_ids))
    permissions = db.query(Permission).filter(
        Permission.id.in_(requested_ids),
        Permission.active == True
    ).with_for_update().all() if requested_ids else []
    
    if len(permissions) != len(requested_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One or more permission IDs are invalid"
        )
    
    refuse_permissions_not_held(
        current_user, db, (perm.name for perm in permissions), "grant these permissions"
    )
    
    db.execute(role_permissions.delete().where(role_permissions.c.role_id == role.id))
    for perm in permissions:
        db.execute(role_permissions.insert().values(role_id=role.id, permission_id=perm.id))
    
    role.modified_by = current_user.id
    db.commit()
    
    # Return updated permissions
    updated_permissions = db.query(Permission).join(role_permissions).filter(
        role_permissions.c.role_id == role.id,
        Permission.active == True
    ).all()
    
    return [PermissionResponse.from_orm(perm) for perm in updated_permissions]
