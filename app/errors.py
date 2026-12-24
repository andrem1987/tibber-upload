class AppError(Exception):
    """Fehler mit verständlicher Meldung. retry=True: ein späterer Versuch kann helfen."""

    def __init__(self, message: str, retry: bool = True):
        super().__init__(message)
        self.retry = retry
