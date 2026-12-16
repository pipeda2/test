"""
Динамическое обнаружение операций.

Сканирует пакет `operations/`, импортирует модули, находит классы-наследники
BaseOperation и регистрирует их в таблице `operations`.
"""
import importlib
import inspect
import logging
import pkgutil
import sys

from operations.base import BaseOperation


log = logging.getLogger("oploader")


class OperationsLoader:
    def __init__(self, db, package="operations"):
        self.db = db
        self.package = package
        self.loaded = {}

    def discover(self):
        found = {}
        try:
            pkg = importlib.import_module(self.package)
        except Exception:
            log.exception("Пакет %s не найден", self.package)
            return found

        for finder, modname, ispkg in pkgutil.iter_modules(pkg.__path__):
            if ispkg or modname.startswith("_"):
                continue
            full = f"{self.package}.{modname}"
            try:
                module = importlib.import_module(full)
            except Exception:
                log.exception("Не удалось импортировать модуль %s", full)
                continue
            for name, obj in inspect.getmembers(module, inspect.isclass):
                if obj is BaseOperation:
                    continue
                if not issubclass(obj, BaseOperation):
                    continue
                if not getattr(obj, "code", None) or not getattr(obj, "name", None):
                    log.warning("Класс %s.%s пропущен: не заданы code/name", full, name)
                    continue
                if obj.code in found:
                    log.warning("Дублирующийся code=%r: %s.%s (уже занят %s.%s)",
                                obj.code, full, name,
                                found[obj.code][0], found[obj.code][1])
                    continue
                found[obj.code] = (full, name, obj)

        return found

    def register_all(self):
        found = self.discover()
        for code, (module, class_name, cls) in found.items():
            try:
                self.db.upsert_operation(
                    code=cls.code,
                    name=cls.name,
                    module=module,
                    class_name=class_name,
                    keywords=cls.keywords or "",
                    interactive=int(bool(cls.interactive)),
                )
                log.info("Зарегистрирована операция code=%r (%s.%s)",
                         code, module, class_name)
            except Exception:
                log.exception("Не удалось зарегистрировать операцию %r", code)
        self.loaded = {code: cls for code, (_, _, cls) in found.items()}
        return self.loaded

    def reload(self):
        prefix = self.package + "."
        base_mod = self.package + ".base"
        for modname in list(sys.modules.keys()):
            if modname.startswith(prefix) and modname != base_mod:
                try:
                    importlib.reload(sys.modules[modname])
                except Exception:
                    log.exception("Не удалось перезагрузить %s", modname)
        return self.register_all()

    def list_loaded(self):
        return {code: (cls.__module__, cls.__name__, cls)
                for code, cls in self.loaded.items()}