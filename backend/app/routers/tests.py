"""
Tests router for NimbleLims
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import cast
from app.database import get_db
from models.test import Test
from models.sample import Sample
from models.user import User
from models.project import Project, ProjectUser
from app.schemas.test import (
    TestCreate, TestUpdate, TestResponse, TestListResponse,
    TestAssignmentRequest, TestStatusUpdateRequest, TestReviewRequest
)
from app.core.rbac import (
    require_test_assign, require_test_update, require_result_review,
    require_result_read, validate_client_access
)
from app.core.security import get_current_user, get_user_permissions
from app.core.patch_fields import explicit_updates
from datetime import date, datetime, timezone
from uuid import UUID
from models.list import ListEntry, List as ListModel

from app.core.db_errors import commit_or_409

TEST_UNIQUE = {
    "tests_name_key": "This sample already has that test (same analysis). Use the existing test.",
}

TEST_STATUS_LIST_NAMES = ("Test Status", "test_status")

router = APIRouter()


def _test_status_entry(db: Session, status_id: UUID) -> ListEntry:
    """Return the active test-status list entry with this id, or refuse with 400."""
    entry = (
        db.query(ListEntry)
        .join(ListModel, ListEntry.list_id == ListModel.id)
        .filter(
            ListEntry.id == status_id,
            ListEntry.active == True,
            ListModel.name.in_(TEST_STATUS_LIST_NAMES),
        )
        .first()
    )
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid status ID: not an active entry on the test status list",
        )
    return entry


def _is_complete_status(entry: ListEntry) -> bool:
    return (entry.name or "").strip().casefold() == "complete"


def _calendar_day(value: Optional[datetime]) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    return value


def _require_review_permission(
    db: Session,
    user: User,
    *,
    completes: bool,
    sets_review_date: bool,
) -> None:
    """Completing a test or storing its review date is a review action (result:review)."""
    if not (completes or sets_review_date):
        return
    if "result:review" in get_user_permissions(user, db):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=(
            "Permission 'result:review' required to mark a test Complete "
            "or set its review date"
        ),
    )


@router.get("", response_model=TestListResponse)
def get_tests(
    request: Request,
    sample_id: Optional[UUID] = Query(None, description="Filter by sample ID"),
    analysis_id: Optional[UUID] = Query(None, description="Filter by analysis ID"),
    status: Optional[UUID] = Query(None, description="Filter by status ID"),
    technician_id: Optional[UUID] = Query(None, description="Filter by technician ID"),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(10, ge=1, le=100, description="Page size"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get tests with filtering and pagination.
    Scoped by user access via RLS policies.
    RLS policy tests_access automatically filters based on has_project_access(sample.project_id)
    """
    # Build query with filters - RLS will automatically filter based on project access
    # No need for manual Python-level filtering - RLS handles:
    # - Admin users: see all tests
    # - Lab users: see tests for samples in projects they have access to via project_users
    # - Client users: see tests for samples from their client's projects
    query = db.query(Test).filter(Test.active == True)
    
    # Apply filters
    if sample_id:
        query = query.filter(Test.sample_id == sample_id)
    if analysis_id:
        query = query.filter(Test.analysis_id == analysis_id)
    if status:
        query = query.filter(Test.status == status)
    if technician_id:
        query = query.filter(Test.technician_id == technician_id)
    
    # Parse and apply custom_attributes filters (e.g., ?custom.ph_level=7.0)
    custom_filters = {}
    for key, value in request.query_params.items():
        if key.startswith('custom.'):
            attr_name = key[7:]  # Remove 'custom.' prefix
            # Try to parse as number, otherwise keep as string
            try:
                if '.' in value:
                    custom_filters[attr_name] = float(value)
                else:
                    custom_filters[attr_name] = int(value)
            except ValueError:
                custom_filters[attr_name] = value
    
    # Apply custom_attributes JSONB filters
    if custom_filters:
        for attr_name, attr_value in custom_filters.items():
            filter_dict = {attr_name: attr_value}
            query = query.filter(
                Test.custom_attributes.op("@>")(cast(filter_dict, JSONB))
            )
    
    # Get total count
    total = query.count()
    
    # Apply pagination
    offset = (page - 1) * size
    tests = query.offset(offset).limit(size).all()
    
    # Calculate pages
    pages = (total + size - 1) // size
    
    return TestListResponse(
        tests=[TestResponse.from_orm(test) for test in tests],
        total=total,
        page=page,
        size=size,
        pages=pages
    )


