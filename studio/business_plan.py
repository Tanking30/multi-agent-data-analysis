"""Resolve named metrics into constrained plans. Only declared fields can be queried."""

import re
from datetime import date, timedelta

from .planning import ACTIVE_METRICS, MAX_BUSINESS_DAYS, Clarify, Unsupported, Plan, calendar_text, today, ORD
from .semantic import AD_METRICS, METRICS, LABELS

INTENTS = {
    "ab": r"(?<![a-z])a/?b(?![a-z])|实验组|显著性|显著提升",
    "churn": r"(?:流失|不活跃).{0,8}(?:预测|风险|概率)|预测.{0,12}流失",
    "forecast": r"预测|未来.{0,8}(?:销售|收入|销量)",
    "drivers": r"(?:销售额|成交额|收入|金额).*(?:归因|为什么|异动|贡献|拆解|原因|为何)|(?:为什么|为何|拆解|分析异动).*(?:销售额|成交额|收入|金额)|多维归因",
    "rolling": r"移动均值|移动平均|滚动均值|滚动平均|均线",
    "cumulative": r"累计销售|销售额累计|累计收入",
    "stickiness": r"黏性|粘性|dau[/÷]mau|日活[/÷]月活",
    "retention": r"留存|回访率",
    "funnel": r"漏斗|曝光.*点击.*(?:下单|支付)|(?:用户|下单|支付)的?转化率",
    "ltv": r"ltv|生命周期价值",
    "rfm": r"rfm|用户分群|客户分群|高价值用户",
    "repurchase": r"复购率|复购人数",
    "cycle": r"购买周期|购买间隔|复购间隔|复购周期",
    "arpu": r"arpu|每活跃用户收入",
    "growth": r"用户增长|新增.*(?:流失|回流)|流失|回流|活跃.*新增",
    "new_users": r"新增用户|新注册|注册人数|新用户数|新增人数",
    "dau": r"dau|日活|日均活跃|每天.{0,3}活跃|每日.{0,3}活跃",
    "wau": r"wau|周活|周均活跃|每周.{0,3}活跃",
    "mau": r"mau|月活|月均活跃|每月.{0,3}活跃",
    "ctr": r"ctr|点击率",
    "cvr": r"cvr|广告转化率|点击转化率",
    "cpc": r"cpc|点击成本|点击单价",
    "cpm": r"cpm|千次(?:曝光|展示|展现)成本",
    "cpa": r"cpa|获客成本|单次转化成本|转化成本",
    "roas": r"roas|广告支出回报|广告回报率|广告投入产出",
    "ads": r"广告投放|广告效果|广告概览|投放效果|广告表现",
}


def _identify(ds, q):
    if any(f["name"].lower().replace(" ", "") in q for f in ds["formulae"]):
        return ""
    matched = [k for k, pattern in INTENTS.items() if re.search(pattern, q)]
    if not matched:
        if "转化率" in q:
            raise Clarify(
                "请选择广告转化率（转化次数 ÷ 点击次数）或用户转化漏斗（有序完成用户 ÷ 起点用户）。"
            )
        return ""
    if matched[0] == "funnel":
        steps = (ds.get("business") or {}).get("funnel_steps", [])
        if steps:
            end = re.search(r"(下单|支付)的?转化率", q)
            start = re.search(r"从(.+?)(?:到|至|→)", q)
            if end and end[1] != steps[-1] or start and start[1] != steps[0]:
                raise Clarify("当前漏斗按“" + " → ".join(steps) + "”计算。请先在业务指标中调整起点和终点。")
    if matched[0] in ("ab", "churn", "funnel", "stickiness", "drivers"):
        return matched[0]
    if matched[0] == "forecast" and "销量" in q:
        raise Clarify("当前销售预测按金额计算，不能代替件数或销量预测。请明确是否要预测销售额。")
    if matched[0] == "forecast" and not re.search("销售|收入|金额|成交", q):
        raise Clarify("请选择销售预测或用户流失预测，并明确要预测的对象。")
    if len(set(matched) & (AD_METRICS - {"ads"})) > 1 and set(matched) <= AD_METRICS:
        return "ads"
    if len(set(matched) - {"ads", "new_users"}) > 1 and matched[0] not in ("growth", "retention"):
        raise Clarify("识别到多个不同的分析任务。请分别选择指标，或使用广告投放概览。")
    if set(matched) & AD_METRICS and set(matched) - AD_METRICS:
        raise Clarify("投放和用户明细的统计粒度不同。请分别查看广告投放概览和分渠道用户留存。")
    return matched[0]


