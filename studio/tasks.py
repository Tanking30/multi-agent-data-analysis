import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, Future
from contextlib import contextmanager

from .storage import UserError, now


class Stopped(Exception):
    pass


class BudgetExceeded(UserError):
    pass


class Job:
    """One mutable run; only the final, reviewed value is published."""

    def __init__(self, workspace, ident, kind):
        self.ws, self.id, self.kind = workspace, ident, kind
        self.guard = threading.RLock()
        self.events, self.outputs, self.connections = [], {}, set()
        self.started = time.monotonic()
        self.timeout = 90 if kind == "analysis" else 300
        self.done = False
        self.tools = self.calls = self.tokens = 0

    @property
    def remaining(self):
        return self.timeout - (time.monotonic() - self.started)

    def check(self):
        if self.done:
            raise Stopped
        if self.remaining <= 0:
            raise BudgetExceeded("已达到本次任务的时间上限。请缩小范围后重试。")

    def progress(self, message, state="running"):
        with self.guard:
            self.check()
            if not self.ws.update(self.id, state, message, self.events):
                raise Stopped

    @contextmanager
    def connection(self, db):
        with self.guard:
            self.check()
            self.connections.add(db)
        try:
            yield db
        finally:
            with self.guard:
                self.connections.discard(db)

    def step(self, name, role, label, fn, *, attempt=1, deps=(), tool=False, meta=None):
        token = (name, attempt)
        with self.guard:
            self.check()
            existing = self.outputs.get(token)
            if not existing:
                if attempt > 2 or (tool and self.tools >= 20):
                    raise BudgetExceeded("已达到工具调用或重试上限。")
                self.tools += int(tool)
                future = self.outputs[token] = Future()
                event = dict(
                    task=name,
                    role=role,
                    label=label,
                    attempt=attempt,
                    deps=list(deps),
                    started=now(),
                    status="running",
                    meta=meta if meta is not None else {},
                )
                self.events.append(event)
                self.progress(label, "reviewing" if role == "Reviewer" else "running")
        if existing:
            return existing.result(timeout=max(self.remaining, 0.01))
        started = time.monotonic()
        event["started"] = now()
        try:
            value = fn()
            self.check()
        except Exception as exc:
            event["status"] = "failed"
            event["reason"] = str(exc) if isinstance(exc, UserError) else type(exc).__name__
            future.set_exception(exc)
            raise
        else:
            event["status"] = "done"
            future.set_result(value)
            return value
        finally:
            with self.guard:
                event["ms"] = round((time.monotonic() - started) * 1000, 2)

    def finish(self, status, message, result=None):
        with self.guard:
            if self.done:
                return
            if result is not None:
                result["usage"] = dict(
                    ms=round((time.monotonic() - self.started) * 1000),
                    tools=self.tools,
                    calls=self.calls,
                    tokens=self.tokens,
                )
            for conn in self.connections:
                conn.interrupt()
            for event in self.events:
                if event["status"] == "running":
                    event["status"] = "stopped"
            self.ws.update(self.id, status, message, self.events, result)
            self.done = True


class JobQueue:
    def __init__(self, workspace):
        self.ws = workspace
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="workbench")
        self.active = {}

    def submit(self, kind, action, **fields):
        ident = self.ws.start(kind, **fields)
        job = self.active[ident] = Job(self.ws, ident, kind)

        def worker():
            job.started = time.monotonic()
            timer = threading.Timer(
                job.timeout, job.finish, args=("failed", "任务超时，已停止。可缩小范围后重试。")
            )
            timer.start()
            try:
                job.progress("正在准备数据")
                result = action(job)
                job.finish(result.get("status", "done"), result.get("message", "已完成"), result)
            except Stopped:
                pass
            except UserError as exc:
                job.finish("failed", str(exc))
            except Exception as exc:
                logging.error("run %s failed (%s)", ident, type(exc).__name__)
                job.finish("failed", "本次运行出错。请检查输入与数据映射，或使用执行记录中的任务编号排查。")
            finally:
                timer.cancel()
                self.active.pop(ident, None)

        self.pool.submit(worker)
        return {"id": ident}

    def cancel(self, ident):
        job = self.active.get(ident)
        if job:
            job.finish("cancelled", "已取消。未执行的步骤不会继续。")
        return self.ws.run(ident)

    def close(self):
        for job in list(self.active.values()):
            job.finish("cancelled", "工作台已关闭。")
        self.pool.shutdown(wait=True, cancel_futures=True)
