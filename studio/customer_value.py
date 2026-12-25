"""Deduplicated transactions, buyer cohorts and aggregate customer value."""

from .business_sql import display, rate
from .growth import check_people, people
from .planning import Unsupported
from .queries import division, quantize
from .reports import chart, claim, kpi, proof, table


def purchases(x, dims, amount=True):
    """A mapped order represents a complete transaction, not an item line."""
    gates = []
    for key, value in [("event", x.b["purchase_event"]), ("status", x.ds["success_value"])]:
        if key in x.cols:
            gates.append(x.text(key) + " = ?")
            x.params.append(value)
    x.select["paid"] = " AND ".join(gates) or "true"
    x.select["amt"] = x.number("amount") if amount else "0"
    if "user" in x.cols:
        x.select["uid"] = x.text("user")
    else:
        x.select["uid"] = "''"
    ordered = "order" in x.cols
    if ordered:
        x.select["oid"] = x.text("order")
    projection = ", ".join(["uid", "ts", "amt", *dims])
    unique = "DISTINCT oid, " if ordered else ""
    conflict = "count(*) <> count(DISTINCT oid) OR " if ordered else ""
    return f""", orders AS (
         SELECT {unique}{projection} FROM base WHERE paid
    ), checks AS (
         SELECT {conflict}count(*) FILTER (WHERE uid IS NULL OR ts IS NULL OR amt IS NULL OR amt < 0) > 0 AS invalid
         FROM orders)"""


def check_orders(bad):
    if bad:
        raise Unsupported(
            "成交记录缺少订单号、用户、时间或有效非负金额，或同一订单有冲突。请先将商品行汇成一笔订单并核对支付口径。"
        )


def sale_definition(x):
    text = []
    if "event" in x.cols:
        text.append("事件为“" + x.b["purchase_event"] + "”")
    if "status" in x.cols:
        text.append("状态为“" + x.ds["success_value"] + "”")
    selected = "且".join(text) if text else "未映射交易事件或状态，视每条记录为已成交"
    grain = "按订单号去重，同号须为一致的整单记录" if "order" in x.cols else "未映射订单号，按来源行累加"
    claim(x.report, "limit", f"{selected}。{grain}。请确认币种一致、金额为成交口径，未扣后续退款。", "E1")


def _rfm(x, sql):
    p, r, unit = x.p, x.report, x.ds["currency"]
    rows = x.run(
        sql
        + """, buyers AS (
        SELECT uid, ?::date - max(ts)::date AS recency, count(*) AS freq, sum(amt) AS money
        FROM orders GROUP BY uid),
        limits AS (SELECT median(recency) AS mr, median(freq) AS mf, median(money) AS mm FROM buyers)
        SELECT recency <= mr AS recent, freq >= mf AS frequent, money >= mm AS high,
        count(*) AS buyers, avg(recency) AS avg_recency, avg(freq) AS avg_freq, sum(money) AS total,
        first(mr), first(mf), first(mm), (SELECT invalid FROM checks)
        FROM buyers CROSS JOIN limits GROUP BY 1,2,3 ORDER BY 7 DESC,1,2,3""",
        [p.end],
    )
    check_orders(rows[0][-1])
    detail = []
    for recent, frequent, high, n, days, freq, money, *_ in rows:
        tag = " · ".join(
            ["近购" if recent else "久未购", "高频" if frequent else "低频", "高额" if high else "低额"]
        )
        detail.append([tag, n, display(days), display(freq), quantize(money, unit)])
    kpi(r, "购买用户", "人", sum(v[1] for v in detail))
    kpi(r, "实际分群", "组", len(detail))
    table(r, "RFM 分群", ["群体", "人数", "平均距末购天数", "人均订单", f"总成交额 ({unit})"], detail)
    chart(r, "群体成交额", "bar", unit, [v[0] for v in detail], [("成交额", [v[4] for v in detail])])
    mr, mf, mm = rows[0][7:10]
    proof(
        r,
        "V1",
        "分群阈值",
        "以所选期间购买用户为基准，各维度使用样本中位数。",
        data={"R": mr, "F": mf, "M": mm},
    )
    claim(
        r,
        "fact",
        f"截至 {p.end}，距末购不超过 {mr:g} 天为近购，订单数至少 {mf:g} 为高频，成交额至少 {mm:g} {unit} 为高额。等于中位数归入较高组。",
        "E1",
        "V1",
    )


