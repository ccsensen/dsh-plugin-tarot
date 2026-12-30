class DomainError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


class QueryError(DomainError):
    def __init__(self, message, *, code="INVALID_INPUT", status=422):
        super().__init__(code, message, status)
