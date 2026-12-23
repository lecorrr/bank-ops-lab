"""What can go wrong with a package, as messages for the person who runs the command."""


class ReleaseError(Exception):
    """The command stops here; the message says why."""


class PackageError(ReleaseError):
    """The package is not what its manifest says, or its manifest is not one."""


class SignatureError(ReleaseError):
    """The package was not signed by this repository's release workflow for its version."""
