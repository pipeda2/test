"""
Адаптер мессенджера MAX с поддержкой inline-кнопок и callback.

- Принимает текстовые сообщения (MessageCreated) и нажатия inline-кнопок (MessageCallback).
- chat_id берётся из event.message.recipient.chat_id.
- Ответы с кнопками (OutgoingMessage.buttons) собираются через InlineKeyboardBuilder
  и отправляются как attachments.
- Метод send() потокобезопасно отправляет сообщения из фонового потока операции
  (через asyncio.run_coroutine_threadsafe) и тоже поддерживает кнопки.
"""
import asyncio
import logging

from maxapi import Bot, Dispatcher, F
from maxapi.types import (
    MessageCreated,
    MessageCallback,
    CallbackButton,
)
from maxapi.utils.inline_keyboard import InlineKeyboardBuilder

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

    # ================================================================
    # Запуск polling
    # ================================================================
    def start(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        self.bot = Bot(token=self.token)
        self.dp = Dispatcher()

        # Подписываемся на текстовые сообщения и нажатия inline-кнопок
        self.dp.message_created(F.message.body.text)(self._on_message)
        self.dp.message_callback()(self._on_callback)

        log.info("MAX-адаптер запущен (polling)")
        try:
            self.loop.run_until_complete(self.dp.start_polling(self.bot))
        except Exception:
            log.exception("MAX polling завершился с ошибкой")
        finally:
            self.loop.close()

    # ================================================================
    # Входящее текстовое сообщение
    # ================================================================
    async def _on_message(self, event: MessageCreated):
        text = (event.message.body.text or "").strip()
        if not text:
            return

        chat_id = str(event.message.recipient.chat_id)
        log.debug("MAX in  chat=%s text=%r", chat_id, text)

        # service.handle синхронный → в пул потоков, чтобы не блокировать event loop
        replies = await asyncio.to_thread(
            self.service.handle,
            IncomingMessage("max", chat_id, text),
        )

        for reply in replies:
            await self._send_reply(chat_id, reply)

    # ================================================================
    # Нажатие inline-кнопки (callback)
    # ================================================================
    async def _on_callback(self, event: MessageCallback):
        payload = event.callback.payload or ""
        if not payload:
            await event.answer(notification="Пустой payload")
            return

        chat_id = str(event.message.recipient.chat_id)
        log.debug("MAX callback chat=%s payload=%r", chat_id, payload)

        replies = await asyncio.to_thread(
            self.service.handle,
            IncomingMessage("max", chat_id, payload),
        )

        for reply in replies:
            await self._send_reply(chat_id, reply)

        # Подтверждаем нажатие (убирает индикатор загрузки с кнопки)
        await event.answer()

    # ================================================================
    # Сборка клавиатуры
    # ================================================================
    def _build_markup(self, text: str, buttons: list[dict] | None):
        """
        Собирает InlineKeyboardBuilder из reply.buttons.
        Если кнопок нет, но в тексте есть «(да/нет)» — добавляет Да/Нет.
        """
        if not buttons and "да/нет" not in (text or "").lower():
            return None

        builder = InlineKeyboardBuilder()

        if buttons:
            row = []
            for b in buttons:
                row.append(CallbackButton(text=b["text"], payload=b["payload"]))
                if len(row) == 2:
                    builder.row(*row)
                    row = []
            if row:
                builder.row(*row)
        else:
            builder.row(
                CallbackButton(text="Да", payload="да"),
                CallbackButton(text="Нет", payload="нет"),
            )

        return builder.as_markup()

    # ================================================================
    # Отправка ответа (из event loop)
    # ================================================================
    async def _send_reply(self, chat_id: str, reply: OutgoingMessage):
        markup = self._build_markup(reply.text, reply.buttons)
        if markup is not None:
            await self.bot.send_message(
                chat_id=chat_id,
                text=reply.text,
                attachments=[markup],
            )
        else:
            await self.bot.send_message(chat_id=chat_id, text=reply.text)
        log.debug("MAX out chat=%s text=%r", chat_id, reply.text)

    # ================================================================
    # Потокобезопасная отправка из фонового потока операции (ctx.send)
    # ================================================================
    async def _send_async(self, chat_id: str, text: str, buttons: list[dict] | None):
        markup = self._build_markup(text, buttons)
        if markup is not None:
            await self.bot.send_message(
                chat_id=chat_id,
                text=text,
                attachments=[markup],
            )
        else:
            await self.bot.send_message(chat_id=chat_id, text=text)
        log.debug("MAX out (async) chat=%s text=%r", chat_id, text)

    def send(self, msg: OutgoingMessage):
        if not self.bot or not self.loop:
            log.warning("MAX-адаптер ещё не запущен, сообщение пропущено")
            return
        try:
            coro = self._send_async(msg.external_id, msg.text, msg.buttons)
            asyncio.run_coroutine_threadsafe(coro, self.loop)
        except Exception:
            log.exception("Не удалось отправить сообщение в MAX")