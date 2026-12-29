"""Exceptions raised by Forge's core services."""


class ForgeError(Exception):
    """Base exception for expected Forge failures."""


class ConfigError(ForgeError):
    """A configuration source contains an invalid value."""


class StorageError(ForgeError):
    """A persistent store could not be accessed or updated."""


class CorruptDataError(StorageError):
    """A JSON store contains malformed or unsupported data."""


class LockTimeoutError(StorageError):
    """A persistent store remained locked beyond the timeout."""


class MigrationError(StorageError):
    """A required schema upgrade could not be applied."""


class ToolError(ForgeError):
    """A tool operation could not be completed."""


class ToolValidationError(ToolError):
    """A tool name or argument does not satisfy its declared contract."""


class PolicyViolationError(ToolError):
    """An action is blocked by the shield."""


class LLMError(ForgeError):
    """An LLM provider could not complete a request."""


class LLMConnectionError(LLMError):
    """The configured provider could not be reached or timed out."""


class LLMHTTPError(LLMError):
    """The provider returned an unsuccessful HTTP response."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        super().__init__(message)


class LLMResponseError(LLMError):
    """The provider response did not contain the expected completion."""


class JSONModeError(LLMError):
    """A completion did not contain unambiguous, valid JSON."""


class ResponseValidationError(ForgeError):
    """A decoded model response violates the required data contract."""


class PlanValidationError(ResponseValidationError):
    """A plan or step violates the planner's data contract."""


class DecompositionError(ForgeError):
    """The goal could not be decomposed into a valid plan."""


class PlanStoreError(StorageError):
    """A plan could not be created, loaded or checkpointed."""


class PlanExecutionError(ForgeError):
    """A plan cannot continue executing."""


class PlanAlreadyRunningError(PlanExecutionError):
    """Another process owns this plan's execution lock."""


class VoiceError(ForgeError):
    """The optional local voice interface could not be used."""


class TemplateError(PlanExecutionError):
    """A template cannot be resolved from the current plan state."""


class ExecutionHalted(PlanExecutionError):
    """Execution must stop at a safe boundary."""


class BudgetExceededError(ExecutionHalted):
    """A configured plan execution budget is exhausted."""

    def __init__(self, limit: str, used: float | int, allowed: float | int) -> None:
        self.limit = limit
        self.used = used
        self.allowed = allowed
        super().__init__(f"{limit} exhausted ({used:g} used, limit {allowed:g})")
