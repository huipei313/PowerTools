PENDING = "待核对"

__version__ = "0.1.0"


class RadarError(Exception):
    """User-facing error carrying one or more messages."""

    def __init__(self, *messages: str):
        super().__init__("\n".join(messages))
        self.messages = list(messages)
