"""
Results router for NimbleLims
"""
from typing import List, Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_, select
from app.database import get_db
from models.result import Result
from models.test import Test
from models.sample import Sample
from models.analysis import AnalysisAnalyte
from models.user import User
from models.batch import Batch, BatchContainer
from models.container import Container, Contents
from models.list import ListEntry, List as ListModel
import os
from app.schemas.result import (
    ResultCreate, ResultUpdate, ResultResponse, ResultListResponse,
    BatchResultEntryRequest, BatchResultsEntryRequest, ResultValidationRequest, ResultValidationResponse,
    BatchResultsEntryRequestUS28, TestResultEntry, AnalyteResultEntry
)
from app.schemas.batch import BatchResponse
from app.routers.batches import batch_container_response, links_caller_can_see
from app.core.rbac import (
    require_result_enter, require_result_read, require_result_update,
    require_result_delete, require_result_review, require_permission,
    require_any_permission,
    validate_client_access
)
from app.core.security import get_current_user
from app.core.patch_fields import explicit_updates
from app.services.result_review_guard import ResultReviewGuard
from datetime import datetime, timezone

from app.core.lab_time import current_lab_day
from uuid import UUID

router = APIRouter()


def _refuse_calculated(value: Optional[str]) -> None:
    if value is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "calculated_locked",
                "message": "calculated_result is written only by a calculation.",
            },
        )


def _require_run_test(test: Test) -> None:
    if test.lims_run_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "result_test_has_no_run",
                "message": (
                    "Results are entered on a LIMS run. "
                    "This Test has no LIMS run (tests.lims_run_id)."
                ),
            },
        )


def _lock_result_for_write(
    db: Session, guard: ResultReviewGuard, result_id: UUID
) -> Tuple[Result, Test]:
    """Lock an active result's test and sample, then the result row itself."""
    test_id = db.execute(
        select(Result.test_id).where(Result.id == result_id, Result.active == True)
    ).scalar_one_or_none()
    test = guard.lock_tests(Test.id == test_id).get(test_id) if test_id else None
    result = None
    if test is not None:
        result = db.execute(
            select(Result)
            .where(
                Result.id == result_id,
                Result.test_id == test.id,
                Result.active == True,
            )
            .with_for_update(of=Result)
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Result not found"
        )
    return result, test


@router.get("/", response_model=ResultListResponse)
def get_results(
    request: Request,
    test_id: Optional[UUID] = Query(None, description="Filter by test ID"),
    analyte_id: Optional[UUID] = Query(None, description="Filter by analyte ID"),
    entered_by: Optional[UUID] = Query(None, description="Filter by user who entered results"),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(10, ge=1, le=100, description="Page size"),
    current_user: User = Depends(require_result_read),
    db: Session = Depends(get_db)
):
    """
    Get results with filtering and pagination.
    Access control is enforced entirely by Row-Level Security (RLS) policies at the database level.
    No Python-level filtering is applied - RLS automatically filters results based on project access.
    """
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy import cast
    
    # Build query with filters - RLS will automatically filter based on project access
    # No need for manual Python-level filtering - RLS handles:
    # - Admin users: see all results
    # - System client users (lab employees): see all results
    # - Client users: see results for tests from their client's projects
    query = db.query(Result).filter(Result.active == True)
    
    # Apply filters
    if test_id:
        query = query.filter(Result.test_id == test_id)
    if analyte_id:
        query = query.filter(Result.analyte_id == analyte_id)
    if entered_by:
        query = query.filter(Result.entered_by == entered_by)
    
    # Parse and apply custom_attributes filters (e.g., ?custom.attr_name=value)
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
                Result.custom_attributes.op("@>")(cast(filter_dict, JSONB))
            )
    
    # Get total count
    total = query.count()
    
    # Apply pagination
    offset = (page - 1) * size
    results = query.offset(offset).limit(size).all()
    
    # Calculate pages
    pages = (total + size - 1) // size
    
    return ResultListResponse(
        results=[ResultResponse.from_orm(result) for result in results],
        total=total,
        page=page,
        size=size,
        pages=pages
    )