@router.get("/{test_id}", response_model=TestResponse)
def get_test(
    test_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get a specific test by ID.
    Scoped by user access.
    """
    test = db.query(Test).filter(
        Test.id == test_id,
        Test.active == True
    ).first()
    
    if not test:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Test not found"
        )
    
    # Validate client access: non-System/Admin users can only view tests for their own client's projects
    # RLS also enforces this, but we add explicit check for API layer validation
    validate_client_access(current_user, test.sample.project.client_id)
    
    return TestResponse.from_orm(test)


@router.post("/", response_model=TestResponse)
def create_test(
    test_data: TestCreate,
    current_user: User = Depends(require_test_assign),
    db: Session = Depends(get_db)
):
    """
    Create a new test.
    Requires test:assign permission. The status must be an entry on the test
    status list. Creating a Complete test or one with a review date also
    requires result:review.
    """
    # Verify sample exists and user has access
    sample = db.query(Sample).filter(
        Sample.id == test_data.sample_id,
        Sample.active == True
    ).first()
    
    if not sample:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sample not found"
        )
    
    # Validate client access: non-System/Admin users can only create tests for their own client's projects
    validate_client_access(current_user, sample.project.client_id)
    
    # Verify analysis exists
    from models.analysis import Analysis
    analysis = db.query(Analysis).filter(
        Analysis.id == test_data.analysis_id,
        Analysis.active == True
    ).first()
    
    if not analysis:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid analysis ID"
        )

    status_entry = _test_status_entry(db, test_data.status)
    _require_review_permission(
        db,
        current_user,
        completes=_is_complete_status(status_entry),
        sets_review_date=test_data.review_date is not None,
    )
    
    # Validate custom_attributes if provided
    validated_custom_attributes = {}
    if test_data.custom_attributes:
        from app.core.custom_attributes import validate_custom_attributes
        validated_custom_attributes = validate_custom_attributes(
            db=db,
            entity_type='tests',
            custom_attributes=test_data.custom_attributes
        )
    
    # Create test
    test = Test(
        name=test_data.name,
        description=test_data.description,
        sample_id=test_data.sample_id,
        analysis_id=test_data.analysis_id,
        status=status_entry.id,
        review_date=test_data.review_date,
        test_date=test_data.test_date,
        technician_id=test_data.technician_id,
        custom_attributes=validated_custom_attributes,
        asked_for_params=None,
        created_by=current_user.id,
        modified_by=current_user.id
    )
    
    db.add(test)
    commit_or_409(db, TEST_UNIQUE)
    db.refresh(test)
    
    return TestResponse.from_orm(test)


@router.post("/assign", response_model=TestResponse)
def assign_test_to_sample(
    assignment_data: TestAssignmentRequest,
    current_user: User = Depends(require_test_assign),
    db: Session = Depends(get_db)
):
    """
    Assign a test to a sample.
    Implements US-7: Assign Tests to Samples.
    """
    # Verify sample exists and user has access
    sample = db.query(Sample).filter(
        Sample.id == assignment_data.sample_id,
        Sample.active == True
    ).first()
    
    if not sample:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sample not found"
        )
    
    # Validate client access: non-System/Admin users can only assign tests for their own client's projects
    validate_client_access(current_user, sample.project.client_id)
    
    # Verify analysis exists
    from models.analysis import Analysis
    analysis = db.query(Analysis).filter(
        Analysis.id == assignment_data.analysis_id,
        Analysis.active == True
    ).first()
    
    if not analysis:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid analysis ID"
        )
    
    # Get "In Process" status
    from models.list import ListEntry, List as ListModel
    in_process_status = db.query(ListEntry).join(ListModel, ListEntry.list_id == ListModel.id).filter(
        # list_id is a UUID FK; match the list by name (was compared to a string -> DataError)
        ListModel.name.in_(("Test Status", "test_status")),
        ListEntry.name == "In Process"
    ).first()
    
    if not in_process_status:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Test status 'In Process' not found in configuration"
        )
    
    # Create test
    test = Test(
        name=f"{sample.name}_{analysis.name}_test",
        sample_id=assignment_data.sample_id,
        analysis_id=assignment_data.analysis_id,
        status=in_process_status.id,
        test_date=assignment_data.test_date,
        technician_id=assignment_data.technician_id or current_user.id,
        asked_for_params=None,
        created_by=current_user.id,
        modified_by=current_user.id
    )
    
    db.add(test)
    commit_or_409(db, TEST_UNIQUE)
    db.refresh(test)
    
    return TestResponse.from_orm(test)


@router.patch("/{test_id}", response_model=TestResponse)
def update_test(
    test_id: UUID,
    test_data: TestUpdate,
    current_user: User = Depends(require_test_update),
    db: Session = Depends(get_db)
):
    """
    Partially update a test.
    
    Requires test:update permission. Updates only the fields provided in the request.
    Validates custom attributes against EAV configuration. Updates audit fields (modified_at, modified_by).
    The status must be an entry on the test status list. Moving a test to Complete
    or changing its review date also requires result:review.
    
    **Example: Update test status**
    ```json
    {
        "status": "uuid-of-complete-status"
    }
    ```
    
    **Example: Update technician assignment**
    ```json
    {
        "technician_id": "uuid-of-technician",
        "test_date": "2025-01-03T10:00:00Z"
    }
    ```
    
    **Example: Update custom attributes**
    ```json
    {
        "custom_attributes": {
            "instrument": "GC-MS-001",
            "run_number": "2025-001"
        }
    }
    ```
    
    Returns 404 if test not found, 403 if user lacks access (RLS enforced).
    All updates are performed in a single atomic transaction.
    """
    test = db.query(Test).filter(
        Test.id == test_id,
        Test.active == True
    ).first()
    
    if not test:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Test not found"
        )
    
    # Validate client access: non-System/Admin users can only update tests for their own client's projects
    validate_client_access(current_user, test.sample.project.client_id)
    
    updates = explicit_updates(test_data, test, refuse_null={"active"})

    # A resent unchanged value is not a change. Dropping it also keeps a stale
    # copy from overwriting a concurrent reviewer's write.
    completes = False
    if "status" in updates:
        status_entry = _test_status_entry(db, updates["status"])
        if status_entry.id == test.status:
            del updates["status"]
        else:
            updates["status"] = status_entry.id
            completes = _is_complete_status(status_entry)
    if "review_date" in updates and _calendar_day(updates["review_date"]) == test.review_date:
        del updates["review_date"]
    _require_review_permission(
        db,
        current_user,
        completes=completes,
        sets_review_date="review_date" in updates,
    )

    if "custom_attributes" in updates:
        if updates["custom_attributes"] is None:
            test.custom_attributes = None
        else:
            from app.core.custom_attributes import validate_custom_attributes
            validated_custom_attributes = validate_custom_attributes(
                db=db,
                entity_type='tests',
                custom_attributes=updates["custom_attributes"]
            )
            test.custom_attributes = validated_custom_attributes
    
    for field, value in updates.items():
        if field == "custom_attributes":
            continue
        setattr(test, field, value)
    
    test.modified_by = current_user.id
    test.modified_at = datetime.now(timezone.utc)
    
    db.commit()
    db.refresh(test)
    
    return TestResponse.from_orm(test)


@router.patch("/{test_id}/status", response_model=TestResponse)
def update_test_status(
    test_id: UUID,
    status_data: TestStatusUpdateRequest,
    current_user: User = Depends(require_test_update),
    db: Session = Depends(get_db)
):
    """
    Update test status.
    Implements US-8: Test Status Management.

    The status must be an entry on the test status list. Moving a test to
    Complete or changing its review date also requires result:review. The
    technician is set to the signed-in user.
    """
    test = db.query(Test).filter(
        Test.id == test_id,
        Test.active == True
    ).first()
    
    if not test:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Test not found"
        )
    
    # Check access control
    if current_user.role.name != "Administrator":
        if current_user.client_id and test.sample.project.client_id != current_user.client_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: insufficient project permissions"
            )
    
    status_entry = _test_status_entry(db, status_data.status)
    completes = status_entry.id != test.status and _is_complete_status(status_entry)
    sets_review_date = (
        status_data.review_date is not None
        and _calendar_day(status_data.review_date) != test.review_date
    )
    _require_review_permission(
        db,
        current_user,
        completes=completes,
        sets_review_date=sets_review_date,
    )

    if status_entry.id != test.status:
        test.status = status_entry.id
    if sets_review_date:
        test.review_date = status_data.review_date
    if status_data.test_date:
        test.test_date = status_data.test_date
    test.technician_id = current_user.id
    
    test.modified_by = current_user.id
    test.modified_at = datetime.now(timezone.utc)
    
    db.commit()
    db.refresh(test)
    
    return TestResponse.from_orm(test)


@router.patch("/{test_id}/review", response_model=TestResponse)
def review_test(
    test_id: UUID,
    review_data: TestReviewRequest,
    current_user: User = Depends(require_result_review),
    db: Session = Depends(get_db)
):
    """
    Review and approve a test.
    Implements US-10: Results Review.
    """
    test = db.query(Test).filter(
        Test.id == test_id,
        Test.active == True
    ).first()
    
    if not test:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Test not found"
        )
    
    # Check access control
    if current_user.role.name != "Administrator":
        if current_user.client_id and test.sample.project.client_id != current_user.client_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: insufficient project permissions"
            )
    
    # Get "Complete" status
    from models.list import ListEntry, List as ListModel
    complete_status = db.query(ListEntry).join(ListModel, ListEntry.list_id == ListModel.id).filter(
        # list_id is a UUID FK; match the list by name (was compared to a string -> DataError)
        ListModel.name.in_(("Test Status", "test_status")),
        ListEntry.name == "Complete"
    ).first()
    
    if not complete_status:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Test status 'Complete' not found in configuration"
        )
    
    # Update test with review
    test.status = complete_status.id
    test.review_date = review_data.review_date
    test.modified_by = current_user.id
    test.modified_at = datetime.now(timezone.utc)
    
    # Update sample status to "Reviewed" if all tests are complete
    from models.list import ListEntry, List as ListModel
    reviewed_status = db.query(ListEntry).join(ListModel, ListEntry.list_id == ListModel.id).filter(
        # list_id is a UUID FK; match the list by name (was compared to a string -> DataError)
        ListModel.name.in_(("Sample Status", "sample_status")),
        ListEntry.name == "Reviewed"
    ).first()
    
    if reviewed_status:
        # Check if all tests for this sample are complete
        incomplete_tests = db.query(Test).filter(
            Test.sample_id == test.sample_id,
            Test.active == True,
            Test.status != complete_status.id
        ).count()
        
        if incomplete_tests == 0:
            test.sample.status = reviewed_status.id
            test.sample.modified_by = current_user.id
            test.sample.modified_at = datetime.now(timezone.utc)
    
    db.commit()
    db.refresh(test)
    
    return TestResponse.from_orm(test)


@router.delete("/{test_id}")
def delete_test(
    test_id: UUID,
    current_user: User = Depends(require_test_update),
    db: Session = Depends(get_db)
):
    """
    Soft delete a test (set active=False).

    A-14 / Lab Ops L4: refuse DELETE when any results exist for the test.
    """
    from models.result import Result
    from sqlalchemy.orm import joinedload

    test = (
        db.query(Test)
        .options(joinedload(Test.sample).joinedload(Sample.project))
        .filter(Test.id == test_id, Test.active == True)
        .first()
    )
    
    if not test:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Test not found"
        )
    
    # Check access control
    if current_user.role.name != "Administrator":
        if current_user.client_id and test.sample.project.client_id != current_user.client_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: insufficient project permissions"
            )

    has_results = (
        db.query(Result)
        .filter(Result.test_id == test_id, Result.active == True)
        .first()
        is not None
    )
    if has_results:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete test that has results",
        )
    
    # Soft delete
    test.active = False
    test.modified_by = current_user.id
    test.modified_at = datetime.now(timezone.utc)
    
    db.commit()
    
    return {"message": "Test deleted successfully"}
