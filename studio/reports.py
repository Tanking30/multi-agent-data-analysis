"""Compose facts, tables and visual encodings from a single verified result."""

from datetime import date, timedelta
from decimal import Decimal as D, ROUND_HALF_UP

from .metrics import contributions, delta
from .queries import MONEY, division, quantize
from .planning import Unsupported

SYMBOL = {"CNY": "¥", "GBP": "£", "USD": "$", "EUR": "€"}


def fmt(value, unit=""):
    if value is None:
        return "无定义"
    n = D(str(value))
    if unit in MONEY or unit in ("%", "％"):
        text = f"{n.quantize(D('.01'), rounding=ROUND_HALF_UP):,.2f}"
    else:
        text = f"{n:,.4f}".rstrip("0").rstrip(".")
    return SYMBOL[unit] + text if unit in SYMBOL else text + unit


def new_report(title):
    return dict(title=title, status="done", kpis=[], claims=[], evidence=[], charts=[], tables=[])


def claim(r, kind, text, *refs):
    number = int(r["claims"][-1]["id"][1:]) + 1 if r["claims"] else 1
    r["claims"].append(dict(id=f"C{number}", kind=kind, text=text, refs=list(refs)))


def proof(r, ident, title, detail, **kwargs):
    r["evidence"].append(dict(id=ident, title=title, detail=detail, **kwargs))


def kpi(r, name, unit, last, prev=None, ref="E1"):
    new = D(str(last)) if last is not None else None
    old = D(str(prev)) if prev is not None else None
    diff, rate = delta(old, new)
    item = dict(
        label=name,
        unit=unit,
        value=quantize(new, unit),
        before=quantize(old, unit),
        change=quantize(diff, unit),
        rate=rate,
        ref=ref,
    )
    r["kpis"].append(item)
    return item


def chart(r, title, kind, unit, labels, series, group=""):
    r["charts"].append(
        dict(
            title=title,
            type=kind,
            unit=unit,
            labels=labels,
            group=group,
            series=[{"name": n, "values": [quantize(v, unit) for v in vals]} for n, vals in series],
        )
    )


def table(r, title, columns, rows):
    r["tables"].append(dict(title=title, columns=columns, rows=rows))


def waterfall(r, title, unit, labels, changes, start, end):
    if abs(sum(changes) - (end - start)) > D("0.000001"):
        raise Unsupported("贡献拆解无法还原两期差额，请核对统计口径。")
    chart(r, title, "waterfall", unit, ["基期", *labels, "本期"], [("金额", [start, *changes, end])])


def summary(metric):
    unit, change, rate = metric["unit"], metric["change"], metric["rate"]
    val = fmt(metric["value"], unit)
    if metric["before"] is None:
        return f"{metric['label']}为 {val}。"
    label = metric["label"] + (" " if metric["label"].endswith("GMV") else "")
    before = fmt(metric["before"], unit)
    if metric["value"] is None:
        return f"{label}基期为 {before}，本期无定义，不能计算环比。"
    if metric["before"] == metric["value"] and metric["before"]:
        return f"{label}两期均为 {val}，环比持平。"
    begin = f"{label}从 {before} 变为 {val}"
    if unit in ("%", "％"):
        begin += f"，变化 {fmt(change, ' 个百分点')}"
    if rate is None:
        return f"{begin}，基期为零，环比无定义。"
    if not rate:
        return f"{begin}，环比持平。"
    direction = "增长" if rate > 0 else "下降"
    return f"{begin}，相差 {fmt(abs(change), unit)}，环比{direction} {fmt(abs(rate) * 100, '%')}。"


def _dates(labels, grain, limit=1500):
    if not labels:
        return []
    point = date.fromisoformat(min(labels))
    end = date.fromisoformat(max(labels))
    result = []
    while point <= end:
        result.append(str(point))
        if len(result) > limit:
            raise Unsupported(f"时间分组超过 {limit:,} 个。请缩短期间或改用更大的时间粒度。")
        if grain == "month":
            point = (point.replace(day=28) + timedelta(days=4)).replace(day=1)
        else:
            point += timedelta(days=7 if grain == "week" else 1)
    return result


