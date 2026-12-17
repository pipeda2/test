"""
Обёртка над Yandex AI Studio (OpenAI-совместимый API).

Методы:
  ask(...)   — свободный ответ;
  route(...) — определение intent (zayavka / none / off_topic);
  nudge(...) — реплика ИИ-агента, если пользователь во время операции
               вводит что-то не по шагу или пытается отвлечься.
"""
import json
import logging
import os

import requests

log = logging.getLogger("ai")


SYSTEM_ROUTER = """Ты — ИИ-агент компании, которая подключает интернет и ТВ.
Ты общаешься ТОЛЬКО на темы, связанные с подключением интернета, ТВ,
тарифами, оборудованием и оставлением заявки. На любые другие темы
(политика, погода, программирование, личные вопросы и т.п.) отвечай
коротким отказом и не развивай тему.

Твоя задача — определить намерение пользователя и вернуть СТРОГО JSON
без пояснений и без markdown-обёртки, вида:
{
  "intent": "<код операции или off_topic или none>",
  "confidence": <число от 0 до 1>,
  "reply": "<короткий ответ пользователю, если операция не запускается>",
  "args": { ... }
}

Доступные операции (intent):
  zayavka  — пользователь хочет оставить заявку на подключение интернета/ТВ;
             args: {"service": "интернет|тв|интернет+тв", "address": "...", "phone": "..."}
  none     — вопрос по теме (тарифы, оборудование, сроки), но не заявка;
             reply — ответ по существу;
  off_topic — тема не связана с подключением услуг;
              reply — короткий отказ.

Правила:
  - Если пользователь явно просит оставить заявку или говорит «хочу подключить» —
    intent = "zayavka". В args заполни то, что удалось извлечь из текста;
    отсутствующие поля оставь пустыми строками.
  - Если пользователь просто спрашивает про условия/тарифы/сроки — intent = "none".
  - Если тема посторонняя — intent = "off_topic".
  - confidence — твоя уверенность в выборе intent (0..1).
"""


SYSTEM_NUDGE = """Ты — ИИ-агент компании (интернет и ТВ).
Пользователь сейчас проходит пошаговое оформление заявки.
Он ввёл текст, который не подходит к текущему шагу, или пытается уйти в сторону.
Напиши ОДНО короткое сообщение (1–2 предложения) на русском языке:
  - вежливо напомни, какой шаг сейчас и что нужно ввести (используй переданные
    step_name и expected);
  - попроси не отвлекаться и вернуться к оформлению заявки;
  - если попыток уже много (invalid_count >= 2), предложи нажать кнопку
    «Завершить» или написать «отмена», если передумал.
Не отвечай на постороннюю тему и не шути. Только текст, без JSON и без кавычек.
"""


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
        return f"gpt://{self.folder_id}/{self.model_name}"

    def _chat(self, system: str, user_text: str, history=None,
              temperature=0.2, max_tokens=1000) -> str:
        messages = [{"role": "system", "content": system}]
        if history:
            messages.extend(history[-10:])
        messages.append({"role": "user", "content": user_text})

        r = requests.post(
            f"{self.api_url}/chat/completions",
            headers={
                "Authorization": f"Api-Key {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self._model_uri(),
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            },
            timeout=self.timeout,
        )
        r.raise_for_status()
        data = r.json()
        return data["choices"][0]["message"]["content"].strip()

    def ask(self, user_name, text, history=None) -> str:
        if not self.enabled:
            return ("ИИ-ассистент не настроен: не заданы YANDEX_API_KEY "
                    "и/или YANDEX_FOLDER_ID.")
        system = (SYSTEM_ROUTER +
                  f"\nИмя пользователя: {user_name or 'неизвестно'}. "
                  "Верни только текстовый ответ без JSON.")
        try:
            return self._chat(system, text, history=history) \
                or "Не удалось получить ответ."
        except Exception:
            log.exception("Ошибка запроса к Yandex AI Studio (ask)")
            return "ИИ-ассистент временно недоступен."

    def route(self, user_name, text, history=None) -> dict:
        default = {"intent": "none", "confidence": 0.0,
                   "reply": "ИИ-ассистент временно недоступен.",
                   "args": {}}
        if not self.enabled:
            default["reply"] = ("ИИ-ассистент не настроен: не заданы "
                                "YANDEX_API_KEY / YANDEX_FOLDER_ID.")
            return default

        system = SYSTEM_ROUTER + f"\nИмя пользователя: {user_name or 'неизвестно'}."
        try:
            raw = self._chat(system, text, history=history, temperature=0.0)
            data = self._parse_json(raw)
            if not isinstance(data, dict) or "intent" not in data:
                raise ValueError("Некорректный JSON от LLM")
            data.setdefault("confidence", 0.0)
            data.setdefault("reply", "")
            data.setdefault("args", {})
            data["confidence"] = float(data["confidence"])
            return data
        except Exception:
            log.exception("Ошибка маршрутизации запроса (route)")
            return default

    def nudge(self, step_name: str, expected: str, user_text: str,
              invalid_count: int = 0) -> str:
        """
        Короткая реплика ИИ, если пользователь отвлекается/вводит не то
        во время активной пошаговой операции.
        """
        fallback = (
            f"Сейчас оформление заявки: {expected}. "
            f"Пожалуйста, введите данные или напишите «отмена»."
        )
        if not self.enabled:
            return fallback
        prompt = (
            f"Текущий шаг: {step_name}\n"
            f"Ожидается: {expected}\n"
            f"Неверных попыток подряд: {invalid_count}\n"
            f"Пользователь написал: {user_text!r}"
        )
        try:
            ans = self._chat(SYSTEM_NUDGE, prompt, temperature=0.3, max_tokens=150)
            return ans or fallback
        except Exception:
            log.exception("Ошибка запроса к Yandex AI Studio (nudge)")
            return fallback

    @staticmethod
    def _parse_json(raw: str) -> dict:
        s = raw.strip()
        if s.startswith("```"):
            s = s.strip("`")
            if s.lower().startswith("json"):
                s = s[4:]
            s = s.strip()
        start, end = s.find("{"), s.rfind("}")
        if start != -1 and end != -1:
            s = s[start:end + 1]
        return json.loads(s)