"""Check billing frequency and customer counts on UCI invoices, with no payment claim."""

import csv
import json
import tempfile
from collections import defaultdict
from datetime import date
from decimal import Decimal

from python_calamine import CalamineWorkbook

from studio.catalog import defaults, save
from studio.ingest import sample_source, scan, stage
from studio.provider import Config, Provider
from studio.storage import ROOT, Workspace
from studio.tasks import Job
from studio.workflow import Question, execute

START = date(2010, 12, 1)
END = date(2011, 11, 30)


def verify(ws):
    path = ws.files / sample_source(ws, "retail")["file"]
    eligible = 0
    invoices = {}
    with CalamineWorkbook.from_path(str(path)) as book:
        sheet = book.get_sheet_by_name("Year 2010-2011")
        total = sheet.height - 1
        rows = iter(sheet.iter_rows())
        assert next(rows) == [
            "Invoice",
            "StockCode",
            "Description",
            "Quantity",
            "InvoiceDate",
            "Price",
            "Customer ID",
            "Country",
        ]
        for inv, _, _, qty, stamp, price, user, _ in rows:
            if not inv or str(inv).upper().startswith("C") or not user or qty <= 0 or price <= 0:
                continue
            if not START <= stamp.date() <= END:
                continue
            eligible += 1
            # A single invoice can contain many product lines.
            pair = (user, stamp.date())
            assert invoices.setdefault(inv, pair) == pair
    buyers = defaultdict(list)
    for user, day in invoices.values():
        buyers[user].append(day)
    repeat = sum(1 for days in buyers.values() if len(days) >= 2)
    gaps = [(max(days) - min(days)).days for days in buyers.values()]
    expected_rate = Decimal(100 * repeat) / len(buyers)
    expected_cycle = Decimal(sum(gaps)) / (len(invoices) - len(buyers))
    csv_path = ws.home / "positive-invoices.csv"
    with csv_path.open("w", encoding="utf8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["order_id", "user_id", "date"])
        for inv, (user, day) in invoices.items():
            writer.writerow([inv, user, day])
    job = Job(ws, ws.start("scan"), "scan")
    definition = defaults(scan(job, stage(ws, csv_path)))
    definition.start, definition.end, definition.confirmed = START, END, True
    ds = save(ws, definition)
    job.finish("done", "ok")

    def metric(question):
        req = Question(dataset=ds["id"], question=question)
        task = Job(ws, ws.start("analysis", ds["id"], question=question), "analysis")
        result = execute(task, req, Provider(Config()))
        assert result["status"] == "done" and not result["usage"]["calls"], result["message"]
        task.finish("done", "ok", result)
        return result

    assert metric("复购率")["kpis"][0]["value"] == round(expected_rate, 4)
    assert metric("购买间隔")["kpis"][0]["value"] == round(expected_cycle, 4)
    january = {date(2011, 1, day): set() for day in range(1, 32)}
    for user, day in invoices.values():
        if day in january:
            january[day].add(user)
    customer_days = sum(map(len, january.values()))
    unique = len(set.union(*january.values()))
    average = Decimal(customer_days) / len(january)
    report = metric("2011年一月份平均日活")
    assert report["tables"][0]["rows"] == [[str(day), len(group)] for day, group in january.items()]
    assert report["tables"][1]["rows"][0] == ["整体", customer_days, 31, round(average, 4), unique]
    assert report["kpis"][0]["value"] == round(average, 2)
    return {
        "source": "UCI Online Retail II · Year 2010-2011",
        "period": [str(START), str(END)],
        "scope": "仅核对有客户编号的正向发票，不能视为支付、留存或净收入。",
        "input_lines": total,
        "eligible_lines": eligible,
        "unique_invoices": len(invoices),
        "customers": len(buyers),
        "repeat_customers": repeat,
        "repeat_billing_pct": float(round(expected_rate, 4)),
        "intervals": len(invoices) - len(buyers),
        "avg_interval_days": float(round(expected_cycle, 4)),
        "january_2011_billing": {
            "calendar_days": len(january),
            "days_with_bills": sum(bool(group) for group in january.values()),
            "customer_days": customer_days,
            "unique_customers": unique,
            "mean_daily_customers": float(round(average, 4)),
        },
    }


if __name__ == "__main__":
    folder = ROOT / ".runtime" / "tmp"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as root:
        result = verify(Workspace(root))
    out = ROOT / "test-results" / "official-metrics.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print(out.read_text(encoding="utf8"))
