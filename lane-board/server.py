"""Static file server for the lane board: Python's own, with three differences.

1. A request whose Host header is not one of the allowed addresses is refused (421). This closes DNS rebinding: a web page on
   another site can point its own name at 127.0.0.1, and without this check the browser would let that page read the board data.
2. Only GET and HEAD, no folder listings, and a Content-Security-Policy that allows this page's own files only, plus requests to
   the 3D office on this computer (port 4327). A lane's own files
   (/data/files/, read-only copies the board builds) open as they are: a PDF in the browser's viewer, a picture, text, and an HTML page
   in a sandbox with no scripts, so a page a lane wrote can show itself but never run code or reach the board's data.
3. Data files are never cached; the page's own files are re-checked on every load (Cache-Control: no-cache).

ALLOWED_HOSTS (comma separated, default localhost:8421,127.0.0.1:8421) names the addresses people type in the browser.
"""
import os
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ALLOWED = {h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "localhost:8421,127.0.0.1:8421").split(",") if h.strip()}


class Handler(SimpleHTTPRequestHandler):
    # a lane's report.md and log are shown as text in the browser, never downloaded or run
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".md": "text/plain; charset=utf-8", ".log": "text/plain; charset=utf-8",
                      ".txt": "text/plain; charset=utf-8", ".csv": "text/plain; charset=utf-8", ".json": "text/plain; charset=utf-8"}

    def host_ok(self):
        return (self.headers.get("Host") or "").strip().lower() in ALLOWED

    def do_GET(self):
        if not self.host_ok():
            return self.send_error(421, "Misdirected Request")
        return super().do_GET()

    def do_HEAD(self):
        if not self.host_ok():
            return self.send_error(421, "Misdirected Request")
        return super().do_HEAD()

    def do_POST(self):
        self.send_error(405, "Method Not Allowed")

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_POST

    def list_directory(self, path):
        self.send_error(404, "Not Found")
        return None

    def csp(self):
        path = self.path.split("?")[0].lower()
        if path.startswith("/data/files/"):
            if path.endswith(".pdf"):
                return "frame-ancestors 'none'"  # the browser's own PDF viewer needs no other rule, and a PDF runs nothing of ours
            if path.endswith((".html", ".htm")):
                return "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'; frame-ancestors 'none'"
        # the one other address the page may talk to: the 3D office on this computer, which keeps the answers and opens the files
        return "default-src 'self'; connect-src 'self' http://127.0.0.1:4327 http://localhost:4327; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'"

    def end_headers(self):
        self.send_header("Content-Security-Policy", self.csp())
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.path.split("?")[0].startswith("/data/"):
            self.send_header("Cache-Control", "no-store")
        else:
            # the page's own files are checked against the server on every load, so a tab never keeps drawing with old code
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def main(argv):
    root = argv[1] if len(argv) > 1 else "/srv"
    port = int(argv[2]) if len(argv) > 2 else 8080
    ThreadingHTTPServer(("0.0.0.0", port), partial(Handler, directory=root)).serve_forever()


if __name__ == "__main__":
    main(sys.argv)
