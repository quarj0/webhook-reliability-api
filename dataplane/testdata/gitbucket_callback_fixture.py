"""Generate a real local GitBucket callback; never connect to another instance."""

import base64
import http.cookiejar
import json
import os
import secrets
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from threading import Thread

root = Path(os.environ["FIXTURE_ROOT"])
port = int(os.environ["GITBUCKET_FIXTURE_PORT"])
assert 1024 <= port <= 65535
origin = f"http://127.0.0.1:{port}"


class LocalRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith(origin + "/"):
            raise RuntimeError("GitBucket fixture redirected outside its private origin")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    LocalRedirect(),
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
)


class Parse(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.current = (a.get("action"), [])
            self.forms.append(self.current)
        if self.current and tag in ("input", "select", "textarea", "button") and a.get("name"):
            self.current[1].append(a)

    def handle_endtag(self, tag):
        if tag == "form":
            self.current = None


def call(path, data=None):
    target = origin + path
    req = urllib.request.Request(
        target,
        data=urllib.parse.urlencode(data, doseq=True).encode() if data is not None else None,
        headers={"Referer": target},
    )
    with opener.open(req, timeout=8) as r:
        assert r.geturl().startswith(origin + "/")
        return urllib.parse.urlparse(r.geturl()).path, r.read().decode()


def form(path):
    got, html = call(path)
    assert got == path, (got, path)
    p = Parse()
    p.feed(html)
    candidates = [
        xs
        for action, xs in p.forms
        if urllib.parse.urlparse(urllib.parse.urljoin(origin + path, action or "")).path == path
    ]
    if not candidates:
        print("form paths", [action for action, _ in p.forms], flush=True)
        raise RuntimeError("Expected fixture form absent")
    return candidates[0]


def hidden(fields):
    return {f["name"]: f.get("value", "") for f in fields if f.get("type") == "hidden"}


for _ in range(60):
    try:
        form("/signin")
        break
    except OSError:
        time.sleep(0.4)
else:
    raise RuntimeError("GitBucket fixture not ready")
sign = hidden(form("/signin"))
sign.update(userName="root", password="root")
assert call("/signin", sign)[0] != "/signin"
repo = "/root/fixture-callback"
f = form("/new")
fields = hidden(f)
fields.update(
    name="fixture-callback", description="Local provider acceptance fixture", isPrivate="true"
)
for v in f:
    if v.get("name") == "initOption" and "checked" in v:
        fields["initOption"] = v.get("value", "")
got, _ = call("/new", fields)
assert got == repo, got
requests = Queue()


class Hook(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != "/webhook":
            self.send_error(404)
            return
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= 1048576:
            self.send_error(400)
            return
        requests.put((dict(self.headers), self.rfile.read(size)))
        self.send_response(204)
        self.end_headers()


with ThreadingHTTPServer(("127.0.0.1", 0), Hook) as receiver:
    thread = Thread(target=receiver.serve_forever, daemon=True)
    thread.start()
    hook = f"http://127.0.0.1:{receiver.server_port}/webhook"
    secret = secrets.token_hex(24)
    hook_path = repo + "/settings/hooks/new"
    for _ in range(40):
        try:
            f = form(hook_path)
            break
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            time.sleep(0.5)
    else:
        raise RuntimeError("Repository creation did not materialize")
    fields = hidden(f)
    fields.update(url=hook, ctype="json", token=secret)
    for v in f:
        if v.get("name", "").startswith("events") and "checked" in v:
            fields[v["name"]] = v.get("value", "")
    got, _ = call(hook_path, fields)
    if got != repo + "/settings/hooks":
        raise RuntimeError("Fixture webhook form did not accept configuration")
    git_env = {
        "PATH": os.environ["PATH"],
        "HOME": str(root),
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "0",
    }
    origin_credential = f"http://root:root@127.0.0.1:{port}/git{repo}.git"
    work = root / "checkout"

    def git(*args, workdir=root):
        try:
            subprocess.run(
                [
                    "git",
                    "-c",
                    "credential.helper=",
                    "-c",
                    "http.proxy=",
                    "-c",
                    "http.followRedirects=false",
                    *args,
                ],
                cwd=workdir,
                env=git_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=15,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            raise RuntimeError("Disposable GitBucket Git command failed") from None

    git("clone", origin_credential, str(work))
    (work / "fixture.txt").write_text("local disposable provider test\n")
    git("add", "fixture.txt", workdir=work)
    git(
        "-c",
        "user.email=fixture@example.test",
        "-c",
        "user.name=Fixture",
        "commit",
        "-m",
        "fixture push",
        workdir=work,
    )
    git("push", "origin", "HEAD", workdir=work)
    headers, body = requests.get(timeout=20)
    hdr = {k.lower(): v for k, v in headers.items()}
    assert hdr["x-github-event"] == "push" and hdr["x-hub-signature-256"].startswith("sha256=")
    assert json.loads(body)["repository"]["name"] == "fixture-callback"
    capture = root / "capture.json"
    fd = os.open(capture, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fp:
        json.dump(
            {"headers": headers, "body": base64.b64encode(body).decode(), "secret": secret}, fp
        )
    print("Pinned GitBucket generated a signed JSON push callback on loopback")
    receiver.shutdown()
