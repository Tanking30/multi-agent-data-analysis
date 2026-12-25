"""Build parameterized SELECTs from checked identifiers, never from generated SQL text."""

from collections import Counter
from datetime import timedelta
from decimal import Decimal as D, ROUND_HALF_UP

from .ingest import q, reader
from .planning import Unsupported
from .storage import UserError, now

NAMES = {
    "sum": "合计",
    "avg": "平均值",
    "min": "最小值",
    "max": "最大值",
    "count": "非空计数",
    "distinct": "去重计数",
}
MONEY = {"USD", "GBP", "CNY", "元", "人民币", "美元", "英镑", "EUR"}


def num(name):
    return f"CAST({q(name)} AS DECIMAL(28,8))"


def division(a, b):
    return None if a is None or not b else D(str(a)) / D(str(b))


def quantize(value, unit):
    if value is None:
        return None
    amount = D(str(value))
    if unit in MONEY:
        return amount.quantize(D(".01"), rounding=ROUND_HALF_UP)
    return amount


def window(ds, p, bounds, mapping=None):
    conditions, args = [], []
    mapping = mapping or ds["mapping"]
    if bounds[0]:
        time = f"CAST({q(mapping['time'])} AS TIMESTAMP)"
        conditions.extend((time + " >= CAST(? AS DATE)", time + " < CAST(? AS DATE)"))
        args.extend([bounds[0].isoformat(), (bounds[1] + timedelta(days=1)).isoformat()])
    for field, value in sorted(p.filters.items()):
        if mapping != ds["mapping"]:
            field = mapping["region"]
        conditions.append(f"CAST({q(field)} AS VARCHAR) = ?")
        args.append(value)
    return conditions, args


def where(conditions):
    return (" WHERE " + " AND ".join(conditions)) if conditions else ""


def aggregate(ds, p):
    """Return SQL expression(s), displayed labels and units, plus eligibility predicates."""
    m, unit = ds["mapping"], ds["currency"]
    if p.metric == "rows":
        return [("COUNT(*)", "记录数", "行")], []
    if p.metric in NAMES:
        val = ds["fields"][p.field]
        amount = val["unit"]
        expr = f"{p.metric.upper()}({num(p.field)})"
        if p.metric in ("count", "distinct"):
            amount = "个"
            expr = f"COUNT({'DISTINCT ' if p.metric == 'distinct' else ''}{q(p.field)})"
        return [(expr, (val["alias"] or p.field) + NAMES[p.metric], amount)], []
    if p.metric == "custom":
        f = next(x for x in ds["formulae"] if x["name"] == p.field)
        lhs, rhs = num(f["left"]), num(f["right"])
        if f["scope"] == "totals":
            lhs, rhs = f"SUM({lhs})", f"SUM({rhs})"
        if f["op"] == "/":
            rhs = f"NULLIF({rhs},0)"
        calc = f"({lhs} {f['op']} {rhs})"
        if f["op"] == "/" and f["unit"] in ("%", "％"):
            calc = f"(100 * {calc})"
        if f["scope"] == "row_sum":
            calc = f"SUM({calc})"
        return [(calc, f["name"], f["unit"])], []
    if p.metric == "costs":
        return [
            (f"SUM(CAST({q(m[k])} AS DECIMAL(20,2)))", label, unit)
            for k, label in [("fare", "计价器车费"), ("total", "计收总额")]
        ], []
    inv = f"TRIM(CAST({q(m['invoice'])} AS VARCHAR))"
    qty, price = num(m["qty"]), num(m["price"])
    gross = f"SUM({qty} * {price})"
    if p.metric == "signed":
        return [(gross, "带符号开票额", unit)], []
    valid = [f"{inv} <> ''", f"UPPER({inv}) NOT LIKE 'C%'", qty + " > 0", price + " > 0"]
    metrics = [(gross, "正向开票额", unit), (f"COUNT(DISTINCT {inv})", "正向发票数", "张")]
    if p.metric == "invoices":
        metrics.reverse()
    return metrics, valid


