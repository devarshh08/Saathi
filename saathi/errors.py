"""Errors that carry an HTTP status code (4xx answers to the interface)."""


class HttpError(Exception):
    """An error the server turns into ``{"error": message}`` with this status code."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message

    def __str__(self) -> str:
        return self.message
