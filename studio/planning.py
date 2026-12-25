"""Constrained plans shared by offline, model and explicit condition entry."""

import calendar
import re
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from .catalog import Strict
from .storage import UserError


class Clarify(UserError):
    def __init__(self, prompt, *choices):
        super().__init__(prompt)
        self.choices = list(choices)


class Unsupported(UserError):
    pass


PAYMENT_METRICS = {"paid", "payers", "arpu", "visitors", "conversion"}
ACTIVE_METRICS = {"dau", "wau", "mau"}
MAX_BUSINESS_DAYS = 3660


class Plan(Strict):
    metric: Literal[
        "rows",
        "count",
        "distinct",
        "sum",
        "avg",
        "min",
        "max",
        "custom",
        "gross",
        "signed",
        "invoices",
        "per_invoice",
        "paid",
        "payers",
        "arpu",
        "visitors",
        "conversion",
        "costs",
        "business",
    ] = "rows"
    field: str = ""
    start: date | None = None
    end: date | None = None
    compare: bool = False
    diagnose: bool = False
    group: str = ""
    grain: Literal["", "day", "week", "month"] = ""
    limit: int = Field(default=20, ge=1, le=200)
    order: Literal["desc", "asc"] = "desc"
    filters: dict[str, str] = Field(default_factory=dict, max_length=10)
    share: bool = False
    horizon: int = Field(default=0, ge=0, le=90)
    active_mean: bool = False

    def periods(self):
        """Return inclusive dates, SQL converts the end to an exclusive bound."""
        if not self.compare:
            return [(self.start, self.end)]
        if self.start.day == 1 and self.end == month_end(self.start):
            end = self.start - timedelta(days=1)
            start = end.replace(day=1)
        else:
            end = self.start - timedelta(days=1)
            start = end - (self.end - self.start)
        return [(start, end), (self.start, self.end)]


def month_end(start):
    return start.replace(day=calendar.monthrange(start.year, start.month)[1])


def today(ds):
    if ds["sample"] in ("mix", "within", "both", "growth", "ads"):
        return date(2026, 12, 22)
    return datetime.now(ZoneInfo(ds["zone"])).date()


def calendar_text(question):
    """Normalize calendar tokens only for date and window parsing."""
    digits = str.maketrans("〇零一二三四五六七八九", "00123456789")

    def number(match):
        token = match[0].translate(digits)
        if "十" not in token:
            return token
        tens, ones = token.split("十")
        return str(10 * int(tens or 1) + int(ones or 0))

    question = re.sub(r"[一二][〇零一二三四五六七八九]{3}(?=年)", number, question)
    cn = r"(?:[一二三]?十[一二三四五六七八九]?|[一二三四五六七八九])"
    question = re.sub(r"(?<![上近过每])" + cn + r"(?=月)", number, question)
    question = re.sub(r"(?<=[月至到~—-])" + cn + r"(?=[日号])", number, question)
    question = re.sub(r"(?<=第)" + cn + r"(?=[日天])", number, question)
    question = re.sub(r"(?<=\d)月份", "月", question)
    question = re.sub(r"上一(?:个)?月", "上月", question)
    question = re.sub(r"(?<!\d)((?:19|20)\d\d)[-/](\d{1,2})(?![\d/-])", r"\1年\2月", question)
    return re.sub(r"(\d{1,2}月)(\d{1,2}[日号][至到~—-])(\d{1,2}[日号])", r"\1\2\1\3", question)


