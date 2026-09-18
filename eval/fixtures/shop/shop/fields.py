"""Minimal ORM field types (stand-in for django.db.models)."""


class Field:
    def __init__(self, null: bool = False, default=None):
        self.null = null
        self.default = default


class IntegerField(Field):
    pass


class CharField(Field):
    """Bounded text column. Values longer than max_length are truncated by the database."""

    def __init__(self, max_length: int, **kwargs):
        super().__init__(**kwargs)
        self.max_length = max_length


class TextField(Field):
    """Unbounded text column."""


class JSONField(Field):
    """Structured JSON column; values are (de)serialized by the ORM."""
