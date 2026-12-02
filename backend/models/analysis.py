import uuid
from sqlalchemy import CheckConstraint, Column, String, DateTime, ForeignKey, Boolean, Numeric, Integer
from sqlalchemy.dialects.postgresql import UUID as PostgresUUID, JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .base import BaseModel, Base


class Analysis(BaseModel):
    __tablename__ = 'analyses'
    
    # Analysis-specific fields
    method = Column(String(255), nullable=True)
    turnaround_time = Column(Integer, nullable=True)  # in days
    cost = Column(Numeric(10, 2), nullable=True)
    shelf_life = Column(Integer, nullable=True)  # Days until expiration = date_sampled + shelf_life
    custom_attributes = Column(JSONB, nullable=True, default={})  # Custom attributes as JSON
    # Incremented by the database on every committed change (OQ-CALC-31); the
    # application role cannot write it. A new version clears the release.
    version = Column(Integer, nullable=False, server_default="1")
    # Both null, or both set (Marc, 2026-12-01). An Admin releases the analysis.
    # A committed change that increments version clears both.
    released_on = Column(DateTime(timezone=True), nullable=True)
    released_by = Column(
        PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "(released_on IS NULL AND released_by IS NULL) OR "
            "(released_on IS NOT NULL AND released_by IS NOT NULL)",
            name="ck_analyses_released_both",
        ),
    )

    # Relationships
    analytes = relationship("Analyte", secondary="analysis_analytes", back_populates="analyses")
    tests = relationship("Test", back_populates="analysis")
    analysis_analytes = relationship("AnalysisAnalyte", back_populates="analysis")
    battery_analyses = relationship("BatteryAnalysis", back_populates="analysis")
    creator = relationship("User", foreign_keys="Analysis.created_by", back_populates="created_analyses")
    modifier = relationship("User", foreign_keys="Analysis.modified_by", back_populates="modified_analyses")


class Analyte(BaseModel):
    __tablename__ = 'analytes'
    
    # Analyte-specific fields
    cas_number = Column(String(50), nullable=True)  # CAS registry number
    units_default = Column(PostgresUUID(as_uuid=True), ForeignKey('units.id'), nullable=True)
    data_type = Column(String(20), nullable=True)  # numeric, text, date, boolean
    custom_attributes = Column(JSONB, nullable=True, default={})  # Custom attributes as JSON
    
    # Relationships
    analyses = relationship("Analysis", secondary="analysis_analytes", back_populates="analytes")
    results = relationship("Result", back_populates="analyte")
    analysis_analytes = relationship("AnalysisAnalyte", back_populates="analyte")
    aliases = relationship(
        "AnalyteAlias",
        back_populates="analyte",
        cascade="all, delete-orphan",
        order_by="AnalyteAlias.alias",
    )
    default_unit = relationship("Unit", foreign_keys=[units_default])
    creator = relationship("User", foreign_keys="Analyte.created_by", back_populates="created_analytes")
    modifier = relationship("User", foreign_keys="Analyte.modified_by", back_populates="modified_analytes")


class AnalyteAlias(Base):
    """
    Maintained synonym for instrument/CRO column names (e.g. EtOH, C2H5OH → Ethanol).
    Matching is exact after lower/trim — not pattern-based.
    """
    __tablename__ = 'analyte_aliases'

    id = Column(PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    analyte_id = Column(
        PostgresUUID(as_uuid=True),
        ForeignKey('analytes.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    alias = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_by = Column(PostgresUUID(as_uuid=True), ForeignKey('users.id'), nullable=True)

    analyte = relationship("Analyte", back_populates="aliases")


class AnalysisAnalyte(Base):
    """
    Junction table for Analysis-Analyte many-to-many relationship.
    Uses composite primary key (analysis_id, analyte_id) - no separate id column.
    Does NOT extend BaseModel since this is a pure junction table without audit fields.
    """
    __tablename__ = 'analysis_analytes'
    
    analysis_id = Column(PostgresUUID(as_uuid=True), ForeignKey('analyses.id'), primary_key=True)
    analyte_id = Column(PostgresUUID(as_uuid=True), ForeignKey('analytes.id'), primary_key=True)
    data_type = Column(String(50), nullable=True)  # e.g., 'numeric', 'text'
    list_id = Column(PostgresUUID(as_uuid=True), ForeignKey('lists.id'), nullable=True)
    high_value = Column(Numeric(15, 6), nullable=True)
    low_value = Column(Numeric(15, 6), nullable=True)
    significant_figures = Column(Integer, nullable=True)
    calculation = Column(String, nullable=True)
    reported_name = Column(String(255), nullable=True)
    display_order = Column(Integer, nullable=True)
    is_required = Column(Boolean, default=False, nullable=False)
    default_value = Column(String(255), nullable=True)
    # Final units of calculated and reported; defaults from analytes.units_default
    # when the analyte is added (CALC-REQ-28).
    pairing_unit_id = Column(PostgresUUID(as_uuid=True), ForeignKey('units.id'), nullable=True)
    # Calculation configuration (CALC-REQ-40, OQ-CALC-48). All five are null, or
    # all are set. ``calculation_order`` is distinct from ``display_order``
    # (OQ-CALC-35). The free-text ``calculation`` column above is not this
    # configuration.
    calculation_order = Column(Integer, nullable=True)
    calculation_config_name = Column(String(100), nullable=True)
    calculation_config_version = Column(Integer, nullable=True)
    calculation_config = Column(JSONB, nullable=True)
    calculation_config_state = Column(String(10), nullable=True)
    
    # Relationships
    analysis = relationship("Analysis", back_populates="analysis_analytes")
    analyte = relationship("Analyte", back_populates="analysis_analytes")
    pairing_unit = relationship("Unit", foreign_keys=[pairing_unit_id])
