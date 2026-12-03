"""
Pydantic schemas for results
"""
from app.core.lab_time import current_lab_day
from app.schemas._dates import is_future, store_calendar_day
from pydantic import Field, validator
from app.schemas._instants import APIModel as BaseModel
from typing import Optional, List, Dict, Any
from datetime import date, datetime
from uuid import UUID


class ResultBase(BaseModel):
    """Base schema for result data"""
    test_id: UUID = Field(..., description="ID of test")
    analyte_id: UUID = Field(..., description="ID of analyte")
    raw_result: Optional[str] = Field(None, max_length=255, description="Raw result value")
    reported_result: Optional[str] = Field(None, max_length=255, description="Reported result value")
    qualifiers: Optional[UUID] = Field(None, description="ID of qualifier from list_entries")
    calculated_result: Optional[str] = Field(
        None,
        max_length=255,
        description="Written only by a calculation. Sending a value is refused (400 calculated_locked).",
    )
    entry_date: datetime = Field(default_factory=current_lab_day, description="Date result was entered")
    entered_by: UUID = Field(..., description="ID of user who entered result")
    custom_attributes: Dict[str, Any] = Field(default_factory=dict, description="Custom attributes as JSON")
    replicate: int = Field(1, ge=1, description="Replicate number (default 1)")


class ResultCreate(ResultBase):
    """Schema for creating a new result.

    Entry-date checks run on create, update, and batch entry, not on read.
    """

    entered_by: Optional[UUID] = Field(
        None,
        description="Ignored. The result is recorded as entered by the authenticated user.",
    )

    @validator('entry_date', always=True)
    def validate_entry_date(cls, v):
        if v is not None and is_future(v):
            raise ValueError('Entry date cannot be in the future')
        return store_calendar_day(v)


class ResultUpdate(BaseModel):
    """Schema for updating a result"""
    raw_result: Optional[str] = Field(None, max_length=255)
    reported_result: Optional[str] = Field(None, max_length=255)
    qualifiers: Optional[UUID] = None
    calculated_result: Optional[str] = Field(None, max_length=255)
    entry_date: Optional[datetime] = None
    entered_by: Optional[UUID] = Field(
        None,
        description="Changing the recorded author requires result:review",
    )
    custom_attributes: Optional[Dict[str, Any]] = Field(None, description="Custom attributes as JSON")
    replicate: Optional[int] = Field(None, ge=1)

    @validator('entry_date')
    def validate_entry_date(cls, v):
        if v is not None and is_future(v):
            raise ValueError('Entry date cannot be in the future')
        return store_calendar_day(v)


class ResultResponse(ResultBase):
    """Schema for result response. entry_date is a SQL date, sent as YYYY-MM-DD."""
    entry_date: date
    id: UUID
    active: bool
    created_at: datetime
    created_by: Optional[UUID] = None
    modified_at: datetime
    modified_by: Optional[UUID] = None
    description: Optional[str] = None
    lims_run_id: Optional[UUID] = Field(
        None, description="The LIMS run of this result's Test (tests.lims_run_id)"
    )
    display_order: Optional[int] = None
    raw_units: Optional[str] = None
    final_units_id: Optional[UUID] = None
    knocked_out: bool = False
    knocked_out_by: Optional[UUID] = None
    knocked_out_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ResultListResponse(BaseModel):
    """Schema for result list response with pagination"""
    results: List[ResultResponse]
    total: int
    page: int
    size: int
    pages: int


class BatchResultEntryRequest(BaseModel):
    """Schema for entering results for a batch"""
    test_id: UUID = Field(..., description="ID of test")
    analyte_id: UUID = Field(..., description="ID of analyte")
    raw_result: Optional[str] = Field(None, max_length=255)
    reported_result: Optional[str] = Field(None, max_length=255)
    qualifiers: Optional[UUID] = None
    calculated_result: Optional[str] = Field(None, max_length=255)


class BatchResultsEntryRequest(BaseModel):
    """Schema for entering multiple results for a batch (US-9)"""
    batch_id: UUID = Field(..., description="ID of batch")
    test_id: UUID = Field(..., description="ID of test")
    results: List[BatchResultEntryRequest] = Field(..., description="List of results to enter")


class AnalyteResultEntry(BaseModel):
    """Schema for a single analyte result entry"""
    analyte_id: UUID = Field(..., description="ID of analyte")
    raw_result: Optional[str] = Field(None, max_length=255, description="Raw result value")
    reported_result: Optional[str] = Field(None, max_length=255, description="Reported result value")
    qualifiers: Optional[UUID] = Field(None, description="ID of qualifier from list_entries")
    notes: Optional[str] = Field(None, description="Optional notes for this result")


class TestResultEntry(BaseModel):
    """Schema for results for a single test"""
    test_id: UUID = Field(..., description="ID of test")
    analyte_results: List[AnalyteResultEntry] = Field(..., description="List of analyte results for this test")
    entry_date: Optional[datetime] = Field(None, description="Date result was entered")

    @validator('entry_date')
    def validate_entry_date(cls, v):
        if v is not None and is_future(v):
            raise ValueError('Entry date cannot be in the future')
        return store_calendar_day(v)


class BatchResultsEntryRequestUS28(BaseModel):
    """Schema for entering batch results (US-28: Batch Results Entry)"""
    batch_id: UUID = Field(..., description="ID of batch")
    results: List[TestResultEntry] = Field(..., description="List of test results, each with analyte_results dict")


class ResultValidationRequest(BaseModel):
    """Schema for validating results against analysis_analytes rules"""
    test_id: UUID = Field(..., description="ID of test")
    analyte_id: UUID = Field(..., description="ID of analyte")
    raw_result: str = Field(..., description="Raw result to validate")
    reported_result: Optional[str] = Field(None, description="Reported result to validate")


class ResultValidationResponse(BaseModel):
    """Schema for result validation response"""
    is_valid: bool
    errors: List[str] = Field(default_factory=list, description="Validation errors if any")
    warnings: List[str] = Field(default_factory=list, description="Validation warnings if any")
    significant_figures: Optional[int] = Field(None, description="Required significant figures")
    data_type: Optional[str] = Field(None, description="Expected data type")
    high_value: Optional[float] = Field(None, description="High validation limit")
    low_value: Optional[float] = Field(None, description="Low validation limit")