def _groups(r, p, parts):
    last = parts[-1]
    names = set().union(*(x["groups"].keys() for x in parts))
    if p.grain and p.start:
        for d in (p.start, p.end):
            bucket = (
                d.replace(day=1)
                if p.grain == "month"
                else d - timedelta(days=d.weekday())
                if p.grain == "week"
                else d
            )
            names.add(str(bucket))
    if not names:
        return
    unit, metric = last["units"][0], last["title"][0]
    if p.grain:
        names.discard("（空值）")
        labels = _dates(names, p.grain)
        dimension = {"day": "日期", "week": "周起始日", "month": "月份"}[p.grain]
    else:

        def rank(label):
            value = last["groups"].get(label, [None])[0]
            return (value is None, (value or 0) * (-1 if p.order == "desc" else 1), label)

        labels = sorted(names, key=rank)[: p.limit]
        dimension = p.group
    if not labels:
        return
    series, columns = [], [dimension]
    rows = [[name] for name in labels]
    for part, suffix in zip(parts, ["基期", "本期"] if p.compare else [""], strict=False):
        data = [part["groups"].get(n, [None])[0] for n in labels]
        if p.grain and p.metric == "paid" and part.get("confirmed"):
            data = [x if x is not None else 0 for x in data]
        series.append((suffix or metric, data))
        columns.append((suffix + metric) + (f" ({unit})" if unit else ""))
        if p.share:
            columns.append(suffix + "占比")
        for row, val in zip(rows, data, strict=False):
            row.append(quantize(val, unit))
            if p.share:
                rate = division(val, part["total"][0])
                row.append(fmt(100 * rate if rate is not None else None, "%"))
    title = metric + ("趋势" if p.grain else f" · 按 {dimension} 分组")
    chart(r, title, "line" if p.grain else "bar", unit, labels, series, p.group)
    if p.compare:
        columns.append("变化额")
        for idx, row in enumerate(rows):
            a, b = (values[idx] for _, values in series)
            row.append(quantize(b - a, unit) if a is not None and b is not None else None)
    table(r, title, columns, rows)
    proof(
        r,
        "G1",
        "分组与排序",
        f"全量分组 {len(names)} 项，展示 {len(labels)} 项。占比分母取筛选后的全量合计。",
        data={"分母": last["total"][0], "排序": "时间顺序" if p.grain else p.order, "展示行": rows[:20]},
    )
    if p.group and series[-1][1][0] is not None:
        rank_word = "最高" if p.order == "desc" else "最低"
        claim(
            r,
            "fact",
            f"按 {dimension} 分组，{labels[0]} 的{metric}{rank_word}，为 {fmt(series[-1][1][0], unit)}。",
            "G1",
        )


def _invoice_explanation(r, parts, country_parts):
    old, new = parts
    values = [dict(zip(part["title"], part["total"], strict=False)) for part in parts]
    a, b = values
    if a["正向发票数"] and b["正向发票数"]:

        def factor(item):
            return [item["正向发票数"], item["单张发票均额"]]

        numbers = contributions(factor(a), factor(b))
        unit = next(u for t, u in zip(old["title"], old["units"], strict=False) if t == "正向开票额")
        waterfall(
            r, "开票额变化拆解", unit, ["发票数", "单张均额"], numbers, a["正向开票额"], b["正向开票额"]
        )
        proof(
            r,
            "F1",
            "开票额拆解",
            "依次替换发票数、单张均额。交互项归入第二项。",
            data={"数量贡献": numbers[0], "均额贡献": numbers[1]},
        )
        claim(
            r,
            "reason",
            f"先替换发票数，金额变化 {fmt(numbers[0], unit)}。再替换单张均额，金额变化 {fmt(numbers[1], unit)}。",
            "F1",
        )
    if not country_parts:
        return
    x, y = country_parts
    keys = x["groups"].keys() | y["groups"].keys()
    diffs = [(k, y["groups"].get(k, [0])[0] - x["groups"].get(k, [0])[0]) for k in keys]
    positive = sorted([z for z in diffs if z[1] > 0], key=lambda z: (-z[1], z[0]))[:3]
    negative = sorted([z for z in diffs if z[1] < 0], key=lambda z: (z[1], z[0]))[:3]
    selected = positive + negative
    net = y["total"][0] - x["total"][0]
    rest = net - sum(z[1] for z in selected)
    if sum(z[1] for z in diffs) != net:
        raise Unsupported("国家分组差额与开票额变化不一致。")
    rows = [[k, quantize(v, unit)] for k, v in selected + [("其他", rest)]]
    table(r, "国家对开票额变化的贡献", ["客户所在国", f"金额差 ({unit})"], rows)
    proof(
        r,
        "F2",
        "国家贡献核对",
        "分别展示正负方向的前三项，未展示的国家合计列入其他。",
        sql=y["sql"],
        params=[x["params"], y["params"]],
        data={"分组差额之和": net},
    )
    claim(
        r,
        "advice",
        "请运营先核对变化最大的国家，按商品细分发票增长与单张均额变化。发票记录不能证明支付转化发生了变化。",
        "F2",
    )


