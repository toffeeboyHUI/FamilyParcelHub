"""Local emulator QA only. Deliberately synthetic; never bundled into the release APK."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import json
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parents[2]
QA = ROOT / "work" / "android-qa-build"
STATE = {"mode": "started", "posts": 0, "gets": 0, "after_post": 0,
         "post_auth": False, "post_origin": "", "post_body": ""}


def progress(state):
    return {"id": STATE.get("job_id", "qa-refresh-123"), "state": state, "started_at": "2026-10-22T12:01:00Z" if state != "queued" else None,
            "updated_at": "2026-10-22T12:01:20Z", "completed_at": "2026-10-22T12:01:20Z" if state == "completed" else None,
            "total": 4, "completed": 4 if state == "completed" else 1,
            "succeeded": 2 if state == "completed" else 1, "failed": 1 if state == "completed" else 0,
            "skipped": 1 if state == "completed" else 0, "message": "合成查询已结束，部分来源需核对" if state == "completed" else "合成查询进行中"}


def feed():
    STATE["gets"] += 1
    if STATE["posts"]:
        STATE["after_post"] += 1
    done = STATE.get("manual_collected", False) or STATE["after_post"] >= 3 and STATE["mode"] != "never_finish"
    result = {"schema_version": 1, "generated_at": "2026-10-22T12:05:00Z", "interval": 120,
              "query_intervals": {"fengchao": 300, "pdd": 900},
              "accounts": [{"provider": "fengchao", "label": "合成丰巢账号", "status": "ready", "last_attempt": "2026-10-22T12:01:00Z", "last_success": "2026-10-22T12:00:00Z"},
                           {"provider": "pdd", "label": "合成拼多多账号", "status": "partial", "last_success": "2026-10-22T11:50:00Z"}],
              "phones": [{"id": "qa-phone", "owner": "合成测试", "phone": "13900000011"}],
              "parcels": [{"id": "qa-refresh-parcel", "title": "合成刷新验收（不是真实包裹）", "status": "collected" if done else "pending",
                           "tracking_number": "SYNTHETIC-REFRESH", "carrier": "合成快递", "owner": "合成测试", "pickup_code": "1-2-3", "manual_collected": STATE.get("manual_collected", False),
                           "seen_at": "2026-10-22T12:00:00Z", "updated_at": "2026-10-22T11:59:00Z",
                           "location_display": "合成驿站", "location_group_id": "qa-place", "recipient_phone_ids": ["qa-phone"],
                           "events": [{"time": "2026-10-22T11:59:00Z", "text": "合成运输记录", "sources": []}],
                           "sources": [{"provider": "fengchao", "label": "合成丰巢账号", "seen_at": "2026-10-22T12:00:00Z"}]}]}
    if STATE["posts"]:
        result["refresh"] = progress("completed" if done else ("queued" if STATE["mode"] == "queued" else "running"))
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/qa/reset":
            STATE.update(mode=parse_qs(url.query).get("mode", ["started"])[0], posts=0, gets=0, after_post=0, post_auth=False, post_origin="", post_body="", job_id="qa-refresh-123")
            STATE.update(patches=0, manual_collected=False, patch_auth=False, patch_origin="", patch_body="")
            data = b'{}'
        elif url.path == "/qa/finish":
            STATE["mode"] = "started"; STATE["after_post"] = 3
            data = b'{}'
        elif url.path == "/qa/new_job":
            STATE.update(mode="queued", posts=1, after_post=0, job_id="qa-other-job")
            data = b'{}'
        elif url.path == "/qa/state":
            data = json.dumps(STATE).encode()
        elif url.path == "/feed":
            data = json.dumps(feed(), ensure_ascii=False).encode()
        elif url.path == "/api/mobile-bootstrap":
            data = json.dumps({"local_url": "http://10.0.2.2:18770/feed", "local_key": "SYNTHETIC-READ-ONLY"}).encode()
        elif self.path == "/api/mobile-release":
            data = (QA / "upgrade-manifest.json").read_bytes()
        elif self.path == "/api/mobile-release/apk":
            data = (QA / "FamilyParcelHub-Android-QA-upgrade.apk").read_bytes()
        elif self.path == "/invalid":
            data = b'{"error":"synthetic upstream failure"}'
        else:
            self.send_response(503)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_PATCH(self):
        if self.path != "/api/parcels/qa-refresh-parcel":
            self.send_response(404); self.end_headers(); return
        STATE["patches"] = STATE.get("patches", 0) + 1
        STATE["patch_auth"] = self.headers.get("Authorization") is not None
        STATE["patch_origin"] = self.headers.get("Origin", "")
        STATE["patch_body"] = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        if STATE["mode"] == "forbidden":
            self.send_response(403); self.end_headers(); return
        if STATE["mode"] == "redirect":
            self.send_response(302); self.send_header("Location", "http://127.0.0.1:1/never-follow"); self.end_headers(); return
        okay = STATE["mode"] != "bad_ok"
        if okay:
            STATE["manual_collected"] = json.loads(STATE["patch_body"])["collected"]
        data = json.dumps({"ok": okay}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_POST(self):
        if self.path != "/api/mobile-refresh":
            self.send_response(404); self.end_headers(); return
        STATE["posts"] += 1
        STATE["post_auth"] = self.headers.get("Authorization") is not None
        STATE["post_origin"] = self.headers.get("Origin", "")
        STATE["post_body"] = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        mode = STATE["mode"]
        if mode == "forbidden":
            self.send_response(403); self.end_headers(); return
        data = {"ok": mode != "bad_ok", "status": mode if mode in ("started", "queued", "coalesced", "cooldown") else "started",
                "accepted": mode in ("started", "queued"), "coalesced": mode == "coalesced", "cooldown": mode == "cooldown",
                "retry_after_seconds": 51 if mode == "cooldown" else 0,
                "refresh": progress("completed" if mode == "cooldown" else "queued" if mode == "queued" else "running")}
        if mode == "bad_state": data["refresh"]["state"] = "made_up"
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(202 if mode in ("started", "queued") else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers(); self.wfile.write(raw)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 18770), Handler).serve_forever()