def _cycle(x, sql):
    r = x.report
    count, buyers, avg, median, bad = x.run(
        sql
        + """, gaps AS (
        SELECT uid, ts::date - lag(ts::date) OVER (PARTITION BY uid ORDER BY ts, oid) AS days
        FROM orders)
        SELECT count(days), count(DISTINCT uid) FILTER (WHERE days IS NOT NULL), avg(days),
        median(days), (SELECT invalid FROM checks) FROM gaps"""
    )[0]
    check_orders(bad)
    if not count:
        raise Unsupported("观察期内没有至少购买两次的用户，无法计算购买间隔。")
    kpi(r, "平均购买间隔", "天", display(avg))
    kpi(r, "中位购买间隔", "天", display(median))
    table(
        r,
        "相邻订单",
        ["复购用户", "间隔数", "平均天数", "中位天数"],
        [[buyers, count, display(avg), display(median)]],
    )
    claim(
        r,
        "limit",
        "按两次订单的自然日差计算，同日两笔记 0 天。只计两端都在期内的间隔，购买次数多的用户权重较高。",
        "E1",
    )


def _ratio(x, sql):
    r, p = x.report, x.p
    code = p.field
    args = []
    if code == "repurchase":
        body = """, buyers AS (SELECT segment, uid, count(*) AS n FROM orders GROUP BY 1,2)
        SELECT segment, count(*) FILTER (WHERE n>=2) AS repeat_buyers, count(*) AS users,
        (SELECT invalid FROM checks), false FROM buyers GROUP BY 1"""
        num_label, den_label, unit = "复购用户", "购买用户", "%"
    elif code == "arpu":
        body = """, audience AS (SELECT DISTINCT uid, segment FROM base WHERE active)
        SELECT segment, coalesce(sum(amt),0) AS revenue, count(DISTINCT uid) AS users,
        (SELECT invalid FROM checks), count(*) FILTER (WHERE uid IS NULL) > 0
        FROM audience LEFT JOIN orders USING(uid,segment) GROUP BY 1"""
        num_label, den_label, unit = "活跃用户成交额", "活跃用户", x.ds["currency"]
        claim(r, "limit", "仅计算当期活跃人群的订单。单独上传订单表无法覆盖未购买的活跃用户。", "E1")
    else:
        body = (
            people(p.group)
            + """, cohort AS (
            SELECT uid, seg, signup FROM people WHERE signup BETWEEN ? AND ?
            AND signup + ?::integer - 1 <= ?::date)
            SELECT seg, coalesce(sum(amt),0) AS revenue, count(DISTINCT cohort.uid) AS users,
            (SELECT invalid FROM checks), (SELECT bool_or(bad) FROM people)
            FROM cohort LEFT JOIN orders ON cohort.uid = orders.uid
            AND ts::date >= signup AND ts::date < signup + ?::integer
            GROUP BY 1"""
        )
        args = [p.start, p.end, p.horizon, x.end, p.horizon]
        num_label, den_label, unit = "窗口成交额", "成熟注册用户", x.ds["currency"]
        claim(
            r,
            "limit",
            f"以注册期入组，统计 D0 至 D{p.horizon - 1}，跟踪至 {x.end}。未满窗口者排除，未购买者计零。衡量固定窗口收入，不能外推终身利润。",
            "E1",
        )
    rows = x.run(sql + body + " ORDER BY 1", args, limit=200)
    check_orders(rows[0][3])
    check_people(any(row[4] for row in rows))
    calc = rate if unit == "%" else division
    detail = []
    for seg, num, den, *_ in rows:
        detail.append([seg or "全部", quantize(num, unit), den, display(calc(num, den))])
    name = x.spec["name"]
    if p.group:
        labels, values = [v[0] for v in detail], [v[-1] for v in detail]
        chart(r, name, "bar", unit, labels, [(name, values)], p.group)
        kpi(r, "有数据分组", "组", len(values))
        if code != "ltv":
            claim(r, "limit", "分组独立去重，用户跨组时不能把各组人数相加。", "E1")
    else:
        kpi(r, name, unit, detail[0][-1])
        kpi(r, den_label, "人", detail[0][2])
    table(r, name, [p.group or "范围", num_label, den_label, f"{name} ({unit})"], detail)


def customer(x):
    code = x.p.field
    if code == "arpu":
        x.activity()
    if code == "ltv":
        x.registrations()
    if not x.p.group:
        x.select["segment"] = "''"
    sql = purchases(x, ["segment"], code not in ("cycle", "repurchase"))
    if code == "rfm":
        _rfm(x, sql)
    elif code == "cycle":
        _cycle(x, sql)
    else:
        _ratio(x, sql)
    sale_definition(x)
