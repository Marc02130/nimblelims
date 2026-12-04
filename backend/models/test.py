from sqlalchemy import Column, String, Date, DateTime, ForeignKey, Boolean, Index
from sqlalchemy.dialects.postgresql import UUID as PostgresUUID, JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .base import BaseModel, scoped_name


class Test(BaseModel):
    __tablename__ = 'tests'
    __table_args__ = (
        Index('uq_tests_name_sample', 'name', 'sample_id', unique=True),
    )

    # Built from the sample name, so unique per sample like the sample is per project.
    name = scoped_name()
    # Test-specific fields
    sample_id = Column(PostgresUUID(as_uuid=True), ForeignKey('samples.id'), nullable=False)
    analysis_id = Column(PostgresUUID(as_uuid=True), ForeignKey('analyses.id'), nullable=False)
    status = Column(PostgresUUID(as_uuid=True), ForeignKey('list_entries.id'), nullable=False)
    review_date = Column(Date)
    test_date = Column(Date)
    technician_id = Column(PostgresUUID(as_uuid=True), ForeignKey('users.id'))
    custom_attributes = Column(JSONB, nullable=True, server_default='{}')
    asked_for_params = Column(JSONB, nullable=True)
    
    # Relationships
    sample = relationship("Sample", back_populates="tests")
    analysis = relationship("Analysis", back_populates="tests")
    technician = relationship("User", foreign_keys=[technician_id])
    results = relationship("Result", back_populates="test")
    experiment_sample_executions = relationship(
        "ExperimentSampleExecution",
        back_populates="test",
        foreign_keys="ExperimentSampleExecution.test_id",
    )
