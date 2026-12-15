"""
Role-Based Access Control (RBAC) dependencies for NimbleLims
"""
from typing import Iterable, List, Optional, Set
from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session
from app.database import get_db
from models.user import User, Role, Permission, role_permissions
from app.core.security import active_role_name, get_current_user, get_user_permissions
from uuid import UUID

# System client ID (hardcoded for consistency with migrations)
SYSTEM_CLIENT_ID = UUID('00000000-0000-0000-0000-000000000001')

# Role names that grant access by name alone (require_role, RLS policies),
# ranked so a higher name includes what a lower one is given.
ROLE_NAME_RANK = {
    "Administrator": 4,
    "Lab Manager": 3,
    "Lab Technician": 2,
    "Client": 1,
}

# The client-portal role. A System client user holding it is not lab staff.
# Must match is_system_client_staff() in the database.
CLIENT_PORTAL_ROLE_NAME = "Client"


def is_system_client_or_admin(user: User) -> bool:
    """
    Check if user is Administrator or a lab employee on the System client.
    Administrators and System client users on any role other than the
    Client portal role have full access to all data. A Client-role user on
    the System client is not lab staff. A user whose role is inactive has neither.
    """
    role_name = active_role_name(user)
    if role_name is None:
        return False
    if role_name == "Administrator":
        return True
    if user.client_id == SYSTEM_CLIENT_ID and role_name != CLIENT_PORTAL_ROLE_NAME:
        return True
    return False


def validate_client_access(user: User, project_client_id: Optional[UUID]) -> None:
    """
    Validate that user has access to a project based on client_id.
    Raises HTTPException 403 if access is denied.
    
    Rules:
    - Administrators: Full access
    - System client users (lab employees): Full access
    - Regular client users: Only if project.client_id == user.client_id
    """
    if is_system_client_or_admin(user):
        return  # Full access granted
    
    if project_client_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: project client_id is required"
        )
    
    if user.client_id != project_client_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: insufficient client permissions"
        )


def role_name_rank(name: Optional[str]) -> int:
    return ROLE_NAME_RANK.get(name or "", 0)


def role_permission_names(db: Session, role_id: UUID) -> Set[str]:
    """Active permission names attached to a role, read the same way as get_user_permissions."""
    rows = (
        db.query(Permission.name)
        .join(role_permissions, role_permissions.c.permission_id == Permission.id)
        .filter(role_permissions.c.role_id == role_id, Permission.active == True)  # noqa: E712
        .all()
    )
    return {row[0] for row in rows}


def ensure_role_names_within_caller(caller: User, names: Iterable[Optional[str]]) -> None:
    """Refuse when a role name carries more access by name than the caller's own role."""
    caller_rank = role_name_rank(active_role_name(caller))
    for name in names:
        if role_name_rank(name) > caller_rank:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Only a user whose role is at least '{name}' can grant or change that role",
            )


def ensure_role_within_caller(
    db: Session, caller: User, caller_permissions: Set[str], role: Role
) -> None:
    """Refuse when holding ``role`` would give access the caller does not have."""
    beyond = role_permission_names(db, role.id) - caller_permissions
    if beyond:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Role '{role.name}' has permissions you do not hold: "
                + ", ".join(sorted(beyond))
            ),
        )
    ensure_role_names_within_caller(caller, [role.name])


def ensure_client_within_caller(caller: User, client_id: Optional[UUID]) -> None:
    """Refuse a client assignment outside the caller's own data scope."""
    if is_system_client_or_admin(caller):
        return
    if client_id is None or client_id != caller.client_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: insufficient client permissions",
        )


def require_permission(permission: str):
    """
    Dependency factory for permission-based authorization.
    Returns a dependency that checks if the current user has the required permission.
    """
    def permission_checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db)
    ) -> User:
        user_permissions = get_user_permissions(current_user, db)
        if permission not in user_permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission '{permission}' required"
            )
        return current_user
    
    return permission_checker


def require_any_permission(permissions: List[str], detail: Optional[str] = None):
    """
    Dependency factory for requiring any of the specified permissions.
    Returns a dependency that checks if the current user has at least one of the required permissions.
    ``detail`` replaces the default 403 message, for routes whose response
    must not name permissions.
    """
    def permission_checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db)
    ) -> User:
        user_permissions = get_user_permissions(current_user, db)
        if not any(perm in user_permissions for perm in permissions):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=detail or f"One of the following permissions required: {', '.join(permissions)}"
            )
        return current_user
    
    return permission_checker


def require_all_permissions(permissions: List[str]):
    """
    Dependency factory for requiring all of the specified permissions.
    Returns a dependency that checks if the current user has all of the required permissions.
    """
    def permission_checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db)
    ) -> User:
        user_permissions = get_user_permissions(current_user, db)
        missing_permissions = [perm for perm in permissions if perm not in user_permissions]
        if missing_permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permissions: {', '.join(missing_permissions)}"
            )
        return current_user
    
    return permission_checker


