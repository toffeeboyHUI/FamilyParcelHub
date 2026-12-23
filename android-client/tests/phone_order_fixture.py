"""Synthetic emulator sorting API; no NAS, platform, account or real phone data."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit, parse_qs
import json

PHONES = [{"id": "order-a", "owner": "合成甲", "phone": "19900000001"},
          {"id": "order-b", "owner": "合成乙", "phone": "19900000002"},
          {"id": "order-c", "owner": "合成丙", "phone": "19900000003"}]
STATE = {}


def reset(case="normal"):
    STATE.clear()
    STATE.update(case=case, mode="name_asc", revision=4,
                 manual_ids=["order-c", "order-a", "order-b"], phones=[dict(p) for p in PHONES],
                 puts=0, order_gets=0, feed_gets=0, redirect_hits=0, auth=[], origins=[], bodies=[])


def result():
    ids = STATE["manual_ids"] if STATE["mode"] == "manual" else (
        ["order-b", "order-a", "order-c"] if STATE["mode"] == "pending_desc" else [p["id"] for p in STATE["phones"]])
    ordered = {p["id"]: p for p in STATE["phones"]}
    return {"ok": True, "phone_sorting": {"mode": STATE["mode"], "revision": STATE["revision"],
                                         "manual_ids": STATE["manual_ids"]}, "phones": [ordered[i] for i in ids]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, body, status=200):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/qa/reset":
            reset(parse_qs(url.query).get("case", ["normal"])[0]); self.reply({}); return
        if url.path == "/qa/state":
            self.reply(STATE); return
        if url.path == "/never-follow":
            STATE["redirect_hits"] += 1; self.reply({}); return
        if url.path == "/api/phones/order":
            STATE["order_gets"] += 1
            STATE["auth"].append(self.headers.get("Authorization", ""))
            STATE["origins"].append(self.headers.get("Origin", ""))
            if STATE["case"] == "get_forbidden": self.reply({}, 403); return
            if STATE["case"] == "get_redirect":
                self.send_response(302); self.send_header("Location", "/never-follow"); self.end_headers(); return
            data = result()
            if STATE["case"] == "bad_get": data["phone_sorting"]["revision"] = "4"
            self.reply(data); return
        if url.path == "/feed":
            STATE["feed_gets"] += 1
            if STATE["case"] == "readback_failure" and STATE["puts"]: self.reply({}, 503); return
            if STATE["case"] == "readback_newer" and STATE["puts"] and STATE["mode"] == "manual":
                STATE["mode"] = "phone_asc"; STATE["revision"] += 1
            data = result()
            if STATE["case"] == "readback_old" and STATE["puts"]: data["phone_sorting"]["revision"] = 3
            if STATE["case"] == "readback_wrong_mode" and STATE["puts"]: data["phone_sorting"]["mode"] = "phone_asc"
            if STATE["case"] == "readback_wrong_manual" and STATE["puts"]: data["phone_sorting"]["manual_ids"] = list(reversed(data["phone_sorting"]["manual_ids"]))
            if STATE["case"] == "readback_manual_misordered" and STATE["puts"]: data["phones"] = list(reversed(data["phones"]))
            data.update(schema_version=1, generated_at="2026-10-24T04:00:00Z", interval=900, accounts=[], parcels=[])
            self.reply(data); return
        self.reply({}, 404)

    def do_PUT(self):
        if self.path != "/api/phones/order": self.reply({}, 404); return
        STATE["puts"] += 1
        STATE["auth"].append(self.headers.get("Authorization", ""))
        STATE["origins"].append(self.headers.get("Origin", ""))
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        STATE["bodies"].append(body)
        if STATE["case"] == "forbidden": self.reply({}, 403); return
        if STATE["case"] == "redirect":
            self.send_response(302); self.send_header("Location", "/never-follow"); self.end_headers(); return
        if STATE["case"] == "bad_ok": self.reply({"ok": False, **{k: v for k, v in result().items() if k != "ok"}}); return
        if STATE["case"] == "conflict":
            STATE["revision"] += 1
            if not any(p["id"] == "order-d" for p in STATE["phones"]):
                STATE["phones"].append({"id": "order-d", "owner": "合成新家人", "phone": "19900000004"})
                STATE["manual_ids"].append("order-d")
            self.reply({"detail": "合成并发冲突，请重新读取", **result()}, 409); return
        if body.get("revision") != STATE["revision"]:
            self.reply({"detail": "合成版本冲突", **result()}, 409); return
        ids = body.get("phone_ids")
        if ids is not None:
            if body.get("mode") != "manual" or len(ids) != len(set(ids)) or set(ids) != {p["id"] for p in STATE["phones"]}:
                self.reply({}, 400); return
            STATE["manual_ids"] = ids
        STATE["mode"] = body["mode"]; STATE["revision"] += 1
        self.reply(result())


if __name__ == "__main__":
    reset()
    HTTPServer(("127.0.0.1", 18809), Handler).serve_forever()
