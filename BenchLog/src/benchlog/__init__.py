"""BenchLog: general-purpose hardware bench logging and comparison reports."""

__version__ = "0.1.0"


class BenchLogError(Exception):
    """A problem the user can fix; `details` lists individual issues."""

    def __init__(self, message: str, details: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or []

    def __str__(self) -> str:
        return "\n  - ".join([self.message, *self.details])