@router.get("/{result_id}", response_model=ResultResponse)
def get_result(
    result_id: UUID,
    current_user: User = Depends(require_result_read),
    db: Session = Depends(get_db)
):
    """
    Get a specific result by ID.
    Scoped by user access.
    """
    result = db.query(Result).filter(
        Result.id == result_id,
        Result.active == True
    ).first()
    
    if not result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Result not found"
        )
    
    # Validate client access: non-System/Admin users can only view results for their own client's projects
    # RLS also enforces this, but we add explicit check for API layer validation
    validate_client_access(current_user, result.test.sample.project.client_id)
    
    return ResultResponse.from_orm(result)


@router.post("/", response_model=ResultResponse)
def create_result(
    result_data: ResultCreate,
    current_user: User = Depends(require_result_enter),
    db: Session = Depends(get_db)
):
    """
    Create a new result.
    Requires result:enter permission.
    """
    # Verify test exists and user has access
    guard = ResultReviewGuard(db, current_user)
    test = guard.lock_test(result_data.test_id)
    
    # Validate client access: non-System/Admin users can only create results for their own client's projects
    validate_client_access(current_user, test.sample.project.client_id)
    _refuse_calculated(result_data.calculated_result)
    _require_run_test(test)
    guard.authorize(test, replacing=False)
    
    # Validate custom_attributes if provided
    validated_custom_attributes = {}
    if result_data.custom_attributes:
        from app.core.custom_attributes import validate_custom_attributes
        try:
            validated_custom_attributes = validate_custom_attributes(
                db, "results", result_data.custom_attributes
            )
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(e)
            )
    
    # Create result (no global name — Decision #17)
    result = Result(
        test_id=result_data.test_id,
        analyte_id=result_data.analyte_id,
        raw_result=result_data.raw_result,
        reported_result=result_data.reported_result,
        qualifiers=result_data.qualifiers,
        entry_date=result_data.entry_date,
        entered_by=current_user.id,
        custom_attributes=validated_custom_attributes,
        replicate=getattr(result_data, 'replicate', None) or 1,
        created_by=current_user.id,
        modified_by=current_user.id
    )
    
    guard.reopen(test)
    db.add(result)
    db.commit()
    db.refresh(result)
    
    return ResultResponse.from_orm(result)


