"""Build a read-only, parameterized aggregate over the same version as the plan."""

from datetime import date, timedelta
from decimal import Decimal

from .ingest import q, reader
from .planning import Unsupported, today
from .queries import division, where, window
from .reports import claim, new_report, proof, summary
from .semantic import METRICS


def rate(num, den):
    return division(100 * num, den) if num is not None else None


def display(n):
    return None if n is None else round(Decimal(str(n)), 4)


def label(name):
    return f"coalesce(nullif(trim(cast({q(name)} as varchar)), ''), '（空值）')"


class Query:
    def __init__(self, job, ds, p):
        self.job, self.ds, self.p = job, ds, p
        self.b = ds["business"]
        self.cols = self.b["columns"]
        self.end = (
            min(date.fromisoformat(ds["end"]), today(ds) - timedelta(days=1)) if ds["confirmed"] else None
        )
        self.spec = METRICS[p.field]
        self.report = new_report(self.spec["name"])
        self.select = {}
        self.params = []
        self.bounds = p.start, p.end
        if p.group:
            self.select["segment"] = label(p.group)
        if ds["mapping"].get("time"):
            time = ds["mapping"]["time"]
            if p.start or p.grain or p.field in {"dau", "wau", "mau", "funnel"}:
                field = next(f for f in job.ws.profile(ds["table"])["fields"] if f["name"] == time)
                if field["empty"] or field["invalid"]:
                    raise Unsupported(f"时间字段 {time} 存在缺失或无效值，无法确定所属日期。请补齐后再计算。")
            self.select["ts"] = f"cast({q(time)} as timestamp)"

    def text(self, key):
        return f"nullif(trim(cast({q(self.cols[key])} as varchar)), '')"

    def number(self, key):
        return f"try_cast({q(self.cols[key])} as decimal(28,8))"

    def activity(self):
        self.select["uid"] = self.text("user")
        events = self.b["active_events"]
        if events:
            self.select["active"] = (
                "coalesce(" + self.text("event") + " in (" + ",".join("?" for _ in events) + "),false)"
            )
            self.params.extend(events)
        else:
            self.select["active"] = "true"

    def registrations(self):
        self.select["reg"] = f"try_cast({q(self.cols['registered'])} as date)"
        self.bounds = (date.fromisoformat(self.ds["start"]), self.end)

    def run(self, body, params=(), *, limit=1500, overflow=""):
        # The only table reference is fixed. Plan fields are quoted, values are bound.
        projection = ", ".join(f"{expr} AS {key}" for key, expr in self.select.items())
        filters, values = window(self.ds, self.p, self.bounds)
        sql = f"WITH base AS (SELECT {projection} FROM source.facts{where(filters)})\n" + body
        args = [*self.params, *values, *params]
        with reader(self.job, self.ds) as db:
            if self.p.filters and self.p.field in {"new_users", "retention", "ltv", "growth", "churn", "ab"}:
                # Check before filtering. A channel that changes per visit cannot define a fixed cohort.
                unstable = " OR ".join(f"count(DISTINCT {label(name)})>1" for name in self.p.filters)
                check = f"SELECT 1 FROM source.facts GROUP BY {self.text('user')} HAVING {unstable} LIMIT 1"
                if db.execute(check).fetchone():
                    raise Unsupported(
                        "筛选字段随同一用户的记录变化，无法稳定划分人群。请使用固定注册渠道等用户属性。"
                    )
            result = db.execute(sql, args)
            columns = [col[0] for col in result.description]
            rows = result.fetchmany(limit + 1)
        if len(rows) > limit:
            raise Unsupported(overflow or f"汇总结果超过 {limit:,} 行。请缩小日期或筛选范围。")
        if not rows:
            raise Unsupported("筛选后没有可用记录。请核对日期、业务映射及事件取值。")
        proof(
            self.report,
            "E1",
            self.spec["name"] + " · 只读汇总",
            self.spec["description"],
            sql=sql,
            params=args,
            data={"汇总字段": columns, "汇总行数": len(rows), "汇总预览": rows[:20]},
        )
        return rows


def checked_report(r):
    """Only derived aggregates are exposed. Recheck chart dimensions and proof links."""
    if not r["kpis"] or not r["tables"] or not r["evidence"]:
        raise Unsupported("聚合结果缺少数值或证据，已停止发布。")
    evidence = {item["id"] for item in r["evidence"]}
    for k in r["kpis"]:
        if k["ref"] not in evidence or (k["value"] is not None and not k["value"].is_finite()):
            raise Unsupported("指标值与证据未能核对。")
    for chart in r["charts"]:
        if any(len(s["values"]) != len(chart["labels"]) for s in chart["series"]):
            raise Unsupported("图表与结果行数未能核对。")
    if any(len(row) != len(t["columns"]) for t in r["tables"] for row in t["rows"]):
        raise Unsupported("结果列数和表头未能核对。")
    if not any(c["kind"] in ("fact", "estimate") for c in r["claims"]):
        claim(r, "fact", summary(r["kpis"][0]), r["kpis"][0]["ref"])
    r["claims"].sort(key=lambda c: c["kind"] == "limit")
    for i, item in enumerate(r["claims"], 1):
        item["id"] = f"C{i}"
    return r