def _horizon(code, q):
    q = re.sub(
        r"(?:(?:19|20)\d\d[-/年])?\d{1,2}月\d{1,2}[日号]|(?:19|20)\d\d[-/]\d{1,2}[-/]\d{1,2}[日号]?|最?近\d+[天日]|过去\d+[天日]",
        "",
        calendar_text(q),
    )
    if code == "retention":
        days = {int(n or d) for n, d in re.findall(r"(\d+)(?=日|天)|d(\d+)", q)}
        for series in re.findall(r"\d+(?:[、/，,和及]\d+)+(?=[天日])", q):
            days.update(int(n) for n in re.findall(r"\d+", series))
        if "次日" in q or "翌日" in q:
            days.add(1)
        if days - {1, 3, 7, 30}:
            raise Clarify("留存支持次日、第 3、7、30 天或全部窗口。")
        return next(iter(days)) if len(days) == 1 else 0
    if code in ("forecast", "rolling", "ltv", "churn"):
        values = re.findall(r"(?<![年月\d])(\d+)(?:天|日)", q)
        if values:
            return int(values[-1])
        weeks = re.search(r"未来(\d+|[一二两三四五十])周", q)
        if weeks:
            return 7 * (ORD[weeks[1]] if weeks[1] in ORD else int(weeks[1]))
    return 0


