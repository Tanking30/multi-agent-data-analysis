"""User counts, exact-day retention and ordered event completion."""

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from .business_sql import display, rate
from .planning import MAX_BUSINESS_DAYS, Unsupported
from .queries import division
from .reports import _dates, chart, claim, fmt, kpi, proof, table


def _period(ts, grain):
    return f"cast(date_trunc('{grain}', {ts}) as date)"


def _bucket(day, grain):
    if grain == "month":
        return day.replace(day=1)
    if grain == "week":
        return day - timedelta(days=day.weekday())
    return day


def _active_counts(x, grain):
    x.activity()
    segment = "segment" if x.p.group else "NULL"
    by = "(bucket), (bucket, segment), (segment), ()" if x.p.group else "(bucket), ()"
    overflow = f"活跃趋势最多展示 8 个分组、{MAX_BUSINESS_DAYS:,} 个周期，请缩小范围。"
    counts = x.run(
        f""", events AS (SELECT {_period("ts", grain)} AS bucket, uid, {segment} AS segment FROM base WHERE active)
        SELECT bucket, {segment} AS category, count(DISTINCT uid) AS users, count(*) - count(uid) AS missing
        FROM events GROUP BY GROUPING SETS ({by}) ORDER BY bucket NULLS FIRST, category NULLS FIRST""",
        limit=(MAX_BUSINESS_DAYS + 1) * (9 if x.p.group else 1),
        overflow=overflow,
    )
    # Time and group labels are non-null in the input. The first row is the entire selection.
    _, _, users, missing = counts[0]
    if missing:
        raise Unsupported(
            f"筛选后有 {missing:,} 条活跃记录缺少用户编号（{x.cols['user']}），无法按用户去重。请核对映射或补齐编号后重试。"
        )
    if not users:
        raise Unsupported("筛选后没有可用的活跃记录。请核对日期、业务映射及事件取值。")
    data, grouped, distinct = {}, {}, {}
    for day, key, n, _ in counts:
        if day is None:
            distinct[key] = n
        elif key is None:
            data[str(day)] = n
        else:
            grouped.setdefault(key, {})[str(day)] = n
    if len(grouped) > 8 or len(data) > MAX_BUSINESS_DAYS:
        raise Unsupported(overflow)
    return data, grouped, distinct


def _active_summary(x, grain, values, distinct, grouped):
    r, name = x.report, x.spec["name"]
    period, unit = {"day": ("日", "天"), "week": ("周", "周"), "month": ("月", "月")}[grain]
    total, n = sum(values), len(values)
    mean = division(total, n)
    rounded = mean.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    label = period + "均活跃用户数"
    current = ("末期" + name, values[-1])
    average = (label, rounded)
    for title, value in [average, current] if x.p.active_mean else [current, average]:
        kpi(r, title, "人", value)
    kpi(r, "峰值", "人", max(values))
    basis = "完整覆盖" if x.ds["confirmed"] else "有记录"
    claim(
        r,
        "fact",
        f"{label}为 {rounded:,.2f} 人。{total:,} 人{unit} ÷ {n:,} {unit}（{basis}）。期间去重 {distinct[None]:,} 人。",
        "E1",
    )
    if x.cols.get("order") and not x.cols.get("event"):
        claim(
            r,
            "limit",
            f"按订单记录中的 {x.ds['mapping']['time']} 划分日期，按 {x.cols['user']} 去重。结果仅代表有订单记录的用户，不能据此判断全站活跃人数或已支付人数。",
            "E1",
        )
    else:
        events = "、".join(x.b["active_events"]) or "全部记录"
        claim(
            r,
            "limit",
            f"以 {x.ds['mapping']['time']} 为时间，按 {x.cols['user']} 去重。活跃范围为{events}。",
            "E1",
        )
    stats = [["整体", total, n, display(mean), distinct[None]]]
    for key, group in grouped.items():
        divisor = n if x.ds["confirmed"] else len(group)
        count = sum(group.values())
        stats.append([key, count, divisor, display(division(count, divisor)), distinct[key]])
    table(
        r,
        "活跃均值核算",
        ["统计范围", f"逐{period}去重合计（人{unit}）", f"统计{unit}数", label, "期间去重人数"],
        stats,
    )
    r["evidence"][0]["data"].update(
        {
            "期间去重人数": distinct[None],
            f"逐{period}去重合计": total,
            f"统计{unit}数": n,
            label: display(mean),
        }
    )


