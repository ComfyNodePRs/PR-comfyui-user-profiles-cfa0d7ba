class ProfileError(Exception):
    """An expected failure that is safe to show to the user."""

    def __init__(self, message: str, status: int = 400, code: str = "invalid_request"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
