"""
Точка входа. Собирает ядро и запускает выбранные адаптеры.
"""
import argparse
import logging
import threading

from core.database import Database
from core.dispatcher import Dispatcher
from core.chat_service import ChatService
from core.operations_loader import OperationsLoader

#from core.adapters.console import ConsoleAdapter
#from core.adapters.web import WebAdapter
from core.adapters.max import MaxAdapter
#from core.adapters.asterisk import AsteriskAdapter


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("run")


def main():
    p = argparse.ArgumentParser(description="Чат-диспетчер операций")
    p.add_argument("--console", action="store_true", help="запустить консольный адаптер")
    p.add_argument("--user", help="логин для консольного адаптера")
    p.add_argument("--admin", action="store_true", help="сделать консольного пользователя админом")
    p.add_argument("--web", action="store_true", help="запустить веб-адаптер (сайт)")
    p.add_argument("--port", type=int, default=8000, help="порт веб-адаптера")
    p.add_argument("--max-token", help="токен бота MAX")
    p.add_argument("--max-admin-id", help="MAX user_id, которого сразу сделать админом")
    p.add_argument("--asterisk", action="store_true", help="запустить webhook IP-телефонии")
    p.add_argument("--asterisk-port", type=int, default=8001, help="порт asterisk-адаптера")
    args = p.parse_args()

    # --- база данных ---
    db = Database("app.db")

    # --- динамическая загрузка операций из пакета operations/ ---
    loader = OperationsLoader(db, package="operations")
    loaded = loader.register_all()
    log.info("Загружено операций: %d — %s",
             len(loaded), ", ".join(sorted(loaded.keys())))

    # --- диспетчер и сервис ---
    dispatcher = Dispatcher(db)
    service = ChatService(db, dispatcher, loader=loader)

    threads = []

    # --- консольный адаптер ---
    if args.console:
        if not args.user:
            print("--user обязателен для --console")
            return
        if args.admin:
            u = db.get_or_create_user("console", args.user)
            if u["role"] != "admin":
                db.set_user_role(u["id"], "admin")
        a = ConsoleAdapter(service, args.user)
        service.register_adapter("console", a)
        threads.append(threading.Thread(target=a.start, daemon=True, name="console"))

    # --- веб-адаптер ---
    if args.web:
        a = WebAdapter(service, args.port)
        service.register_adapter("web", a)
        threads.append(threading.Thread(target=a.start, daemon=True, name="web"))

    # --- MAX-адаптер ---
    if args.max_token:
        if args.max_admin_id:
            u = db.get_or_create_user("max", args.max_admin_id)
            if u["role"] != "admin":
                db.set_user_role(u["id"], "admin")
        a = MaxAdapter(service, args.max_token)
        service.register_adapter("max", a)
        threads.append(threading.Thread(target=a.start, daemon=True, name="max"))

    # --- IP-телефония ---
    if args.asterisk:
        a = AsteriskAdapter(service, args.asterisk_port)
        service.register_adapter("asterisk", a)
        threads.append(threading.Thread(target=a.start, daemon=True, name="asterisk"))

    if not threads:
        print("Не выбран ни один адаптер (--console / --web / --max-token / --asterisk)")
        return

    print("Ядро запущено. Адаптеры:", ", ".join(t.name for t in threads))
    for t in threads:
        t.start()
    try:
        for t in threads:
            t.join()
    except KeyboardInterrupt:
        print("\nОстановка по Ctrl+C")


if __name__ == "__main__":
    main()