def general_report(ds, p, parts, country_parts=None):
    old, new = parts[0], parts[-1]
    if any(not part["count"] for part in parts):
        raise Unsupported("筛选后没有匹配记录。请核对所选日期、地区与口径，空结果不会被当作零。")
    r = new_report(new["title"][0] + ("环比分析" if p.compare else "趋势" if p.grain else "分析"))
    for i, (label, unit) in enumerate(zip(new["title"], new["units"], strict=False)):
        kpi(r, label, unit, new["total"][i], old["total"][i] if p.compare else None)
    undefined = any(part["total"][0] is None for part in parts)
    if undefined:
        claim(r, "limit", "指标存在空值或分母为零，相关期间结果无定义，不当作零处理。", "E1")
    rows = [[part["period"], part["count"], part["total"]] for part in parts]
    proof(
        r,
        "E1",
        "查询与汇总",
        "按当前快照执行只读 SQL。参数按基期、本期顺序列出，日期右端不包含在内。",
        sql=new["sql"],
        params=[part["params"] for part in parts],
        time=new["time"],
        data={"字段": new["title"], "期间 / 合格行数 / 原始聚合结果": rows},
    )
    if p.compare:
        proof(
            r,
            "E2",
            "两期复算",
            "差额 = 本期 − 基期。环比 = 差额 ÷ 基期。原始结果参与计算。",
            data={"基期": old["total"], "本期": new["total"], "变化率": [k["rate"] for k in r["kpis"]]},
        )
    claim(r, "fact", summary(r["kpis"][0]), *(["E1", "E2"] if p.compare else ["E1"]))
    table(
        r,
        "汇总明细",
        ["期间", "合格行数"]
        + [f"{name} ({u})" if u else name for name, u in zip(new["title"], new["units"], strict=False)],
        [
            [
                " 至 ".join(x["period"]) if x["period"][0] else "全部期间",
                x["count"],
                *[quantize(v, u) for v, u in zip(x["total"], x["units"], strict=False)],
            ]
            for x in parts
        ],
    )
    if any(x["missing"] for x in parts):
        counts = "，".join(
            f"{name}{part['missing']:,} 行"
            for name, part in zip(["基期", "本期"] if p.compare else [""], parts, strict=True)
        )
        detail = "每列合计忽略自身空值。" if p.metric == "custom" else "聚合时不计入这些空值。"
        if (
            p.metric == "custom"
            and next(x["scope"] for x in ds["formulae"] if x["name"] == p.field) == "row_sum"
        ):
            detail = "逐行计算后求和，不计入缺失值或分母为零的行。"
        claim(r, "limit", f"指标输入不完整或逐行运算无定义的记录共 {counts}。{detail}", "E1")
        r["evidence"][0]["data"]["指标输入异常行数"] = [x["missing"] for x in parts]
    boundary = new.get("boundaries")
    if boundary and p.metric == "rows":
        proof(
            r,
            "Q1",
            "上车时间边界",
            "月度文件按原表的实际上车时间核对，保留本地时间。",
            sql=boundary["sql"],
            params=new["params"],
            data={
                "全表": boundary["total"],
                "早于范围": boundary["earlier"],
                "晚于范围": boundary["later"],
                "时间缺失": boundary["missing"],
                "期间内": new["count"],
            },
        )
        claim(
            r,
            "fact",
            f"文件共有 {boundary['total']:,} 条记录。按上车时间筛选，{boundary['earlier']:,} 条早于该期间，{boundary['later']:,} 条晚于该期间，{boundary['missing']:,} 条缺少时间，共排除 {boundary['total'] - new['count']:,} 条。",
            "Q1",
        )
    if new.get("check_sql"):
        excluded = [x["scanned"] - x["count"] for x in parts]
        proof(
            r,
            "Q1",
            "开票明细纳入检查",
            "对比同一筛选下的原始行数与正向行数。排除发票号缺失、冲销、数量或单价非正及缺失的行。",
            sql=new["check_sql"],
            params=[x["params"] for x in parts],
            data={
                "原始行数": [x["scanned"] for x in parts],
                "合格行数": [x["count"] for x in parts],
                "排除行数": excluded,
            },
        )
        if any(excluded):
            amounts = "，".join(
                f"{name}排除 {n:,} 行"
                for name, n in zip(["基期", "本期"] if p.compare else [""], excluded, strict=False)
            )
            claim(r, "limit", f"正向开票规则下，{amounts}。已保留缺少客户编号的合格行。", "Q1")
    _groups(r, p, parts)
    if p.metric in ("gross", "per_invoice", "invoices") and p.compare:
        for metric in r["kpis"][1:]:
            claim(r, "fact", summary(metric), "E1", "E2")
        _invoice_explanation(r, parts, country_parts)
    if not r["charts"] and p.compare and not undefined:
        chart(
            r,
            new["title"][0] + "对比",
            "bar",
            new["units"][0],
            ["基期", "本期"],
            [(new["title"][0], [old["total"][0], new["total"][0]])],
        )
    if p.metric in ("signed", "gross", "invoices", "per_invoice"):
        claim(r, "limit", "按开票时间统计，金额不代表实付金额或利润。", "E1")
    if ds["kind"] == "taxi" and p.metric == "costs":
        claim(r, "limit", "计收总额包含已记录的小费，不含现金小费，不能用来估计司机净收入。", "E1")
    if not ds["confirmed"]:
        claim(r, "limit", "数据覆盖范围尚未确认，结果仅描述文件内的匹配记录。", "E1")
    return r
