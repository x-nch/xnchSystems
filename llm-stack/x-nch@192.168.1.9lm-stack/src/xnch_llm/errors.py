from enum import StrEnum


class ErrorCode(StrEnum):
    CONFIG = "config_error"
    MODEL_NOT_FOUND = "model_not_found"
    MODEL_NOT_LOADED = "model_not_loaded"
    CONSTRAINT_VIOLATION = "constraint_violation"
    VRAM_INSUFFICIENT = "vram_insufficient"
    PORT_IN_USE = "port_in_use"
    MODEL_LOAD_FAILED = "model_load_failed"
    SWITCH_FAILED = "switch_failed"


class XnchLlmError(Exception):
    code: ErrorCode = ErrorCode.CONFIG

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ConfigError(XnchLlmError):
    code = ErrorCode.CONFIG


class ModelNotFound(XnchLlmError):
    code = ErrorCode.MODEL_NOT_FOUND


class ModelNotLoaded(XnchLlmError):
    code = ErrorCode.MODEL_NOT_LOADED


class ConstraintViolation(XnchLlmError):
    code = ErrorCode.CONSTRAINT_VIOLATION


class VramInsufficient(XnchLlmError):
    code = ErrorCode.VRAM_INSUFFICIENT


class PortInUse(XnchLlmError):
    code = ErrorCode.PORT_IN_USE


class ModelLoadFailed(XnchLlmError):
    code = ErrorCode.MODEL_LOAD_FAILED


class SwitchFailed(XnchLlmError):
    code = ErrorCode.SWITCH_FAILED
