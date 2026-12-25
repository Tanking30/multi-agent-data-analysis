"""The shared business vocabulary for dataset settings, the planner and the UI."""

import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from .storage import UserError

# The first entry is the label in the mapping editor. Only exact, normalized names are suggested.
NAMES = {
    "user": "用户编号 用户ID 会员号 用户标识 客户编号 user_id uid customer_id visitor_id",
    "registered": "注册时间 注册日期 注册日 register_time registration_date registered_at signup_date signup_time reg_date",
    "event": "事件 事件名称 事件类型 行为 用户行为 行为类型 event event_name action behavior_type event_type",
    "order": "订单号 订单编号 支付流水 订单ID order_id transaction_id payment_id",
    "amount": "销售额 成交金额 订单金额 实付金额 支付金额 金额 销售收入 amount payment_amount sales gmv sales_amount",
    "status": "支付状态 订单状态 payment_status order_status",
    "channel": "渠道 来源渠道 获客渠道 广告渠道 channel source_channel",
    "campaign": "广告计划 广告系列 投放计划 计划名称 campaign campaign_name campaign_id",
    "region": "地区 区域 城市 region city",
    "product": "商品 品类 商品类目 商品类别 类目 产品 category product product_name",
    "impressions": "曝光次数 曝光量 展现量 展示次数 曝光数 impressions impression_count",
    "clicks": "点击次数 点击量 点击数 clicks click_count",
    "cost": "广告花费 花费 消耗 投放费用 广告费 广告成本 成本 广告消耗 spend ad_spend cost",
    "conversions": "转化次数 转化数 转化量 获客数 成交数 conversions conversion_count",
    "revenue": "广告收入 归因收入 广告带来的收入 转化金额 ad_revenue conversion_value revenue 收入",
    "variant": "实验分组 实验组别 分组 实验组 版本 variant experiment_group group_name",
    "outcome": "是否转化 转化标记 转化结果 转化成功 converted is_converted outcome conversion",
}
LABELS = {k: v.split()[0] for k, v in NAMES.items()}
Text = Annotated[str, Field(min_length=1, max_length=128)]


