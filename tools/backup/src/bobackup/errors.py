"""What can go wrong, in words for whoever runs the command."""


class BackupError(Exception):
    """The command ends with this text."""


class OracleError(BackupError):
    """SQL*Plus or RMAN has reported an error."""
