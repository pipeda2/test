"""
Операция «ИИ-ассистент».

Через Dispatcher не запускается (interactive=True). Реальная логика
обработки запроса ИИ — в ChatService._handle_ai(). Этот класс нужен,
чтобы:
  - операция была в каталоге (видна в !операции и match_operation);
  - к её id привязывались сообщения в журнале `messages`;
  - пользователь мог явно вызвать её словом «ии» / «ассистент».
"""
from .base import BaseOperation


class AIAssistantOperation(BaseOperation):
    code = "ai_assistant"
    name = "ИИ-ассистент"
    interactive = True
    keywords = "ии,ии-ассистент,ассистент,нейросеть,ai,assistant,помощник"

    def run(self):
        return "handled interactively"