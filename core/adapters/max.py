"""
Операция «Заявка на подключение интернета/ТВ».
Полностью автономна: шаги, валидация, редактирование, запись в БД, кнопки.
"""
import re
from .base import BaseOperation


SERVICES = {
    "1": "интернет",
    "2": "тв",
    "3": "интернет+тв",
    "интернет": "интернет",
    "тв": "тв",
    "телевидение": "тв",
    "интернет+тв": "интернет+тв",
    "интернет и тв": "интернет+тв",
    "только интернет": "интернет",
    "только тв": "тв",
}


class ZayavkaOperation(BaseOperation):
    code = "zayavka"
    name = "Заявка на подключение интернета и ТВ"
    keywords = ("заявка,подключить интернет,подключение интернета,"
                "подключить тв,оставить заявку")
    interactive = False

    @staticmethod
    def normalize_phone(s: str):
        digits = re.sub(r"\D", "", s or "")
        if len(digits) == 11 and digits[0] in ("7", "8"):
            return "+7" + digits[1:]
        if len(digits) == 10:
            return "+7" + digits
        return None

    @staticmethod
    def valid_name(s: str) -> bool:
        s = (s or "").strip()
        return 2 <= len(s) <= 100 and bool(re.search(r"[А-Яа-яA-Za-z]", s))

    @staticmethod
    def valid_address(s: str) -> bool:
        return 5 <= len((s or "").strip()) <= 200

    @classmethod
    def parse_service(cls, text: str):
        t = (text or "").lower().strip()
        if not t:
            return None

        # Если указано «интернет и тв» / «интернет+тв»
        if "интернет" in t and ("тв" in t or "телевид" in t):
            return "интернет+тв"
        if t in SERVICES:
            return SERVICES[t]
        if "интернет" in t:
            return "интернет"
        if "тв" in t or "телевид" in t:
            return "тв"
        return None

    def run(self):
        db = self.ctx.db
        run_id = self.ctx.run_id
        user_id = self.ctx.user_id

        z = db.get_zayavka_by_run(run_id)
        if not z:
            z = db.create_zayavka(run_id, user_id)

        # Предзаполнение из params (от ИИ-агента)
        params = self.ctx.params or {}
        updates = {}
        if params.get("service"):
            val = self.parse_service(str(params["service"]))
            if val:
                updates["service"] = val
        if params.get("full_name") and self.valid_name(params["full_name"]):
            updates["full_name"] = params["full_name"].strip()
        if params.get("address") and self.valid_address(params["address"]):
            updates["address"] = params["address"].strip()
        if params.get("phone"):
            p = self.normalize_phone(params["phone"])
            if p:
                updates["phone"] = p

        # Также пробуем извлечь услугу из исходного текста запроса (requested_query)
        if not updates.get("service"):
            run = db.get_run(run_id)
            if run and run["requested_query"]:
                val = self.parse_service(run["requested_query"])
                if val:
                    updates["service"] = val

        if updates:
            db.update_zayavka(run_id, **updates)

        self._goto_next_step(run_id)

        while True:
            kind, value = self.ctx.wait_input(timeout=300.0)
            if kind == "stop":
                self.ctx.end("Заявка отменена", status="stopped")
                return "Заявка отменена"
            if kind == "timeout":
                self.ctx.end("Заявка закрыта по таймауту", status="stopped")
                return "Таймаут ожидания ввода"

            if kind == "callback":
                self._handle_callback(value)
            else:
                self._handle_text(value)

            if self._is_finished(run_id):
                res = self._final_result(run_id)
                self.ctx.end(res, status="completed")
                return res

    def _is_finished(self, run_id) -> bool:
        z = self.ctx.db.get_zayavka_by_run(run_id)
        return bool(z and z["status"] in ("confirmed", "cancelled"))

    def _final_result(self, run_id) -> str:
        z = self.ctx.db.get_zayavka_by_run(run_id)
        if z["status"] == "confirmed":
            return f"Заявка подтверждена! Телефон: {z['phone']}"
        return "Заявка отменена"

    def _goto_next_step(self, run_id):
        db = self.ctx.db
        z = db.get_zayavka_by_run(run_id)
        if not z["service"]:
            db.update_zayavka(run_id, status="service")
            self.ctx.send(
                "Какую услугу хотите подключить?",
                buttons=[
                    {"text": "Интернет", "payload": "zayavka:service:интернет"},
                    {"text": "ТВ", "payload": "zayavka:service:тв"},
                    {"text": "Интернет + ТВ", "payload": "zayavka:service:интернет+тв"},
                ],
            )
        elif not z["full_name"]:
            db.update_zayavka(run_id, status="full_name")
            self.ctx.send("Укажите ФИО (например: Иванов Иван Иванович).")
        elif not z["address"]:
            db.update_zayavka(run_id, status="address")
            self.ctx.send("Укажите адрес подключения (город, улица, дом, квартира).")
        elif not z["phone"]:
            db.update_zayavka(run_id, status="phone")
            self.ctx.send("Укажите контактный телефон (+7XXXXXXXXXX или 8XXXXXXXXXX).")
        else:
            db.update_zayavka(run_id, status="confirm")
            self._send_confirm(run_id)

    def _send_confirm(self, run_id):
        z = self.ctx.db.get_zayavka_by_run(run_id)
        self.ctx.send(
            f"Проверьте данные заявки:\n"
            f"• Услуга: {z['service']}\n"
            f"• ФИО: {z['full_name']}\n"
            f"• Адрес: {z['address']}\n"
            f"• Телефон: {z['phone']}\n\n"
            f"Всё верно?",
            buttons=[
                {"text": "Подтвердить", "payload": "zayavka:confirm"},
                {"text": "Изменить услугу", "payload": "zayavka:edit:service"},
                {"text": "Изменить ФИО", "payload": "zayavka:edit:full_name"},
                {"text": "Изменить адрес", "payload": "zayavka:edit:address"},
                {"text": "Изменить телефон", "payload": "zayavka:edit:phone"},
                {"text": "Отменить", "payload": "zayavka:cancel"},
            ],
        )

    def _handle_callback(self, payload: str):
        db = self.ctx.db
        run_id = self.ctx.run_id

        if payload.startswith("zayavka:edit:"):
            field = payload.split(":")[-1]
            db.update_zayavka(run_id, status=field)
            if field == "service":
                self.ctx.send(
                    "Выберите новую услугу:",
                    buttons=[
                        {"text": "Интернет", "payload": "zayavka:service:интернет"},
                        {"text": "ТВ", "payload": "zayavka:service:тв"},
                        {"text": "Интернет + ТВ", "payload": "zayavka:service:интернет+тв"},
                    ],
                )
            elif field == "full_name":
                self.ctx.send("Введите новое ФИО:")
            elif field == "address":
                self.ctx.send("Введите новый адрес:")
            elif field == "phone":
                self.ctx.send("Введите новый телефон (+7XXXXXXXXXX):")
            return

        if payload.startswith("zayavka:service:"):
            val = self.parse_service(payload.split(":")[-1])
            if val:
                db.update_zayavka(run_id, service=val)
                self._goto_next_step(run_id)
            return

        if payload == "zayavka:confirm":
            db.update_zayavka(run_id, status="confirmed")
            return

        if payload == "zayavka:cancel":
            db.update_zayavka(run_id, status="cancelled")
            return

    def _handle_text(self, text: str):
        db = self.ctx.db
        run_id = self.ctx.run_id
        z = db.get_zayavka_by_run(run_id)
        step = z["status"]

        if step == "service":
            val = self.parse_service(text)
            if not val:
                self.ctx.send(
                    "Выберите услугу: интернет, тв или интернет+тв.",
                    buttons=[
                        {"text": "Интернет", "payload": "zayavka:service:интернет"},
                        {"text": "ТВ", "payload": "zayavka:service:тв"},
                        {"text": "Интернет + ТВ", "payload": "zayavka:service:интернет+тв"},
                    ],
                )
                return
            db.update_zayavka(run_id, service=val)
            self._goto_next_step(run_id)
            return

        if step == "full_name":
            if not self.valid_name(text):
                self.ctx.send("ФИО слишком короткое/некорректное. Введите ФИО (2–100 символов):")
                return
            db.update_zayavka(run_id, full_name=text.strip())
            self._goto_next_step(run_id)
            return

        if step == "address":
            if not self.valid_address(text):
                self.ctx.send("Адрес слишком короткий. Введите адрес (город, улица, дом, кв.):")
                return
            db.update_zayavka(run_id, address=text.strip())
            self._goto_next_step(run_id)
            return

        if step == "phone":
            p = self.normalize_phone(text)
            if not p:
                self.ctx.send("Некорректный телефон. Формат: +7XXXXXXXXXX или 8XXXXXXXXXX.")
                return
            db.update_zayavka(run_id, phone=p)
            self._goto_next_step(run_id)
            return

        if step == "confirm":
            low = text.lower().strip()
            if low in ("да", "подтвердить", "верно", "yes"):
                db.update_zayavka(run_id, status="confirmed")
            elif low in ("нет", "отмена", "отменить", "no"):
                db.update_zayavka(run_id, status="cancelled")
            else:
                self.ctx.send(
                    "Подтвердите заявку кнопкой ниже или напишите «да» / «отмена».",
                    buttons=[
                        {"text": "Подтвердить", "payload": "zayavka:confirm"},
                        {"text": "Отменить", "payload": "zayavka:cancel"},
                    ],
                )
            return