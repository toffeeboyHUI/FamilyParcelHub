"""Loopback-only synthetic UI fixture. Never connects to NAS or a platform."""
import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

counts = {"feed": 0, "manifest": 0, "writes": 0, "apk": 0}
lock = threading.Lock()


def feed():
    now = datetime.now(timezone.utc).isoformat()
    return {"schema_version": 1, "generated_at": now, "interval": 120,
            "accounts": [], "phones": [], "parcels": [
                {"id": "feedback-parcel", "title": "合成可可牛奶 250ml × 12盒", "status": "pending",
                 "pickup_code": "73341010", "location_group_id": "synthetic-venue", "location_display": "合成花园取件处",
                 "owner": "合成家人", "phone_full": "19900000001", "phone_display_kind": "recipient",
                 "tracking_number": "SYNTHETIC0001", "updated_at": now, "seen_at": now,
                 "events": [{"time": now, "text": "合成快件已暂存，等待核对取走"}]}]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, value, code=200):
        body = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/qa/state":
            self.send(counts)
        elif self.path == "/api/mobile-feed":
            with lock:
                counts["feed"] += 1
            time.sleep(.7)
            self.send(feed())
        elif self.path == "/api/mobile-bootstrap":
            self.send({"local_url": "http://127.0.0.1:18812/api/mobile-feed", "local_key": "SYNTHETIC-FEEDBACK-ONLY"})
        elif self.path == "/api/mobile-release":
            with lock:
                counts["manifest"] += 1
            time.sleep(.15)
            self.send({"schema_version": 1, "package_id": "com.familyparcel.app", "version_code": 14,
                       "version_name": "SYNTHETIC-NEWER", "sha256": "1" * 64, "size": 1024,
                       "download_url": "/api/mobile-release/apk", "download_filename": "synthetic-only.apk",
                       "notes": "合成查新提示，测试不会下载或调用安装器。"})
        elif self.path == "/api/mobile-release/apk":
            with lock:
                counts["apk"] += 1
            self.send({"error": "test must not download"}, 400)
        else:
            self.send({"error": "not found"}, 404)

    def do_POST(self):
        with lock:
            counts["writes"] += 1
        self.send({"error": "writes forbidden in this fixture"}, 405)

    do_PATCH = do_POST
    do_PUT = do_POST


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 18812), Handler).serve_forever()
