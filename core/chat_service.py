"""
Универсальное ядро чат-бота.

Ядро НЕ содержит бизнес-логики конкретных операций. Вся логика заявки,
отчётов и т.д. находится в `operations/*.py`. Здесь только:
  - онбординг (hello);
  - базовые команды (стоп, статус, ии);
  - админ-команды;
  - маршрутизация ввода в активную операцию через Dispatcher;
  - fallback на ИИ-агента (Yandex AI Studio);
  - журналирование всех in/out сообщений.
"""
import logging

from core.models import IncomingMessage, OutgoingMessage


log = logging.getLogger("service")


class ChatService:
    def __init__(self, db, dispatcher, loader=None, ai_client=None):
        self.db = db
        self.dispatcher = dispatcher
        self.loader = loader
        self.ai = ai_client
        self.adapters = {}
        self.pending_confirm = set()
        dispatcher.on_finished = self._on_run_finished

    def register_adapter(self, source, adapter):
        self.adapters[source] = adapter

    def handle(self, msg: IncomingMessage) -> list[OutgoingMessage]:
        user = self.db.get_or_create_user(msg.source, msg.external_id)
        operation_id = self._determine_operation_id(user, msg.text)

        self.db.log_message(
            user_id=user["id"],
            operation_id=operation_id,
            direction="in",
            source=msg.source,
            external_id=msg.external_id,
            text=msg.text,
        )

        replies: list[OutgoingMessage] = []

        def reply(text: str, buttons=None):
            replies.append(OutgoingMessage(msg.source, msg.external_id, text,
                                           buttons=buttons or []))
            self.db.log_message(
                user_id=user["id"],
                operation_id=operation_id,
                direction="out",
                source=msg.source,
                external_id=msg.external_id,
                text=text,
            )

        if user["state"] == "new":
            self._start_hello(user, msg.text, reply)
        elif user["state"] == "pending_name":
            self._handle_pending_name(user, msg.text, reply)
        else:
            self._handle_ready(user, msg.text, reply)

        return replies

    def _determine_operation_id(self, user, text):
        stripped = text.strip()
        if stripped.startswith("!"):
            return None
        if user["state"] in ("new", "pending_name"):
            hello = self.db.get_operation_by_code("hello")
            return hello["id"] if hello else None

        active = self.dispatcher.get_active(user["id"])
        if active:
            return active["op_row"]["id"]

        op = self.db.match_operation(stripped)
        if op:
            return op["id"]

        ai_op = self.db.get_operation_by_code("ai_assistant")
        return ai_op["id"] if ai_op else None

    def _start_hello(self, user, first_text, reply):
        hello_op = self.db.get_operation_by_code("hello")
        if not hello_op:
            reply("Бот: операция hello не зарегистрирована.")
            return
        run_id = self.db.create_run(user["id"], hello_op["id"], first_text)
        self.db.set_run_status(run_id, "running")
        self.db.set_user_state(user["id"], "pending_name")
        reply("Здравствуйте! Я бот-диспетчер операций.")
        reply("Как я могу к вам обращаться? (введите имя)")

    def _handle_pending_name(self, user, text, reply):
        name = text.strip()
        if not name or len(name) > 50:
            reply("Пожалуйста, введите имя (1–50 символов).")
            return
        self.db.set_user_name(user["id"], name)
        run = self.db.get_hello_run_for_user(user["id"])
        if run:
            self.db.set_run_status(run["id"], "completed",
                                   f"Пользователь назвался: {name}")
        self.db.set_user_state(user["id"], "ready")
        reply(f"Приятно познакомиться, {name}!")
        reply("Могу выполнить: 'сделай отчёт', 'почисти временные', 'статус', 'стоп'. "
              "Или просто задайте вопрос — ответит ИИ-ассистент.")

    def _handle_ready(self, user, text, reply):
        t = text.lower().strip()

        # 1. Если у пользователя есть активная операция — передаём ввод ей
        active = self.dispatcher.get_active(user["id"])
        if active:
            kind = "callback" if text.startswith("zayavka:") or ":" in text else "text"
            if self.dispatcher.route_input(user["id"], kind, text):
                return

        # 2. Подтверждение стоп
        if user["id"] in self.pending_confirm:
            self.pending_confirm.discard(user["id"])
            if t in ("да", "д", "yes", "y", "1"):
                self._perform_stop(user, reply)
            else:
                reply("Остановка отменена.")
            return

        # 3. Базовые команды
        if t in ("стоп", "stop"):
            self._ask_stop(user, reply)
            return
        if t in ("статус", "status"):
            self._status(user, reply)
            return

        # 4. Управление ИИ
        if t in ("ии", "ассистент", "ai", "assistant"):
            self.db.set_user_ai_mode(user["id"], True)
            reply("ИИ-ассистент включён.")
            return
        if t in ("ии стоп", "ии выкл", "ai off", "assistant off"):
            self.db.set_user_ai_mode(user["id"], False)
            reply("ИИ-ассистент выключен.")
            return

        # 5. Админ-команды
        if user["role"] == "admin" and text.strip().startswith("!"):
            self._handle_admin(user, text, reply)
            return

        # 6. Диспетчеризация новой операции
        self._dispatch(user, text, reply)

    def _make_send_cb(self, user, source):
        """Создаёт функцию прямой отправки сообщения из потока операции."""
        adapter = self.adapters.get(source)

        def send_cb(text: str, buttons: list):
            op_id = None
            active = self.dispatcher.get_active(user["id"])
            if active:
                op_id = active["op_row"]["id"]
            self.db.log_message(
                user_id=user["id"],
                operation_id=op_id,
                direction="out",
                source=source,
                external_id=user["external_id"],
                text=text,
            )
            if adapter:
                adapter.send(OutgoingMessage(source, user["external_id"], text,
                                             buttons=buttons or []))
        return send_cb

    def _dispatch(self, user, text, reply):
        op = self.db.match_operation(text)

        if op is None:
            if self._ai_allowed_for(user):
                self._handle_ai(user, text, reply)
                return
            reply("Не удалось определить операцию. Доступно:")
            for o in self.db.list_operations():
                if not o["interactive"]:
                    reply(f"• {o['name']} (ключи: {o['keywords']})")
            return

        if self.dispatcher.is_busy(user["id"]):
            reply("У вас уже выполняется операция. Сначала остановите её ('стоп').")
            return

        send_cb = self._make_send_cb(user, user["source"])
        run_id = self.dispatcher.start(user["id"], op, text, send_cb=send_cb)
        reply(f"Запущена операция «{op['name']}» (id={run_id}). Для остановки — 'стоп'.")

    def _ask_stop(self, user, reply):
        run = self.db.get_current_run_for_user(user["id"])
        if not run:
            reply("У вас нет активных операций.")
            return
        self.pending_confirm.add(user["id"])
        reply(f"Остановить операцию «{run['operation_name']}»? (да/нет)")

    def _perform_stop(self, user, reply):
        run_id = self.dispatcher.request_stop(user["id"])
        if run_id is None:
            reply("У вас нет активных операций.")
            return
        reply("Отправлен сигнал остановки, ожидаем завершения...")
        self.dispatcher.wait_current(user["id"], timeout=15)
        run = self.db.get_run(run_id)
        reply(f"Операция остановлена (id={run_id}, статус={run['status']}).")

    def _status(self, user, reply):
        active = self.dispatcher.get_active(user["id"])
        if active:
            reply(f"Активная операция: «{active['op_row']['name']}» "
                  f"(id={active['run_id']})")
            return
        run = self.db.get_current_run_for_user(user["id"])
        if not run:
            reply("У вас нет активных операций.")
            return
        reply(f"«{run['operation_name']}» (id={run['id']}), "
              f"статус={run['status']}, старт={run['started_at']}")

    def _ai_allowed_for(self, user) -> bool:
        if self.ai is None or not self.ai.enabled:
            return False
        return self.db.get_user_ai_mode(user["id"])

    def _handle_ai(self, user, text, reply):
        route = self.ai.route(user["name"], text)
        intent = (route.get("intent") or "none").lower()
        confidence = float(route.get("confidence") or 0.0)
        args = route.get("args") or {}
        agent_reply = (route.get("reply") or "").strip()

        if intent == "off_topic":
            reply(agent_reply or "Я помогаю только по вопросам подключения интернета и ТВ.")
            return

        if confidence >= 0.6 and intent not in ("none", "off_topic"):
            op = self.db.get_operation_by_code(intent)
            if op and not op["interactive"]:
                if self.dispatcher.is_busy(user["id"]):
                    reply("У вас уже выполняется операция. Сначала остановите её ('стоп').")
                    return
                send_cb = self._make_send_cb(user, user["source"])
                run_id = self.dispatcher.start(user["id"], op, text,
                                               params=args, send_cb=send_cb)
                if agent_reply:
                    reply(agent_reply)
                reply(f"Запущена операция «{op['name']}» (id={run_id}). "
                      f"Для остановки — 'стоп'.")
                return
            if op and op["interactive"] and agent_reply:
                reply(agent_reply)
                return

        if agent_reply:
            reply(agent_reply)
        else:
            reply("Уточните, пожалуйста: вы хотите подключить интернет, ТВ "
                  "или оставить заявку на подключение?")

    def _handle_admin(self, user, text, reply):
        parts = text.strip().split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""

        if cmd == "!пользователи":
            users = self.db.list_users()
            reply(f"Пользователей: {len(users)}")
            for u in users:
                ai = "ИИ=вкл" if u["ai_mode"] else "ИИ=выкл"
                reply(f"#{u['id']} [{u['source']}] {u['external_id']} "
                      f"(name={u['name'] or '-'}, role={u['role']}, "
                      f"state={u['state']}, {ai})")

        elif cmd == "!запуски":
            runs = self.db.get_active_runs()
            if not runs:
                reply("Активных операций нет.")
            else:
                for r in runs:
                    who = r["user_name"] or r["external_id"]
                    reply(f"run#{r['id']}: «{r['operation_name']}» у {who} "
                          f"(status={r['status']}, source={r['user_source']})")

        elif cmd == "!остановить":
            try:
                rid = int(arg.strip())
            except ValueError:
                reply("Укажите run_id: !остановить 5")
                return
            ok = self.dispatcher.request_stop_by_run(rid)
            reply(f"Сигнал остановки для run#{rid} {'отправлен' if ok else 'не найден'}.")

        elif cmd == "!остановить_все":
            n = sum(1 for r in self.db.get_active_runs()
                    if self.dispatcher.request_stop_by_run(r["id"]))
            reply(f"Отправлены сигналы для {n} операций.")

        elif cmd == "!админ":
            try:
                uid = int(arg.strip())
            except ValueError:
                reply("Укажите user_id: !админ 3")
                return
            u = self.db.get_user_by_id(uid)
            if not u:
                reply(f"Пользователь #{uid} не найден.")
                return
            self.db.set_user_role(uid, "admin")
            reply(f"{u['source']}/{u['external_id']} теперь администратор.")

        elif cmd == "!ии":
            tokens = arg.split()
            if len(tokens) < 2:
                reply("Использование: !ии <user_id> <вкл|выкл>")
                return
            try:
                uid = int(tokens[0])
            except ValueError:
                reply("user_id должен быть числом.")
                return
            mode = tokens[1].lower() in ("вкл", "on", "1", "true")
            u = self.db.get_user_by_id(uid)
            if not u:
                reply(f"Пользователь #{uid} не найден.")
                return
            self.db.set_user_ai_mode(uid, mode)
            reply(f"ИИ-режим для {u['source']}/{u['external_id']}: "
                  f"{'включён' if mode else 'выключен'}.")

        elif cmd == "!история":
            tokens = arg.split()
            if not tokens:
                reply("Использование: !история <user_id> [N]")
                return
            try:
                uid = int(tokens[0])
                limit = int(tokens[1]) if len(tokens) > 1 else 20
            except ValueError:
                reply("user_id и N должны быть числами.")
                return
            msgs = self.db.get_messages_for_user(uid, limit=limit)
            if not msgs:
                reply(f"У пользователя #{uid} нет сообщений.")
                return
            reply(f"Последние {len(msgs)} сообщений пользователя #{uid}:")
            for m in msgs:
                arrow = "→" if m["direction"] == "out" else "←"
                op = f"op#{m['operation_id']}" if m["operation_id"] else "op=—"
                reply(f"  #{m['id']} {arrow} [{op}] {m['created_at']} {m['text']}")

        elif cmd == "!операции":
            ops = self.db.list_operations()
            if not ops:
                reply("Операции не загружены.")
            else:
                reply(f"Операций в каталоге: {len(ops)}")
                for o in ops:
                    flag = " [интерактивная]" if o["interactive"] else ""
                    reply(f"• {o['code']}: {o['name']}{flag} "
                          f"({o['module']}.{o['class_name']})")

        elif cmd == "!перезагрузить_операции":
            if self.loader is None:
                reply("Загрузчик операций не подключён.")
                return
            loaded = self.loader.reload()
            reply(f"Перезагружено операций: {len(loaded)}")
            for code in sorted(loaded):
                reply(f"• {code}: {loaded[code].name}")

        elif cmd == "!помощь":
            reply("!пользователи | !запуски | !остановить <id> | !остановить_все | "
                  "!админ <user_id> | !ии <user_id> <вкл|выкл> | "
                  "!история <user_id> [N] | !операции | "
                  "!перезагрузить_операции | !помощь")

        else:
            reply("Неизвестная админ-команда. !помощь")

    def _on_run_finished(self, run_id, user_id, status, result):
        user = self.db.get_user_by_id(user_id)
        if not user:
            return
        adapter = self.adapters.get(user["source"])
        if not adapter:
            return

        run = self.db.get_run(run_id)
        operation_id = run["operation_id"] if run else None

        verb = {
            "completed": "завершена",
            "stopped": "остановлена",
            "failed": "завершилась с ошибкой",
        }.get(status, status)
        text = f"Операция {verb} (id={run_id}). {result or ''}".strip()

        self.db.log_message(
            user_id=user_id,
            operation_id=operation_id,
            direction="out",
            source=user["source"],
            external_id=user["external_id"],
            text=text,
            run_id=run_id,
        )

        try:
            adapter.send(OutgoingMessage(user["source"], user["external_id"], text))
        except Exception:
            log.exception("Не удалось отправить уведомление о завершении операции")