def _part(db, ds, p, bounds):
    filters, args = window(ds, p, bounds)
    items, gates = aggregate(ds, p)
    dimension = ""
    if p.grain:
        dimension = f"CAST(date_trunc('{p.grain}',CAST({q(ds['mapping']['time'])} AS TIMESTAMP)) AS DATE)"
    elif p.group:
        dimension = f"CAST({q(p.group)} AS VARCHAR)"
    projection = ", ".join(f"{sql} AS value{i}" for i, (sql, *_rest) in enumerate(items))
    # Count absent inputs independently of the aggregate, which skips NULLs.
    omitted = "0"
    if p.metric in NAMES:
        omitted = f"COUNT(*) - COUNT({q(p.field)})"
    elif p.metric == "custom":
        f = next(x for x in ds["formulae"] if x["name"] == p.field)
        omitted = f"COUNT(*) FILTER (WHERE {q(f['left'])} IS NULL OR {q(f['right'])} IS NULL"
        if f["scope"] == "row_sum" and f["op"] == "/":
            omitted += f" OR {num(f['right'])}=0"
        omitted += ")"
    prefix = dimension + " AS bucket, GROUPING(" + dimension + "), " if dimension else ""
    sql = f"SELECT {prefix}COUNT(*) AS eligible_rows, {omitted} AS incomplete_rows, {projection}\nFROM source.facts"
    sql += where(filters + gates)
    if dimension:
        sql += f"\nGROUP BY GROUPING SETS (({dimension}), ())"
    if not dimension:
        sql = sql.replace("SELECT ", "SELECT NULL, 1, ", 1)
    rows = db.execute(sql, args).fetchmany(50002)
    if len(rows) > 50001:
        raise Unsupported("分组超过 50,000 个。请缩小日期范围或选择低基数字段。")
    title = [x[1] for x in items]
    units = [x[2] for x in items]
    if p.metric in ("gross", "invoices", "per_invoice"):
        title.append("单张发票均额")
        units.append(ds["currency"])
    groups = {}
    for name, overall, count, incomplete, *values in rows:
        if not count:
            values = [None] * len(values)
        if p.metric in ("gross", "invoices", "per_invoice"):
            a, b = values if p.metric != "invoices" else list(reversed(values))
            values.append(division(a, b))
            if p.metric == "per_invoice":
                values = [values[2], values[0], values[1]]
        if overall:
            total, matched, missing = values, count, incomplete
        else:
            groups[str(name) if name is not None else "（空值）"] = values
    if p.metric == "per_invoice":
        title = [title[2], title[0], title[1]]
        units = [units[2], units[0], units[1]]
    if gates:
        check_sql = "SELECT COUNT(*) FROM source.facts" + where(filters)
        scanned = db.execute(check_sql, args).fetchone()[0]
    else:
        scanned, check_sql = matched, ""
    return dict(
        title=title,
        units=units,
        total=total,
        count=matched,
        missing=missing,
        scanned=scanned,
        check_sql=check_sql,
        groups=groups,
        sql=sql,
        params=args,
        time=now(),
        period=[str(d) if d else "" for d in bounds],
    )


def query_table(job, ds, plan):
    with reader(job, ds) as db:
        parts = [_part(db, ds, plan, period) for period in plan.periods()]
        if ds["kind"] == "taxi" and plan.start and not plan.filters and not plan.compare:
            col = f"CAST({q(ds['mapping']['time'])} AS TIMESTAMP)"
            sql = f"""SELECT COUNT(*) FILTER (WHERE {col} < CAST(? AS DATE)),
                COUNT(*) FILTER (WHERE {col} >= CAST(? AS DATE)),
                COUNT(*) FILTER (WHERE {col} IS NULL), COUNT(*) FROM source.facts"""
            earlier, later, missing, total = db.execute(sql, parts[0]["params"]).fetchone()
            if total - earlier - later - missing != parts[0]["count"]:
                raise Unsupported("上车时间分组与文件记录数不一致。")
            parts[0]["boundaries"] = dict(sql=sql, earlier=earlier, later=later, missing=missing, total=total)
        return parts


def _transaction_cte(ds, plan, bounds):
    m = ds["mapping"]
    cols = [(q(m[k]), k) for k in ("payment", "user", "region", "status", "currency", "time", "amount")]
    conditions, args = window(ds, plan, bounds)
    selects = ", ".join(f"{col} AS {q(label)}" for col, label in cols)
    # Normalize exact duplicates only. A single id with inconsistent attributes cannot be trusted.
    sql = f"SELECT DISTINCT {selects} FROM source.facts" + where(conditions)
    return sql, args