class Business(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    columns: dict[str, Text] = Field(default_factory=dict)
    active_events: list[Text] = Field(default_factory=list, max_length=50)
    funnel_steps: list[Text] = Field(
        default=["曝光", "点击", "浏览", "加购", "下单", "支付"], min_length=2, max_length=12
    )
    purchase_event: Text = "支付"
    control: Text = "A"
    treatment: Text = "B"


def normalize(name):
    return re.sub(r"[\s_-]", "", name).casefold()


def suggest(fields):
    names = {normalize(name): name for name, f in fields.items() if f["role"] != "private"}

    def pick(words):
        return next((names[normalize(n)] for n in words.split() if normalize(n) in names), "")

    selected = {key: col for key, words in NAMES.items() if (col := pick(words))}
    time = pick(
        "事件时间 行为时间 访问时间 支付时间 下单时间 日期 时间 交易日期 event_time event_date timestamp datetime date"
    )
    return Business(columns=selected), time


def check_settings(b, allowed):
    if not set(b.columns).issubset(LABELS) or not set(b.columns.values()).issubset(allowed):
        raise UserError("业务指标引用了未知或受限字段，请检查“业务指标”中的映射。")
    for group in (
        ("impressions", "clicks", "cost", "conversions", "revenue"),
        ("user", "order", "amount", "registered", "event", "status"),
        ("user", "variant", "outcome"),
    ):
        mapped = [b.columns[k] for k in group if k in b.columns]
        if len(mapped) != len(set(mapped)):
            raise UserError("同一指标内的不同字段不能映射到同一列。请检查业务指标映射。")
    if b.control == b.treatment:
        raise UserError("A/B 对照组与实验组的取值不能相同。")


def metric(name, required, definition, *, group=False, trend=False, covered=False):
    return dict(
        name=name,
        required=required.split(),
        description=definition,
        group=group,
        trend=trend,
        covered=covered,
    )


METRICS = {
    "dau": metric(
        "日活 DAU",
        "user",
        "每个自然日按活跃用户去重。日均活跃用户数 = 逐日去重人数之和 ÷ 统计天数。已确认完整覆盖时包含零活跃日，否则只计有匹配记录的日期。",
        group=True,
    ),
    "wau": metric(
        "周活 WAU",
        "user",
        "周一为周起点，按自然周去重。周均活跃用户数 = 逐周去重人数之和 ÷ 统计周数。首尾周只含所选日期。",
        group=True,
    ),
    "mau": metric(
        "月活 MAU",
        "user",
        "每个自然月按活跃用户去重。月均活跃用户数 = 逐月去重人数之和 ÷ 统计月数。首尾月只含所选日期。",
        group=True,
    ),
    "new_users": metric(
        "新增用户", "user registered", "按注册日期去重统计新增用户。", group=True, trend=True, covered=True
    ),
    "growth": metric(
        "用户增长",
        "user registered",
        "比较前后等长窗口的新增、活跃、流失与回流人数，默认末 7 天。",
        covered=True,
    ),
    "stickiness": metric(
        "用户黏性 DAU/MAU", "user", "月内日均活跃用户数 ÷ 月内去重活跃人数，按实际覆盖天数。", covered=True
    ),
    "retention": metric(
        "留存率",
        "user registered",
        "注册人群中第 N 个自然日活跃的比例。仅纳入观察期完整的群体。",
        group=True,
        covered=True,
    ),
    "funnel": metric(
        "转化漏斗", "user event", "同一用户须在选定期间依次完成各步，后一步时间严格晚于前一步。", group=True
    ),
    "ctr": metric(
        "广告点击率 CTR", "clicks impressions", "总点击次数 ÷ 总曝光次数。", group=True, trend=True
    ),
    "cvr": metric(
        "广告转化率 CVR", "conversions clicks", "总转化次数 ÷ 总点击次数。", group=True, trend=True
    ),
    "cpc": metric("单次点击成本 CPC", "cost clicks", "总广告花费 ÷ 总点击次数。", group=True, trend=True),
    "cpm": metric(
        "千次曝光成本 CPM", "cost impressions", "总广告花费 × 1000 ÷ 总曝光次数。", group=True, trend=True
    ),
    "cpa": metric(
        "单次转化成本 CPA",
        "cost conversions",
        "总广告花费 ÷ 总转化次数。只有转化定义为获客时才是获客成本。",
        group=True,
        trend=True,
    ),
    "roas": metric(
        "广告支出回报 ROAS", "revenue cost", "归因收入 ÷ 总广告花费，按倍数展示。", group=True, trend=True
    ),
    "ads": metric(
        "广告投放概览",
        "impressions clicks cost conversions revenue",
        "汇总广告投放后计算 CTR、CVR、CPC、CPM、CPA 和 ROAS。",
        group=True,
        trend=True,
    ),
    "arpu": metric(
        "每活跃用户收入 ARPU",
        "user order amount",
        "期间成交总额 ÷ 去重活跃人数，未消费的活跃用户也计入分母。",
        group=True,
        covered=True,
    ),
    "rfm": metric(
        "RFM 用户分群",
        "user order amount",
        "按最近购买距期末天数、订单数、成交总额分群，仅展示群体汇总。",
        covered=True,
    ),
    "repurchase": metric(
        "复购率", "user order", "期间至少两个不同订单的购买用户数 ÷ 购买用户数。", group=True, covered=True
    ),
    "cycle": metric(
        "购买周期", "user order", "同一用户相邻两笔不同订单的平均间隔天数，按间隔加权。", covered=True
    ),
    "ltv": metric(
        "观察期 LTV",
        "user registered order amount",
        "从注册日开始 N 天内的累计实付 ÷ 已满观察期的新增人数，含未购者。",
        group=True,
        covered=True,
    ),
    "drivers": metric(
        "销售额异动归因",
        "amount",
        "按维度分别核对销售额增减与贡献，选择分组可继续下钻。",
        group=True,
        covered=True,
    ),
    "rolling": metric(
        "销售额移动平均", "amount", "按自然日汇总销售额，计算窗口内的日均值，窗口不足时留空。", covered=True
    ),
    "cumulative": metric("累计销售额", "amount", "按自然日汇总后，从选定起始日向后逐日累加。", covered=True),
    "ab": metric(
        "A/B 转化实验",
        "user variant outcome",
        "按独立用户比较两组二元转化率，给出差值、95% 置信区间和双侧检验。",
    ),
    "forecast": metric(
        "销售预测",
        "amount",
        "按日预测未来销售额，用时间顺序回测评估误差，最少 42 个完整自然日。",
        covered=True,
    ),
    "churn": metric(
        "用户流失预测", "user", "用历史活跃频次和近期性估计未来 7 天未活跃风险，仅显示群体。", covered=True
    ),
}
AD_METRICS = {"ctr", "cvr", "cpc", "cpm", "cpa", "roas", "ads"}
VALUE_METRICS = {"rfm", "arpu", "cycle", "ltv", "repurchase"}
SALES_METRICS = {"drivers", "rolling", "cumulative", "forecast"}
