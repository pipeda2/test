import time
from .base import BaseOperation


class ReportOperation(BaseOperation):
    code = "report"
    name = "Генерация отчёта"
    keywords = "отчет,отчёт,report,сформируй отчет,сделай отчет"

    def run(self):
        for i in range(1, 6):
            self.ctx.check_stop()
            self.ctx.log(f"Считаем раздел {i}/5")
            time.sleep(2)
        return "Отчёт сформирован"