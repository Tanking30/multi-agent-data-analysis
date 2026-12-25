"""Local metadata only. Uploaded tables are isolated in immutable DuckDB files."""

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager, closing
from datetime import datetime, UTC
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACTIVE = ("queued", "running", "reviewing")


class UserError(Exception):
    """A safe, actionable explanation suitable for the workbench."""


def encode(value):
    def scalar(x):
        if isinstance(x, Decimal):
            return format(x, "f")
        if hasattr(x, "isoformat"):
            return x.isoformat()
        raise TypeError(type(x).__name__)

    return json.dumps(value, ensure_ascii=False, default=scalar, allow_nan=False, sort_keys=True)


def key(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Workspace:
    def __init__(self, path):
        self.home = Path(path)
        self.files = self.home / "files"
        self.tables = self.home / "tables"
        for folder in (self.tables, self.files):
            folder.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS profiles(id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS datasets(
                    id TEXT PRIMARY KEY, family TEXT NOT NULL, version INTEGER NOT NULL,
                    created TEXT, data TEXT NOT NULL, UNIQUE(family,version));
                CREATE TABLE IF NOT EXISTS runs(
                    id TEXT PRIMARY KEY, kind TEXT, dataset TEXT, parent TEXT, question TEXT,
                    mode TEXT, status TEXT, created TEXT, updated TEXT, progress TEXT,
                    trace TEXT DEFAULT '[]', result TEXT);
                CREATE TABLE IF NOT EXISTS tickets(
                    business_key TEXT PRIMARY KEY, number INTEGER UNIQUE NOT NULL,
                    mode TEXT, state TEXT, created TEXT, updated TEXT, data TEXT);
                CREATE TABLE IF NOT EXISTS ticket_events(
                    run TEXT PRIMARY KEY, business_key TEXT, created TEXT, data TEXT);
                CREATE TABLE IF NOT EXISTS feedback(
                    id INTEGER PRIMARY KEY, run TEXT, claim TEXT, category TEXT, note TEXT, created TEXT);
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.home / "workspace.sqlite3", timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def recover(self):
        # Called once before the local server accepts requests, never by a worker.
        with self.connect() as db:
            db.execute(
                """UPDATE runs SET status='failed',progress=?,updated=?
                          WHERE status IN ('queued','running','reviewing')""",
                ("上次运行中断。可重新发起分析，已写入的模拟工单会自动复用。", now()),
            )

    def profile(self, ident):
        with self.connect() as db:
            row = db.execute("SELECT data FROM profiles WHERE id=?", (ident,)).fetchone()
        if not row:
            raise UserError("该数据预览不存在，请重新导入。")
        return json.loads(row[0])

    def dataset(self, ident):
        with self.connect() as db:
            row = db.execute("SELECT data FROM datasets WHERE id=?", (ident,)).fetchone()
        if not row:
            raise UserError("找不到指定的数据版本，请重新选择。")
        return json.loads(row[0])

    def save_dataset(self, data, revision_of=None):
        # File hashes, not display names, define identical input.
        identity = key({k: data[k] for k in ("table", "visits")})
        family = self.dataset(revision_of)["family"] if revision_of else identity
        base = {k: v for k, v in data.items() if k not in ("name", "confirmed_at")}
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not revision_of:
                existing = db.execute(
                    "SELECT family FROM datasets WHERE json_extract(data,'$.identity')=? ORDER BY rowid DESC LIMIT 1",
                    (identity,),
                ).fetchone()
                if existing:
                    family = existing[0]
            ident = key([family, base])
            prior = db.execute("SELECT data FROM datasets WHERE id=?", (ident,)).fetchone()
            if prior:
                return {**json.loads(prior[0]), "reused": True}
            version = db.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM datasets WHERE family=?", (family,)
            ).fetchone()[0]
            item = dict(data, id=ident, family=family, version=version, created=now(), identity=identity)
            db.execute(
                "INSERT INTO datasets VALUES (?,?,?,?,?)",
                (ident, family, version, item["created"], encode(item)),
            )
            return item

    def datasets(self):
        with self.connect() as db:
            rows = db.execute("SELECT data FROM datasets ORDER BY rowid DESC").fetchall()
        return [
            {k: item[k] for k in ("id", "name", "family", "version", "kind", "rows", "created", "sample")}
            for item in (json.loads(r[0]) for r in rows)
        ]

    def start(self, kind, dataset="", parent=None, question="", mode="offline"):
        ident, stamp = uuid.uuid4().hex, now()
        with self.connect() as db:
            db.execute(
                """INSERT INTO runs(id,kind,dataset,parent,question,mode,status,created,updated,progress)
                          VALUES (?,?,?,?,?,?,'queued',?,?,?)""",
                (ident, kind, dataset, parent, question, mode, stamp, stamp, "准备执行"),
            )
        return ident

    def update(self, ident, status, progress, trace, result=None):
        with self.connect() as db:
            return db.execute(
                """UPDATE runs SET status=?,progress=?,trace=?,result=?,updated=?
                                 WHERE id=? AND status IN ('queued','running','reviewing')""",
                (status, progress, encode(trace), encode(result), now(), ident),
            ).rowcount

    def run(self, ident):
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (ident,)).fetchone()
        if not row:
            raise UserError("分析记录不存在。")
        return {**dict(row), "result": json.loads(row["result"] or "null"), "trace": json.loads(row["trace"])}

    def history(self):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id,dataset,parent,question,mode,status,created,updated FROM runs
                   WHERE kind='analysis' ORDER BY rowid DESC"""
                )
            ]

    def record_feedback(self, run, claim, category, note):
        result = self.run(run)["result"] or {}
        if not any(c["id"] == claim for c in result.get("claims", [])):
            raise UserError("该分析没有这条结论，请刷新后重试。")
        with self.connect() as db:
            cursor = db.execute(
                "INSERT INTO feedback(run,claim,category,note,created) VALUES (?,?,?,?,?)",
                (run, claim, category, note, now()),
            )
            return {"id": cursor.lastrowid}

    def feedback(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM feedback ORDER BY id DESC")]
