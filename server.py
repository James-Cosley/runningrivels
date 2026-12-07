import os
import socket
import subprocess
import time
import requests
import tornado.httpclient
import tornado.ioloop
import tornado.web
import tornado.websocket

ADS_TXT = "google.com, pub-8959255234600715, DIRECT, f08c47fec0942fa0\n"
ST_PORT = 8502

def wait_for_streamlit(port, timeout=30):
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

class ProxyHTTPHandler(tornado.web.RequestHandler):
    def get(self):
        self._forward()
    def post(self):
        self._forward()
    def head(self):
        self._forward()

    def _forward(self):
        url = f"http://127.0.0.1:{ST_PORT}{self.request.uri}"
        headers = {k: v for k, v in self.request.headers.items() if k.lower() != "host"}
        resp = requests.request(
            method=self.request.method,
            url=url,
            headers=headers,
            data=self.request.body or None,
            allow_redirects=False,
        )
        self.set_status(resp.status_code)
        for k, v in resp.headers.items():
            if k.lower() not in ("transfer-encoding", "content-encoding", "content-length", "connection"):
                self.set_header(k, v)
        self.write(resp.content)

class ProxyWSHandler(tornado.websocket.WebSocketHandler):
    def check_origin(self, origin):
        return True

    async def open(self, *args):
        url = f"ws://127.0.0.1:{ST_PORT}{self.request.uri}"
        req = tornado.httpclient.HTTPRequest(url)
        self.upstream = await tornado.websocket.websocket_connect(
            req, on_message_callback=self._on_upstream_msg
        )

    def _on_upstream_msg(self, msg):
        if msg is None:
            self.close()
        else:
            self.write_message(msg, binary=isinstance(msg, bytes))

    def on_message(self, msg):
        if hasattr(self, "upstream") and self.upstream:
            self.upstream.write_message(msg, binary=isinstance(msg, bytes))

    def on_close(self):
        if hasattr(self, "upstream") and self.upstream:
            self.upstream.close()

if __name__ == "__main__":
    subprocess.Popen([
        "streamlit", "run", "app.py",
        "--server.port", str(ST_PORT),
        "--server.address", "127.0.0.1",
        "--server.headless", "true",
        "--server.enableCORS", "false",
        "--server.enableXsrfProtection", "false",
    ])
    wait_for_streamlit(ST_PORT, timeout=30)
    public_port = int(os.environ.get("PORT", 10000))
    app = tornado.web.Application([
        (r"/ads\.txt", AdsTxtHandler),
        (r"/_stcore/stream", ProxyWSHandler),
        (r".*", ProxyHTTPHandler),
    ])
    app.listen(public_port, address="0.0.0.0")
    tornado.ioloop.IOLoop.current().start()