def business_plan(ds, question, q, previous, period):
    code = _identify(ds, q)
    mean_only = previous.field in ACTIVE_METRICS and re.fullmatch(
        r"(?:那|看)?(?:平均值?|均值)(?:呢|是多少|多少)?[?？。]?", q
    )
    explicit = re.search(
        "多少条|记录数|总行数|多少行|记录总数|多少次|笔数|条数|总记录|多少笔|非空|去重|合计|求和|均值|平均值|最大值|最小值",
        q,
    ) or any(f["name"].lower().replace(" ", "") in q for f in ds["formulae"])
    follow = (
        previous.metric == "business"
        and not code
        and (
            mean_only
            or (
                not explicit
                and (period or re.search(r"只看|换成|按|分组|=|等于|全部期间|全部时间|近\d+天|取消筛选", q))
            )
        )
    )
    if not code and not follow:
        if previous.metric == "business":
            previous.metric, previous.field, previous.horizon = "rows", "", 0
            previous.active_mean = False
            previous.grain, previous.group = "", ""
            previous.compare = False
        return None
    code = code or previous.field
    if re.search("排除|除了|不含|不等于|分位数|同比|按行号", q):
        raise Clarify("该分析只接受明确的等值筛选，请通过分析条件限定口径。")
    p = Plan(metric="business", field=code, start=previous.start, end=previous.end, filters=previous.filters)
    if code in ACTIVE_METRICS:
        p.active_mean = bool(re.search("平均|均值|[日周月]均", q) or (follow and previous.active_mean))
    if follow:
        p.group, p.grain, p.horizon = previous.group, previous.grain, previous.horizon
    else:
        p.horizon = _horizon(code, q)
        if p.horizon > 90 or re.search(r"(?<!\d)0[天日]|d0留存", q):
            raise Clarify("观察或预测窗口须为 1 至 90 个自然日。")
    if "全部期间" in q or "全部时间" in q:
        p.start = p.end = None
    recent = re.search(r"(?:最?近|过去)(\d+)[天日]", q)
    if recent:
        if period or not 1 <= int(recent[1]) <= MAX_BUSINESS_DAYS:
            raise Clarify("请指定一个明确的日期区间，或单独使用最近 N 天。")
        p.end = (
            min(today(ds) - timedelta(days=1), date.fromisoformat(ds["end"]))
            if ds["confirmed"]
            else today(ds) - timedelta(days=1)
        )
        p.start = p.end - timedelta(days=int(recent[1]) - 1)
    if re.search(r"环比|比上(?:周|月)", q) and code not in ("drivers", "growth"):
        raise Clarify("该指标请按趋势查看，或分别指定两个期间。")
    if re.search("不限|取消筛选|全部地区|所有渠道|全部渠道|清除筛选", q):
        p.filters = {}
    columns = (ds.get("business") or {}).get("columns", {})
    dimensions = {
        LABELS[k]: v for k, v in columns.items() if k in ("channel", "campaign", "product", "region")
    }
    groups = set()
    selected = set()
    for name, f in ds["fields"].items():
        if f["role"] == "private":
            continue
        for label in {name, f["alias"], *(k for k, v in dimensions.items() if v == name)} - {""}:
            token = re.escape(label.replace(" ", "").lower())
            if re.search(r"(?:按照?|各个?|每个|不同|哪个)" + token + "|" + token + "分组", q):
                groups.add(name)
            match = re.search(
                re.escape(label) + r"\s*(?:等于|=|为(?!什么|何))\s*([^，,。?？]+)", question, re.I
            )
            if match:
                val = match[1].strip()
                p.filters[name] = re.split("的(?=.+)|(?=统计|查看)", val, maxsplit=1)[0].strip()
                selected.add(name)
    if (
        len(selected) < len(re.findall("等于|=", q))
        or (re.search("华东|华南|华北|华中|东北|西南|西北", q) and columns.get("region") not in selected)
        or any(
            k in q and v not in selected | groups and not re.search("全部" + k + "|所有" + k, q)
            for k, v in dimensions.items()
        )
    ):
        raise Clarify(
            "有维度或筛选未能确认。可写“渠道=搜索，点击率”或“按渠道看点击率”，也可在分析条件中选择。"
        )
    if len(groups) > 1:
        raise Clarify("一次请选择一个分组维度。销售额异动归因可以分别展示多个维度。")
    if groups:
        p.group, p.grain = next(iter(groups)), ""
    elif re.search(r"按(?:照)?(?!日|月|周|天|时间|日期|自然|用户|注册日)", q) or re.search(
        "各渠道|各广告计划|各地区", q
    ):
        raise Clarify("未识别到分组列，请在数据设置检查业务字段并选择一个分组。")
    if "不分组" in q or "总览" in q:
        p.group = ""
    date_only = period and re.search(
        r"(?:只看|仅看|限定)(?:在)?(?:\d{4}年|\d{1,2}月|\d{4}[-/]\d)", calendar_text(q)
    )
    if re.search("只看|仅看|限定", q) and not (date_only or "=" in q or "等于" in q or "为" in q):
        raise Clarify("请把筛选写为“渠道=搜索，日活”，或在分析条件里选择。")
    if METRICS[code]["trend"]:
        for grain, patt in [
            ("week", "每周|按周|按自然周"),
            ("month", "每月|按月"),
            ("day", "按天|按日|每天|每日|逐日|趋势"),
        ]:
            if re.search(patt, q):
                p.grain = grain
                break
    if code in ACTIVE_METRICS and re.search("按日|按天|按周|按月", q):
        if not re.search({"dau": "按日|按天", "wau": "按周", "mau": "按月"}[code], q):
            raise Clarify("请在日活、周活或月活中选择一种时间粒度。")
    rank = re.search(r"(前|后|top)(\d+)(?![\d天日年月周])", q)
    if rank:
        if not p.group or not 1 <= int(rank[2]) <= 200 or code not in AD_METRICS:
            raise Clarify("请在广告指标中选择分组，排名条数为 1 到 200。")
        p.limit = int(rank[2])
        p.order = "asc" if rank[1] == "后" else "desc"
    if "最低" in q or "升序" in q:
        p.order = "asc"
    return p


