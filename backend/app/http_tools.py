"""Executing user-defined HTTP tools safely.

The URLs come from users, and the request is made by our server, so this is a classic SSRF surface: a tool
pointed at http://localhost:5432, http://169.254.169.254 (cloud metadata) or an internal service would make
the platform attack its own network. Defences:
  - only http/https; the host must resolve exclusively to public addresses
  - redirects are not followed (a public URL could redirect to an internal one)
  - timeout and response-size limits; the model only ever sees truncated text
  - AGENTFORGE_ALLOW_PRIVATE_TOOLS=1 lifts the address check for local development only
Known limit: the address is checked before httpx connects, so a DNS rebinding attack (a name that resolves to
a public address for the check and a private one for the connection) is not fully prevented. Deploy behind an
egress firewall for hard isolation.
"""

import ipaddress
import json
import os
import socket
from urllib.parse import quote, urlsplit

import httpx

from .spec import HttpTool

TIMEOUT_S = 10
MAX_RESPONSE_CHARS = 4000


class ToolBlocked(Exception):
    pass


def _allow_private() -> bool:
    return os.getenv("AGENTFORGE_ALLOW_PRIVATE_TOOLS") == "1"


def check_public(url: str, resolver=socket.getaddrinfo) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ToolBlocked("only http(s) URLs with a host are allowed")
    if _allow_private():
        return
    try:
        infos = resolver(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise ToolBlocked(f"cannot resolve host {parts.hostname!r}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved
                or ip.is_unspecified or (ip.version == 6 and ip.ipv4_mapped and not ip.ipv4_mapped.is_global)):
            raise ToolBlocked(f"host {parts.hostname!r} resolves to a non-public address ({ip}); blocked")


def build_request(tool: HttpTool, args: dict) -> tuple[str, dict | None]:
    """Fill {placeholders} (URL-encoded, so arguments can't change the path or host); POST sends the rest as JSON."""
    known = {p.name: p for p in tool.params}
    missing = [p.name for p in tool.params if p.required and p.name not in args]
    if missing:
        raise ValueError(f"missing required arguments: {missing}")
    args = {k: v for k, v in args.items() if k in known}
    url, used = tool.url, set()
    for name, value in args.items():
        token = "{" + name + "}"
        if token in url:
            url = url.replace(token, quote(str(value), safe=""))
            used.add(name)
    rest = {k: v for k, v in args.items() if k not in used}
    if tool.method == "GET":
        if rest:
            from urllib.parse import urlencode

            url += ("&" if "?" in url else "?") + urlencode(rest)
        return url, None
    return url, rest


def call(tool: HttpTool, args: dict, client: httpx.Client | None = None, resolver=socket.getaddrinfo) -> str:
    """Run the tool. Never raises: problems are returned as text so the model can react."""
    try:
        url, body = build_request(tool, args)
        check_public(url, resolver)
        c = client or httpx.Client(timeout=TIMEOUT_S, follow_redirects=False)
        r = c.request(tool.method, url, json=body, headers={"User-Agent": "AgentForge-tool/0.1", **tool.headers})
        if 300 <= r.status_code < 400:
            return f"HTTP {r.status_code}: redirects are not followed for safety"
        text = r.text
        try:
            text = json.dumps(r.json(), ensure_ascii=False)
        except ValueError:
            pass
        out = f"HTTP {r.status_code}\n{text}"
        return out[:MAX_RESPONSE_CHARS] + ("…[truncated]" if len(out) > MAX_RESPONSE_CHARS else "")
    except ToolBlocked as e:
        return f"blocked: {e}"
    except ValueError as e:
        return f"error: {e}"
    except httpx.HTTPError as e:
        return f"error: {type(e).__name__}: {e}"


def post_json(url: str, payload: dict, client: httpx.Client | None = None, resolver=socket.getaddrinfo) -> str:
    """Send a webhook with the same guard as tools (public addresses only, no redirects, timeout). Returns 'sent'
    or why not; never raises."""
    try:
        check_public(url, resolver)
        c = client or httpx.Client(timeout=TIMEOUT_S, follow_redirects=False)
        r = c.post(url, json=payload, headers={"User-Agent": "AgentForge-alerts/0.1"})
        return "sent" if 200 <= r.status_code < 300 else f"failed: HTTP {r.status_code}"
    except ToolBlocked as e:
        return f"blocked: {e}"
    except httpx.HTTPError as e:
        return f"failed: {type(e).__name__}: {e}"[:300]
