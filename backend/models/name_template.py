from sqlalchemy import Column, String, Text, Boolean, Integer
from sqlalchemy.dialects.postgresql import UUID as PostgresUUID
from sqlalchemy.orm import relationship
from .base import BaseModel

# Widest {SEQ} zero-pad accepted on write and honoured on generation.
MAX_SEQ_PADDING_DIGITS = 10


class NameTemplate(BaseModel):
    __tablename__ = 'name_templates'
    # The real table (migrations) has no `name` column. exclude_properties only
    # unmaps it, so Base.metadata.create_all() still built a NOT NULL `name`
    # column and every insert failed in the test DB. Drop the inherited column.
    name = None
    
    # Name template-specific fields
    entity_type = Column(String(50), nullable=False)
    template = Column(String(500), nullable=False)
    description = Column(Text, nullable=True)
    active = Column(Boolean, default=True, nullable=False)
    # Number of digits for {SEQ} padding (default 1 = no padding, e.g. 3 -> '001', '010', '100')
    seq_padding_digits = Column(Integer, default=1, nullable=False, server_default='1')
    
    # Relationships
    creator = relationship("User", foreign_keys="NameTemplate.created_by", back_populates="created_name_templates")
    modifier = relationship("User", foreign_keys="NameTemplate.modified_by", back_populates="modified_name_templates")
    
    # Exclude name from mapper since name_templates table doesn't have a name column
    __mapper_args__ = {
        'exclude_properties': ['name']
    }

