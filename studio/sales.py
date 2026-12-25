"""Reconciled sales contributions, SQL windows and chronological forecast evaluation."""

from datetime import timedelta

from .business_sql import display, label, rate
from .customer_value import check_orders, purchases, sale_definition
from .planning import Clarify, Unsupported
from .queries import division, quantize
from .reports import chart, claim, fmt, kpi, proof, table


def _drivers(x):
    p, r, unit = x.p, x.report, x.ds["currency"]
    dims = list(dict.fromkeys(x.cols[k] for k in ("channel", "region", "product", "campaign") if k in x.cols))
    if p.group:
        dims = [p.group]
    else:
        dims = [k for k in dims if k not in p.filters]
    if not dims:
        raise Clarify("请选择一个尚未筛选的分组字段，或在业务指标中映射渠道、地区、商品或广告计划。")
    fields = [f"dim{i}" for i in range(len(dims))]
    for col, field in zip(dims, fields, strict=True):
        x.select[field] = label(col)
    x.bounds = (p.periods()[0][0], p.end)
    sql = (
        purchases(x, fields)
        + """, phases AS (SELECT *, ts >= ? AS current_period FROM orders),
        changes AS ("""
    )
    parts = []
    for i, group in enumerate(["'全部'", *fields]):
        parts.append(f"""SELECT {i} AS dim, {group} AS item,
             coalesce(sum(amt) FILTER (WHERE NOT current_period),0) AS previous_total,
             coalesce(sum(amt) FILTER (WHERE current_period),0) AS actual
             FROM phases GROUP BY 2""")
    sql += (
        " UNION ALL ".join(parts)
        + """)
        SELECT *, (SELECT invalid FROM checks) FROM changes ORDER BY dim, abs(actual-previous_total) DESC, item"""
    )
    rows = x.run(sql, [p.start])
    _, _, old, new, bad = rows[0]
    check_orders(bad)
    kpi(r, "销售额", unit, new, old)
    delta = new - old
    for i, name in enumerate(dims, 1):
        values = [(key, a, b, b - a) for d, key, a, b, _ in rows if d == i]
        if sum(v[1] for v in values) != old or sum(v[2] for v in values) != new:
            raise Unsupported("维度加总与销售额不一致，已停止发布。")
        ref = f"D{i}"
        proof(
            r,
            ref,
            name + "差额核对",
            "本期分组销售额减去上期，所有分组之和须还原总差额。",
            data={"分组数": len(values), "维度差额之和": sum(v[3] for v in values), "整体差额": delta},
        )
        key, _, _, top = values[0]
        claim(r, "fact", f"按{name}拆解，{key} 的变动幅度最大，销售额变化 {fmt(top, unit)}。", "E1", ref)
        title = name + "对销售额变化的贡献"
        chart(
            r,
            title,
            "bar",
            unit,
            [v[0] for v in values[: p.limit]],
            [("销售额增减", [v[3] for v in values[: p.limit]])],
            name,
        )
        table(
            r,
            title,
            [name, f"上期 ({unit})", f"本期 ({unit})", f"变动 ({unit})", "占净变化 (%)"],
            [
                [key, quantize(a, unit), quantize(b, unit), quantize(d, unit), display(rate(d, delta))]
                for key, a, b, d in values
            ],
        )
    claim(
        r,
        "limit",
        f"每个维度单独还原整体差额，不能跨维度相加。图中按绝对变动最多显示 {p.limit} 项，表中列全量。净变化为零时贡献比例无定义。分组贡献不证明因果。",
        "E1",
    )