def _counts(x, new):
    p, r = x.p, x.report
    grouped = {}
    grain = {"dau": "day", "wau": "week", "mau": "month"}.get(p.field, p.grain or "day")
    if new:
        x.registrations()
        x.select["uid"] = x.text("user")
        key = "seg" if p.group else _period("signup", grain)
        source = (
            people(p.group)
            + f"""
        SELECT {key} AS bucket, count(*) AS users, (SELECT count(*) FROM people WHERE bad) AS errors
        FROM people WHERE signup BETWEEN ? AND ? GROUP BY 1 ORDER BY 1"""
        )
        rows = x.run(source, [p.start, p.end])
        check_people(rows[0][-1])
        data = {str(k): n for k, n, _ in rows}
    else:
        data, grouped, distinct = _active_counts(x, grain)
    if new and p.group:
        if len(data) > 200:
            raise Unsupported("新增用户分组超过 200 项，请缩小范围。")
        data = dict(sorted(data.items(), key=lambda v: (-v[1], v[0])))
    elif p.start and x.ds["confirmed"]:
        labels = _dates(
            [str(_bucket(d, grain)) for d in (p.start, p.end)], grain, 1500 if new else MAX_BUSINESS_DAYS
        )
        data = {key: data.get(key, 0) for key in labels}
    name = x.spec["name"]
    labels, values = list(data), list(data.values())
    if new:
        kpi(r, name, "人", sum(values))
    if new and not p.group:
        kpi(r, "观察期均值", "人", display(division(sum(values), len(values))))
        kpi(r, "峰值", "人", max(values))
    if grouped:
        fill = 0 if x.ds["confirmed"] else None
        series = [(key, [group.get(d, fill) for d in labels]) for key, group in grouped.items()]
        chart(r, name + " · 按" + p.group, "line", "人", labels, series)
        table(
            r,
            name,
            ["周期起始日", "整体去重", *["分组 · " + k for k in grouped]],
            [[d, data[d], *[group.get(d, fill) for group in grouped.values()]] for d in labels],
        )
        claim(
            r, "limit", "每个周期内，整体和各组分别按用户去重。跨组用户在整体只计一次，不能把各组相加。", "E1"
        )
        if not x.ds["confirmed"]:
            claim(
                r, "limit", "各组只用本组有匹配记录的周期计算均值，分母可能不同，详见活跃均值核算表。", "E1"
            )
    else:
        chart(r, name, "bar" if p.group else "line", "人", labels, [(name, values)], p.group)
        table(r, name, [p.group or "周期起始日", "去重人数"], [[k, v] for k, v in data.items()])
    if not p.active_mean and not (new and p.group):
        claim(r, "fact", f"{labels[-1]} 起的末个统计周期，{name}为 {values[-1]:,} 人。", "E1")
    if not new:
        _active_summary(x, grain, values, distinct, grouped)
    if grain != "day" and not (new and p.group):
        claim(r, "limit", "周一或月初为周期标签，首尾周期只计算所选日期内的记录。", "E1")


def people(group=""):
    seg = "min(segment)" if group else "''"
    bad = " OR count(DISTINCT segment) > 1" if group else ""
    return f""", people AS (
            SELECT uid, min(reg) AS signup, {seg} AS seg,
                   uid IS NULL OR count(DISTINCT reg) <> 1{bad} AS bad
            FROM base GROUP BY uid)"""


def check_people(errors):
    if errors:
        raise Unsupported(
            "存在缺失的用户编号、时间，或用户缺少唯一注册日期或分组。请核对数据并按用户统一口径。"
        )


