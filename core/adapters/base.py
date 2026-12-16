"""
Базовый класс адаптера канала.
"""
from core.models import IncomingMessage, OutgoingMessage


class SourceAdapter:
    source = None

    def __init__(self, service):
        self.service = service

    def start(self):
        """Блокирующий цикл приёма сообщений. Запускается в отдельном потоке."""
        raise NotImplementedError

    def send(self, msg: OutgoingMessage):
        """Доставка одного исходящего сообщения. Может вызываться из чужого потока."""
        raise NotImplementedError