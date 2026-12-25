"""Import raw data once. A snapshot is immutable and identified by content and sheet."""

import csv
import hashlib
import os
import re
import shutil
import tempfile
import threading
import zipfile
from contextlib import contextmanager
from datetime import date, time
from pathlib import Path

import duckdb
from python_calamine import CalamineWorkbook, CalamineError

from .samples import SCENARIOS, write_sample
from .storage import ROOT, UserError, encode, key, now

MAX_BYTES = 1000 * 1024 * 1024
MAX_ROWS = 50_000_000
MAX_XLSX_ROWS = 5_000_000
MAX_COLS = 200
PUBLIC = {
    "retail": ("online_retail_II.xlsx", "bcbe73b35f5b7babf197fb0cb983a11f5d9ff929078d4aa53d171b1f2df2e980"),
    "taxi": (
        "yellow_tripdata_2024-01.parquet",
        "c4d59da7bbc8abaeeeb1727947ee93d9891a71acb42854bd80db1571b2030510",
    ),
}
FILE_ID = re.compile(r"[0-9a-f]{64}\.(?:csv|xlsx|parquet)")
SCAN_LOCK = threading.Lock()


def q(name):
    return '"' + name.replace('"', '""') + '"'


def validate_name(name):
    suffix = Path(name).suffix.lower()
    if suffix not in (".xlsx", ".csv", ".parquet"):
        raise UserError("请选择 UTF-8 CSV、Excel (.xlsx) 或平面 Parquet。旧版 Excel 请先另存为 .xlsx。")
    return suffix


def sheets(path):
    if path.suffix != ".xlsx":
        return []
    try:
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > 1536 * 1024**2:
                raise UserError("解压后的工作簿超过 1.5 GB，请拆分工作表后再导入。")
            if "xl/workbook.xml" not in z.namelist():
                raise UserError("未识别到 Excel 工作表。请检查文件格式。")
        with CalamineWorkbook.from_path(str(path)) as book:
            return book.sheet_names
    except (zipfile.BadZipFile, CalamineError, OSError) as exc:
        raise UserError("无法打开此工作簿。请确认文件未加密且格式正确。") from exc


def stage(ws, path, display=None, *, temporary=False):
    name = Path(display or path.name).name
    suffix = validate_name(name)
    size = path.stat().st_size
    if not 0 < size <= MAX_BYTES:
        raise UserError("文件为空或超过 1000 MiB。")
    with path.open("rb") as stream:
        ident = hashlib.file_digest(stream, "sha256").hexdigest() + suffix
    target = ws.files / ident
    if temporary and not target.exists():
        # HTTP uploads are already staged in ws.files, so move them without a second full copy.
        os.replace(path, target)
    elif not target.exists():
        with tempfile.TemporaryDirectory(dir=ws.files) as folder:
            tmp = Path(folder) / "upload"
            shutil.copyfile(path, tmp)
            if not target.exists():
                os.replace(tmp, target)
    return dict(file=ident, name=name, size=size, sheets=sheets(target))


def sample_source(ws, sample):
    if sample in PUBLIC:
        filename, expected = PUBLIC[sample]
        path = ROOT / "data" / "acceptance" / filename
        if not path.is_file():
            raise UserError("未找到验收文件，请根据 README 将官方数据放到 data/acceptance。")
        item = stage(ws, path)
        if item["file"].split(".")[0] != expected:
            raise UserError("文件版本与验收样本不同。可作为自有数据导入。")
        return item
    if sample not in SCENARIOS:
        raise UserError("未知示例。")
    with tempfile.TemporaryDirectory(dir=ws.files) as folder:
        p, v = Path(folder) / "合成支付流水.csv", Path(folder) / "合成访问记录.csv"
        with (
            p.open("w", encoding="utf-8", newline="") as out,
            v.open("w", encoding="utf-8", newline="") as traffic,
        ):
            write_sample(sample, out, traffic)
        return {**stage(ws, p), "visits": stage(ws, v)}


def _header(row):
    names = ["" if x is None else str(x).strip() for x in row]
    if not names or len(names) > MAX_COLS:
        raise UserError("未发现表头或列数超过 200。请检查首行。")
    seen = set()
    for i, name in enumerate(names, 1):
        if not name or len(name) > 128 or any(ord(c) < 32 for c in name):
            raise UserError(f"第 {i} 列字段名为空、过长或包含控制字符，请修改表头。")
        if name.casefold() in seen:
            raise UserError(f"第 {i} 列字段名重复，请在源文件中重命名后导入。")
        seen.add(name.casefold())
    return names


