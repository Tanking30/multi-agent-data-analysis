"""Build a single analysis snapshot from user-selected, read-only input tables."""

from typing import Literal

from pydantic import Field

from .catalog import Strict
from .ingest import MAX_COLS, MAX_ROWS, attach_snapshot, q, snapshot
from .storage import UserError, key


class Join(Strict):
    kind: Literal["left", "inner"]
    keys: list[tuple[str, str]] = Field(min_length=1, max_length=MAX_COLS)


class Combination(Strict):
    mode: Literal["append", "join"]
    tables: list[str] = Field(min_length=2)
    joins: list[Join] = Field(default_factory=list)
    restricted: dict[str, list[str]] = Field(default_factory=dict)


def _append(db, sources, columns):
    first = columns[0]
    for source, fields in zip(sources[1:], columns[1:], strict=True):
        if fields.keys() != first.keys():
            missing = "、".join(sorted(first.keys() - fields.keys())) or "无"
            extra = "、".join(sorted(fields.keys() - first.keys())) or "无"
            raise UserError(f"{source['name']} 与首表列名不一致。缺少 {missing}，多出 {extra}。")
    expected = sum(s["rows"] for s in sources)
    if expected > MAX_ROWS:
        raise UserError(f"追加后共 {expected:,} 行，超过 5000 万行，请减少文件。")
    # Never let implicit type promotion convert a text identifier such as 001 to a number.
    expressions = [
        q(name)
        if len({c[name]["dtype"] for c in columns}) == 1
        else f"CAST({q(name)} AS VARCHAR) AS {q(name)}"
        for name in first
    ]
    projection = ", ".join(expressions)
    query = " UNION ALL ".join(f"SELECT {projection} FROM t{i}.facts" for i in range(len(sources)))
    db.execute("CREATE TABLE facts AS " + query)
    return expected


def _keys(db, index, source, link, main, other):
    left, right = zip(*link.keys, strict=True)
    for names, fields in ((left, main), (right, other)):
        if len(set(names)) != len(names):
            raise UserError(f"{source['name']} 的关联条件重复使用了同一个字段。")
        if any(n not in fields or fields[n]["role"] == "private" for n in names):
            raise UserError(f"{source['name']} 的关联字段不存在或属于受限列，请重新选择。")
    values = [f"CAST({q(n)} AS VARCHAR)" for n in right]
    empty = " OR ".join(f"NULLIF(TRIM({v}), '') IS NULL" for v in values)
    missing, duplicates = db.execute(
        f"SELECT count(*) FILTER (WHERE blank), count(*) FILTER (WHERE n > 1) "
        f"FROM (SELECT ({empty}) AS blank, count(*) AS n FROM t{index}.facts "
        f"GROUP BY {', '.join(values)})"
    ).fetchone()
    if missing or duplicates:
        raise UserError(
            f"{source['name']} 的附表键（{'、'.join(right)}）有 {missing:,} 组空值、"
            f"{duplicates:,} 组重复值。请补齐键、增加匹配字段或先汇总附表，确保每个键只对应一行。"
        )
    condition = " AND ".join(
        f"CAST(m.{q(a)} AS VARCHAR) = CAST(r{index}.{q(b)} AS VARCHAR)" for a, b in link.keys
    )
    return f"t{index}.facts r{index} ON {condition}", f"r{index}.{q(right[0])} IS NOT NULL"


