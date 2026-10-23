"""ORM models. Import every model module here so Base.metadata is complete for Alembic."""

from wine.db import Base

__all__ = ["Base"]
