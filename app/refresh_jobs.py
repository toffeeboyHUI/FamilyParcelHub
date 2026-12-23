"""Bounded human-requested refresh progress; no credentials or parcel data."""
from __future__ import annotations

import math
import secrets
import threading
import time
from datetime import datetime, timezone


class RefreshJobs:
    def __init__(self, *, cooldown=60, clock=None, monotonic=None, changed=None, observer=None):
        if isinstance(cooldown, bool) or not isinstance(cooldown, (int, float)) or not math.isfinite(cooldown) or cooldown < 60:
            raise ValueError("manual cooldown must be at least 60 seconds")
        self.cooldown = float(cooldown)
        self.clock = clock or time.time
        self.monotonic = monotonic or time.monotonic
        self.changed = changed or (lambda: None)
        self.observer = observer
        self._lock = threading.RLock()
        self._accepted_at = None
        self._job = {"id": "", "state": "idle", "started_at": None, "updated_at": None,
                     "completed_at": None, "total": 0, "completed": 0, "succeeded": 0,
                     "failed": 0, "skipped": 0, "message": "尚未请求手动联网查询"}

    def _stamp(self):
        return datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(timespec="seconds")

    def snapshot(self):
        with self._lock:
            return dict(self._job)

    def _notify(self, snapshot):
        self.changed()
        if self.observer is not None:
            try:
                self.observer(snapshot)
            except Exception:
                # Failure to export/record progress cannot undo a queue handoff
                # or make an already accepted platform query run a second time.
                pass

    def active(self):
        with self._lock:
            return self._job["state"] in ("queued", "running")

    def request(self, *, queued=False):
        with self._lock:
            remaining = (max(0, math.ceil(self.cooldown - (self.monotonic() - self._accepted_at)))
                         if self._accepted_at is not None else 0)
            if self._job["state"] in ("queued", "running"):
                status, message = "coalesced", "已有联网查询正在进行或排队，本次已合并到同一任务"
            elif remaining:
                status, message = "cooldown", f"刚刚已请求查询，请在 {remaining} 秒后再试；可以继续刷新清单"
            else:
                self._accepted_at = self.monotonic()
                self._job = {"id": secrets.token_hex(16), "state": "queued", "started_at": None,
                             "updated_at": self._stamp(), "completed_at": None, "total": 0,
                             "completed": 0, "succeeded": 0, "failed": 0, "skipped": 0,
                             "message": "已排队，等待当前联网查询完成" if queued else "已受理，正在准备联网查询"}
                status, message, remaining = ("queued" if queued else "started"), self._job["message"], 0
            accepted = status in ("started", "queued")
            result = {"ok": True, "status": status, "accepted": accepted,
                      "coalesced": status == "coalesced", "cooldown": status == "cooldown",
                      "retry_after_seconds": remaining if status == "cooldown" else 0,
                      "message": message, "refresh": dict(self._job)}
        if accepted:
            self._notify(result["refresh"])
        return result

    def start(self, identity, total):
        with self._lock:
            if identity != self._job["id"] or self._job["state"] != "queued":
                return False
            if type(total) is not int or total < 0:
                raise ValueError("invalid refresh total")
            self._job.update(state="running", total=total, started_at=self._stamp(), updated_at=self._stamp(),
                             message=f"正在联网查询，共 {total} 个已连接账号")
            snapshot = dict(self._job)
        self._notify(snapshot)
        return True

    def advance(self, identity, outcome):
        if outcome not in ("succeeded", "failed", "skipped"):
            raise ValueError("invalid refresh outcome")
        with self._lock:
            if (identity != self._job["id"] or self._job["state"] != "running"
                    or self._job["completed"] >= self._job["total"]):
                return False
            self._job[outcome] += 1
            self._job["completed"] += 1
            self._job.update(updated_at=self._stamp(),
                             message=f"已处理 {self._job['completed']} / {self._job['total']} 个账号；查询失败不会清空原有包裹")
            snapshot = dict(self._job)
        self._notify(snapshot)
        return True

    def finish(self, identity, *, failed=False):
        with self._lock:
            if identity != self._job["id"] or self._job["state"] not in ("queued", "running"):
                return False
            self._job.update(state="failed" if failed else "completed", updated_at=self._stamp(), completed_at=self._stamp(),
                             message=("本次查询未能完整执行，已保留原有包裹，请稍后重试" if failed else
                                      f"本轮查询结束：成功 {self._job['succeeded']}，失败 {self._job['failed']}，跳过 {self._job['skipped']}；部分结果与平台验证请查看账号状态"))
            snapshot = dict(self._job)
        self._notify(snapshot)
        return True
