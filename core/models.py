"""
Модели сообщений — единственный контракт между адаптером и ядром.
"""
from dataclasses import dataclass, field


@dataclass
class IncomingMessage:
    """Сообщение от пользователя."""
    source: str               # "max"
    external_id: str          # chat_id в MAX
    text: str
    meta: dict = field(default_factory=dict)


@dataclass
class OutgoingMessage:
    """Ответ, который ядро возвращает адаптеру для доставки."""
    source: str
    external_id: str
    text: str
    meta: dict = field(default_factory=dict)
    buttons: list[dict] = field(default_factory=list)  # [{"text": "...", "payload": "..."}]