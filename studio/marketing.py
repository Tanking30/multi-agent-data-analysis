"""Ratios of advertising totals and an independent two-arm conversion test."""

import math

from .business_sql import display, rate
from .planning import Unsupported
from .queries import division
from .reports import chart, claim, fmt, kpi, proof, table
from .semantic import LABELS, METRICS

SCALE = {"ctr": 100, "cvr": 100, "cpc": 1, "cpm": 1000, "cpa": 1, "roas": 1}


def ads(x):
    r, p = x.report, x.p
    keys = x.spec["required"]
    codes = list(SCALE) if p.field == "ads" else [p.field]
    units = ["%" if c in ("ctr", "cvr") else "倍" if c == "roas" else x.ds["currency"] for c in codes]
    for key in keys:
        x.select[key] = x.number(key)
    invalid = " OR ".join(
        f"{k} IS NULL OR {k} < 0"
        + (f" OR {k} <> floor({k})" if k in {"impressions", "clicks", "conversions"} else "")
        for k in keys
    )
    group = "segment" if p.group else f"date_trunc('{p.grain}',ts)::date" if p.grain else "'全部'"
    sums = ", ".join(f"sum({k}) AS {k}" for k in keys)
    rows = x.run(f"""SELECT {group} AS bucket, {sums}, count(*) FILTER (WHERE {invalid}) AS bad
                    FROM base GROUP BY 1 ORDER BY 1""")
    if any(row[-1] or row[0] is None for row in rows):
        raise Unsupported("广告指标有缺失、负数或无效输入。曝光、点击、转化需为非负整数，趋势还需有效时间。")

    def ratios(vals):
        totals = dict(zip(keys, vals, strict=True))
        result = []
        for code in codes:
            num, den = METRICS[code]["required"]
            result.append(display(division(totals[num] * SCALE[code], totals[den])))
        return result

    totals = [sum(v[i + 1] for v in rows) for i in range(len(keys))]
    values = ratios(totals)
    for code, unit, val in zip(codes, units, values, strict=True):
        kpi(r, METRICS[code]["name"], unit, val)
    proof(
        r,
        "A1",
        "投放合计复算",
        "先合计各原始列，再相除。汇总包含排名之外的分组。",
        data={LABELS[key]: n for key, n in zip(keys, totals, strict=True)},
    )
    summary = "，".join(
        f"{code.upper()} {fmt(v, unit)}" for code, v, unit in zip(codes, values, units, strict=True)
    )
    claim(r, "fact", "全量汇总为 " + summary + "。", "E1", "A1")
    detail = [[str(v[0]), *ratios(v[1:-1]), *v[1:-1]] for v in rows]
    if p.group:
        detail.sort(key=lambda v: (v[1] is None, (v[1] or 0) * (-1 if p.order == "desc" else 1), v[0]))
        detail = detail[: p.limit]
        if len(detail) < len(rows):
            claim(r, "limit", f"共 {len(rows)} 组，按 {codes[0].upper()} 排序展示 {len(detail)} 组。", "E1")
    if None in values or any(None in v[1 : 1 + len(codes)] for v in detail):
        claim(r, "limit", "分母为零时比率无定义，图表留空。", "E1")
    if p.group or p.grain:
        labels = [v[0] for v in detail]
        for unit in dict.fromkeys(units):
            series = [
                (code.upper(), [v[i + 1] for v in detail]) for i, code in enumerate(codes) if units[i] == unit
            ]
            chart(
                r,
                " · ".join(v[0] for v in series),
                "bar" if p.group else "line",
                unit,
                labels,
                series,
                p.group,
            )
    columns = [p.group or ("周期起始日" if p.grain else "范围")]
    columns += [f"{k.upper()} ({u})" for k, u in zip(codes, units, strict=True)] + [LABELS[k] for k in keys]
    table(r, "广告效果与计算基数", columns, detail)
    claim(
        r,
        "limit",
        "同币种、同归因窗口下汇总。CVR 以点击次数为分母。CPA 仅在转化定义为获客时代表获客成本。ROAS 衡量收入回报，未扣除其他成本。",
        "E1",
    )