@router.post("/batch", response_model=BatchResponse)
def enter_batch_results_us28(
    batch_data: BatchResultsEntryRequestUS28,
    current_user: User = Depends(require_result_enter),
    db: Session = Depends(get_db)
):
    """
    Enter results for a batch (US-28: Batch Results Entry).
    Accepts batch_id and list of test results with analyte_results.
    Validates permissions, runs validations, checks QC, and updates test statuses.
    """
    from app.core.rbac import require_batch_read
    
    # Check batch access (batch:read permission). require_batch_read is already
    # the (sync) permission checker; it used to be called with no args and
    # awaited, which raised AttributeError ('Depends' object has no attribute
    # 'query') and made every POST /results/batch a 500.
    require_batch_read(current_user=current_user, db=db)
    
    # Fetch batch
    batch = db.query(Batch).filter(
        Batch.id == batch_data.batch_id,
        Batch.active == True
    ).first()
    
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch not found"
        )
    
    # Get all containers in batch
    batch_containers = db.query(BatchContainer).filter(
        BatchContainer.batch_id == batch.id
    ).all()
    
    if not batch_containers:
            raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch has no containers"
            )
    
    # Get all samples from batch containers
    container_ids = [bc.container_id for bc in batch_containers]
    contents = db.query(Contents).filter(
        Contents.container_id.in_(container_ids)
    ).all()
    
    sample_ids = [c.sample_id for c in contents]
    if not sample_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch has no samples"
        )
    
    # Lock the requested tests that belong to this batch, and their samples.
    # Batch membership and review state are read from these locked rows and
    # every write below goes through them.
    requested_test_ids = {tr.test_id for tr in batch_data.results}
    guard = ResultReviewGuard(db, current_user)
    test_lookup = guard.lock_tests(
        Test.id.in_(list(requested_test_ids)),
        Test.sample_id.in_(sample_ids),
        Test.active == True,
    )

    invalid_test_ids = requested_test_ids - set(test_lookup)
    if invalid_test_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Tests not found in batch: {', '.join(str(tid) for tid in invalid_test_ids)}"
        )
    
    # Validation errors per row
    validation_errors = []
    qc_failures = []
    
    # Get "Complete" status for tests
    test_status_list = db.query(ListModel).filter(
        ListModel.name == "test_status"
    ).first()
    
    if test_status_list:
        complete_status_entry = db.query(ListEntry).filter(
            ListEntry.list_id == test_status_list.id,
            ListEntry.name == "Complete"
        ).first()
    else:
        complete_status_entry = None
    
    if not complete_status_entry:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Test status 'Complete' not found in database"
        )
    
    complete_status_id = complete_status_entry.id
    
    # Get QC block configuration
    fail_qc_blocks_batch = os.getenv("FAIL_QC_BLOCKS_BATCH", "false").lower() == "true"
    
    # Start transaction
    try:
        created_results = []
        updated_tests = []
        # (entry, locked test, analysis_analytes, validated analyte results)
        planned = []
        seen_pairs = set()
        
        # Validate every row before anything is written
        for test_result_entry in batch_data.results:
            test = test_lookup.get(test_result_entry.test_id)
            if not test:
                validation_errors.append({
                    "test_id": str(test_result_entry.test_id),
                    "error": "Test not found in batch"
                })
                continue
            if test.lims_run_id is None:
                validation_errors.append({
                    "test_id": str(test_result_entry.test_id),
                    "code": "result_test_has_no_run",
                    "error": "Results are entered on a LIMS run; this Test has no LIMS run"
                })
                continue
            
            # Get analysis_analytes for this test
            analysis_analytes = db.query(AnalysisAnalyte).filter(
                # analysis_analytes is a pure junction table (no `active`
                # column); filtering on it raised AttributeError -> 500.
                AnalysisAnalyte.analysis_id == test.analysis_id,
            ).all()
            
            analyte_lookup = {aa.analyte_id: aa for aa in analysis_analytes}
            accepted = []
            
            for analyte_result in test_result_entry.analyte_results:
                analyte_id = analyte_result.analyte_id
                analysis_analyte = analyte_lookup.get(analyte_id)
                
                if not analysis_analyte:
                    validation_errors.append({
                        "test_id": str(test_result_entry.test_id),
                        "analyte_id": str(analyte_id),
                        "error": "Analyte not configured for this analysis"
                    })
                    continue
                
                # Validate required analytes
                if analysis_analyte.is_required and not analyte_result.raw_result and not analyte_result.reported_result:
                    validation_errors.append({
                        "test_id": str(test_result_entry.test_id),
                        "analyte_id": str(analyte_id),
                        "error": f"Required analyte '{analysis_analyte.reported_name or analysis_analyte.analyte.name}' must have a result"
                    })
                    continue
                
                # Validate data type
                if analysis_analyte.data_type == "numeric":
                    if analyte_result.raw_result:
                        try:
                            float(analyte_result.raw_result)
                        except ValueError:
                            validation_errors.append({
                                "test_id": str(test_result_entry.test_id),
                                "analyte_id": str(analyte_id),
                                "error": f"Raw result '{analyte_result.raw_result}' is not numeric"
                            })
                            continue
                    
                    if analyte_result.reported_result:
                        try:
                            float(analyte_result.reported_result)
                        except ValueError:
                            validation_errors.append({
                                "test_id": str(test_result_entry.test_id),
                                "analyte_id": str(analyte_id),
                                "error": f"Reported result '{analyte_result.reported_result}' is not numeric"
                            })
                            continue
                
                # Validate range
                if analysis_analyte.data_type == "numeric" and analyte_result.raw_result:
                    try:
                        raw_val = float(analyte_result.raw_result)
                        if analysis_analyte.low_value is not None and raw_val < analysis_analyte.low_value:
                            validation_errors.append({
                                "test_id": str(test_result_entry.test_id),
                                "analyte_id": str(analyte_id),
                                "error": f"Raw result {raw_val} is below minimum {analysis_analyte.low_value}"
                            })
                            continue
                        if analysis_analyte.high_value is not None and raw_val > analysis_analyte.high_value:
                            validation_errors.append({
                                "test_id": str(test_result_entry.test_id),
                                "analyte_id": str(analyte_id),
                                "error": f"Raw result {raw_val} is above maximum {analysis_analyte.high_value}"
                            })
                            continue
                    except ValueError:
                        pass  # Already caught by data type validation

                pair = (test.id, analyte_id)
                if pair in seen_pairs:
                    validation_errors.append({
                        "test_id": str(test_result_entry.test_id),
                        "analyte_id": str(analyte_id),
                        "error": "Analyte is listed more than once for this test"
                    })
                    continue
                seen_pairs.add(pair)
                accepted.append(analyte_result)

            planned.append((test_result_entry, test, analysis_analytes, accepted))

        if validation_errors:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "message": "Validation errors found",
                    "errors": validation_errors
                }
            )

        # Lock the replicate-1 results this request would replace, then
        # authorize every test before any write.
        existing_by_pair = {}
        written_tests = {}
        for _entry, test, _analysis_analytes, accepted in planned:
            if not accepted:
                continue
            written_tests[test.id] = test
            rows = db.execute(
                select(Result)
                .where(
                    Result.test_id == test.id,
                    Result.analyte_id.in_([ar.analyte_id for ar in accepted]),
                    Result.replicate == 1,
                    Result.active == True,
                )
                .order_by(Result.created_at, Result.id)
                .with_for_update(of=Result)
                .execution_options(populate_existing=True)
            ).scalars().all()
            for row in rows:
                existing_by_pair.setdefault((test.id, row.analyte_id), row)

        replacing_test_ids = {test_id for test_id, _analyte_id in existing_by_pair}
        for test in written_tests.values():
            guard.authorize(test, replacing=test.id in replacing_test_ids)
        for test in written_tests.values():
            guard.reopen(test)

        for test_result_entry, test, analysis_analytes, accepted in planned:
            for analyte_result in accepted:
                analyte_id = analyte_result.analyte_id
                existing_result = existing_by_pair.get((test.id, analyte_id))

                if existing_result:
                    # Update existing result
                    existing_result.raw_result = analyte_result.raw_result
                    existing_result.reported_result = analyte_result.reported_result
                    existing_result.qualifiers = analyte_result.qualifiers
                    if test_result_entry.entry_date is not None:
                        existing_result.entry_date = test_result_entry.entry_date
                    existing_result.modified_by = current_user.id
                    existing_result.modified_at = datetime.now(timezone.utc)
                    created_results.append(existing_result)
                else:
                    # Create new result. An omitted entry date is the lab calendar day.
                    new_result = Result(
                        test_id=test_result_entry.test_id,
                        analyte_id=analyte_id,
                        raw_result=analyte_result.raw_result,
                        reported_result=analyte_result.reported_result,
                        qualifiers=analyte_result.qualifiers,
                        entry_date=(
                            current_lab_day()
                            if test_result_entry.entry_date is None
                            else test_result_entry.entry_date
                        ),
                        entered_by=current_user.id,
                        created_by=current_user.id,
                        modified_by=current_user.id,
                        replicate=1,
                    )
                    db.add(new_result)
                    created_results.append(new_result)
    
            # Check if all required analytes are entered for this test
            required_analytes = [aa for aa in analysis_analytes if aa.is_required]
            entered_analyte_ids = {ar.analyte_id for ar in test_result_entry.analyte_results}
            missing_required = [aa for aa in required_analytes if aa.analyte_id not in entered_analyte_ids]
            
            # Check if test has all results (all analytes have results)
            all_analyte_ids = {aa.analyte_id for aa in analysis_analytes}
            existing_results = db.query(Result).filter(
                Result.test_id == test_result_entry.test_id,
                Result.analyte_id.in_(all_analyte_ids),
                Result.active == True
            ).all()
            existing_analyte_ids = {r.analyte_id for r in existing_results}
            
            # Add newly entered analytes
            all_entered_analyte_ids = existing_analyte_ids | entered_analyte_ids
            
            # Update test status to Complete if all analytes have results
            if all_analyte_ids.issubset(all_entered_analyte_ids) and test.status != complete_status_id:
                test.status = complete_status_id
                test.modified_by = current_user.id
                test.modified_at = datetime.now(timezone.utc)
                updated_tests.append(test)
        
        # Check QC samples for failures
        qc_samples = db.query(Sample).filter(
            Sample.id.in_(sample_ids),
            Sample.qc_type.isnot(None),
            Sample.active == True
        ).all()
        
        if qc_samples:
            # Get QC test results
            qc_sample_ids = {s.id for s in qc_samples}
            qc_tests = db.query(Test).filter(
                Test.sample_id.in_(qc_sample_ids),
                Test.active == True
            ).all()
            
            # Check for QC failures (simplified: check if any QC test has no results or failed validation)
            for qc_test in qc_tests:
                qc_results = db.query(Result).filter(
                    Result.test_id == qc_test.id,
                    Result.active == True
                ).all()
                
                if not qc_results:
                    qc_failures.append({
                        "test_id": str(qc_test.id),
                        "sample_id": str(qc_test.sample_id),
                        "reason": "No results entered for QC sample"
                    })
                else:
                    # Check if QC results are within expected ranges (simplified check)
                    # In practice, this would check against QC acceptance criteria
                    pass
        
        # If QC failures and blocking is enabled, rollback
        if qc_failures and fail_qc_blocks_batch:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "message": "QC failures detected and blocking is enabled",
                    "qc_failures": qc_failures
                }
            )
        
        # Check if all tests in batch are complete and update batch status
        all_batch_tests = db.query(Test).filter(
            Test.sample_id.in_(sample_ids),
            Test.active == True
        ).all()
        
        # Get batch status list
        batch_status_list = db.query(ListModel).filter(
            ListModel.name == "batch_status"
        ).first()
        
        if batch_status_list:
            completed_status_entry = db.query(ListEntry).filter(
                ListEntry.list_id == batch_status_list.id,
                ListEntry.name == "Completed"
            ).first()
            
            if completed_status_entry:
                # Check if all tests are complete
                all_tests_complete = all(
                    test.status == complete_status_id for test in all_batch_tests
                ) if all_batch_tests else False
                
                # Update batch status to "Completed" if all tests are complete
                if all_tests_complete and batch.status != completed_status_entry.id:
                    batch.status = completed_status_entry.id
                    batch.end_date = current_lab_day()
                    batch.modified_by = current_user.id
                    batch.modified_at = datetime.now(timezone.utc)
        
        # Commit transaction
        db.commit()
        
        # Refresh batch and return with containers
        db.refresh(batch)
        
        batch_containers_response = [
            batch_container_response(bc) for bc in links_caller_can_see(db, batch.id)
        ]
        
        return BatchResponse(
            id=batch.id,
            name=batch.name,
            description=batch.description,
            type=batch.type,
            status=batch.status,
            start_date=batch.start_date,
            end_date=batch.end_date,
            active=batch.active,
            created_at=batch.created_at,
            created_by=batch.created_by,
            modified_at=batch.modified_at,
            modified_by=batch.modified_by,
            containers=batch_containers_response
        )
        
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error entering batch results: {str(e)}"
        )