def _series(x):
    p, r, unit = x.p, x.report, x.ds["currency"]
    if p.field == "forecast" and (p.end - p.start).days + 1 < 42:
        raise Unsupported("销售预测需要至少 42 个完整自然日，以便按时间顺序选模型和独立回测。")
    if p.field == "rolling" and (p.end - p.start).days + 1 < p.horizon:
        raise Unsupported("所选日期不足一个移动平均窗口，请缩短窗口或扩大区间。")
    sql = (
        purchases(x, [])
        + """, daily AS (
        SELECT ts::date AS d, sum(amt) AS revenue FROM orders GROUP BY 1),
        grid AS (
        SELECT stamp::date AS d, coalesce(revenue,0) AS sales
        FROM generate_series(?::date, ?::date, INTERVAL 1 DAY) AS calendar(stamp)
        LEFT JOIN daily ON daily.d = stamp)
        SELECT d, sales, """
    )
    if p.field == "rolling":
        window = f"ORDER BY d ROWS BETWEEN {p.horizon - 1} PRECEDING AND CURRENT ROW"
        sql += f"CASE WHEN count(*) OVER ({window}) = {p.horizon} THEN avg(sales) OVER ({window}) END"
    else:
        sql += "sum(sales) OVER (ORDER BY d)"
    sql += """ AS result, (SELECT invalid FROM checks), (SELECT count(*) FROM orders)
        FROM grid ORDER BY d"""
    rows = x.run(sql, [p.start, p.end], limit=3660)
    check_orders(rows[0][-2])
    if not rows[0][-1]:
        raise Unsupported("没有匹配的成交记录。请核对日期、事件及状态。")
    labels = [str(v[0]) for v in rows]
    values = [v[1] for v in rows]
    claim(
        r, "limit", "按已确认的完整日历补齐没有销售记录的日期，计为零。若实际有漏报，需先补齐原始数据。", "E1"
    )
    if p.field == "forecast":
        _forecast(x, labels, values)
        return
    name = f"{p.horizon} 日移动平均" if p.field == "rolling" else "累计销售额"
    results = [v[2] for v in rows]
    kpi(r, "期末" + name, unit, results[-1])
    kpi(r, "期末当日销售额", unit, values[-1])
    chart(r, name, "line", unit, labels, [("日销售额", values), (name, results)])
    table(
        r,
        name,
        ["日期", f"销售额 ({unit})", f"{name} ({unit})"],
        [[str(d), quantize(v, unit), quantize(a, unit)] for d, v, a, *_ in rows],
    )


def _forecast(x, labels, values):
    """Choose on the penultimate week. Never tune on the final test week."""
    p, r, unit = x.p, x.report, x.ds["currency"]

    def predict(train, weeks, days):
        week = [sum(train[-7 * i + j] for i in range(1, weeks + 1)) / weeks for j in range(7)]
        return [week[i % 7] for i in range(days)]

    def errors(actual, pred):
        total = sum(abs(a - b) for a, b in zip(actual, pred, strict=True))
        return division(total, len(actual)), rate(total, sum(actual))

    if not any(values[:-14]):
        raise Unsupported("训练期没有有效销售量，无法评估季节性预测。")
    models = {1: "上周同日", 4: "近四周同星期均值"}
    scores = {n: errors(values[-14:-7], predict(values[:-14], n, 7))[0] for n in models}
    selected = min(scores, key=scores.get)
    test = predict(values[:-7], selected, 7)
    mae, wape = errors(values[-7:], test)
    future = predict(values, selected, p.horizon)
    dates = [str(p.end + timedelta(days=i + 1)) for i in range(p.horizon)]
    proof(
        r,
        "P1",
        "按时间顺序留出两周",
        "倒数第二周按平均绝对误差选择方法，最后一周仅评估，随后用全部历史重新预测。",
        data={
            "选择期": [labels[-14], labels[-8]],
            "选择期 MAE": {models[k]: v for k, v in scores.items()},
            "方法": models[selected],
            "测试期": [labels[-7], labels[-1]],
            "测试 MAE": mae,
            "测试 WAPE (%)": wape,
        },
    )
    kpi(r, f"未来 {p.horizon} 天预计销售额", unit, sum(future), ref="P1")
    kpi(r, "回测日均绝对误差", unit, mae, ref="P1")
    kpi(r, "回测 WAPE", "%", display(wape), ref="P1")
    claim(
        r,
        "estimate",
        f"按{models[selected]}估算，{dates[0]} 至 {dates[-1]} 预计销售额为 {fmt(sum(future), unit)}。最后 7 天回测 MAE 为 {fmt(mae, unit)}，WAPE 为 {fmt(wape, '%')}。",
        "E1",
        "P1",
    )
    claim(
        r,
        "limit",
        "预测仅为基于历史星期规律的基线估计，不含促销、节假日或突发变化。回测仅覆盖 7 天，不保证未来精度。实际额合计为零时 WAPE 无定义。",
        "P1",
    )
    chart(
        r,
        "近 28 天实绩与未来预测",
        "line",
        unit,
        labels[-28:] + dates,
        [("实际", values[-28:] + [None] * len(dates)), ("预测", [None] * 28 + future)],
    )
    table(
        r,
        "未来预测",
        ["预测日期", f"预计销售额 ({unit})"],
        [[d, quantize(v, unit)] for d, v in zip(dates, future, strict=True)],
    )
    table(
        r,
        "独立回测",
        ["日期", "实际", "当时预测", "绝对误差"],
        [
            [d, quantize(a, unit), quantize(b, unit), quantize(abs(a - b), unit)]
            for d, a, b in zip(labels[-7:], values[-7:], test, strict=True)
        ],
    )


def sales(x):
    if x.p.field == "drivers":
        _drivers(x)
    else:
        _series(x)
    sale_definition(x)
