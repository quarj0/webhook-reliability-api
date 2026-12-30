"""Human-curated, server-rendered API documentation."""

import json
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.shortcuts import render
from django.utils.text import slugify
from django.views.decorators.http import require_safe

CATALOG_PATH = (
    Path(__file__).resolve().parent.parent / "apps" / "webhooks" / "docs_catalog.json"
)

LEGACY_CATALOG_PATH = CATALOG_PATH.with_name("docs_catalog_legacy_v1.json")

AUTH_VARIABLES = {
    "control": "CONTROL_TOKEN",
    "project": "API_KEY",
    "registration": "REGISTRATION_KEY",
}


@lru_cache(maxsize=1)
def get_catalog():
    with CATALOG_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


@lru_cache(maxsize=1)
def get_legacy_catalog():
    """Retain the deployed legacy contract separately from the v2 public mirror."""
    with LEGACY_CATALOG_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def _examples(endpoint, base_url):
    method = endpoint["method"]
    path = endpoint["path"]
    url = base_url + path
    body = endpoint["body"]
    auth = endpoint["auth"]
    auth_header = {
        "none": None,
        "control": "Bearer $CONTROL_TOKEN",
        "project": "Bearer $API_KEY",
        "registration": "Bearer $REGISTRATION_KEY",
    }[auth]
    headers = {"Accept": "application/json"}
    if auth_header:
        headers["Authorization"] = auth_header
    if body is not None:
        headers["Content-Type"] = "application/json"

    curl = [f"curl -X {method} '{url}'"]
    for name, value in headers.items():
        if name == "Authorization":
            curl.append(f'  -H "{name}: {value}"')
        else:
            curl.append(f"  -H '{name}: {value}'")
    if body is not None:
        # Human-curated snippets contain no shell metacharacters requiring escaping.
        curl.append("  -d '" + json.dumps(body, separators=(",", ":")) + "'")
    curl_code = " \\\n".join(curl)

    js_headers = {
        name: (
            value.replace("$CONTROL_TOKEN", "${CONTROL_TOKEN}")
            .replace("$API_KEY", "${API_KEY}")
            .replace("$REGISTRATION_KEY", "${REGISTRATION_KEY}")
        )
        for name, value in headers.items()
    }
    js_lines = []
    if auth != "none":
        variable = AUTH_VARIABLES[auth]
        js_lines.append(f"const {variable} = 'YOUR_TOKEN';")
    js_header_lines = []
    for name, value in js_headers.items():
        if name == "Authorization":
            variable = AUTH_VARIABLES[auth]
            js_header_lines.append(f"    Authorization: `Bearer ${{{variable}}}`,")
        else:
            js_header_lines.append(f"    {json.dumps(name)}: {json.dumps(value)},")
    js_lines.extend(
        [
            f"const response = await fetch({json.dumps(url)}, {{",
            f"  method: {json.dumps(method)},",
            "  headers: {",
            *js_header_lines,
            "  },",
        ]
    )
    if body is not None:
        js_lines.append(f"  body: JSON.stringify({json.dumps(body, indent=2)}),")
    js_lines.append("});")
    js_lines.append(
        "const data = response.status === 204 ? null : await response.json();"
    )
    js_lines.append("console.log(response.status, data);")

    py_lines = ["import requests", ""]
    if auth != "none":
        variable = AUTH_VARIABLES[auth]
        py_lines.extend([f"{variable} = 'YOUR_TOKEN'", ""])
    py_lines.extend(
        [
            "response = requests.request(",
            f"    {json.dumps(method)},",
            f"    {json.dumps(url)},",
            "    headers={",
        ]
    )
    for name, value in headers.items():
        if name == "Authorization":
            variable = AUTH_VARIABLES[auth]
            py_lines.append(f"        'Authorization': f'Bearer {{{variable}}}',")
        else:
            py_lines.append(f"        {json.dumps(name)}: {json.dumps(value)},")
    py_lines.append("    },")
    if body is not None:
        py_lines.append(f"    json={repr(body)},")
    py_lines.extend(
        [
            ")",
            "print(response.status_code)",
            "if response.content:",
            "    print(response.json())",
        ]
    )
    return {
        "curl": curl_code,
        "javascript": "\n".join(js_lines),
        "python": "\n".join(py_lines),
    }


@require_safe
def documentation(request):
    """Render a public, responsive reference without invoking the database."""
    legacy_api_enabled = settings.LEGACY_WEBHOOK_API_ENABLED
    catalog = get_legacy_catalog() if legacy_api_enabled else get_catalog()
    base_url = request.build_absolute_uri("/").rstrip("/")
    endpoints = []
    for item in catalog["endpoints"]:
        if item["group"] == "ingress" and not settings.WEBHOOK_INGRESS_ENABLED:
            continue
        endpoint = dict(item)
        cleaned_path = item["path"].replace("/", "-").replace("_", "-")
        endpoint["anchor"] = slugify(f"{item['method']}-{cleaned_path}")
        endpoint["snippets"] = _examples(item, base_url)
        endpoint["request_json"] = (
            json.dumps(item["body"], indent=2) if item["body"] is not None else None
        )
        endpoint["response_json"] = (
            json.dumps(item["response"], indent=2)
            if item["response"] is not None
            else "204 No Content"
        )
        endpoints.append(endpoint)

    return render(
        request,
        "docs/index.html",
        {
            "endpoints": endpoints,
            "groups": [
                group
                for group in catalog["groups"]
                if group["id"] != "ingress" or settings.WEBHOOK_INGRESS_ENABLED
            ],
            "ingress_enabled": settings.WEBHOOK_INGRESS_ENABLED,
            "base_url": base_url,
            "api_version": catalog["version"],
            "legacy_api_enabled": legacy_api_enabled,
            "event_path": f"/api/{catalog['version']}/events/",
        },
    )
