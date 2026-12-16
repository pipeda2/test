"""
Адаптер IP-телефонии (Asterisk): webhook.

Принимает POST /asterisk/incoming с телом {"caller": "...", "text": "..."}.
Текст распознаётся снаружи (STT), ответы ядра возвращаются в {"replies": [...]},
которые AGI/ARI-скрипт проигрывает через TTS.

Follow-up уведомления (завершение операции) уходят в send() — там нужно
подставить ваш канал (SMS/push/повторный звонок).
"""
import logging
from fastapi import FastAPI
from pydantic import BaseModel
import uvicorn

from core.models import IncomingMessage
from .base import SourceAdapter


log = logging.getLogger("asterisk")


class CallEvent(BaseModel):
    caller: str
    text: str


class AsteriskAdapter(SourceAdapter):
    source = "asterisk"

    def __init__(self, service, port: int = 8001):
        super().__init__(service)
        self.port = port

    def start(self):
        app = FastAPI()
        adapter = self

        @app.post("/asterisk/incoming")
        def incoming(ev: CallEvent):
            msg = IncomingMessage("asterisk", ev.caller, ev.text)
            replies = adapter.service.handle(msg)
            return {"replies": [r.text for r in replies]}

        uvicorn.run(app, host="0.0.0.0", port=self.port, log_level="warning")

    def send(self, msg):
        # Уведомления приходят, когда звонка уже нет.
        # Здесь — лог-заглушка; подставьте ваш канал (SMS / push / originate).
        log.info("[follow-up -> %s] %s", msg.external_id, msg.text)