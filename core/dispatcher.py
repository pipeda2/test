"""
Диспетчер операций.
"""
import importlib
import logging
import threading

from operations.base import OperationContext, OperationStopped


log = logging.getLogger("dispatcher")


class Dispatcher:
    def __init__(self, db, on_finished=None, ai_client=None):
        self.db = db
        self._lock = threading.RLock()
        self._runs = {}
        self.on_finished = on_finished
        self.ai_client = ai_client          # <-- ссылка на AIClient (может быть None)

    def is_busy(self, user_id):
        with self._lock:
            info = self._runs.get(user_id)
            return info is not None and info["thread"].is_alive()

    def get_active(self, user_id):
        with self._lock:
            info = self._runs.get(user_id)
            if info and info["thread"].is_alive():
                return info
            return None

    def find_unfinished(self, user_id):
        active = self.get_active(user_id)
        if active:
            return {
                "op_row": active["op_row"],
                "cls": active["op"].__class__,
                "draft": None,
                "active": True,
            }
        for op_row in self.db.list_operations():
            if op_row["interactive"]:
                continue
            try:
                module = importlib.import_module(op_row["module"])
                cls = getattr(module, op_row["class_name"])
            except Exception:
                continue
            if not hasattr(cls, "get_unfinished"):
                continue
            try:
                draft = cls.get_unfinished(self.db, user_id)
            except Exception:
                log.exception("get_unfinished failed for %s", op_row["code"])
                draft = None
            if draft:
                return {"op_row": op_row, "cls": cls, "draft": draft, "active": False}
        return None

    def _make_ctx(self, run_id, user_id, stop_event, params, send_cb):
        return OperationContext(
            run_id=run_id,
            user_id=user_id,
            stop_event=stop_event,
            db=self.db,
            logger=log,
            params=params or {},
            send_cb=send_cb,
            ai_client=self.ai_client,       # <-- прокидываем ИИ в контекст
        )

    def start(self, user_id, op_row, query, params=None, send_cb=None):
        with self._lock:
            if self.is_busy(user_id):
                raise RuntimeError("У пользователя уже выполняется операция")
            if op_row["interactive"]:
                raise RuntimeError("Интерактивные операции через Dispatcher не запускаются")

            run_id = self.db.create_run(user_id, op_row["id"], query)
            stop_event = threading.Event()
            ctx = self._make_ctx(run_id, user_id, stop_event, params, send_cb)

            module = importlib.import_module(op_row["module"])
            cls = getattr(module, op_row["class_name"])
            op = cls(ctx)

            t = threading.Thread(
                target=self._run,
                args=(op, ctx, run_id, user_id, stop_event),
                daemon=True,
            )
            self._runs[user_id] = {
                "run_id": run_id,
                "thread": t,
                "stop_event": stop_event,
                "ctx": ctx,
                "op": op,
                "op_row": op_row,
            }
            self.db.set_run_status(run_id, "running")
            t.start()
            return run_id

    def start_resume(self, user_id, found, send_cb=None):
        if found.get("active"):
            return None
        op_row = found["op_row"]
        draft = found["draft"]
        run_id = draft["run_id"]

        stop_event = threading.Event()
        ctx = self._make_ctx(run_id, user_id, stop_event, {}, send_cb)
        module = importlib.import_module(op_row["module"])
        cls = getattr(module, op_row["class_name"])
        op = cls(ctx)

        t = threading.Thread(
            target=self._run,
            args=(op, ctx, run_id, user_id, stop_event),
            daemon=True,
        )
        with self._lock:
            self._runs[user_id] = {
                "run_id": run_id,
                "thread": t,
                "stop_event": stop_event,
                "ctx": ctx,
                "op": op,
                "op_row": op_row,
            }
        self.db.set_run_status(run_id, "running")
        t.start()
        return run_id

    def _run(self, op, ctx, run_id, user_id, stop_event):
        status, result = "failed", None
        try:
            result = op.run()
            status = ctx._final_status or ("stopped" if stop_event.is_set() else "completed")
            if result is None:
                result = ctx._final_result or ""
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

    def route_input(self, user_id, kind, value) -> bool:
        with self._lock:
            info = self._runs.get(user_id)
            if not info or not info["thread"].is_alive():
                return False
            info["ctx"].push_input(kind, value)
            return True

    def request_stop(self, user_id):
        with self._lock:
            info = self._runs.get(user_id)
            if not info or not info["thread"].is_alive():
                return None
            self.db.set_run_status(info["run_id"], "stopping")
            info["stop_event"].set()
            return info["run_id"]

    def request_stop_by_run(self, run_id):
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