def _growth(x):
    p, r = x.p, x.report
    x.activity()
    x.registrations()
    x.bounds = (x.bounds[0], p.end)
    prev = p.start - (p.end - p.start) - timedelta(days=1)
    sql = (
        people()
        + """, states AS (
          SELECT uid, bool_or(active AND ts >= ?) AS cur,
          bool_or(active AND ts >= ? AND ts < ?) AS prior,
          bool_or(active AND ts < ?) AS history FROM base GROUP BY uid)
          SELECT count(*) FILTER (WHERE cur), count(*) FILTER (WHERE prior),
          count(*) FILTER (WHERE signup >= ? AND signup <= ?),
          count(*) FILTER (WHERE prior AND NOT cur),
          count(*) FILTER (WHERE cur AND NOT prior AND history),
          (SELECT count(*) FROM people WHERE bad) FROM states JOIN people USING(uid)"""
    )
    cur, old, new, lost, back, bad = x.run(sql, [p.start, prev, p.start, prev, p.start, p.end])[0]
    check_people(bad)
    if not (cur or old or new):
        raise Unsupported("两个观察期没有可识别的活跃或新增记录，请检查事件定义和时间范围。")
    names = ["本期活跃", "新增注册", "流失", "回流"]
    counts = [cur, new, lost, back]
    for i, (name, n) in enumerate(zip(names, counts, strict=True)):
        kpi(r, name, "人", n, old if i == 0 else None)
    chart(r, "用户增长", "bar", "人", names, [("去重人数", counts)])
    table(r, "活跃与新增", ["上期活跃", *names], [[old, *counts]])
    claim(
        r,
        "limit",
        f"前期从 {prev} 至 {p.start - timedelta(days=1)}。流失指上期活跃、本期未活跃。回流指更早活跃、上期未活跃且本期活跃。历史仅追溯到 {x.ds['start']}。新增按注册日独立计算。",
        "E1",
    )


def _stickiness(x):
    p, r = x.p, x.report
    x.activity()
    rows = x.run("""SELECT date_trunc('month', ts)::DATE AS month_start,
        count(DISTINCT (uid, cast(ts AS date))) AS user_days, count(DISTINCT uid) AS monthly,
        count(*) FILTER (WHERE uid IS NULL) AS errors FROM base WHERE active GROUP BY 1 ORDER BY 1""")
    check_people(sum(v[-1] for v in rows))
    data = {str(d): (days, n) for d, days, n, _ in rows}
    labels = _dates([str(d.replace(day=1)) for d in (p.start, p.end)], "month")
    results = []
    for key in labels:
        d = date.fromisoformat(key)
        last = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        days = (min(last, p.end) - max(d, p.start)).days + 1
        user_days, n = data.get(key, (0, 0))
        avg = division(user_days, days)
        results.append([key, days, display(avg), n, display(rate(avg, n))])
    kpi(r, "末月黏性", "%", results[-1][-1])
    chart(r, "日均 DAU / MAU", "line", "%", labels, [("黏性", [v[-1] for v in results])])
    table(r, "月度黏性", ["月初", "覆盖天数", "日均 DAU", "月内活跃", "黏性 (%)"], results)
    claim(r, "limit", "只计算观察范围内的日历天数，包含零活跃日。部分月份不代表整月。", "E1")


def _retention(x):
    p, r = x.p, x.report
    x.activity()
    x.registrations()
    windows = [p.horizon] if p.horizon else [1, 3, 7, 30]
    cohort = "seg" if p.group else "signup"
    cols = ", ".join(
        f"count(*) FILTER (WHERE signup + {n} <= cutoff) AS eligible{n}, "
        f"count(*) FILTER (WHERE signup + {n} <= cutoff AND d{n}) AS retained{n}"
        for n in windows
    )
    flags = ", ".join(f"bool_or(active AND ts::date = signup + {n}) AS d{n}" for n in windows)
    sql = (
        people(p.group)
        + f""", membership AS (
            SELECT uid, seg, signup, ?::DATE AS cutoff, {flags}
            FROM people JOIN base USING(uid) WHERE signup BETWEEN ? AND ?
            GROUP BY uid, seg, signup)
        SELECT {cohort} AS cohort, count(*) AS users, {cols},
               (SELECT count(*) FROM people WHERE bad) AS errors
        FROM membership GROUP BY 1 ORDER BY 1"""
    )
    rows = x.run(sql, [x.end, p.start, p.end], limit=200 if p.group else 1500)
    check_people(rows[0][-1])
    labels = [str(row[0]) for row in rows]
    series, totals = [], []
    detail = [[str(row[0]), row[1]] for row in rows]
    fields = [p.group or "注册日", "注册人数"]
    for i, n in enumerate(windows):
        name, offset = f"D{n}", 2 + 2 * i
        eligible, hits = (sum(v[j] for v in rows) for j in [offset, offset + 1])
        val = display(rate(hits, eligible))
        totals.append([name, eligible, hits, val])
        kpi(r, name + " 留存率", "%", val)
        fields.extend([name + " 可观察", name + " 留存人数", name + " (%)"])
        values = []
        for line, row in zip(detail, rows, strict=True):
            size, retained = row[offset : offset + 2]
            value = display(rate(retained, size))
            line.extend([size, retained if size else None, value])
            values.append(value)
        series.append((name, values))
    chart(r, "注册用户留存率", "heatmap", "%", labels, series, p.group)
    table(r, "留存汇总", ["观察日", "可观察人数", "留存人数", "留存率 (%)"], totals)
    table(r, "分群留存", fields, detail)
    proof(
        r,
        "R1",
        "留存分母核对",
        "留存人数之和除以可观察人数之和，各群体按人数加权。",
        data={"各期汇总": totals},
    )
    claim(
        r,
        "fact",
        "，".join(f"{n} 为 {fmt(v, '%')}（{k}/{d}）" if d else f"{n} 尚无可观察用户" for n, d, k, v in totals)
        + "。",
        "E1",
        "R1",
    )
    claim(
        r,
        "limit",
        f"所选日期限定注册人群，活跃追踪至 {x.end}。未满观察期的用户从对应分母排除，空格不代表零。须有完整注册记录，包括此后未回访的人。",
        "E1",
    )


