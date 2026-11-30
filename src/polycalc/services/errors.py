class ServiceError(ValueError):
    """Erro de regra de negócio com mensagem destinada ao usuário."""

    def __init__(self, message: str, *, code: str = "INVALID", detail: str | list[str] | None = None, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.detail = detail
        self.status_code = status_code


class NotFound(ServiceError):
    def __init__(self, message: str):
        super().__init__(message, code="NOT_FOUND", status_code=404)
