from .base import BaseOperation


class HelloOperation(BaseOperation):
    code = "hello"
    name = "Приветствие и регистрация"
    interactive = True
    keywords = ""

    def run(self):
        return "handled interactively"