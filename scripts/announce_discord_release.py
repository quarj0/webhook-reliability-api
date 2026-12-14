"""Post one Discord notification for a verified package publication."""

import hashlib
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(method, url, headers=None, data=None, *, read_json=False):
    headers = dict(headers or {})
    if data is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(data).encode()
    req = Request(url, data=data, headers=headers, method=method)
    try:
        with build_opener(NoRedirect()).open(req, timeout=15) as response:
            return response.status, (json.load(response) if read_json else None)
    except HTTPError as exc:
        status = exc.code
        exc.close()
        return status, None


def notice(env, send=request):
    webhook = env.get("DISCORD_RELEASE_WEBHOOK_URL", "")
    if not webhook:
        return "skipped: Discord webhook secret is not configured"
    pattern = r"https://discord\.com/api/(?:v[0-9]+/)?webhooks/[0-9]+/[A-Za-z0-9_-]+"
    if not re.fullmatch(pattern, webhook):
        raise ValueError("invalid Discord webhook URL")
    name, version, registry, tag, install, link = (
        env[k] for k in ("PACKAGE_NAME", "PACKAGE_VERSION", "PACKAGE_REGISTRY",
                         "RELEASE_TAG", "INSTALL_COMMAND", "RELEASE_URL")
    )
    if not re.fullmatch(r"[A-Za-z0-9@][A-Za-z0-9@._:/+-]{0,159}", name):
        raise ValueError("invalid package name")
    if not re.fullmatch(r"[0-9][A-Za-z0-9.+_-]{0,63}", version):
        raise ValueError("invalid version")
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", registry):
        raise ValueError("invalid package registry")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/+~-]{0,159}", tag):
        raise ValueError("invalid release tag")
    if not re.fullmatch(r"[\x20-\x5f\x61-\x7e]{1,200}", install) or not install.strip():
        raise ValueError("invalid installation command")
    url = urlsplit(link)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or len(link) > 500 or any(ch.isspace() for ch in link)):
        raise ValueError("invalid public release URL")

    api = f"{env['GITHUB_API_URL']}/repos/{env['GITHUB_REPOSITORY']}"
    auth = {"Authorization": f"Bearer {env['GH_TOKEN']}", "Accept": "application/vnd.github+json"}
    release_url = f"{api}/releases/tags/{quote(tag, safe='')}"
    status, release = send("GET", release_url, auth, read_json=True)
    if (status != 200 or release.get("tag_name") != tag or release.get("draft")
            or not release.get("published_at")):
        raise RuntimeError("published GitHub release metadata unavailable")
    notes = (release.get("body") or "").strip() or "See the package release for details."
    # Limit by UTF-16 code units conservatively, including emoji, then append one ellipsis.
    if len(notes.encode("utf-16-le")) > 7200:
        notes = notes.encode("utf-16-le")[:7198].decode("utf-16-le", errors="ignore") + "…"
    payload = {
        "allowed_mentions": {"parse": []},
        "embeds": [{
            "title": f"{name} {version}",
            "url": link,
            "description": notes,
            "color": 2531991,
            "fields": [
                {"name": "Install", "value": f"\x60\x60\x60\n{install}\n\x60\x60\x60"},
                {"name": "Release", "value": f"[View {registry} release]({link})"},
            ],
            "footer": {"text": "Hookstride releases"},
        }],
    }

    # Serialize across concurrent jobs and reruns with a durable, atomic Git ref.
    # Claim before sending: an ambiguous timeout must never cause a second post.
    identity = "\0".join((registry, name, version))
    marker = f"tags/discord-release-notified/{hashlib.sha256(identity.encode()).hexdigest()}"
    status, _ = send("POST", f"{api}/git/refs", auth,
                     {"ref": f"refs/{marker}", "sha": env["GITHUB_SHA"]})
    if status != 201:
        if status in (409, 422):
            exists, _ = send("GET", f"{api}/git/ref/{marker}", auth)
            if exists == 200:
                return "skipped: package version already claimed"
        raise RuntimeError(f"could not claim notification (HTTP {status})")

    status, _ = send("POST", f"{webhook}?wait=true", data=payload)
    if status != 200:
        raise RuntimeError(f"Discord returned HTTP {status}; claim retained")
    return f"posted Discord announcement for {name} {version}"


def main():
    try:
        print(notice(os.environ))
    except (ValueError, RuntimeError) as exc:
        # Internal messages are fixed or HTTP status only. Never print a URL or response.
        print(f"::warning::Discord release announcement failed ({type(exc).__name__}).")
        return 1
    except Exception:
        print("::warning::Discord release announcement failed due to an unexpected error.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
