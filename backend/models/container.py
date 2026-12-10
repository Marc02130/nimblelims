from sqlalchemy import Column, String, DateTime, ForeignKey, Boolean, Numeric, Integer, Table, Index
from sqlalchemy.dialects.postgresql import UUID as PostgresUUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .base import BaseModel, Base, owner_client_id, scoped_name


class ContainerType(BaseModel):
    __tablename__ = 'container_types'
    
    # Container type-specific fields
    capacity = Column(Numeric(10, 3))
    material = Column(String(255))
    # Grid size: 1×1 = single-position vessel; plates are e.g. 8×12 / 16×24
    rows = Column(Integer, nullable=False, default=1)
    columns = Column(Integer, nullable=False, default=1)
    preservative = Column(String(255))
    
    # Relationships
    containers = relationship("Container", back_populates="container_type")

    @property
    def is_single_position(self) -> bool:
        return int(self.rows or 0) == 1 and int(self.columns or 0) == 1


class Container(BaseModel):
    __tablename__ = 'containers'
    __table_args__ = (
        Index(
            'uq_containers_name_client',
            'name',
            'client_id',
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index('idx_containers_client_id', 'client_id'),
    )

    name = scoped_name()
    client_id = owner_client_id()

    # Container-specific fields
    row = Column(Integer, default=1)
    column = Column(Integer, default=1)
    concentration = Column(Numeric(15, 6))
    concentration_units = Column(PostgresUUID(as_uuid=True), ForeignKey('units.id'))
    amount = Column(Numeric(15, 6))
    amount_units = Column(PostgresUUID(as_uuid=True), ForeignKey('units.id'))
    type_id = Column(PostgresUUID(as_uuid=True), ForeignKey('container_types.id'), nullable=False)
    parent_container_id = Column(PostgresUUID(as_uuid=True), ForeignKey('containers.id'), nullable=True)
    
    # Relationships
    container_type = relationship("ContainerType", back_populates="containers")
    parent_container = relationship("Container", primaryjoin="Container.parent_container_id == Container.id")
    child_containers = relationship("Container", primaryjoin="Container.id == Container.parent_container_id")
    contents = relationship("Contents", back_populates="container")
    batches = relationship("Batch", secondary="batch_containers", back_populates="containers")
    batch_containers = relationship("BatchContainer", back_populates="container")
    concentration_units_rel = relationship("Unit", foreign_keys=[concentration_units], back_populates="concentration_containers")
    amount_units_rel = relationship("Unit", foreign_keys=[amount_units], back_populates="amount_containers")


class Contents(Base):  
    __tablename__ = 'contents'
    
    container_id = Column(PostgresUUID(as_uuid=True), ForeignKey('containers.id'), primary_key=True)
    sample_id = Column(PostgresUUID(as_uuid=True), ForeignKey('samples.id'), primary_key=True)
    concentration = Column(Numeric(15, 6), nullable=True)
    concentration_units = Column(PostgresUUID(as_uuid=True), ForeignKey('units.id'), nullable=True)
    amount = Column(Numeric(15, 6), nullable=True)
    amount_units = Column(PostgresUUID(as_uuid=True), ForeignKey('units.id'), nullable=True)
    
    # Relationships
    container = relationship("Container", back_populates="contents")
    sample = relationship("Sample", back_populates="contents")
    concentration_units_rel = relationship("Unit", foreign_keys=[concentration_units], back_populates="concentration_contents")
    amount_units_rel = relationship("Unit", foreign_keys=[amount_units], back_populates="amount_contents")