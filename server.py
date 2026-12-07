import hashlib
import json
import os
import socket
import subprocess
import time
from datetime import datetime
import libsql_experimental as libsql
import requests
import tornado.httpclient
import tornado.ioloop
import tornado.web
import tornado.websocket

ADS_TXT = "google.com, pub-8959255234600715, DIRECT, f08c47fec0942fa0\n"

ROBOTS_TXT = (
    "User-agent: *\n"
    "Allow: /\n"
    "Sitemap: https://runningrivels.com/sitemap.xml\n"
)

SITEMAP_XML = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>https://runningrivels.com/</loc>
    <changefreq>daily</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>
"""

ST_PORT = 8502


def get_db():
    url = os.environ.get("TURSO_DATABASE_URL", "")
    token = os.environ.get("TURSO_AUTH_TOKEN", "")
    if url and token:
        return libsql.connect("runningrivels.db", sync_url=url, auth_token=token)
    return libsql.connect("runningrivels.db")


def make_watch_token(username: str) -> str:
    secret = os.environ.get("TURSO_AUTH_TOKEN", "runningrivels-secret-salt")
    raw = f"{username.strip().lower()}:{secret}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def wait_for_streamlit(port, timeout=45):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.5)
    return False


class AdsTxtHandler(tornado.web.RequestHandler):
    def get(self):
        self.set_header("Content-Type", "text/plain; charset=utf-8")
        self.write(ADS_TXT)


class RobotsTxtHandler(tornado.web.RequestHandler):
    def get(self):
        self.set_header("Content-Type", "text/plain; charset=utf-8")
        self.write(ROBOTS_TXT)


class SitemapXmlHandler(tornado.web.RequestHandler):
    def get(self):
        self.set_header("Content-Type", "application/xml; charset=utf-8")
        self.write(SITEMAP_XML)


class HealthHandler(tornado.web.RequestHandler):
    def get(self):
        self.set_header("Content-Type", "application/json")
        self.write(json.dumps({"status": "ok", "service": "runningrivels"}))


class WatchWebhookHandler(tornado.web.RequestHandler):
    def check_xsrf_cookie(self):
        pass

    def post(self):
        self.set_header("Content-Type", "application/json")
        username = self.get_argument("user", "").strip()
        token = self.get_argument("token", "").strip()

        if not username or token != make_watch_token(username):
            self.set_status(401)
            self.write(json.dumps({"error": "Invalid user or watch sync token"}))
            return

        try:
            payload = json.loads(self.request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self.set_status(400)
            self.write(json.dumps({"error": "Invalid JSON payload"}))
            return

        workouts_to_save = []

        if "data" in payload and isinstance(payload["data"], dict) and "workouts" in payload["data"]:
            for w in payload["data"]["workouts"]:
                name = str(w.get("name", ""))
                if "run" not in name.lower():
                    continue
                dist_obj = w.get("distance", {})
                qty = float(dist_obj.get("qty", 0))
                units = str(dist_obj.get("units", "mi")).lower()
                miles = round(qty * 0.621371, 2) if "km" in units else round(qty, 2)

                dur_sec = float(w.get("duration", 0))
                minutes = round(dur_sec / 60.0, 1) if dur_sec > 0 else 0.0
                start_str = str(w.get("start", ""))[:10] or datetime.now().strftime("%Y-%m-%d")
                if miles > 0:
                    workouts_to_save.append((start_str, miles, minutes, f"Apple Watch Auto-Sync: {name}"))
        else:
            miles = round(float(payload.get("miles", 0)), 2)
            minutes = round(float(payload.get("minutes", 0)), 1)
            run_date = str(payload.get("date", datetime.now().strftime("%Y-%m-%d")))[:10]
            notes = str(payload.get("notes", "Watch Auto-Sync"))
            if miles > 0:
                workouts_to_save.append((run_date, miles, minutes, notes))

        if not workouts_to_save:
            self.set_status(400)
            self.write(json.dumps({"error": "No valid running distance found in payload"}))
            return

        conn = get_db()
        if hasattr(conn, "sync"):
            conn.sync()
        cur = conn.cursor()

        saved_count = 0
        skipped_duplicates = 0

        for run_date, miles, minutes, notes in workouts_to_save:
            cur.execute(
                """
                SELECT id FROM runs
                WHERE username = ?
                  AND run_date = ?
                  AND ABS(miles - ?) < 0.05
                  AND ABS(minutes - ?) < 1.0
                LIMIT 1
                """,
                (username, run_date, miles, minutes),
            )
            if cur.fetchone():
                skipped_duplicates += 1
                continue

            cur.execute(
                "INSERT INTO runs (username, run_date, miles, minutes, notes) VALUES (?, ?, ?, ?, ?)",
                (username, run_date, miles, minutes, notes),
            )
            saved_count += 1

        conn.commit()
        if hasattr(conn, "sync"):
            conn.sync()

        self.write(json.dumps({
            "status": "ok",
            "saved": saved_count,
            "skipped_duplicates": skipped_duplicates,
        }))


class ProxyHTTPHandler(tornado.web.RequestHandler):
    def get(self):
        self._forward()

    def post(self):
        self._forward()

    def head(self):
        self._forward()

    def put(self):
        self._forward()

    def delete(self):
        self._forward()

    def _forward(self):
        url = f"http://127.0.0.1:{ST_PORT}{self.request.uri}"
        headers = {k: v for k, v in self.request.headers.items() if k.lower() != "host"}
        try:
            resp = requests.request(
                method=self.request.method,
                url=url,
                headers=headers,
                data=self.request.body or None,
                allow_redirects=False,
                timeout=15,
            )
        except requests.RequestException as e:
            self.set_status(502)
            self.set_header("Content-Type", "text/plain; charset=utf-8")
            self.write(f"Streamlit backend starting or unreachable: {e}")
            return

        self.set_status(resp.status_code)
        for k, v in resp.headers.items():
            if k.lower() not in ("transfer-encoding", "content-encoding", "content-length", "connection"):
                self.set_header(k, v)
        self.write(resp.content)


class ProxyWSHandler(tornado.websocket.WebSocketHandler):
    def check_origin(self, origin):
        return True

    def select_subprotocol(self, subprotocols):
        return subprotocols[0] if subprotocols else None

    async def open(self, *args):
        self.upstream = None
        self.pending_msgs = []
        url = f"ws://127.0.0.1:{ST_PORT}{self.request.uri}"
        headers = {}
        if "Sec-WebSocket-Protocol" in self.request.headers:
            headers["Sec-WebSocket-Protocol"] = self.request.headers["Sec-WebSocket-Protocol"]
        req = tornado.httpclient.HTTPRequest(url, headers=headers)
        try:
            self.upstream = await tornado.websocket.websocket_connect(
                req, on_message_callback=self._on_upstream_msg
            )
            for msg, is_bin in self.pending_msgs:
                self.upstream.write_message(msg, binary=is_bin)
            self.pending_msgs.clear()
        except Exception:
            self.close()

    def _on_upstream_msg(self, msg):
        if msg is None:
            self.close()
        else:
            try:
                self.write_message(msg, binary=isinstance(msg, bytes))
            except tornado.websocket.WebSocketClosedError:
                pass

    def on_message(self, msg):
        is_bin = isinstance(msg, bytes)
        if self.upstream is not None:
            self.upstream.write_message(msg, binary=is_bin)
        else:
            self.pending_msgs.append((msg, is_bin))

    def on_close(self):
        if self.upstream is not None:
            self.upstream.close()


if __name__ == "__main__":
    subprocess.Popen([
        "streamlit", "run", "app.py",
        "--server.port", str(ST_PORT),
        "--server.address", "127.0.0.1",
        "--server.headless", "true",
        "--server.enableCORS", "false",
        "--server.enableXsrfProtection", "false",
        "--server.enableWebsocketCompression", "false",
    ])
    wait_for_streamlit(ST_PORT, timeout=45)
    public_port = int(os.environ.get("PORT", 10000))
    app = tornado.web.Application([
        (r"/ads\.txt", AdsTxtHandler),
        (r"/robots\.txt", RobotsTxtHandler),
        (r"/sitemap\.xml", SitemapXmlHandler),
        (r"/health", HealthHandler),
        (r"/webhook/watch", WatchWebhookHandler),
        (r"/_stcore/stream", ProxyWSHandler),
        (r".*", ProxyHTTPHandler),
    ])
    app.listen(public_port, address="0.0.0.0")
    tornado.ioloop.IOLoop.current().start()
