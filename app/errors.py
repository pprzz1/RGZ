class ApiError(Exception):
    # сохраняем код ошибки и текст для ответа
    def __init__(self, status_code: int, error: str, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.error = error
        self.detail = detail