def require_role(role_name: str):
    """
    Dependency factory for role-based authorization.
    Returns a dependency that checks if the current user has the required role.
    """
    def role_checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db)
    ) -> User:
        if active_role_name(current_user) != role_name:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{role_name}' required"
            )
        return current_user
    
    return role_checker


def require_any_role(role_names: List[str]):
    """
    Dependency factory for requiring any of the specified roles.
    Returns a dependency that checks if the current user has at least one of the required roles.
    """
    def role_checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db)
    ) -> User:
        if active_role_name(current_user) not in role_names:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"One of the following roles required: {', '.join(role_names)}"
            )
        return current_user
    
    return role_checker


def require_client_access(client_id: Optional[str] = None):
    """
    Dependency factory for client-based data access control.
    Ensures users can only access data from their own client or if they're an admin.
    """
    def client_checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db)
    ) -> User:
        # Admins can access all data
        if active_role_name(current_user) == "Administrator":
            return current_user
        
        # If client_id is specified, check if user belongs to that client
        if client_id and current_user.client_id != client_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: insufficient client permissions"
            )
        
        # If no client_id specified, user can only access their own client's data
        if not current_user.client_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: user not associated with any client"
            )
        
        return current_user
    
    return client_checker


def require_project_access(project_id: Optional[str] = None):
    """
    Dependency factory for project-based data access control.
    Ensures users can only access data from projects they have access to.
    """
    def project_checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db)
    ) -> User:
        # Admins can access all data
        if active_role_name(current_user) == "Administrator":
            return current_user
        
        # If project_id is specified, check if user has access to that project
        if project_id:
            from models.project import ProjectUser
            project_access = db.query(ProjectUser).filter(
                ProjectUser.project_id == project_id,
                ProjectUser.user_id == current_user.id
            ).first()
            
            if not project_access:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: insufficient project permissions"
                )
        
        return current_user
    
    return project_checker


# Pre-defined permission dependencies for common operations
require_sample_create = require_permission("sample:create")
require_sample_read = require_permission("sample:read")
require_sample_update = require_permission("sample:update")
require_sample_delete = require_permission("sample:delete")

require_test_assign = require_permission("test:assign")
require_test_update = require_permission("test:update")

require_result_enter = require_permission("result:enter")
require_result_review = require_permission("result:review")
require_result_read = require_permission("result:read")
require_result_update = require_permission("result:update")
require_result_delete = require_permission("result:delete")

require_batch_manage = require_permission("batch:manage")
require_batch_read = require_permission("batch:read")
require_batch_update = require_permission("batch:update")
require_batch_delete = require_permission("batch:delete")

require_project_manage = require_permission("project:manage")
require_project_read = require_permission("project:read")

require_user_manage = require_permission("user:manage")
require_config_edit = require_permission("config:edit")
require_schema_edit = require_permission("schema:edit")
require_layout_edit = require_permission("layout:edit")
require_schema_or_layout = require_any_permission(["schema:edit", "layout:edit"])
require_workflow_execute = require_permission("workflow:execute")

require_analysis_manage = require_permission("analysis:manage")
require_experiment_manage = require_permission("experiment:manage")

# Parser definitions: config editors and run importers (experiment:manage).
# Must match the data_parsers / parser_analyses SELECT policy (0122).
require_parser_read = require_any_permission(["config:edit", "experiment:manage"])

_param_def_permission = require_any_permission(["config:edit", "test:assign"])


def require_param_def_read(current_user: User = Depends(_param_def_permission)) -> User:
    """Method-parameter catalog: config editors and lab staff who order tests.

    The seeded Client role still holds test:assign, so it is refused by name.
    Must match the analysis_param_defs SELECT policy (0130).
    """
    role_name = active_role_name(current_user)
    if role_name is None or role_name == "Client":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Client role cannot read method parameters",
        )
    return current_user


_analysis_catalog_permission = require_any_permission(
    [
        "config:edit",
        "test:configure",
        "analysis:manage",
        "test:assign",
        "test:update",
        "result:enter",
        "batch:manage",
        "experiment:manage",
    ],
    detail="Laboratory permission required to read the analysis catalog",
)


def require_analysis_catalog_read(
    current_user: User = Depends(_analysis_catalog_permission),
) -> User:
    """Assay catalog (price, method, turnaround, shelf life, custom attributes).

    Lab staff who configure, order, run, or batch work. Read-only portal
    accounts are refused, and the Client role is refused by name so a later
    grant of a lab permission to it does not expose lab pricing.
    """
    role_name = active_role_name(current_user)
    if role_name is None or role_name == "Client":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Client role cannot read the analysis catalog",
        )
    return current_user


# Routing map reads: lab roles that run or configure work.
# Must match the routing_map policy (0134). Step accepted-sample-type
# reads stay on require_experiment_manage (0124).
require_routing_read = require_any_permission(["config:edit", "experiment:manage"])

# Role-based dependencies
require_admin = require_role("Administrator")
require_lab_manager = require_any_role(["Administrator", "Lab Manager"])
require_lab_technician = require_any_role(["Administrator", "Lab Manager", "Lab Technician"])
require_client = require_any_role(["Administrator", "Lab Manager", "Lab Technician", "Client"])
