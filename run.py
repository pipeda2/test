"""
Точка входа. Собирает ядро, Yandex AI-клиент и запускает MAX-адаптер.

Первый администратор создаётся параметром --max-admin-id:
указанный MAX user_id получит роль 'admin' при старте.

ИИ-ассистент настраивается через переменные окружения:
    YANDEX_API_KEY    — API-ключ сервисного аккаунта Yandex Cloud
    YANDEX_FOLDER_ID  — идентификатор каталога Yandex Cloud
    YANDEX_MODEL      — имя модели (по умолчанию "yandexgpt/latest")
    YANDEX_API_URL    — базовый URL (по умолчанию "https://ai.api.cloud.yandex.net/v1")
    YANDEX_TIMEOUT    — таймаут в секундах (по умолчанию 30)
"""
import argparse
import logging
import threading

from core.database import Database
from core.dispatcher import Dispatcher
from core.chat_service import ChatService
from core.operations_loader import OperationsLoader
from core.ai_client import AIClient
from core.adapters.max import MaxAdapter


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("run")


def main():
    p = argparse.ArgumentParser(description="Чат-диспетчер операций (MAX)")
    p.add_argument("--max-token", required=True, help="токен бота MAX")
    p.add_argument("--max-admin-id", help="MAX user_id, которого сделать админом")
    args = p.parse_args()

    # --- база данных ---
    db = Database("app.db")

    # --- динамическая загрузка операций из пакета operations/ ---
    loader = OperationsLoader(db, package="operations")
    loaded = loader.register_all()
    log.info("Загружено операций: %d — %s",
             len(loaded), ", ".join(sorted(loaded.keys())))

    # --- ИИ-клиент Yandex AI Studio ---
    ai_client = AIClient()
    if ai_client.enabled:
        log.info("ИИ-ассистент (Yandex) включён: %s, модель=%s, folder=%s",
                 ai_client.api_url, ai_client.model_name, ai_client.folder_id)
    else:
        log.info("ИИ-ассистент (Yandex) не настроен: "
                 "YANDEX_API_KEY / YANDEX_FOLDER_ID не заданы — fallback отключён")

    # --- диспетчер и сервис ---
    dispatcher = Dispatcher(db)
    service = ChatService(db, dispatcher, loader=loader, ai_client=ai_client)

    # --- первый администратор (если указан) ---
    if args.max_admin_id:
        u = db.get_or_create_user("max", args.max_admin_id)
        if u["role"] != "admin":
            db.set_user_role(u["id"], "admin")
            log.info("Пользователь max/%s назначен администратором",
                     args.max_admin_id)

    # --- MAX-адаптер ---
    adapter = MaxAdapter(service, args.max_token)
    service.register_adapter("max", adapter)

    t = threading.Thread(target=adapter.start, daemon=True, name="max")
    print("Ядро запущено. Адаптер: max")
    t.start()
    try:
        t.join()
    except KeyboardInterrupt:
        print("\nОстановка по Ctrl+C")


if __name__ == "__main__":
    main()