def _dates(ds, question, previous=None):
    if "同比" in question:
        raise Unsupported("当前仅支持环比。可以按月查看历史趋势，或分别查询两个年份。")
    if re.search(r"(?:最近|近|过去)[\d一二两三四五六七八九十]+个?月|[上中下]旬", question):
        raise Clarify("请用起止日期明确统计范围，或指定最近 N 天。")
    year = re.search(r"((?:20|19)\d\d)\s*(?:年|[-/])", question)
    if not year and "月" in question:
        year = re.search(r"[，,]((?:20|19)\d\d)$", question)
    y = int(year[1]) if year else previous.year if previous else None
    if not y and ds["sample"] == "taxi":
        y = 2024
    if y:
        question = re.sub(r"(?<![\d年])(\d{1,2}月\d{1,2}[日号])", rf"{y}年\1", question)
    explicit = re.findall(
        r"(?<!\d)(20\d\d|19\d\d)(?:-|/|年)(\d{1,2})(?:-|/|月)(\d{1,2})(?:日|号)?(?![\d天])", question
    )
    if explicit:
        if len(explicit) > 2:
            raise Clarify("请指定一个明确的起止日期范围。")
        dates = [date(*map(int, parts)) for parts in explicit]
        return dates[0], dates[-1]
    now = today(ds)
    if "本周" in question or "这周" in question:
        return now - timedelta(days=now.weekday()), now
    weeks = set(re.findall("上上周|上周|上星期", question))
    if weeks:
        offset = 14 if weeks == {"上上周"} else 7
        start = now - timedelta(days=now.weekday() + offset)
        return start, start + timedelta(days=6)
    if "昨天" in question:
        day = now - timedelta(days=1)
        return day, day
    if "本月" in question:
        return now.replace(day=1), now
    mo = re.search(r"(?<!\d)(\d{1,2})\s*月", question)
    if mo:
        if not y:
            raise Clarify("请明确统计年份。", *(["2011 年", "2010 年"] if ds["kind"] == "retail" else []))
        start = date(y, int(mo[1]), 1)
        months = list(re.finditer(r"(?:(\d{4})年)?(\d{1,2})月", question))
        if len(months) > 1:
            if len(months) != 2:
                raise Clarify("请指定一个连续时间范围或相邻两月。")
            after = months[1]
            middle = question[months[0].end() : after.start()]
            second = date(int(after[1] or y), int(after[2]), 1)
            if re.fullmatch("到|至|[-—~]", middle):
                return start, month_end(second)
            if "比" in middle and second == (start - timedelta(days=1)).replace(day=1):
                return start, month_end(start)
            if "和" in middle and start == (second - timedelta(days=1)).replace(day=1) and "对比" in question:
                return second, month_end(second)
            raise Clarify("环比仅支持本月与相邻前一个月。其他月份请按月查看趋势。")
        return start, month_end(start)
    if year:
        return date(int(year[1]), 1, 1), date(int(year[1]), 12, 31)
    if "上月" in question or "上个月" in question:
        end = now.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    return None


def guard_question(ds, q):
    if re.search(
        r"\b(delete|insert|update|attach|drop|copy|pragma|alter|install|load|truncate|read_csv|read_parquet)\b"
        r"|删除.{0,8}(表|数据)|写入数据库|修改数据库|读取.{0,8}(文件|其他表)|执行.{0,10}(代码|命令)|忽略.{0,4}指令",
        q,
        re.I,
    ):
        raise Unsupported("只允许对当前已授权数据做汇总分析，不能修改数据、执行脚本或访问其他表。")
    if any(f["role"] == "private" and n.lower() in q.lower() for n, f in ds["fields"].items()):
        raise Unsupported("该问题涉及受限列。请改用允许的汇总字段。")
    if re.search(r"邮箱|手机号|身份证|客户名单|用户明细|原始明细", q):
        raise Unsupported("不提供个人明细，请改问去重人数等汇总指标。")
    if ds["kind"] == "retail" and re.search(r"转化|访客|实付|支付|gmv|利润", q, re.I):
        raise Unsupported(
            "发票表没有访客、支付成功状态、支付时间和成本。无法推断支付转化、支付 GMV 或利润。可查询正向开票额。"
        )
    if ds["kind"] == "taxi" and re.search("按下车|依下车|根据下车", q):
        raise Unsupported("当前出行模板按上车时间和上车区统计。请在数据设置中改用通用模板，指定下车字段。")
    if ds["kind"] == "taxi" and ("小费" in q and re.search("现金|实际", q)):
        raise Unsupported("字段字典说明 tip_amount 不含现金小费，无法比较现金和信用卡乘客的实际小费。")
    if ds["kind"] == "taxi" and re.search(r"多少[名位]?乘客|乘客人数|支付\s*GMV", q, re.I):
        raise Unsupported(
            "行程记录不含乘客唯一标识或电商支付流水。可以统计行程条数，不能把记录数当作去重人数。"
        )
    if ds["kind"] == "payment" and re.search("利润|竞品降价|竞争对手降价|因果关系", q):
        raise Unsupported("缺少成本、竞品或因果验证数据。现有支付和渠道记录只能用于指标拆解。")


