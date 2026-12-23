class DrillError(Exception):
    """A drill cannot do what was asked; the message says why."""


class NotServedError(DrillError):
    """What a client of the bank ran into, in words that a client could use."""


class OracleError(DrillError):
    """The database refused a statement."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
