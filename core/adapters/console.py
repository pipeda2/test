"""
Консольный адаптер — для локального тестирования.
"""
from core.models import IncomingMessage
from .base import SourceAdapter


class ConsoleAdapter(SourceAdapter):
    source = "console"

    def __init__(self, service, user_id: str):
        super().__init__(service)
        self.user_id = user_id

    def start(self):
        print(f"[console] вы вошли как '{self.user_id}'. Выход: 'exit'.")
        while True:
            try:
                text = input(f"[{self.user_id}] > ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            if not text:
                continue
            if text.lower() in ("exit", "выход", "quit"):
                return
            for reply in self.service.handle(
                    IncomingMessage("console", self.user_id, text)):
                self.send(reply)

    def send(self, msg):
        print(f"Бот: {msg.text}")