@router.post("/validate", response_model=ResultValidationResponse)
def validate_result(
    validation_data: ResultValidationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_any_permission(["result:enter", "result:review"])
    ),
):
    """
    Validate a result against analysis_analytes rules.
    Requires authentication and result:enter or result:review (S9).
    """
    # The request carries the test. Limits live on that test's analysis.
    lab_test = db.query(Test).filter(Test.id == validation_data.test_id).first()
    if not lab_test:
        return ResultValidationResponse(
            is_valid=False,
            errors=["Test not found"],
        )
    analysis_analyte = db.query(AnalysisAnalyte).filter(
        AnalysisAnalyte.analysis_id == lab_test.analysis_id,
        AnalysisAnalyte.analyte_id == validation_data.analyte_id,
    ).first()
    
    if not analysis_analyte:
        return ResultValidationResponse(
            is_valid=False,
            errors=["Analyte not configured for this analysis"]
        )
    
    errors = []
    warnings = []
    
    # Validate data type
    if analysis_analyte.data_type == "numeric":
        try:
            if validation_data.raw_result:
                float(validation_data.raw_result)
            if validation_data.reported_result:
                float(validation_data.reported_result)
        except ValueError:
            errors.append("Result must be numeric")
    
    # Validate range
    if analysis_analyte.low_value is not None or analysis_analyte.high_value is not None:
        try:
            if validation_data.raw_result:
                raw_val = float(validation_data.raw_result)
                if analysis_analyte.low_value is not None and raw_val < analysis_analyte.low_value:
                    errors.append(f"Raw result {raw_val} is below minimum {analysis_analyte.low_value}")
                if analysis_analyte.high_value is not None and raw_val > analysis_analyte.high_value:
                    errors.append(f"Raw result {raw_val} is above maximum {analysis_analyte.high_value}")
        except ValueError:
            pass  # Already caught by data type validation
    
    # Check significant figures. 0 is a real setting, not "unset".
    if analysis_analyte.significant_figures is not None:
        try:
            if validation_data.reported_result:
                from app.core.conversions import count_significant_figures
                float(validation_data.reported_result)
                sig = count_significant_figures(str(validation_data.reported_result))
                if sig is not None and sig > analysis_analyte.significant_figures:
                    warnings.append(f"Reported result may have more than {analysis_analyte.significant_figures} significant figures")
        except ValueError:
            pass
    
    return ResultValidationResponse(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        significant_figures=analysis_analyte.significant_figures,
        data_type=analysis_analyte.data_type,
        high_value=(
            float(analysis_analyte.high_value)
            if analysis_analyte.high_value is not None
            else None
        ),
        low_value=(
            float(analysis_analyte.low_value)
            if analysis_analyte.low_value is not None
            else None
        ),
    )


