"""What the SDK raises instead of returning a failed envelope."""

from __future__ import annotations

from typing import Any, Dict, Optional


class OperationError(Exception):
    """An operation that did not succeed; the fields are those of the envelope's ``error``.

    ``category`` other than the ones with a subclass here (``runtime``, ``io``,
    ``permission``, ``internal``) is raised as this class.
    """

    def __init__(self, operation: str, code: str, category: str, message: str,
                 details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(operation, code, category, message, details)
        self.operation = operation
        self.code = code
        self.category = category
        self.message = message
        self.details = dict(details or {})

    def __str__(self) -> str:
        return f"{self.operation}: {self.message} [{self.code}]"


class OperationValidationError(OperationError):
    """The request is wrong: fix the arguments or the order of calls."""


class OperationNotFoundError(OperationError):
    """The operation, session, event or object that was named does not exist."""


class OperationCapabilityError(OperationError):
    """This host, driver or capture cannot do it; asking again will not help."""


_CATEGORY_ERRORS = {
    "validation": OperationValidationError,
    "not_found": OperationNotFoundError,
    "capability": OperationCapabilityError,
}


def operation_error(operation: str, error: Dict[str, Any]) -> OperationError:
    """The exception for one envelope ``error``."""
    category = str(error.get("category") or "runtime")
    return _CATEGORY_ERRORS.get(category, OperationError)(
        operation, str(error.get("code") or "runtime_error"), category, str(error.get("message") or ""),
        error.get("details"))


class ExperimentNotRestored(Exception):
    """A shader experiment could not be proven undone: the session may still run replaced shaders.

    ``details`` names what was checked and what was found; close the replay (or
    ``gpu-tool context clear``) before trusting further readings from it.
    """

    def __init__(self, session_id: str, details: Dict[str, Any]) -> None:
        super().__init__(session_id, details)
        self.session_id = session_id
        self.details = details

    def __str__(self) -> str:
        return f"shader experiment on session {self.session_id} was not restored: {self.details}"