def payment_totals(job, ds, plan):
    parts = []
    with reader(job, ds) as db:
        m = ds["mapping"]
        check_sql = (
            "SELECT 1 FROM (SELECT DISTINCT "
            + ", ".join(
                q(m[k]) for k in ("payment", "user", "region", "status", "currency", "time", "amount")
            )
            + " FROM source.facts) s GROUP BY "
            + q(m["payment"])
            + " HAVING COUNT(*) > 1 LIMIT 1"
        )
        if db.execute(check_sql).fetchone():
            raise Unsupported("同一支付流水存在相互冲突的记录，已停止金额核验。请先核对源表。")
        if db.execute(f"SELECT COUNT(*) FROM source.facts WHERE {q(m['time'])} IS NULL").fetchone()[0]:
            raise Unsupported("有支付流水缺少支付时间，无法确认两期完整性。")
        for name in ("status", "region"):
            col = q(m[name])
            if db.execute(
                f"SELECT 1 FROM source.facts WHERE {col} IS NULL OR TRIM(CAST({col} AS VARCHAR))='' LIMIT 1"
            ).fetchone():
                raise Unsupported("支付流水缺少状态或地区。无法核实筛选和期间内的支付金额。")
        if plan.filters:
            col = q(m["region"])
            if not db.execute(
                f"SELECT 1 FROM source.facts WHERE CAST({col} AS VARCHAR)=? LIMIT 1",
                [plan.filters[m["region"]]],
            ).fetchone():
                raise Unsupported("没有匹配的地区。请检查地区映射或选择文件中的实际取值。")
        for bounds in plan.periods():
            body, args = _transaction_cte(ds, plan, bounds)
            sql = f"""WITH unique_payments AS ({body})
SELECT count(*), count(DISTINCT NULLIF(TRIM(CAST("user" AS VARCHAR)),'')),
       sum(CAST(amount AS DECIMAL(24,2))),
       count(*) FILTER (WHERE currency IS NULL OR currency <> ? OR amount IS NULL
           OR CAST(amount AS DECIMAL(28,8)) <> CAST(amount AS DECIMAL(24,2))
           OR CAST(amount AS DECIMAL(28,8)) < 0 OR payment IS NULL OR TRIM(CAST(payment AS VARCHAR))=''),
       count(*) FILTER (WHERE "user" IS NULL OR TRIM(CAST("user" AS VARCHAR))='')
FROM unique_payments WHERE status=?"""
            params = args + [ds["currency"], ds["success_value"]]
            rows, payers, amount, invalid, anonymous = db.execute(sql, params).fetchone()
            if invalid:
                raise Unsupported("支付金额、流水编号或币种不一致。请按单一币种及最小货币单位核对数据。")
            if not rows and not ds["confirmed"]:
                raise Unsupported("没有匹配的成功支付，且覆盖范围未经确认。无法把空结果作为零。")

            # Independent streaming sum uses source fields and a per-id set, without the SQL aggregation.
            checks, check_args = window(ds, plan, bounds)
            checks.append(q(m["status"]) + " = ?")
            check_args.append(ds["success_value"])
            verify = f"SELECT {q(m['payment'])}, {q(m['amount'])} FROM source.facts" + where(checks)
            cursor = db.execute(verify, check_args)
            seen, cents = set(), 0
            while batch := cursor.fetchmany(10000):
                job.check()
                for ref, value in batch:
                    if ref not in seen:
                        seen.add(ref)
                        cents += int(D(str(value)) * 100)
            if cents != (amount or D(0)) * 100 or len(seen) != rows:
                raise UserError("支付金额独立复算不一致，已阻断本次分析与工单。")
            parts.append(
                dict(
                    amount=D(cents) / 100,
                    cents=cents,
                    payers=None if anonymous else payers,
                    count=rows,
                    period=list(map(str, bounds)),
                    sql=sql,
                    params=params,
                    verify=verify,
                    verify_params=check_args,
                    time=now(),
                )
            )
            if plan.grain:
                trend_sql = f"""WITH unique_payments AS ({body})
SELECT CAST(date_trunc('{plan.grain}',CAST("time" AS TIMESTAMP)) AS DATE) AS period_start,
       sum(CAST(amount AS DECIMAL(24,2)))
FROM unique_payments WHERE status=? GROUP BY period_start ORDER BY period_start"""
                trend_params = args + [ds["success_value"]]
                values = db.execute(trend_sql, trend_params).fetchmany(1501)
                if len(values) > 1500:
                    raise Unsupported("时间分组超过 1,500 个，请缩短期间。")
                if sum(v for _, v in values) != parts[-1]["amount"]:
                    raise Unsupported("分期金额与支付总额不一致。")
                parts[-1].update(
                    trend_sql=trend_sql, trend_params=trend_params, groups={str(d): [v] for d, v in values}
                )
        if not any(x["count"] for x in parts):
            if not db.execute(
                f"SELECT 1 FROM source.facts WHERE CAST({q(m['status'])} AS VARCHAR)=? LIMIT 1",
                [ds["success_value"]],
            ).fetchone():
                raise Unsupported("文件中找不到已映射的成功支付状态，请核对状态值，暂不能将空结果判为零。")
    return parts