def _join(db, job, sources, columns, joins):
    names = {n.casefold() for n in columns[0]}
    select = ["m.*"]
    checks, links, matches, required, stats = [], [], [], [], []
    for i, link in enumerate(joins, 1):
        job.progress(f"核对附表 {i} · {sources[i]['name']} 的键是否唯一")
        clause, matched = _keys(db, i, sources[i], link, columns[0], columns[i])
        checks.append("LEFT JOIN " + clause)
        links.append(("LEFT" if link.kind == "left" else "INNER") + " JOIN " + clause)
        matches.append(f"count(*) FILTER (WHERE {matched})")
        if link.kind == "inner":
            required.append(matched)
        right_keys = {b for _, b in link.keys}
        renamed = {}
        for name in columns[i]:
            if name in right_keys:
                continue
            dest = name
            if dest.casefold() in names:
                dest = f"附表{i}_{name}"
                while dest.casefold() in names:
                    dest = "_" + dest
                if len(dest) > 128:
                    raise UserError(f"同名字段 {name} 太长，无法区分来源。请在附表中缩短列名。")
                renamed[name] = dest
            names.add(dest.casefold())
            select.append(f"r{i}.{q(name)} AS {q(dest)}")
        stats.append({**link.model_dump(mode="json"), "renamed": renamed})
    if len(names) > MAX_COLS:
        raise UserError(f"关联后有 {len(names)} 列，超过 200 列，请减少附表或字段。")
    job.progress("核对每张附表在原始主表上的匹配率与最终行数")
    base = " FROM t0.facts m "
    keep = " AND ".join(required) or "TRUE"
    total, expected, *counts = db.execute(
        f"SELECT count(*), count(*) FILTER (WHERE {keep}), {', '.join(matches)}" + base + " ".join(checks)
    ).fetchone()
    if total != sources[0]["rows"]:
        raise UserError("关联导致主表行数放大，已停止。请检查关联键。")
    if not expected:
        raise UserError("内连接后没有匹配行。请核对关联字段、前导零和空格，或改用左连接。")
    for row, count in zip(stats, counts, strict=True):
        row["matched"] = count
    db.execute("CREATE TABLE facts AS SELECT " + ", ".join(select) + base + " ".join(links))
    return expected, stats


def combine(job, spec: Combination):
    if len(set(spec.tables)) != len(spec.tables):
        raise UserError("同一份数据和工作表被重复选择，请移除重复文件，避免重复计算。")
    if len(spec.joins) != (len(spec.tables) - 1 if spec.mode == "join" else 0):
        raise UserError("请为每张附表分别设置关联条件。上下追加无需关联条件。")
    profiles = [job.ws.profile(ident) for ident in spec.tables]
    sources = [{k: p[k] for k in ("id", "name", "sheet", "rows")} for p in profiles]
    columns = [{f["name"]: f for f in p["fields"]} for p in profiles]
    for source, fields in zip(sources, columns, strict=True):
        for name in spec.restricted.get(source["id"], []):
            if name not in fields:
                raise UserError("受限字段已变化，请重新检查文件。")
            fields[name]["role"] = "private"
    mode = "上下追加" if spec.mode == "append" else "左右关联"
    name = f"{mode} · {len(sources)} 张表 · {sources[0]['name']}"
    identity = key(["combine-v1", spec.model_dump(mode="json")])

    def load(db, _folder):
        job.progress("检查各表的字段与行数")
        for i, source in enumerate(sources):
            job.check()
            attach_snapshot(db, job.ws, f"t{i}", source["id"])
        db.execute("SET enable_external_access=false")
        db.execute("SET lock_configuration=true")
        if spec.mode == "append":
            expected, stats = _append(db, sources, columns), []
        else:
            expected, stats = _join(db, job, sources, columns, spec.joins)
        rows = db.execute("SELECT count(*) FROM facts").fetchone()[0]
        if rows != expected:
            raise UserError("组合结果行数与核对值不符，已停止。请检查输入表。")
        restricted = set()
        for i, fields in enumerate(columns):
            renamed = stats[i - 1]["renamed"] if i and stats else {}
            restricted.update(renamed.get(n, n) for n, f in fields.items() if f["role"] == "private")
        info = {"mode": spec.mode, "sources": sources, "joins": stats}
        return rows, {"combination": info, "restricted": sorted(restricted)}

    return snapshot(job, dict(id=identity, file="", name=name, sheet=""), load)
