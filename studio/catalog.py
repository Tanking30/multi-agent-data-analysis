"""Field mappings, versions and the local metric dictionary."""

import re
from datetime import date
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field

from .ingest import PUBLIC, sample_source, scan, sensitive
from .semantic import Business, METRICS, check_settings, suggest
from .storage import UserError, now

MAPPING = {
    "retail": {
        "invoice": "Invoice",
        "time": "InvoiceDate",
        "qty": "Quantity",
        "price": "Price",
        "country": "Country",
        "product": "StockCode",
    },
    "taxi": {
        "time": "tpep_pickup_datetime",
        "fare": "fare_amount",
        "total": "total_amount",
        "location": "PULocationID",
    },
    "payment": {
        "payment": "支付流水",
        "time": "支付时间",
        "region": "地区",
        "currency": "币种",
        "status": "支付状态",
        "user": "用户编号",
        "amount": "实付金额",
    },
    "visits": {"time": "访问时间", "region": "地区", "user": "用户编号", "channel": "渠道"},
    "generic": {},
}
SAMPLE_NAMES = {
    "retail": "英国零售发票",
    "taxi": "纽约出租车行程",
    "mix": "华东支付 · 渠道结构",
    "within": "华东支付 · 渠道内转化",
    "both": "华东支付 · 混合变化",
    "growth": "用户行为与交易",
    "ads": "广告投放日报",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FieldRole(Strict):
    role: Literal["number", "time", "id", "dimension", "private"]
    unit: str = Field(default="", max_length=20)
    alias: str = Field(default="", max_length=40)


class Formula(Strict):
    name: str = Field(min_length=1, max_length=40)
    left: str
    right: str
    op: Literal["+", "-", "*", "/"]
    scope: Literal["row_sum", "totals"]
    unit: str = Field(default="", max_length=20)


class Definition(Strict):
    name: str = Field(min_length=1, max_length=90)
    table: str
    visits: str = ""
    kind: Literal["retail", "taxi", "payment", "generic"]
    mapping: dict[str, str] = {}
    visit_mapping: dict[str, str] = {}
    fields: dict[str, FieldRole] = {}
    formulae: list[Formula] = Field(default=[], max_length=20)
    zone: str = "Asia/Shanghai"
    currency: str = Field(default="CNY", pattern=r"^[A-Z]{3}$")
    success_value: str = Field(default="成功", min_length=1, max_length=40)
    start: date | None = None
    end: date | None = None
    confirmed: bool = False
    revision_of: str = ""
    business: Business | None = None


def defaults(p, visits=None, sample=""):
    fields = {f["name"]: dict(role=f["role"], alias="", unit="") for f in p["fields"]}
    kind = "generic"
    if sample in ("mix", "within", "both"):
        kind = "payment"
    else:
        for template in ("retail", "taxi", "payment"):
            required = {v for k, v in MAPPING[template].items() if k not in ("country", "product")}
            if required <= fields.keys():
                kind = template
                break
    known = next((k for k, (_, digest) in PUBLIC.items() if p["file"].startswith(digest)), "")
    start = end = None
    if known == "retail":
        year = int(p["sheet"][5:9])
        start, end = f"{year}-12-01", f"{year + 1}-11-30"
    if known == "taxi":
        start, end = "2024-01-01", "2024-01-31"
    if sample in ("mix", "within", "both"):
        start, end = "2026-12-07", "2026-12-20"
    if sample in ("growth", "ads"):
        start, end = "2026-08-01", "2026-12-20"
    mapping = {k: v for k, v in MAPPING[kind].items() if v in fields}
    if "time" not in mapping:
        mapping["time"] = next((n for n, f in fields.items() if f["role"] == "time"), "")
    business = None
    if kind == "generic":
        business, timestamp = suggest(fields)
        if timestamp and fields[timestamp]["role"] == "time":
            mapping["time"] = timestamp
    if kind == "taxi":
        for k in ("fare", "total"):
            fields[mapping[k]]["unit"] = "USD"
    name = SAMPLE_NAMES.get(sample or known, p["name"])
    if p.get("sheet"):
        name += " · " + p["sheet"]
    return Definition(
        name=name[:90],
        table=p["id"],
        visits=visits["id"] if visits else "",
        kind=kind,
        mapping=mapping,
        visit_mapping=MAPPING["visits"] if visits else {},
        fields=fields,
        zone={"taxi": "America/New_York", "retail": "Europe/London"}.get(kind, "Asia/Shanghai"),
        currency={"taxi": "USD", "retail": "GBP"}.get(kind, "CNY"),
        start=start,
        end=end,
        confirmed=bool(start),
        business=business,
    )


def save(ws, definition, sample=""):
    p = ws.profile(definition.table)
    d = definition.model_dump(mode="json")
    d.pop("revision_of")
    fields = {f["name"]: f for f in p["fields"]}
    if set(d["fields"]) != set(fields):
        raise UserError("字段列表已变化，请重新预览数据。")
    aliases = {n.casefold().replace(" ", "") for n in fields}
    for name, tag in d["fields"].items():
        if (sensitive(name) or fields[name]["role"] == "private") and tag["role"] != "private":
            raise UserError("敏感字段必须保留为受限列。")
        if tag["alias"]:
            token = tag["alias"].casefold().replace(" ", "")
            if token in aliases:
                raise UserError("字段别名重复。请使用唯一名称。")
            aliases.add(token)
    allowed = {n for n, f in d["fields"].items() if f["role"] != "private"}
    if definition.kind == "generic" and definition.business:
        check_settings(definition.business, allowed)
    else:
        d.pop("business", None)
    required = set(MAPPING[definition.kind]) - {"country", "product"}
    mapped = {k: v for k, v in d["mapping"].items() if v}
    if set(mapped) - set(MAPPING[definition.kind]) - {"time"}:
        raise UserError("字段映射超出所选模板的范围。")
    if not required.issubset(mapped) or not set(mapped.values()) <= allowed:
        raise UserError("请补齐模板的字段映射，受限列不可用于分析。")
    if len(set(mapped.values())) != len(mapped):
        raise UserError("同一个字段不能同时对应两种模板含义。")
    d["mapping"] = mapped
    if mapped.get("time") and fields[mapped["time"]].get("invalid"):
        raise UserError(
            f"时间字段 {mapped['time']} 含 {fields[mapped['time']]['invalid']} 行格式异常，请先在源文件中更正。"
        )
    if not definition.visits:
        d["visit_mapping"] = {}
    if definition.visits:
        v = ws.profile(definition.visits)
        cols = {f["name"] for f in v["fields"] if f["role"] != "private"}
        if (
            definition.kind != "payment"
            or set(d["visit_mapping"]) != set(MAPPING["visits"])
            or not set(d["visit_mapping"].values()) <= cols
            or len(set(d["visit_mapping"].values())) != 4
        ):
            raise UserError("请完整映射访客表的访问时间、地区、用户和渠道。")
    if definition.confirmed and not (
        definition.start and definition.end and definition.start <= definition.end
    ):
        raise UserError("请确认完整覆盖的开始及结束日期。")
    try:
        ZoneInfo(definition.zone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise UserError("请使用有效的数据时区。") from exc
    prior = ws.dataset(definition.revision_of) if definition.revision_of else None
    if prior and prior["kind"] != definition.kind:
        raise UserError("数据修订需要保留原模板。更换模板时请新建数据集。")
    numbers = {n for n, f in d["fields"].items() if f["role"] == "number"}
    for f in definition.formulae:
        token = f.name.casefold().replace(" ", "")
        if token in aliases or token in {
            "gmv",
            "支付gmv",
            "记录数",
            "正向开票额",
            "正向发票数",
            "支付人数",
            "支付转化率",
        }:
            raise UserError("自定义指标与已有名称冲突。")
        if not {f.left, f.right} <= numbers:
            raise UserError("公式只接受可用的数值字段。")
        aliases.add(token)
    sample = sample or next((k for k, (_, digest) in PUBLIC.items() if p["file"].startswith(digest)), "")
    if prior and prior["table"] == definition.table and prior["visits"] == definition.visits:
        sample = prior["sample"]
    listed = False
    if sample:
        preset = defaults(p, sample=sample)
        listed = (
            definition.start == preset.start
            and definition.end == preset.end
            and definition.zone == preset.zone
        )
    if not definition.confirmed:
        d.update(start=None, end=None)
    d.update(
        rows=p["rows"],
        source=p["name"],
        sheet=p["sheet"],
        sample=sample,
        confirmed_by=("样例清单" if listed else "本机用户") if definition.confirmed else "",
        confirmed_at=now() if definition.confirmed else None,
    )
    return ws.save_dataset(d, definition.revision_of)


def demo(job, sample):
    job.progress("准备本地验收数据")
    if sample in ("growth", "ads"):
        from .business_samples import business_sample

        src = business_sample(job.ws, sample)
    else:
        src = sample_source(job.ws, sample)
    p = scan(job, src, "Year 2010-2011" if sample == "retail" else "")
    visits = scan(job, src["visits"]) if src.get("visits") else None
    return {"dataset": save(job.ws, defaults(p, visits, sample), sample)}


RULES = {
    "generic": [
        ("记录数", "统计筛选后的行数，空值行仍计入。去重计数排除空值。"),
        ("环比", "两期使用相同条件。变化率 =（本期 − 基期）÷ 基期，基期为零时不定义。"),
    ],
    "retail": [
        (
            "正向开票额",
            "发票号非空且不以 C 开头，数量、单价均大于零。逐行相乘后求和，保留缺客户编号和重复外观行。",
        ),
        ("正向发票数", "在相同正向行内按发票号去重。单张均额 = 正向开票额 ÷ 正向发票数。"),
        ("带符号开票额", "按发票日期汇总所有行的数量 × 单价，保留冲销行。开票额不能替代实际支付。"),
    ],
    "taxi": [
        ("上车时间", "按计价器开启时间筛选。月份包含首日零点，不含下月首日零点。"),
        ("费用", "fare_amount 是计价器车费，total_amount 是计收总额。保留零和负数，不重复累加小费。"),
        ("现金小费", "tip_amount 不包含现金小费，无法比较现金与信用卡乘客的实际小费。"),
    ],
    "payment": [
        (
            "支付 GMV",
            "按支付时间、地区、币种及成功状态筛选。唯一支付流水实付金额之和，不扣后续退款。冲突流水阻断。",
        ),
        ("支付人数", "同一期间成功支付用户去重。人均支付金额 = 支付 GMV ÷ 支付人数。"),
        (
            "转化率与渠道",
            "每位访客每期归属一个渠道。支付转化率 = 访客中的去重支付人数 ÷ 去重访客数。渠道人数需与交易表一致。",
        ),
    ],
}


def retrieve(dataset, query):
    """Version-scoped retrieval: only the active snapshot is eligible."""
    kinds = list(dict.fromkeys(["generic", dataset["kind"]]))
    docs = [
        dict(title=title, text=body, source=f"{kind} 指标字典", version=dataset["version"])
        for kind in kinds
        for title, body in RULES[kind]
    ]
    for f in dataset["formulae"]:
        calc = f["left"] + " " + f["op"] + " " + f["right"]
        if f["op"] == "/" and f["unit"] in ("%", "％"):
            calc = "(" + calc + ") × 100，单位为百分比"
        docs.append(
            dict(
                title=f["name"],
                text=calc + ("，先逐行计算再求和" if f["scope"] == "row_sum" else "，先分别求和再计算"),
                source="自定义公式",
                version=dataset["version"],
            )
        )
    if dataset["kind"] == "generic":
        from .business_plan import INTENTS

        compact = re.sub(r"\s+", "", query.lower())
        for code, spec in METRICS.items():
            if re.search(INTENTS[code], compact):
                docs.append(
                    dict(
                        title=spec["name"],
                        text=spec["description"],
                        source="业务指标字典",
                        version=dataset["version"],
                    )
                )
    text = query.lower().replace(" ", "")
    for doc in docs:
        title = doc["title"].lower().replace(" ", "")
        doc["score"] = 10 * int(title in text) + sum(title[i : i + 2] in text for i in range(len(title) - 1))
        if doc["source"] == "业务指标字典":
            doc["score"] += 10
        doc["period"] = [dataset["start"], dataset["end"]]
    return sorted(docs, key=lambda doc: -doc["score"])[:6]
