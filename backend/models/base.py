from sqlalchemy import Column, String, DateTime, Boolean, FetchedValue, ForeignKey
from sqlalchemy.dialects.postgresql import UUID as PostgresUUID
from sqlalchemy.sql import func
from sqlalchemy.ext.declarative import declarative_base
import uuid

Base = declarative_base()


class BaseModel(Base):
    """Base class for all LIMS models with standard audit fields."""
    __abstract__ = True
    
    id = Column(PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Unique lab-wide. A table whose rows row-level security hides from some
    # callers must override this and scope its unique index to the policy's
    # boundary, or the index confirms and reserves names across clients.
    name = Column(String(255), unique=True, nullable=False)
    description = Column(String)
    active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=func.now())
    created_by = Column(PostgresUUID(as_uuid=True), ForeignKey('users.id'))
    modified_at = Column(DateTime(timezone=True), default=func.now(), onupdate=func.now())
    modified_by = Column(PostgresUUID(as_uuid=True), ForeignKey('users.id'))


def scoped_name() -> Column:
    """``name`` for a table whose unique index is declared per scope in ``__table_args__``."""
    return Column(String(255), nullable=False)


def owner_client_id() -> Column:
    """Client that owns the row.

    The database stamps it from ``created_by`` on insert and keeps it on every
    update (trigger ``stamp_owner_client_id``, migration 0135). Row-level
    security and the name index both use it. Never write it from the API.
    """
    return Column(
        PostgresUUID(as_uuid=True),
        ForeignKey('clients.id', ondelete='RESTRICT'),
        nullable=True,
        server_default=FetchedValue(),
    )
