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
from app.core.security import get_user_permissions
from app.core.rbac import (
    ensure_role_names_within_caller,
    require_any_permission,
    role_permission_names,
)
from app.core.patch_fields import explicit_updates
from uuid import UUID

router = APIRouter()


def _active_users_on_role(db: Session, role_id: UUID) -> int:
    return db.query(User).filter(User.role_id == role_id, User.active == True).count()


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
    current_user: User = Depends(require_any_permission(["user:manage", "config:edit"])),
    db: Session = Depends(get_db)
):
    """
    Create a new role.
    Requires user:manage or config:edit permission. A role name that grants
    access by name (e.g. Administrator) needs a caller whose role is at least that.
    """
    ensure_role_names_within_caller(current_user, [role_data.name])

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
    current_user: User = Depends(require_any_permission(["user:manage", "config:edit"])),
    db: Session = Depends(get_db)
):
    """
    Update a role.
    Requires user:manage or config:edit permission. A role whose current or new
    name grants access by name needs a caller whose role is at least that.
    """
    role = db.query(Role).filter(Role.id == role_id).with_for_update().first()
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found"
        )
    
    updates = explicit_updates(role_data, role, refuse_null={"active"})
    ensure_role_names_within_caller(current_user, [role.name, updates.get("name")])
    if updates.get("active") is False:
        # Same rule as delete. The role row is locked above, and user
        # create/update hold it FOR SHARE, so no assignment can slip in.
        users_with_role = _active_users_on_role(db, role.id)
        if users_with_role > 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Cannot deactivate role: {users_with_role} user(s) "
                    "are assigned to this role"
                ),
            )
    if "name" in updates and updates["name"] != role.name:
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
    current_user: User = Depends(require_any_permission(["user:manage", "config:edit"])),
    db: Session = Depends(get_db)
):
    """
    Soft delete a role.
    Requires user:manage or config:edit permission.
    Fails if role is assigned to any users.
    """
    role = db.query(Role).filter(Role.id == role_id).with_for_update().first()
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found"
        )
    ensure_role_names_within_caller(current_user, [role.name])
    
    # Check if role is assigned to any users
    users_with_role = _active_users_on_role(db, role.id)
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
    current_user: User = Depends(
        require_any_permission(
            ["user:manage", "config:edit"],
            detail="Not permitted to read role permissions",
        )
    ),
    db: Session = Depends(get_db)
):
    """
    Get all permissions for a role.
    Requires user:manage or config:edit, the same gate as the role and
    permission lists (S13). The 403 names no permissions, so a refused
    caller learns nothing about the role's permission set.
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
    current_user: User = Depends(require_any_permission(["user:manage", "config:edit"])),
    db: Session = Depends(get_db)
):
    """
    Update permissions for a role.
    Requires user:manage or config:edit permission. A role whose name grants
    access by name needs a caller whose role is at least that, even when the
    replacement only removes permissions. Every permission the replacement
    adds must already be held by the caller.
    """
    role = db.query(Role).filter(Role.id == role_id).with_for_update().first()
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found"
        )
    ensure_role_names_within_caller(current_user, [role.name])
    
    # Verify all permission IDs exist
    permissions = db.query(Permission).filter(
        Permission.id.in_(permissions_data.permission_ids),
        Permission.active == True
    ).all()
    
    if len(permissions) != len(permissions_data.permission_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One or more permission IDs are invalid"
        )

    held = set(get_user_permissions(current_user, db))
    added = {perm.name for perm in permissions} - role_permission_names(db, role.id)
    beyond = added - held
    if beyond:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot grant permissions you do not hold: " + ", ".join(sorted(beyond)),
        )
    
    # Clear existing permissions
    db.execute(role_permissions.delete().where(role_permissions.c.role_id == role.id))
    
    # Add new permissions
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



