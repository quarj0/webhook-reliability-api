"""Fixed private v2 destination-tool routes; no public aliases or retries."""

from apps.events.go_history import go_api_url

MARKER = "X-Hookstride-Private-Destination-Tools-V2"
_PATHS = {
    "delivery-preview/": "payload-preview/",
    "destination-probes/": "reachability/",
    "destination-probes/delegated/": "reachability/delegated/",
}


def private_destination_tools_url(path, *, base_origin=None):
    if path not in _PATHS:
        raise ValueError("Unknown private destination operation")
    legacy = go_api_url(path, base_origin=base_origin)
    return (
        legacy.removesuffix("/api/v1/" + path)
        + "/internal/v2/destination-tools/" + _PATHS[path]
    )


def canonical_destination_tool_response(response):
    return (
        response.headers.get("X-Hookstride-Data-Plane") == "go"
        and response.headers.get(MARKER) == "1"
    )
