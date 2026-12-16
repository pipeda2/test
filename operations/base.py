"""
Базовый контракт для всех операций.

Наследник BaseOperation обязан задать:
    code        — уникальный строчный идентификатор (латиницей, без пробелов)
    name        — человекочитаемое название
    keywords    — CSV ключевых слов для сопоставления запроса (может быть "")
    interactive — True, если операция ведётся диалогом, а не потоком
"""


class OperationStopped(Exception):
    """Сигнал, что операция остановлена пользователем или администратором."""


class OperationContext:
    def __init__(self, run_id, stop_event, db, logger):
        self.run_id = run_id
        self.stop_event = stop_event
        self.db = db
        self.logger = logger

    def check_stop(self):
        """Операция должна вызывать этот метод в цикле — точка кооперативной остановки."""
        if self.stop_event.is_set():
            raise OperationStopped()
        run = self.db.get_run(self.run_id)
        if run and run["status"] == "stopping":
            self.stop_event.set()
            raise OperationStopped()

    def log(self, msg):
        self.logger.info("[run %s] %s", self.run_id, msg)


class BaseOperation:
    code: str = None
    name: str = None
    keywords: str = ""
    interactive: bool = False

    def __init__(self, ctx: OperationContext):
        self.ctx = ctx

    def run(self) -> str:
        raise NotImplementedError