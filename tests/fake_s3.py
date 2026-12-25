"""An in-memory stand-in for R2. Set `down = True` to simulate losing 4G."""
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit
from xml.sax.saxutils import escape


class FakeS3(ThreadingHTTPServer):
    def __init__(self, port=0, page=1000):
        super().__init__(("127.0.0.1", port), Handler)
        self.objects, self.puts, self.page = {}, [], page
        self.down, self.fail_after = False, None


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def ready(self):
        s = self.server
        if s.down or (s.fail_after is not None and len(s.puts) >= s.fail_after):
            self.close_connection = True
            self.connection.close()
            return False
        if "Credential=key/" not in self.headers.get("Authorization", ""):
            self.reply(403, b"<Error><Code>InvalidAccessKeyId</Code></Error>")
            return False
        return True

    def do_PUT(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.ready():
            key = unquote(self.path).split("/", 2)[2]
            self.server.objects[key] = body
            self.server.puts.append(key)
            self.reply(200)

    def do_GET(self):
        if not self.ready():
            return
        url = urlsplit(self.path)
        parts = unquote(url.path).split("/", 2)
        if len(parts) == 3:
            data = self.server.objects.get(parts[2])
            return self.reply(200, data) if data is not None else self.reply(404, b"<Error><Code>NoSuchKey</Code></Error>")
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        after = q.get("continuation-token") or q.get("start-after", "")
        keys = [k for k in sorted(self.server.objects) if k.startswith(q["prefix"]) and k > after]
        page = keys[:self.server.page]
        more = f"<NextContinuationToken>{escape(page[-1])}</NextContinuationToken>" if len(keys) > len(page) else ""
        items = "".join(f"<Contents><Key>{escape(k)}</Key></Contents>" for k in page)
        self.reply(200, f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{items}{more}</ListBucketResult>'.encode())

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    FakeS3(int(sys.argv[1])).serve_forever()
