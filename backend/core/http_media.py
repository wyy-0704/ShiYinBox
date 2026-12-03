"""Open one upstream media stream and keep its credentials scoped to its origin."""

from contextlib import AsyncExitStack, asynccontextmanager
from urllib.parse import urljoin, urlsplit


_PUBLIC_HEADERS = {"referer", "user-agent", "origin", "accept", "accept-language",
                   "accept-encoding", "range", "if-range"}


def _public_headers(headers):
    return {key: value for key, value in (headers or {}).items() if key.lower() in _PUBLIC_HEADERS}


def _origin(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("媒体地址必须是有效的 HTTP 或 HTTPS 链接")
    port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
    return parts.scheme, parts.hostname, port


def same_origin(first, second):
    return _origin(first) == _origin(second)


@asynccontextmanager
async def _open_one(url, headers, range_header, if_range):
    import httpx

    _origin(url)
    blocked = {
        "host", "connection", "keep-alive", "te", "trailer", "upgrade",
        "transfer-encoding", "content-length", "proxy-authorization",
        "proxy-connection", "range", "if-range", "accept-encoding",
    }
    outgoing = httpx.Headers()
    for key, value in (headers or {}).items():
        if key.lower() not in blocked and "\r" not in value and "\n" not in value:
            outgoing[key] = value
    outgoing["Accept-Encoding"] = "identity"
    if range_header:
        outgoing["Range"] = range_header
    if if_range:
        outgoing["If-Range"] = if_range
    timeout = httpx.Timeout(30, connect=10)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        for _ in range(11):
            async with client.stream("GET", url, headers=outgoing) as response:
                if not response.has_redirect_location:
                    yield response
                    return
                next_url = urljoin(url, response.headers["location"])
                if not same_origin(url, next_url):
                    client.cookies.clear()
                    outgoing = httpx.Headers(_public_headers(outgoing))
                url = next_url
        raise ValueError("媒体地址重定向次数过多")


@asynccontextmanager
async def open_media(url, headers=None, *, range_header=None, if_range=None, backups=()):
    """Try official mirrors of the same file before committing the HTTP response."""
    import httpx

    sources = list(dict.fromkeys([url, *backups]))
    if len(sources) == 1:
        sources.append(url)  # A cover or single-source recording can also lose its first connection.
    for index, candidate in enumerate(sources):
        last = index == len(sources) - 1
        scoped = headers if same_origin(url, candidate) else _public_headers(headers)
        async with AsyncExitStack() as stack:
            try:
                response = await stack.enter_async_context(_open_one(candidate, scoped, range_header, if_range))
            except httpx.TransportError:
                if last:
                    raise
                continue
            if not last:
                if response.status_code == 408 or response.status_code >= 500:
                    continue
                if candidate != sources[index + 1] and response.status_code in (403, 404, 410):
                    continue
            yield response
            return
