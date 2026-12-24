from datetime import datetime
from io import BytesIO

from openpyxl import Workbook


def sample_bytes(dev=0.68):
    wb = Workbook()
    ws = wb.active
    ws.title = "Estimate"
    ws.append(["VSJP", "VSVN", "Title", "Assignee", "Status", "Dev", "Checklist", "Run test", "Fixbug", "Est", "Spent", "Remain", "Expected", "Actual", "Push", "Notes", "Updated"])
    ws.append(["#8568", "VSVN-12001", "Quyết định phần bổ sung 40h", "An", "Pending", dev, 0.5, None, None, 80, 40, 40, datetime(2026, 12, 25), None, None, "Chờ VSJP quyết định phần bổ sung 40h", datetime(2026, 12, 23)])
    ws.append(["8569", "12002", "Kiểm thử luồng thanh toán", "Bình", "Testing", 1, 1, 0.5, None, 24, 20, 4, datetime(2026, 12, 25), None, None, "Dev hoàn tất, đang run test", datetime(2026, 12, 24)])
    ws.append([None, "12003", "Chưa bắt đầu nâng cấp", "Chi", "New", 0, None, None, None, 8, 0, 8, None, None, None, None, None])
    for row in ws.iter_rows(min_row=2, min_col=6, max_col=9):
        for cell in row:
            cell.number_format = "0%"
    ws.freeze_panes = "A2"
    result = BytesIO()
    wb.save(result)
    return result.getvalue()
