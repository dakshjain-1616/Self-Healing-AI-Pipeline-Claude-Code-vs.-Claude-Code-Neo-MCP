"""
Custom exception types for the self-healing agent system.

Classes:
    RateLimitException: Raised when a rate limit is hit on a resource.
    ToolExecutionError: Wraps any tool execution error with full traceback.
"""

from typing import Optional


class RateLimitException(Exception):
    """Raised when a rate limit is encountered during tool execution.

    Attributes:
        message: Human-readable error description.
        retry_after: Suggested wait time in seconds before retrying.
    """

    def __init__(self, message: str = "Rate limit exceeded", retry_after: Optional[float] = None) -> None:
        self.retry_after = retry_after
        super().__init__(message)


class ToolExecutionError(Exception):
    """Wraps any tool execution error with the original exception and its traceback.

    Attributes:
        tool_name: Name of the tool that failed.
        original_exception: The underlying exception that was raised.
        traceback_str: Full traceback as a string for reflection context.
        message: Human-readable description.
    """

    def __init__(
        self,
        tool_name: str,
        original_exception: Exception,
        traceback_str: str,
        message: Optional[str] = None,
    ) -> None:
        self.tool_name = tool_name
        self.original_exception = original_exception
        self.traceback_str = traceback_str
        if message is None:
            message = f"Tool '{tool_name}' failed: {original_exception}"
        super().__init__(message)