"""Errors of the B2 side, split by what the caller should do about them."""


class B2Error(Exception):
    """Base class for every error this package raises on purpose."""


class TransientError(B2Error):
    """A dependency is down or slow; the same work may succeed later."""


class PermanentError(B2Error):
    """Retrying cannot help: the message or the data it points at is wrong."""


class UnknownDocumentError(PermanentError):
    def __init__(self, document_id: int) -> None:
        super().__init__(f"document {document_id} does not exist")


class StoreUnavailableError(TransientError):
    """The Business Online database could not be reached or did not answer."""


class BrokerUnavailableError(TransientError):
    """RabbitMQ could not be reached, or it did not confirm a publish."""


class CbsUnavailableError(TransientError):
    """The core banking system timed out, was unreachable, or asked us to slow down."""


class CbsContractError(PermanentError):
    """The core banking system answered something the contract does not allow."""


class RulesError(B2Error):
    """A rule set is missing or invalid."""


class MessageError(PermanentError):
    """A queue message is not a valid Business Online event."""