def channel_counts(job, ds, plan, detail=False):
    vm = ds["visit_mapping"]
    parts = []
    with reader(job, ds) as db:
        if db.execute(
            f"SELECT 1 FROM traffic.facts WHERE {q(vm['time'])} IS NULL OR {q(vm['region'])} IS NULL LIMIT 1"
        ).fetchone():
            raise Unsupported("访客表存在时间或地区缺失，无法确认渠道归属。")
        for bounds in plan.periods():
            filters, args = window(ds, plan, bounds, vm)
            body, pa = _transaction_cte(ds, plan, bounds)
            sql = f"""WITH visitors AS (
  SELECT DISTINCT CAST({q(vm["user"])} AS VARCHAR) uid, CAST({q(vm["channel"])} AS VARCHAR) channel
  FROM traffic.facts{where(filters)}
), payments AS ({body}), buyers AS (
  SELECT DISTINCT CAST("user" AS VARCHAR) uid FROM payments WHERE status=?
), visitor_channels AS (
  SELECT uid, channel, count(*) OVER (PARTITION BY uid) AS channels FROM visitors
)
SELECT channel, COUNT(*), COUNT(buyers.uid), MAX(channels),
       COUNT(*) FILTER (WHERE v.uid IS NULL OR trim(v.uid)='')
FROM visitor_channels v LEFT JOIN buyers ON buyers.uid=v.uid GROUP BY channel ORDER BY channel"""
            params = args + pa + [ds["success_value"]]
            invalid = "存在访客重复归属、渠道为空或用户键缺失，无法按互斥渠道计算贡献。"
            if detail:
                # Recreate the ownership of each visitor, then count the verified assignments in Python.
                sql = f"""WITH assignments AS (
  SELECT CAST({q(vm["user"])} AS VARCHAR) uid, min(CAST({q(vm["channel"])} AS VARCHAR)) channel,
         count(DISTINCT {q(vm["channel"])}) n, COUNT(*)-COUNT({q(vm["channel"])}) missing
  FROM traffic.facts{where(filters)} GROUP BY 1
), payments AS ({body}), buyers AS (
  SELECT DISTINCT CAST("user" AS VARCHAR) uid FROM payments WHERE status=?
)
SELECT a.uid, channel, n, missing, b.uid IS NOT NULL FROM assignments a LEFT JOIN buyers b ON b.uid=a.uid"""
                cursor = db.execute(sql, params)
                visitors, buyers = Counter(), Counter()
                while batch := cursor.fetchmany(10000):
                    job.check()
                    for uid, label, n, missing, buyer in batch:
                        if not uid or not uid.strip() or not label or not label.strip() or n != 1 or missing:
                            raise Unsupported(invalid)
                        visitors[label] += 1
                        buyers[label] += int(buyer)
                    if len(visitors) > 200:
                        raise Unsupported("渠道超过 200 个。请确认渠道映射或先合并类别。")
                counts = {label: (visitors[label], buyers[label]) for label in sorted(visitors)}
            else:
                rows = db.execute(sql, params).fetchmany(201)
                if len(rows) > 200:
                    raise Unsupported("渠道超过 200 个。请确认渠道映射或先合并类别。")
                if any(
                    not label or not label.strip() or multi != 1 or missing
                    for label, _, _, multi, missing in rows
                ):
                    raise Unsupported(invalid)
                counts = {label: (v, b) for label, v, b, *_ in rows}
            parts.append(
                dict(
                    counts=counts,
                    sql=sql,
                    params=params,
                    time=now(),
                    source="渠道明细复查" if detail else "渠道去重汇总",
                )
            )
    return parts
