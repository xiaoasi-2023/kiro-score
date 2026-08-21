class SupplierError(RuntimeError):
    """Base class for sanitized supplier failures."""

    code = "SUPPLIER_ERROR"

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class SupplierTransportError(SupplierError):
    """The request did not receive a usable HTTP response."""

    code = "SUPPLIER_TRANSPORT_ERROR"


class SupplierRejectedError(SupplierError):
    """The supplier returned an explicit non-success HTTP response."""

    code = "SUPPLIER_REJECTED"


class SupplierProtocolError(SupplierError):
    """A safe/read-only response did not match the documented protocol."""

    code = "SUPPLIER_PROTOCOL_ERROR"


class SupplierUncertainError(SupplierError):
    """A claim may have been processed, but its result cannot be established."""

    code = "SUPPLIER_RESULT_UNCERTAIN"
