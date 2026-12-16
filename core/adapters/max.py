"""
Адаптер мессенджера MAX на базе библиотеки maxapi
(https://github.com/love-apples/maxapi).

Библиотека асинхронная, поэтому:
  - start() запускает собственный event loop в отдельном потоке;
  - send() потокобезопасно планирует корутину через run_coroutine_threadsafe.
"""
import asyncio
import logging

from maxapi import Bot, Dispatcher, F
from maxapi.types import MessageCreated

from core.models import IncomingMessage, OutgoingMessage
from .base import SourceAdapter


log = logging.getLogger("max")


class MaxAdapter(SourceAdapter):
    source = "max"

    def __init__(self, service, token: str):
        super().__init__(service)
        self.token = token
        self.bot = None
        self.dp = None
        self.loop = None

    def start(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        self.bot = Bot(token=self.token)
        self.dp = Dispatcher()

        self.dp.message_created(F.message.body.text)(self._on_message)

        log.info("MAX-адаптер запущен (polling)")
        try:
            self.loop.run_until_complete(self.dp.start_polling(self.bot))
        except Exception:
            log.exception("MAX polling завершился с ошибкой")
        finally:
            self.loop.close()

    async def _on_message(self, event: MessageCreated):
        text = (event.message.body.text or "").strip()
        if not text:
            return

        #chat_id = str(event.chat_id)
        chat_id = str(event.message.recipient.chat_id)
        log.debug("MAX in  chat=%s text=%r", chat_id, text)

        replies = await asyncio.to_thread(
            self.service.handle,
            IncomingMessage("max", chat_id, text),
        )

        for reply in replies:
            await self.bot.send_message(chat_id=chat_id, text=reply.text)
            log.debug("MAX out chat=%s text=%r", chat_id, reply.text)

    def send(self, msg: OutgoingMessage):
        if not self.bot or not self.loop:
            log.warning("MAX-адаптер ещё не запущен, сообщение пропущено")
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self.bot.send_message(chat_id=msg.external_id, text=msg.text),
                self.loop,
            )
            log.debug("MAX out (async) chat=%s text=%r", msg.external_id, msg.text)
        except Exception:
            log.exception("Не удалось отправить сообщение в MAX")