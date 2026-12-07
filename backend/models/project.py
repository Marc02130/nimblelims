from sqlalchemy import Column, String, Date, DateTime, UUID, ForeignKey, Boolean, Index
from sqlalchemy.dialects.postgresql import UUID as PostgresUUID, JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import uuid
from .base import BaseModel, Base, scoped_name


class Project(BaseModel):
    __tablename__ = 'projects'
    __table_args__ = (
        # Not unique: projects_access hides same-client projects that are not
        # assigned to the caller. The router checks names among visible rows.
        Index('idx_projects_name_client', 'name', 'client_id'),
    )

    name = scoped_name()
    # Project-specific fields
    start_date = Column(Date, nullable=False)
    due_date = Column(Date, nullable=True)  # Project-level turnaround; samples inherit if their due_date is null
    client_id = Column(PostgresUUID(as_uuid=True), ForeignKey('clients.id'), nullable=False)
    client_project_id = Column(PostgresUUID(as_uuid=True), ForeignKey('client_projects.id'), nullable=True)
    status = Column(PostgresUUID(as_uuid=True), ForeignKey('list_entries.id'), nullable=False)
    custom_attributes = Column(JSONB, nullable=True, server_default='{}')
    
    # Relationships
    client = relationship("Client", back_populates="projects")
    client_project = relationship("ClientProject", back_populates="projects")
    users = relationship(
        "User", 
        secondary="project_users", 
        primaryjoin="Project.id == project_users.c.project_id",
        secondaryjoin="User.id == project_users.c.user_id",
        back_populates="projects"
    )
    samples = relationship("Sample", back_populates="project")


class ProjectUser(Base):
    __tablename__ = 'project_users'
    
    project_id = Column(PostgresUUID(as_uuid=True), ForeignKey('projects.id'), primary_key=True)
    user_id = Column(PostgresUUID(as_uuid=True), ForeignKey('users.id'), primary_key=True)
    access_level = Column(PostgresUUID(as_uuid=True), ForeignKey('list_entries.id'))
    granted_at = Column(DateTime(timezone=True), default=func.now())
    granted_by = Column(PostgresUUID(as_uuid=True), ForeignKey('users.id'))