def validate_business(ds, p):
    if ds["kind"] != "generic" or not ds.get("business"):
        raise Clarify("请在数据设置中选择通用分析，检查并保存“业务指标”映射。")
    spec = METRICS.get(p.field)
    if not spec:
        raise Clarify("请选择已登记的业务指标。")
    b = ds["business"]
    c = b["columns"]
    missing = [LABELS[k] for k in spec["required"] if not c.get(k)]
    time = ds["mapping"].get("time")
    if not time and (p.field not in AD_METRICS | {"ab"} or p.grain or p.start):
        missing.append("时间字段（口径与映射）")
    if (
        b["active_events"]
        and not c.get("event")
        and p.field in {"dau", "wau", "mau", "growth", "stickiness", "churn", "arpu", "retention"}
    ):
        missing.append("活跃事件列")
    if missing:
        raise Clarify(
            "计算" + spec["name"] + "需要映射" + "、".join(missing) + "。请在数据设置中核对业务指标。"
        )
    if time and time == c.get("registered") and p.field not in AD_METRICS | {"new_users", "ab"}:
        raise Clarify("注册日期只能标识新增人群。请将时间字段设为独立的事件时间或成交时间。")
    if p.field not in AD_METRICS:
        protected = {time, *(c.get(k) for k in ("event", "registered", "amount", "status", "outcome"))}
        if p.field == "ab":
            protected.add(c.get("variant"))
        if (set(p.filters) | {p.group}) & protected:
            raise Clarify(
                "直接按事件、日期或结果字段筛选或分组会改变统计人群。请用统计期间选日期，在业务指标中设置活跃事件或成交口径，分组请选择渠道等维度。"
            )
    if (p.group and not spec["group"]) or (p.grain and not spec["trend"]) or p.diagnose or p.share:
        raise Clarify("所选指标不支持这些分组、时间粒度或占比条件，请调整分析条件。")
    if p.compare and p.field != "drivers":
        raise Clarify("该指标使用自身的观察窗口，不支持额外环比。")
    if p.field == "retention" and p.horizon not in (0, 1, 3, 7, 30):
        raise Clarify("留存支持次日、第 3、7、30 天或全部窗口。")
    if p.field == "churn" and p.horizon not in (0, 7):
        raise Clarify("当前预测未来 7 天的流失风险。")
    if p.horizon and p.field not in ("retention", "ltv", "forecast", "rolling", "churn"):
        raise Clarify("此指标没有可调整的观察天数。")
    if p.field in ("ltv", "forecast", "rolling", "churn") and not p.horizon:
        p.horizon = 30 if p.field in ("ltv", "forecast") else 7
    if spec["covered"] and not ds["confirmed"]:
        raise Unsupported("请在数据设置确认数据已到齐并填写完整覆盖起止日，再计算" + spec["name"] + "。")
    if bool(p.start) != bool(p.end):
        raise Clarify("请同时给出起止日期。")
    if ds["confirmed"] and time and not p.start:
        p.start, p.end = (
            date.fromisoformat(ds["start"]),
            min(today(ds) - timedelta(days=1), date.fromisoformat(ds["end"])),
        )
        if p.field in ("growth", "drivers"):
            p.start = p.end - timedelta(days=6)
    if spec["covered"] and p.end >= today(ds):
        raise Clarify("请选择已经结束的完整日期。")
    if p.field == "drivers":
        p.compare = True
    if p.field == "growth" and p.start - (p.end - p.start) - timedelta(days=1) <= date.fromisoformat(
        ds["start"]
    ):
        raise Clarify("增长分析需要本期、等长前期及更早的历史。请缩短本期或补齐历史。")
    if p.start and (p.end - p.start).days >= MAX_BUSINESS_DAYS:
        raise Clarify(f"分析跨度超过 {MAX_BUSINESS_DAYS} 日，请缩小时间范围。")
    if p.group and (
        p.group in (c.get("user"), c.get("order"), time) or ds["fields"][p.group]["role"] == "time"
    ):
        raise Unsupported("请选择非个人、非时间维度分组。")
    if p.field == "drivers" and not p.group:
        for k in ("channel", "region", "product", "campaign"):
            if c.get(k) and c[k] in {c.get("user"), c.get("order"), time}:
                raise Unsupported("请勿将用户、订单或时间列映射为销售拆解维度。")