def _xlsx_csv(job, path, sheet, dest):
    if not sheet:
        raise UserError("请先选择一张工作表。")
    with CalamineWorkbook.from_path(str(path)) as book, dest.open("w", encoding="utf-8", newline="") as f:
        if sheet not in book.sheet_names:
            raise UserError("工作表不存在，请重新选择。")
        source = book.get_sheet_by_name(sheet)
        if source.height > MAX_XLSX_ROWS + 1 or source.width > MAX_COLS:
            raise UserError(f"工作表 {sheet} 超过 500 万行或 200 列。")
        if not source.height:
            raise UserError("工作表为空。")
        writer = csv.writer(f)
        for idx, row in enumerate(source.iter_rows()):
            if idx % 50000 == 0:
                job.progress(f"读取 {sheet} · {idx:,} / {source.height - 1:,} 行")
            writer.writerow(
                x.isoformat()
                if isinstance(x, (date, time))
                else int(x)
                if isinstance(x, float) and x.is_integer()
                else x
                for x in row
            )


def _load(db, path):
    if path.suffix == ".parquet":
        raw = db.execute("SELECT name, type FROM parquet_schema(?)", [str(path)]).fetchall()
        if any(t is None for _, t in raw[1:]):
            raise UserError("Parquet 含嵌套字段，请展开为平面表后再导入。")
        names = _header([n for n, _ in raw[1:]])
        if db.execute("SELECT num_rows FROM parquet_file_metadata(?)", [str(path)]).fetchone()[0] > MAX_ROWS:
            raise UserError("文件超过 5000 万行，请缩小范围。")
        sql = "SELECT " + ",".join(q(n) + " AS " + q(c) for (n, _), c in zip(raw[1:], names, strict=False))
        sql += " FROM read_parquet(?, hive_partitioning=false)"
    else:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            names = _header(next(csv.reader(stream, strict=True), []))
        cols = ", ".join("'" + n.replace("'", "''") + "': 'VARCHAR'" for n in names)
        sql = (
            "SELECT * FROM read_csv(?, auto_detect=false, delim=',', header=true, "
            "quote='\"', escape='\"', parallel=false, strict_mode=true, columns={" + cols + "})"
        )
    db.execute(f"CREATE TABLE facts AS {sql} LIMIT {MAX_ROWS + 1}", [str(path)])
    count = db.execute("SELECT count(*) FROM facts").fetchone()[0]
    if not 0 < count <= MAX_ROWS:
        raise UserError("请检查文件。表内无数据或超过 5000 万行。")
    return count


def sensitive(name):
    return bool(
        re.search(
            r"手机|邮箱|电话|地址|证件|姓名|身份证|密码|密钥|email|passw|secret|token|phone|address|api.?key",
            name,
            re.I,
        )
    )