@router.patch("/{result_id}", response_model=ResultResponse)
def update_result(
    result_id: UUID,
    result_data: ResultUpdate,
    current_user: User = Depends(require_result_update),
    db: Session = Depends(get_db)
):
    """
    Update a result.
    Requires result:update permission. Changing entered_by also requires result:review.
    Changing a result on a reviewed test requires result:review and clears the review.
    """
    guard = ResultReviewGuard(db, current_user)
    result, test = _lock_result_for_write(db, guard, result_id)
    
    # Validate client access: non-System/Admin users can only update results for their own client's projects
    validate_client_access(current_user, test.sample.project.client_id)
    guard.authorize(test, replacing=True)
    
    update_data = explicit_updates(result_data, result)
    if 'calculated_result' in update_data:
        _refuse_calculated(update_data['calculated_result'] or '')
    _require_run_test(result.test)
    if (
        'entered_by' in update_data
        and update_data['entered_by'] != result.entered_by
        and "result:review" not in guard.permissions()
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'result:review' required to change entered_by"
        )

    # Validate custom_attributes if provided
    if 'custom_attributes' in update_data and update_data['custom_attributes'] is not None:
        from app.core.custom_attributes import validate_custom_attributes
        try:
            validated_custom_attributes = validate_custom_attributes(
                db, "results", update_data['custom_attributes']
            )
            update_data['custom_attributes'] = validated_custom_attributes
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(e)
            )
    
    if update_data:
        guard.reopen(test)

    # Update fields
    for field, value in update_data.items():
        setattr(result, field, value)
    
    result.modified_by = current_user.id
    result.modified_at = datetime.now(timezone.utc)
    
    db.commit()
    db.refresh(result)
    
    return ResultResponse.from_orm(result)


@router.delete("/{result_id}")
def delete_result(
    result_id: UUID,
    current_user: User = Depends(require_result_delete),
    db: Session = Depends(get_db)
):
    """
    Soft delete a result (set active=False).
    Requires result:delete permission. Deleting a result on a reviewed test
    also requires result:review and clears the review.
    """
    guard = ResultReviewGuard(db, current_user)
    result, test = _lock_result_for_write(db, guard, result_id)
    
    # Check access control
    if current_user.role.name != "Administrator":
        if current_user.client_id and test.sample.project.client_id != current_user.client_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: insufficient project permissions"
            )
    guard.authorize(test, replacing=False)
    guard.reopen(test)
    
    # Soft delete
    result.active = False
    result.modified_by = current_user.id
    result.modified_at = datetime.now(timezone.utc)
    
    db.commit()
    
    return {"message": "Result deleted successfully"}
