"""
Обёртка над Yandex AI Studio (OpenAI-совместимый API).

Конфигурация через переменные окружения:
    YANDEX_API_KEY    — API-ключ сервисного аккаунта (обязателен)
    YANDEX_FOLDER_ID  — идентификатор каталога Yandex Cloud (обязателен)
    YANDEX_MODEL      — имя модели, по умолчанию "yandexgpt/latest"
    YANDEX_API_URL    — базовый URL, по умолчанию "https://ai.api.cloud.yandex.net/v1"
    YANDEX_TIMEOUT    — таймаут в секундах, по умолчанию 30

Если ключ или folder_id не заданы — возвращается текст-заглушка,
исключение наружу не пробрасывается.
"""
import logging
import os

import requests

log = logging.getLogger("ai")


class AIClient:
    def __init__(self):
        self.api_url = os.getenv(
            "YANDEX_API_URL", "https://ai.api.cloud.yandex.net/v1"
        ).rstrip("/")
        self.api_key = os.getenv("YANDEX_API_KEY")
        self.folder_id = os.getenv("YANDEX_FOLDER_ID")
        self.model_name = os.getenv("YANDEX_MODEL", "yandexgpt/latest")
        self.timeout = int(os.getenv("YANDEX_TIMEOUT", "30"))

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.folder_id)

    def _model_uri(self) -> str:
        """Yandex AI Studio требует folder-scoped URI модели."""
        return f"gpt://{self.folder_id}/{self.model_name}"

    def ask(self, user_name: str | None, text: str,
            history: list[dict] | None = None) -> str:
        """
        Отправить запрос в YandexGPT и вернуть текст ответа.

        :param user_name: имя пользователя (для системного промпта)
        :param text:      текущее сообщение пользователя
        :param history:   опциональная история [{"role": "...", "content": "..."}]
        """
        if not self.enabled:
            return ("ИИ-ассистент не настроен: не заданы YANDEX_API_KEY "
                    "и/или YANDEX_FOLDER_ID. Обратитесь к администратору.")

        system = (
            "Ты — дружелюбный ИИ-ассистент в корпоративном чат-боте. "
            "Отвечай кратко и по делу на русском языке. "
            f"Имя пользователя: {user_name or 'неизвестно'}."
        )
        messages = [{"role": "system", "content": system}]
        if history:
            messages.extend(history[-10:])   # последние 10 реплик
        messages.append({"role": "user", "content": text})

        try:
            r = requests.post(
                f"{self.api_url}/chat/completions",
                headers={
                    # Yandex AI Studio использует Api-Key, не Bearer
                    "Authorization": f"Api-Key {self.api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self._model_uri(),
                    "messages": messages,
                    "temperature": 0.4,
                    "max_tokens": 2000,
                },
                timeout=self.timeout,
            )
            r.raise_for_status()
            data = r.json()
            answer = data["choices"][0]["message"]["content"].strip()
            return answer or "Не удалось получить ответ от ИИ."
        except Exception:
            log.exception("Ошибка запроса к Yandex AI Studio")
            return "ИИ-ассистент временно недоступен. Попробуйте позже."