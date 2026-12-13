"""
Адаптер мессенджера MAX для универсального ядра чат-бота.

Использует библиотеку maxapi (https://github.com/love-apples/maxapi).
Библиотека асинхронная, поэтому:
  - start() запускает собственный event loop в отдельном потоке;
  - send() безопасно отправляет сообщение из любого потока через
    asyncio.run_coroutine_threadsafe.
"""
import asyncio
import logging
from maxapi import Bot, Dispatcher, F
from maxapi.types import MessageCreated

from itvkom.models import IncomingMessage, OutgoingMessage
from .base import SourceAdapter

log = logging.getLogger("max")


class MaxAdapter(SourceAdapter):
    source = "max"

    def __init__(self, service, token: str):
        """
        :param service: экземпляр ChatService (ядро)
        :param token:   токен бота MAX (можно также задать через MAX_BOT_TOKEN)
        """
        super().__init__(service)
        self.token = token
        self.bot: Bot | None = None
        self.dp: Dispatcher | None = None
        self.loop: asyncio.AbstractEventLoop | None = None

    # ------------------------------------------------------------------
    # Запуск: поднимаем event loop и polling
    # ------------------------------------------------------------------
    def start(self):
        """Блокирующий цикл приёма сообщений. Запускается в отдельном потоке."""
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        self.bot = Bot(token=self.token)
        self.dp = Dispatcher()

        # Подписываемся на все сообщения, содержащие текст.
        # Фильтр F.message.body.text отсекает вложения без текста.
        self.dp.message_created(F.message.body.text)(self._on_message)

        log.info("MAX-адаптер запущен (polling)")
        try:
            self.loop.run_until_complete(self.dp.start_polling(self.bot))
        except Exception:
            log.exception("MAX polling завершился с ошибкой")
        finally:
            self.loop.close()

    # ------------------------------------------------------------------
    # Обработчик входящих сообщений
    # ------------------------------------------------------------------
    async def _on_message(self, event: MessageCreated):
        """
        Асинхронный хендлер maxapi. Вызывается библиотекой в её event loop.
        """
        text = (event.message.body.text or "").strip()
        if not text:
            return

        # В MAX сообщение приходит в чат (chat_id).
        # Для личных диалогов chat_id однозначно соответствует пользователю.
        chat_id = str(event.chat_id)
        log.debug("MAX in  chat=%s text=%r", chat_id, text)

        # Синхронный service.handle запускаем в пуле потоков,
        # чтобы не блокировать event loop библиотеки.
        replies = await asyncio.to_thread(
            self.service.handle,
            IncomingMessage("max", chat_id, text),
        )

        for reply in replies:
            await self.bot.send_message(chat_id=chat_id, text=reply.text)
            log.debug("MAX out chat=%s text=%r", chat_id, reply.text)

    # ------------------------------------------------------------------
    # Отправка исходящего сообщения (из любого потока)
    # ------------------------------------------------------------------
    def send(self, msg: OutgoingMessage):
        """
        Доставка сообщения пользователю MAX.

        Может вызываться из потока диспетчера операций (уведомление
        о завершении). Поэтому используем run_coroutine_threadsafe —
        это потокобезопасный способ поставить корутину в чужой event loop.
        """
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