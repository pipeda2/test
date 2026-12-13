import logging

class OperationStopped(Exception):
    pass

class OperationContext:
    def __init__(self, run_id, stop_event, db, logger):
        self.run_id = run_id
        self.stop_event = stop_event
        self.db = db
        self.logger = logger

    def check_stop(self):
        if self.stop_event.is_set():
            raise OperationStopped()
        run = self.db.get_run(self.run_id)
        if run and run["status"] == "stopping":
            self.stop_event.set()
            raise OperationStopped()

    def log(self, msg):
        self.logger.info("[run %s] %s", self.run_id, msg)

class BaseOperation:
    code = None
    name = None
    def __init__(self, ctx): self.ctx = ctx
    def run(self) -> str: raise NotImplementedError