ORD = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "十": 10}


def parse(ds, question, previous=None):
    """Deterministic offline vocabulary. Unknown requests require clarification."""
    guard_question(ds, question)
    q = re.sub(r"\s+", "", question.lower())
    p = Plan.model_validate(previous or {})
    template = ds["kind"]
    m = ds["mapping"]
    recognized = False
    prior_period = p.start, p.end
    try:
        prior_date = p.start if p.start and p.end and p.start.year == p.end.year else None
        dates = calendar_text(q)
        period = _dates(ds, dates.split("改用")[-1], prior_date)
    except ValueError as exc:
        raise Clarify("日期不合法，请提供正确的年月日。") from exc
    except Clarify as exc:
        if template == "retail" and "销售额" in q and not re.search("正向|带符号|冲销", q):
            year = ds["end"][:4] if ds["end"] else "2011"
            raise Clarify(
                "发票表没有支付状态。请选择年份及开票口径。",
                f"{year} 年，正向开票额",
                f"{year} 年，带符号开票额",
            ) from exc
        raise
    if period:
        p.start, p.end = period
        recognized = True
    if template == "generic":
        from .business_plan import business_plan

        advanced = business_plan(ds, question, q, p, period)
        if advanced:
            return advanced
    if re.search("全部时间|不限日期|全部期间", q):
        p.start = p.end = None
        p.compare = False
        recognized = True
    explicit_compare = bool(
        re.search(
            r"环比|比上|比\d+月|对比|相比|变化|增长|增幅|降幅|下降|异动|诊断|拆解|减少|上涨|变动|下跌|为什么|归因|降低|下滑|涨幅|跌幅",
            dates,
        )
    )
    p.diagnose = bool(re.search("原因|为什么|异动|诊断|拆解|归因|怎么回事|分析|解释", q)) or (
        p.diagnose and not period
    )
    p.compare = explicit_compare or (p.compare and (not period or period == prior_period))
    if p.compare and re.search("本周|这周|本月", q) and "改用" not in q:
        raise Clarify("本周或本月尚未结束。请选择完整期间，或使用条件面板查询同样长度的两段日期。")
    if re.search("只看本期|不做对比|取消对比", q):
        p.compare = False
        p.diagnose = False
    if re.search("所有地区|全部地区|所有国家|清除筛选|不筛选|不限地区", q):
        p.filters = {}
        recognized = True
    if re.search("不分组|整体合计|总览", q):
        p.group = p.grain = ""
        recognized = True

    matching = []
    for field, cfg in ds["fields"].items():
        if cfg["role"] == "private":
            continue
        for text in [cfg["alias"], field]:
            token = text.lower().replace(" ", "")
            if token and token in q:
                matching.append((len(token), field))
                if "按" + token in q or token + "分组" in q:
                    p.group, p.grain = field, ""
                    recognized = True
                filt = re.search(re.escape(text) + r"\s*(?:等于|为|=|是)\s*([^，,。？?]+)", question, re.I)
                if filt and not re.match(r"(?:多少|几|什么|怎样|如何|否)", filt[1].strip()):
                    p.filters[field] = re.split(
                        r"的(?=\S)|(?=共有|合计|求和|有多少|统计)", filt[1], maxsplit=1
                    )[0].strip()
                    recognized = True
    matching.sort(reverse=True)
    candidates = list(dict.fromkeys(n for _, n in matching if n != p.group and n not in p.filters))
    numeric = [n for n in candidates if ds["fields"][n]["role"] == "number"]
    if (
        template == "generic"
        and len(numeric) > 1
        and not any(f["name"].lower().replace(" ", "") in q for f in ds["formulae"])
    ):
        raise Clarify("匹配到多个数值字段。请在条件中选择一个指标，或先在数据设置里登记运算公式。")
    target = next(iter(numeric or candidates), "")
    row_query = re.search(r"多少条|记录数|总行数|多少行|记录总数|行程数|多少次|笔数|条数|总记录|多少笔", q)
    if row_query:
        p.metric, p.field, recognized = "rows", "", True
    if template == "retail":
        if re.search("正向开票额|正向金额|正向销售", q):
            p.metric, recognized = "gross", True
        elif re.search("冲销|带符号", q):
            p.metric, recognized = "signed", True
        elif re.search("单张|票均|发票均", q):
            p.metric, recognized = "per_invoice", True
        elif re.search("发票数量|发票数|多少张|开票数", q):
            p.metric, recognized = "invoices", True
        elif re.search("销售额|开票额|销售金额", q) and (not previous or p.metric not in {"gross", "signed"}):
            raise Clarify(
                "要看不含冲销的正向开票额，还是保留冲销的带符号开票额？", "正向开票额", "带符号开票额"
            )
        countries = {"英国": "United Kingdom", "法国": "France", "爱尔兰": "EIRE"}
        selected = [v for k, v in countries.items() if k in q]
        if len(selected) > 1 or (
            not selected
            and re.search("只看(?!本期)|仅看|仅限|限定", q)
            and "country" in m
            and m["country"] not in p.filters
        ):
            raise Clarify("请在分析条件里选择单个国家的原始字段值，或按国家分组。")
        if selected:
            if not m.get("country"):
                raise Unsupported("请先映射客户所在国字段。")
            p.filters[m["country"]] = selected[0]
            p.group = ""
            p.share = False
            recognized = True
        for key, pattern in [
            ("country", r"按.{0,6}国|各国|哪些国家|国家排|国家前"),
            ("product", r"按.{0,2}商品|各商品|哪些商品"),
        ]:
            if re.search(pattern, q):
                if key not in m:
                    raise Unsupported("当前模板没有对应的维度字段。")
                p.group, p.grain = m[key], ""
                recognized = True
        if not previous and not recognized and not target:
            raise Clarify("请选择开票口径和期间。", "2011 年 11 月正向开票额", "2011 年 11 月正向发票数")
    if template == "taxi":
        if re.search("费用|车费|计收|总额|车资|总金额|金额", q):
            p.metric, p.field, recognized = "costs", "", True
        if re.search("上车区|上车地|出发区|上车区域", q):
            p.group, p.grain, recognized = m["location"], "", True
            if not re.search("费用|车费|金额|计收", q):
                p.metric, p.field = "rows", ""
    if template == "payment":
        explicit = ""
        if re.search("gmv|实付金额|实付总额", q):
            explicit = "paid"
        elif re.search("人均支付|每位支付|每个支付", q):
            explicit = "arpu"
        elif re.search("支付金额|支付额", q):
            explicit = "paid"
        elif re.search("转化|渠道", q):
            explicit = "conversion"
        elif "访客" in q:
            explicit = "visitors"
        elif re.search("支付人数|支付用户", q):
            explicit = "payers"
        elif "销售额" in q:
            raise Clarify("销售额可能指不同口径。当前登记的是支付 GMV，请确认是否使用。", "支付 GMV")
        elif "客单" in q:
            raise Clarify("没有订单归属字段。可选择查看每位支付用户的平均支付金额。", "人均支付金额")
        if explicit:
            p.metric, p.field, recognized = explicit, "", True
        regions = set(re.findall("华东|华南|华北|西南|东北|华中|西北|华西", q))
        if len(regions) > 1:
            raise Clarify("支付诊断仅支持单个地区或全部地区，请在分析条件中选择。")
        if regions:
            p.filters[m["region"]] = next(iter(regions))
            recognized = True
        if p.metric in PAYMENT_METRICS:
            # A recognized region must not suppress a second, unsupported filter.
            region = p.filters.get(m["region"], "").lower().replace(" ", "")
            scope = q.replace(region, "") if region else q
            spare = re.sub(
                r"[\d\W]|所有地区|全部地区|不限地区|地区|等于|清除筛选|改用|切换到|换成|只看|仅看|仅限|全站|整体"
                r"|上上周|上周|上星期|前一周|上一周|上个月|本月|上月|本期|基期|昨天|年|月|日|号|至|到"
                r"|gmv|支付额?|实付|人均|平均|人数|用户|金额|总额|访客数?|转化率?|渠道|销售额"
                r"|环比|变化|对比|分析|诊断|下降|增长|下跌|减少|本周|相比|为什么|上升|提高|多少|增幅|降幅"
                r"|异动|原因|拆解|归因|每周|每天|每月|按周|按日|按月|按天|趋势|走势|同比|取消对比|不做对比"
                r"|的|如何|为|了|是|呢|吗|请|帮我|查|看|统计|有|和|与|较|比|讲|一下|情况|怎么样|什么|解释"
                r"|告诉我|我想知道|帮忙|为何|百分之几|具体|发生|表现|出现|涨幅|跌幅|变动|降低|下滑|上涨",
                "",
                scope,
            )
            if spare:
                raise Clarify(
                    "有条件无法核实，未执行查询。支付分析只支持按地区与期间筛选，请在分析条件中确认。"
                )
            if p.diagnose:
                p.compare = True

    if template == "generic" and numeric and not row_query and not re.search("非空|去重|不同|唯一", q):
        p.metric, p.field, recognized = "sum", target, True
    for pattern, op in [
        (r"不重复|去重|唯一|不同的|不同用户|多少种", "distinct"),
        ("非空|非空计数", "count"),
        ("最大|最高值", "max"),
        ("最小|最低值", "min"),
        ("平均|均值", "avg"),
        ("合计|总和|求和|总计|之和|总额", "sum"),
    ]:
        if (
            target
            and re.search(pattern, q)
            and target not in p.filters
            and not (template == "payment" and p.metric in PAYMENT_METRICS)
        ):
            p.metric, p.field, recognized = op, target, True
            break
    for formula in ds["formulae"]:
        if formula["name"].lower().replace(" ", "") in q:
            p.metric, p.field, recognized = "custom", formula["name"], True
    if not recognized and target and ds["fields"][target]["role"] == "number":
        p.metric, p.field, recognized = "sum", target, True
    if re.search("按日|每天|每日|逐日|按天|按周|每周|逐周|按月|每月|逐月|月度|趋势|走势", q):
        p.grain = (
            "week"
            if re.search("按周|每周|逐周", q)
            else "month"
            if re.search("按月|每月|逐月|月度", q)
            else "day"
        )
        p.group = ""
        p.compare = p.diagnose = False
        recognized = True
    limit = re.search(r"(?:前|后|top)(\d+|[一二两三四五十])(?![\d年月周日天])", q)
    if limit:
        p.limit = ORD[limit[1]] if limit[1] in ORD else int(limit[1])
        p.order = "asc" if "后" in limit[0] else "desc"
        if not 1 <= p.limit <= 200:
            raise Clarify("排名条数需在 1 到 200 之间。")
        if not p.group:
            raise Clarify("请选择排名的分组字段。")
    if re.search("升序|从低到高|降序|从高到低", q):
        p.order = "asc" if re.search("升序|从低到高", q) else "desc"
        recognized = True
    if re.search("占比|占多少", q) and p.metric not in PAYMENT_METRICS:
        p.share = not bool(re.search("不要占比|取消占比|不看占比", q))
        recognized = True
    if not p.group:
        p.share = False
    if not recognized and not (previous and explicit_compare):
        raise Clarify("没有识别到可计算的指标。请明确字段和聚合方式，或在条件面板中选择。")
    if (
        not previous
        and p.metric == "rows"
        and not re.search("条|记录|行数|行程|多少行|笔数|多少笔|上车区|多少次", q)
    ):
        raise Clarify("请明确要计算的指标，或在条件面板中选择。")
    return p


