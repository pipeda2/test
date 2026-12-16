import time
from .base import BaseOperation


class CleanupOperation(BaseOperation):
    code = "cleanup"
    name = "Очистка временных файлов"
    keywords = "очистка,почисти,cleanup,удали временные,уборка"

    def run(self):
        for i in range(1, 11):
            self.ctx.check_stop()
            self.ctx.log(f"Удаляем файл {i}/10")
            time.sleep(1)
        return "Очистка завершена"