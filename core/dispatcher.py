"""
Диспетчер операций.

Хранит реестр запусков user_id → (run_id, thread, stop_event).
Запускает класс операции, указанный в БД, в отдельном потоке.
По завершении вызывает on_finished callback (его устанавливает ChatService).
"""
import importlib
import logging
import threading

from operations.base import OperationContext, OperationStopped


log = logging.getLogger("dispatcher")


class Dispatcher:
    def __init__(self, db, on_finished=None):
        self.db = db
        self._lock = threading.RLock()
        self._runs = {}                     # user_id -> {run_id, thread, stop_event}
        self.on_finished = on_finished      # (run_id, user_id, status, result)

    # ================================================================
    # Запуск
    # ================================================================
    def is_busy(self, user_id):
        with self._lock:
            info = self._runs.get(user_id)
            return info is not None and info["thread"].is_alive()

    def start(self, user_id, op_row, query):
        with self._lock:
            if self.is_busy(user_id):
                raise RuntimeError("У пользователя уже выполняется операция")
            if op_row["interactive"]:
                raise RuntimeError("Интерактивные операции через Dispatcher не запускаются")
            run_id = self.db.create_run(user_id, op_row["id"], query)
            stop_event = threading.Event()
            t = threading.Thread(
                target=self._run,
                args=(op_row, run_id, user_id, stop_event),
                daemon=True,
            )
            self._runs[user_id] = {
                "run_id": run_id,
                "thread": t,
                "stop_event": stop_event,
            }
            t.start()
            return run_id

    def _run(self, op_row, run_id, user_id, stop_event):
        ctx = OperationContext(run_id, stop_event, self.db, log)
        status, result = "failed", None
        try:
            module = importlib.import_module(op_row["module"])
            cls = getattr(module, op_row["class_name"])
            op = cls(ctx)
            self.db.set_run_status(run_id, "running")
            result = op.run()
            if stop_event.is_set():
                status, result = "stopped", "Остановлено пользователем"
            else:
                status = "completed"
        except OperationStopped:
            status, result = "stopped", "Остановлено пользователем"
        except Exception as e:
            log.exception("Операция завершилась с ошибкой")
            status, result = "failed", str(e)
        finally:
            self.db.set_run_status(run_id, status, result)
            with self._lock:
                for uid, info in list(self._runs.items()):
                    if info["run_id"] == run_id:
                        del self._runs[uid]
                        break
            if self.on_finished:
                try:
                    self.on_finished(run_id, user_id, status, result)
                except Exception:
                    log.exception("on_finished callback failed")

    # ================================================================
    # Остановка
    # ================================================================
    def request_stop(self, user_id):
        with self._lock:
            info = self._runs.get(user_id)
            if not info or not info["thread"].is_alive():
                return None
            self.db.set_run_status(info["run_id"], "stopping")
            info["stop_event"].set()
            return info["run_id"]

    def request_stop_by_run(self, run_id):
        """Остановить конкретный run (для админа)."""
        with self._lock:
            for info in self._runs.values():
                if info["run_id"] == run_id:
                    self.db.set_run_status(run_id, "stopping")
                    info["stop_event"].set()
                    return True
        run = self.db.get_run(run_id)
        if run and run["status"] in ("pending", "running"):
            self.db.set_run_status(run_id, "stopping")
            return True
        return False

    def wait_current(self, user_id, timeout=10.0):
        with self._lock:
            info = self._runs.get(user_id)
        if info:
            info["thread"].join(timeout)