"""Reconcile independent transaction and visitor evidence before attribution."""

from decimal import Decimal as D

from .metrics import channel_effects, contributions
from .queries import division
from .reports import _groups, new_report, proof, kpi, table, fmt, claim, chart, waterfall, summary


def discrepancy(sales, channels):
    if len(sales) != len(channels):
        return "渠道数据缺少对应期间。"
    for trade, branch in zip(sales, channels, strict=False):
        total = sum(v[1] for v in branch["counts"].values())
        if trade["payers"] is None:
            return "交易表缺失支付用户编号。"
        if trade["payers"] != total:
            return f"支付用户 {trade['payers']:,} 人，渠道合计 {total:,} 人，差额 {abs(trade['payers'] - total):,} 人。"
        if not branch["counts"]:
            return "期间内没有可核验的访客。"
    return ""


def payment_report(ds, plan, sales, traffic, reason):
    label = {
        "paid": "支付 GMV",
        "payers": "支付人数",
        "arpu": "人均支付金额",
        "visitors": "访客数",
        "conversion": "支付转化率",
    }[plan.metric]
    title = plan.filters.get(ds["mapping"]["region"], "全部地区") + label
    r = new_report(
        title + (" 趋势" if plan.grain else " 异动诊断" if plan.diagnose else " 对比" if plan.compare else "")
    )
    a, b = sales[0], sales[-1]
    unit = ds["currency"]
    for x in sales:
        x["arpu"] = division(x["amount"], x["payers"])
    gmv = kpi(r, "支付 GMV", unit, b["amount"], a["amount"] if plan.compare else None)
    if all(x["payers"] is not None for x in sales):
        kpi(r, "支付人数", "人", b["payers"], a["payers"] if plan.compare else None)
        kpi(r, "人均支付金额", unit, b["arpu"], a["arpu"] if plan.compare else None)
    else:
        r["status"] = "partial"
        claim(r, "limit", "支付用户编号缺失，无法核对支付人数和人均支付金额。", "E1")
    proof(
        r,
        "E1",
        "支付汇总与流水复算",
        "先按支付流水去重，筛选成功状态，按最小货币单位独立逐笔加总核对。",
        sql=b["sql"],
        params=[x["params"] for x in sales],
        time=b["time"],
        data={
            "复算查询": b["verify"],
            "复算参数": [x["verify_params"] for x in sales],
            "两期结果": [{k: x[k] for k in ("period", "count", "cents", "payers", "arpu")} for x in sales],
        },
    )
    proof(
        r,
        "E2",
        "支付变化核验",
        "金额差 = 本期 − 基期。环比 = 金额差 ÷ 基期，零基期无定义。",
        data={"两期实付": [x["amount"] for x in sales], "变化率": gmv["rate"]},
    )
    claim(r, "fact", summary(gmv), "E1", "E2")
    table(
        r,
        "支付明细汇总",
        ["期间", "成功流水数", f"支付 GMV ({unit})", "支付人数", f"人均支付金额 ({unit})"],
        [
            [" 至 ".join(x["period"]), x["count"], x["amount"], x["payers"], fmt(x["arpu"], unit)]
            for x in sales
        ],
    )
    if not ds["confirmed"]:
        claim(r, "limit", "期间覆盖未确认，汇总仅反映文件内匹配的交易。", "E1")
    if any(x["payers"] == 0 for x in sales):
        claim(r, "limit", "没有成功支付用户的期间，人均支付金额无定义，不能分解人均贡献。", "E1")
    if plan.grain:
        part = dict(
            title=["支付 GMV"],
            units=[unit],
            total=[b["amount"]],
            groups=b["groups"],
            confirmed=ds["confirmed"],
        )
        _groups(r, plan, [part])
        proof(
            r,
            "T1",
            "支付趋势汇总",
            "时间分组之和已与支付总额核对。完整覆盖期内没有成功支付的日期按零处理，未确认时保留缺口。",
            sql=b["trend_sql"],
            params=b["trend_params"],
            data={"分组": b["groups"]},
        )
        return r
    if plan.metric in ("payers", "arpu") and len(r["kpis"]) >= 3:
        primary = r["kpis"].pop(1 if plan.metric == "payers" else 2)
        r["kpis"].insert(0, primary)
        claim(r, "fact", summary(primary), "E1")
    if not plan.compare:
        if plan.metric in ("visitors", "conversion"):
            if reason or not traffic:
                proof(r, "E4", "访客核验未通过", reason or "没有渠道访客表。")
                claim(r, "limit", (reason or "没有渠道访客表。") + "无法核实去重访客和支付转化率。", "E4")
                r["status"] = "partial"
                return r
            counts = traffic[0]["counts"]
            visitors = sum(v for v, _ in counts.values())
            rate = division(b["payers"], visitors) * 100
            proof(
                r,
                "E3",
                "渠道访客与支付",
                "期间内访客按用户去重，核对每位用户的渠道归属和支付状态。",
                sql=traffic[0]["sql"],
                params=traffic[0]["params"],
                time=traffic[0]["time"],
                data=counts,
            )
            kpi(r, "访客数", "人", visitors, ref="E3")
            kpi(r, "支付转化率", "%", rate, ref="E3")
            r["kpis"].insert(0, r["kpis"].pop(-1 if plan.metric == "conversion" else -2))
            claim(r, "fact", f"去重访客 {visitors:,} 人，支付转化率 {fmt(rate, '%')}。", "E1", "E3")
            table(r, "访客与支付", ["渠道", "访客数", "支付人数"], [[c, *t] for c, t in counts.items()])
        return r

    can_split = all(x["arpu"] is not None for x in sales)
    if can_split:
        claim(
            r,
            "fact",
            f"支付人数从 {a['payers']:,} 人变为 {b['payers']:,} 人，人均支付金额从 "
            f"{fmt(a['arpu'], unit)} 变为 {fmt(b['arpu'], unit)}。",
            "E1",
        )
    if not traffic or reason:
        if can_split:
            effects = contributions([a["payers"], a["arpu"]], [b["payers"], b["arpu"]])
            waterfall(r, "支付金额变化", unit, ["支付人数", "人均支付"], effects, a["amount"], b["amount"])
        else:
            chart(
                r, "两期支付 GMV", "bar", unit, ["基期", "本期"], [("实付金额", [a["amount"], b["amount"]])]
            )
        if reason or plan.diagnose or plan.metric in ("visitors", "conversion"):
            r["status"] = "partial"
            proof(r, "E4", "渠道核验未通过", reason or "未映射渠道表。")
            claim(
                r,
                "limit",
                (reason or "未映射渠道表。") + "无法验证渠道贡献。请核对渠道快照和访客归属。",
                "E4",
            )
        return r

    base, current = (v["counts"] for v in traffic)
    v0, v1 = (sum(v for v, _ in rows.values()) for rows in (base, current))
    cr0, cr1 = division(a["payers"], v0), division(b["payers"], v1)
    proof(
        r,
        "E3",
        "渠道访客与支付",
        "同一地区每期访客去重后，与同一期间去重的支付用户集合核对。",
        sql=traffic[-1]["sql"],
        params=[x["params"] for x in traffic],
        time=traffic[-1]["time"],
        data={"来源": traffic[-1]["source"], "基期访客、支付": base, "本期访客、支付": current},
    )
    proof(
        r,
        "E4",
        "两期核对一致",
        "逐期检查访客唯一归属及渠道支付人数之和。",
        data={
            "交易支付人数": [a["payers"], b["payers"]],
            "渠道支付人数": [sum(buyers for _, buyers in x.values()) for x in (base, current)],
        },
    )
    kpi(r, "支付转化率", "%", cr1 * 100, cr0 * 100, "E3")
    if plan.metric == "visitors":
        kpi(r, "访客数", "人", v1, v0, ref="E3")
    if plan.metric in ("visitors", "conversion"):
        r["kpis"].insert(0, r["kpis"].pop())
    visitor_fact = f"两期访客均为 {v0:,} 人。" if v0 == v1 else f"访客数从 {v0:,} 变为 {v1:,}。"
    claim(
        r,
        "fact",
        visitor_fact + f"整体支付转化率从 {fmt(cr0 * 100, '%')} "
        f"变为 {fmt(cr1 * 100, '%')}，变化 {fmt((cr1 - cr0) * 100, ' 个百分点')}。",
        "E3",
        "E4",
    )
    if can_split:
        factors = contributions([v0, cr0, a["arpu"]], [v1, cr1, b["arpu"]])
        waterfall(
            r, "支付 GMV 变化拆解", unit, ["访客数", "转化率", "人均支付"], factors, a["amount"], b["amount"]
        )
        proof(
            r,
            "F1",
            "金额贡献复算",
            "依次替换访客数、转化率、人均支付金额，三项之和等于总差额。",
            data={"各项贡献": factors, "差额": b["amount"] - a["amount"]},
        )
    split = channel_effects(base, current)
    if not split:
        table(
            r,
            "渠道访客与支付",
            ["渠道", "基期访客", "本期访客", "基期支付人数", "本期支付人数"],
            [
                [
                    c,
                    base.get(c, [None, None])[0],
                    current.get(c, [None, None])[0],
                    base.get(c, [None, None])[1],
                    current.get(c, [None, None])[1],
                ]
                for c in sorted(base.keys() | current.keys())
            ],
        )
        r["status"] = "partial"
        claim(r, "limit", "渠道在两期未同时出现或分母为零，无法区分结构和渠道内效应。", "E3")
        return r
    mix = sum(x["mix"] for x in split)
    within = sum(x["within"] for x in split)
    if abs(mix + within - (cr1 - cr0) * 100) > D("0.000001"):
        r["status"] = "partial"
        claim(r, "limit", "贡献合计无法还原整体转化率变化，已暂停渠道拆解。", "E4")
        return r
    r["effects"] = dict(mix=mix, within=within)
    proof(
        r,
        "E5",
        "渠道贡献拆解",
        "结构贡献 = 占比变化 × 两期转化率均值。渠道内贡献 = 转化率变化 × 两期占比均值。"
        "按渠道求和后乘以 100 得到百分点。",
        data={"分项": split, "合计": r["effects"]},
    )
    table(
        r,
        "渠道拆解",
        [
            "渠道",
            "基期访客",
            "本期访客",
            "基期转化率",
            "本期转化率",
            "结构贡献 (百分点)",
            "渠道内贡献 (百分点)",
        ],
        [
            [
                x["channel"],
                base[x["channel"]][0],
                current[x["channel"]][0],
                fmt(x["r0"] * 100, "%"),
                fmt(x["r1"] * 100, "%"),
                fmt(x["mix"]),
                fmt(x["within"]),
            ]
            for x in split
        ],
    )
    chart(r, "转化率贡献", "bar", "个百分点", ["渠道结构", "渠道内转化"], [("变化", [mix, within])])
    chart(
        r,
        "各渠道访客占比",
        "bar",
        "%",
        [x["channel"] for x in split],
        [("基期", [x["w0"] * 100 for x in split]), ("本期", [x["w1"] * 100 for x in split])],
    )
    claim(
        r,
        "reason",
        f"渠道结构贡献 {fmt(mix, ' 个百分点')}，渠道内转化贡献 {fmt(within, ' 个百分点')}。",
        "E3",
        "E4",
        "E5",
    )
    if mix:
        x = max(split, key=lambda row: abs(row["mix"]))
        claim(
            r,
            "reason",
            f"{x['channel']}渠道的访客占比从 {fmt(x['w0'] * 100, '%')} 变为 {fmt(x['w1'] * 100, '%')}。",
            "E3",
            "E5",
        )
        claim(
            r,
            "advice",
            f"请流量运营核对{x['channel']}渠道的曝光、点击和来源标记，先区分流量变化与归属调整。",
            "E5",
        )
    if within:
        x = max(split, key=lambda row: abs(row["within"]))
        claim(
            r,
            "reason",
            f"{x['channel']}渠道的支付转化率从 {fmt(x['r0'] * 100, '%')} 变为 {fmt(x['r1'] * 100, '%')}。",
            "E3",
            "E5",
        )
        claim(
            r,
            "advice",
            f"请运营对比{x['channel']}渠道两期商品页访问、下单与支付人数，定位转化变化的环节。",
            "E5",
        )
    claim(r, "limit", "上述拆解说明了指标如何变化。现有数据无法确认营销、曝光或竞争策略的因果影响。", "E5")
    return r