def _profile(db, rows, job, restricted=()):
    desc = db.execute("DESCRIBE facts").fetchall()
    preview = db.execute("SELECT * FROM facts LIMIT 50").fetchall()
    fields = []
    for i, (name, dtype, *_) in enumerate(desc):
        job.check()
        if dtype in ("BLOB", "BIT", "GEOMETRY"):
            raise UserError(f"字段 {name} 不是可分析的平面标量，请先移除或转换。")
        col = q(name)
        raw = [str(r[i]) for r in preview if r[i] is not None]
        is_id = re.search(r"id$|code$|代码|编号|流水|会员号|发票号|邮编|订单号|^invoice$", name, re.I)
        leading = any(re.fullmatch(r"0[0-9]+", x) for x in raw)
        is_date = (
            "DATE" in dtype
            or "TIMESTAMP" in dtype
            or any(re.match(r"^\d{4}[-/]\d\d?[-/]\d\d?", x) for x in raw)
        )
        role = "dimension"
        if name in restricted or sensitive(name):
            role = "private"
        elif is_id or leading:
            role = "id"
        elif is_date:
            role = "time"
        elif (
            dtype not in ("VARCHAR", "BOOLEAN", "TIME")
            or raw
            and sum(bool(re.fullmatch(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", x)) for x in raw)
            >= max(1, len(raw) * 0.8)
        ):
            role = "number"
        field = dict(name=name, role=role, dtype=dtype, unit="", invalid=0)
        val = f"TRY_CAST({col} AS {'TIMESTAMP' if role == 'time' else 'DECIMAL(36,10)'})"
        extra = f", COUNT({col})-COUNT({val}), MIN({val}), MAX({val})" if role in ("time", "number") else ""
        info = db.execute(f"SELECT COUNT({col}), approx_count_distinct({col}){extra} FROM facts").fetchone()
        field.update(empty=rows - info[0], distinct=info[1])
        if extra:

            def show(x, role=role):
                if x is None:
                    return None
                return str(x)[:10] if role == "time" else format(x, "f").rstrip("0").rstrip(".")

            field.update(invalid=info[2], min=show(info[3]), max=show(info[4]))
        fields.append(field)
    sample = [
        [
            None if x is None else "••••" if f["role"] == "private" else str(x)[:150]
            for f, x in zip(fields, row, strict=False)
        ]
        for row in preview
    ]
    return fields, sample


def scan(job, item, sheet=""):
    ws = job.ws
    file = item["file"]
    if not FILE_ID.fullmatch(file) or not (ws.files / file).is_file():
        raise UserError("未找到上传文件，请重新选择文件。")
    path = ws.files / file
    sheet = sheet if path.suffix == ".xlsx" else ""
    ident = key([file, sheet])

    def load(db, folder):
        work = path
        if path.suffix == ".xlsx":
            work = folder / "sheet.csv"
            _xlsx_csv(job, path, sheet, work)
        job.progress("正在读取完整数据表")
        return _load(db, work), {}

    return snapshot(job, dict(id=ident, file=file, name=item["name"], sheet=sheet), load)


def snapshot(job, source, load):
    """Publish an immutable table only after loading and profiling it successfully."""
    ws, ident = job.ws, source["id"]
    final = ws.tables / (ident + ".duckdb")
    job.progress("检查是否已有相同的数据快照")
    with SCAN_LOCK:
        job.check()
        if final.is_file():
            return {**ws.profile(ident), "reused": True}
        try:
            with tempfile.TemporaryDirectory(dir=ws.tables) as tmp:
                target = Path(tmp) / "snapshot.duckdb"
                with (
                    duckdb.connect(str(target), config={"threads": 4, "memory_limit": "1500MB"}) as db,
                    job.connection(db),
                ):
                    rows, details = load(db, Path(tmp))
                    job.progress(f"分析 {rows:,} 行的类型、空值与日期范围")
                    fields, preview = _profile(db, rows, job, details.get("restricted", ()))
                job.check()
                data = dict(
                    **source,
                    **details,
                    fields=fields,
                    rows=rows,
                    preview=preview,
                    created=now(),
                )
                with ws.connect() as meta:
                    meta.execute("INSERT OR REPLACE INTO profiles VALUES (?,?)", (ident, encode(data)))
                os.replace(target, final)
                return data
        except (duckdb.Error, UnicodeError, CalamineError, csv.Error, OverflowError, ValueError) as exc:
            row = re.search(r"line\s*(?:number\s*)?(\d+)", str(exc), re.I)
            where = f"第 {row[1]} 行" if row else source["sheet"] or source["name"]
            raise UserError(f"无法读取 {where}。请检查编码、日期、列数和引号是否完整。") from exc


def attach_snapshot(db, ws, alias, ident):
    if not re.fullmatch("[0-9a-f]{64}", ident):
        raise UserError("数据版本不合法。")
    path = (ws.tables / (ident + ".duckdb")).as_posix().replace("'", "''")
    db.execute(f"ATTACH '{path}' AS {q(alias)} (READ_ONLY)")


@contextmanager
def reader(job, dataset):
    """Only internal snapshots can be attached. Queries run after all external I/O is disabled."""
    with duckdb.connect(config={"threads": 3, "memory_limit": "1200MB"}) as db, job.connection(db):
        for alias, ident in (("source", dataset["table"]), ("traffic", dataset.get("visits"))):
            if ident:
                attach_snapshot(db, job.ws, alias, ident)
        db.execute("SET enable_external_access=false")
        db.execute("SET lock_configuration=true")
        yield db
