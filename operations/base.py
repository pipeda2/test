"""
Базовый контракт для всех операций.
"""
import queue
import threading
import time


class OperationStopped(Exception):
    """Сигнал, что операция остановлена пользователем или администратором."""


class OperationContext:
    def __init__(self, run_id, user_id, stop_event, db, logger,
                 params=None, send_cb=None, ai_client=None):
        self.run_id = run_id
        self.user_id = user_id
        self.stop_event = stop_event
        self.db = db
        self.logger = logger
        self.params = params or {}
        self._send_cb = send_cb
        self.ai = ai_client                   # AIClient или None
        self._input_queue = queue.Queue()
        self._final_status = "completed"
        self._final_result = None
        self.invalid_count = 0                # счётчик неверных попыток ввода

    def check_stop(self):
        if self.stop_event.is_set():
            raise OperationStopped()
        run = self.db.get_run(self.run_id)
        if run and run["status"] == "stopping":
            self.stop_event.set()
            raise OperationStopped()

    def log(self, msg):
        self.logger.info("[run %s] %s", self.run_id, msg)

    def send(self, text: str, buttons: list | None = None):
        """Отправить сообщение пользователю из потока операции."""
        if self._send_cb:
            self._send_cb(text, buttons or [])

    def ask_ai(self, step_name: str, expected: str, user_text: str) -> str:
        """
        Просит ИИ-агента вежливо напомнить пользователю о текущем шаге
        или предложить завершить операцию, если он отвлекается.
        Возвращает текст ответа (или стандартную фразу при недоступности ИИ).
        """
        if self.ai is None or not getattr(self.ai, "enabled", False):
            return (
                f"Сейчас оформление заявки: {expected}. "
                f"Пожалуйста, введите данные или напишите «отмена»."
            )
        return self.ai.nudge(
            step_name=step_name,
            expected=expected,
            user_text=user_text,
            invalid_count=self.invalid_count,
        )

    def wait_input(self, timeout: float = 300.0):
        """
        Ждёт ввода пользователя (текст или callback) либо остановки.
        Всегда возвращает ровно два значения: (kind, value),
        где kind: 'text' | 'callback' | 'stop' | 'timeout'.
        """
        deadline = time.time() + timeout
        while True:
            if self.stop_event.is_set():
                return ("stop", None)

            remaining = max(0.0, deadline - time.time())
            if remaining <= 0:
                return ("timeout", None)

            try:
                item = self._input_queue.get(timeout=min(0.2, remaining))
                if isinstance(item, tuple):
                    if len(item) >= 2:
                        return (item[0], item[1])
                    if len(item) == 1:
                        return (item[0], None)
                return ("text", str(item))
            except queue.Empty:
                continue

    def push_input(self, kind: str, value: str):
        self._input_queue.put((kind, value))

    def end(self, result: str, status: str = "completed"):
        self._final_status = status
        self._final_result = result


class BaseOperation:
    code: str = None
    name: str = None
    keywords: str = ""
    interactive: bool = False

    def __init__(self, ctx: OperationContext):
        self.ctx = ctx

    def run(self) -> str:
        raise NotImplementedError

    @classmethod
    def get_unfinished(cls, db, user_id):
        return None

    @classmethod
    def cancel_unfinished(cls, db, run_id):
        return "Операция отменена"