def experiment(x):
    r = x.report
    arms = [x.b["control"], x.b["treatment"]]
    x.select.update(uid=x.text("user"), arm=x.text("variant"), converted=x.text("outcome"))
    rows = x.run(""", subject AS (
        SELECT uid, min(arm) AS arm, max(CASE WHEN lower(converted) IN ('1','true','是','1.0') THEN 1 ELSE 0 END) AS converted,
          uid IS NULL OR count(DISTINCT arm) <> 1 OR count(arm) <> count(*) OR
          count(*) FILTER (WHERE converted IS NULL OR lower(converted) NOT IN ('0','1','0.0','1.0','true','false','是','否')) > 0 AS bad
        FROM base GROUP BY uid)
        SELECT arm, count(*) AS n, sum(converted) AS hits, count(*) FILTER (WHERE bad) AS errors
        FROM subject GROUP BY 1 ORDER BY 1""")
    if any(v[-1] for v in rows):
        raise Unsupported(
            "实验存在跨组用户、缺失编号或无效转化标记。每位用户只能在一组，标记须为 0/1、是/否或布尔值。"
        )
    groups = {arm: (n, hits) for arm, n, hits, _ in rows}
    if set(groups) != set(arms):
        raise Unsupported("请在业务指标中确认两组名称。筛选范围必须恰好含所选对照组和实验组。")
    (n0, k0), (n1, k1) = [groups[a] for a in arms]
    a, b = k0 / n0, k1 / n1
    diff = b - a
    for name, n, hits in [("对照组转化率", n0, k0), ("实验组转化率", n1, k1)]:
        kpi(r, name, "%", display(rate(hits, n)))
    kpi(r, "实验组 − 对照组", "个百分点", display(100 * diff))
    chart(r, "用户转化率", "bar", "%", arms, [("转化率", [display(100 * a), display(100 * b)])])
    table(
        r,
        "实验分组",
        ["组别", "人数", "转化人数", "转化率 (%)"],
        [[arm, n, k, display(rate(k, n))] for arm, (n, k) in zip(arms, [(n0, k0), (n1, k1)], strict=True)],
    )
    claim(
        r,
        "fact",
        f"实验组 {arms[1]} 相对对照组 {arms[0]} 的转化率差为 {fmt(100 * diff, ' 个百分点')}。",
        "E1",
    )
    if min(k0, n0 - k0, k1, n1 - k1) < 10:
        claim(r, "limit", "至少一组的转化或未转化人数少于 10，只展示描述统计，不执行正态近似检验。", "E1")
    else:
        pooled = (k0 + k1) / (n0 + n1)
        z = diff / math.sqrt(pooled * (1 - pooled) * (1 / n0 + 1 / n1))
        prob = math.erfc(abs(z) / math.sqrt(2))
        half = 1.95996398454 * math.sqrt(a * (1 - a) / n0 + b * (1 - b) / n1)
        lo, hi = display(100 * (diff - half)), display(100 * (diff + half))
        proof(
            r,
            "AB1",
            "双样本比例检验",
            "零假设为两组转化率相等。双侧 z 检验使用合并比例，95% 差值区间使用两组各自的标准误。",
            data={"z": z, "p": prob, "合并比例": pooled, "区间下限": lo, "区间上限": hi},
        )
        table(
            r,
            "双侧检验",
            ["差值 (百分点)", "95% 下限", "95% 上限", "z", "双侧 p 值"],
            [[display(100 * diff), lo, hi, display(z), prob]],
        )
        significance = "达到" if prob < 0.05 else "未达到"
        pv = "< 0.0001" if prob < 0.0001 else f"= {prob:.4f}"
        claim(
            r,
            "fact",
            f"双侧 p {pv}，{significance} 5% 显著性水平。差值的 95% 置信区间为 [{lo}, {hi}] 个百分点。",
            "AB1",
        )
    claim(
        r,
        "limit",
        "每位用户只计一次，有任一转化标记即为转化。须确保分组随机、用户独立、观测期一致。未校正多重检验或反复查看，统计差异不能单独证明因果。",
        "E1",
    )