def _funnel(x):
    p, r, steps = x.p, x.report, x.b["funnel_steps"]
    x.select.update(uid=x.text("user"), evt=x.text("event"))
    if not p.group:
        x.select["segment"] = "''"
    ctes = [
        ", step0 AS (SELECT uid, segment, min(ts) AS moment FROM base WHERE evt = ? AND uid IS NOT NULL AND ts IS NOT NULL GROUP BY 1,2)"
    ]
    for i in range(1, len(steps)):
        ctes.append(f""", step{i} AS (SELECT uid, segment, min(ts) AS moment
        FROM base JOIN step{i - 1} USING(uid,segment) WHERE evt = ? AND ts > moment GROUP BY 1,2)""")
    counts = " UNION ALL ".join(
        f"SELECT {i} AS idx, segment, count(*) AS users FROM step{i} GROUP BY 2" for i in range(len(steps))
    )
    sql = (
        "\n".join(ctes)
        + f""", counts AS ({counts})
    SELECT segment, idx, users, (SELECT count(*) FROM base WHERE uid IS NULL OR ts IS NULL) AS bad
    FROM counts ORDER BY 1,2"""
    )
    rows = x.run(sql, steps, limit=200 * len(steps))
    check_people(rows[0][-1])
    grouped = {}
    for seg, i, users, _ in rows:
        grouped.setdefault(seg, [0] * len(steps))[i] = users
    if len(grouped) > 200:
        raise Unsupported("漏斗分组超过 200 项，请缩小范围。")
    detail = []
    for seg, counts in grouped.items():
        for i, (step, n) in enumerate(zip(steps, counts, strict=True)):
            prev = counts[i - 1] if i else n
            detail.append(
                ([seg] if p.group else [])
                + [step, n, prev - n, display(rate(n, prev)), display(rate(n, counts[0]))]
            )
    if p.group:
        labels = list(grouped)
        values = [display(rate(counts[-1], counts[0])) for counts in grouped.values()]
        kpi(r, "有起点用户的分组", "组", len(labels))
        chart(r, "分组首尾转化率", "bar", "%", labels, [("转化率", values)], p.group)
        claim(r, "limit", "每个分组内独立匹配同一用户，跨组用户可能重复，不可将分组相加。", "E1")
    else:
        counts = grouped[""]
        kpi(r, "首尾转化率", "%", display(rate(counts[-1], counts[0])))
        kpi(r, "起点用户", "人", counts[0])
        kpi(r, "完成用户", "人", counts[-1])
        chart(r, "有序转化漏斗", "bar", "人", steps, [("到达人数", counts)])
    table(
        r,
        "漏斗步骤",
        ([p.group] if p.group else []) + ["事件", "到达人数", "上步流失", "步骤转化率 (%)", "累计转化率 (%)"],
        detail,
    )
    claim(
        r,
        "limit",
        "只在所选窗口内按事件时间严格递增匹配，同一时刻不算下一步。允许跨会话，每人每步最多计一次。",
        "E1",
    )


def growth(x):
    code = x.p.field
    if code in {"dau", "wau", "mau", "new_users"}:
        _counts(x, code == "new_users")
    else:
        {"growth": _growth, "stickiness": _stickiness, "retention": _retention, "funnel": _funnel}[code](x)