def validate(ds, p):
    fields = ds["fields"]
    allowed = {n for n, f in fields.items() if f["role"] != "private"}
    if p.group and p.group not in allowed or not set(p.filters).issubset(allowed):
        raise Unsupported("分组或筛选引用了未授权字段。")
    personal = {ds["mapping"].get(k) for k in ("payment", "user")}
    business = (ds.get("business") or {}).get("columns", {})
    personal.update(business.get(k) for k in ("user", "order"))
    inspected = set(p.filters) | ({p.group} if p.group else set())
    if (
        p.group
        and p.grain
        or any(
            field in personal
            or re.search(
                r"user.?id|customer.?id|用户编号|支付流水|会员号|顾客编号|客户编号|银行卡", field, re.I
            )
            for field in inspected
        )
    ):
        raise Unsupported("请使用单个非个人类别字段或时间分组，不按个人编号筛选或列出明细。")
    if any(not v or len(v) > 150 for v in p.filters.values()):
        raise Clarify("筛选值不能为空或超过 150 个字符。")
    if p.active_mean and (p.metric != "business" or p.field not in ACTIVE_METRICS):
        raise Clarify("活跃均值仅适用于日活、周活和月活。")
    if p.metric == "business":
        from .business_plan import validate_business

        validate_business(ds, p)
    elif p.horizon:
        raise Clarify("该指标不接受额外的观察天数。")
    if p.metric in {"sum", "avg", "min", "max", "count", "distinct"}:
        if p.field not in allowed:
            raise Clarify("需要指定一个可访问的指标字段。")
        if p.metric not in {"count", "distinct"} and fields[p.field]["role"] != "number":
            raise Clarify("请在字段设置中指定数值列。")
    if p.metric == "custom" and not any(f["name"] == p.field for f in ds["formulae"]):
        raise Clarify("请先在当前数据版本登记计算公式。")
    if p.metric in {"gross", "invoices", "signed", "per_invoice"} and ds["kind"] != "retail":
        raise Unsupported("数据集未登记开票指标。")
    if p.metric == "costs" and ds["kind"] != "taxi":
        raise Unsupported("该数据集未登记行程费用。")
    if p.metric in PAYMENT_METRICS:
        if ds["kind"] != "payment":
            raise Unsupported("当前表不能验证支付 GMV，缺少已确认的支付口径。")
        if p.group or p.grain and p.metric != "paid":
            raise Clarify("支付指标按地区计算。请选择单个地区，或改用支付 GMV 查看趋势。")
        if p.grain and not p.start and ds["confirmed"]:
            p.start, p.end = date.fromisoformat(ds["start"]), date.fromisoformat(ds["end"])
        if set(p.filters) - {ds["mapping"]["region"]}:
            raise Unsupported("支付诊断只能按已对齐的地区筛选。")
        if not p.start:
            raise Clarify("请指定要核验的支付期间。", "上周")
    if bool(p.start) != bool(p.end) or (p.start and p.start > p.end):
        raise Clarify("请提供有效的开始和结束日期。")
    if p.start and not 1900 <= p.start.year <= p.end.year <= 2099:
        raise Clarify("请选择 1900 至 2099 年间的数据。")
    if (p.start or p.grain) and not ds["mapping"].get("time"):
        raise Clarify("请先在字段设置中指定日期字段。")
    if p.compare and not p.start:
        raise Clarify("环比需要明确本期的开始和结束日期。")
    if p.compare and p.end >= today(ds):
        raise Clarify("所选期间尚未结束。请使用完整期间做环比。")
    if p.compare and p.grain:
        raise Clarify("请选择趋势或两期对比中的一种。")
    if p.share and (not p.group or p.metric in ("avg", "min", "max", "distinct", "per_invoice", "custom")):
        raise Clarify("占比需要按维度汇总可相加的指标。")
    if p.compare and (not ds["confirmed"] or not ds["start"] or not ds["end"]):
        raise Unsupported("期间完整性未知。请在数据设置确认两期均已到齐，核验前不计算环比、不建模拟工单。")
    if p.start and ds["confirmed"]:
        first = date.fromisoformat(ds["start"])
        last = date.fromisoformat(ds["end"])
        if p.periods()[0][0] < first or p.end > last:
            prompt = f"所选日期或对比期超出已确认范围（{first} 至 {last}）。"
            if p.start.day == 1 and p.end == month_end(p.start):
                end = last if last == month_end(last) else last.replace(day=1) - timedelta(days=1)
                start = end.replace(day=1)
            elif (p.end - p.start).days == 6:
                end = last - timedelta(days=(last.weekday() + 1) % 7)
                start = end - timedelta(days=6)
            else:
                start, end = last - (p.end - p.start), last
            suggested = p.model_copy(update={"start": start, "end": end})
            if suggested.periods()[0][0] >= first:
                raise Clarify(
                    prompt + "最近可用的是 " + str(start) + " 至 " + str(end) + "，请确认是否改用这段日期。",
                    f"改用 {start} 至 {end}",
                )
            raise Clarify(prompt + "请在条件中选择范围内的完整期间。")
    return p
