"""Shared HTTP, player-state decoding, and TrackItem construction."""

import gzip
import io
import json
import math
import re
import ssl
import zlib
from contextlib import contextmanager
from contextvars import ContextVar
from html.parser import HTMLParser
from http.cookiejar import Cookie, CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import httpx

from backend.core.parse_diagnostics import redact


_SITES = {
    "bilibili": ("bilibili.com", "b23.tv", "bili2233.cn"),
    "douyin": ("douyin.com", "iesdouyin.com"),
    "xiaohongshu": ("xiaohongshu.com", "xhslink.com", "xhs.cn", "rednote.com"),
}
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
_MAX_BODY = 12 * 1024 * 1024
_PAGE_CLIENT = ContextVar("parser_page_client", default=None)
_PAGE_POOL = ContextVar("parser_page_pool", default=None)


def _domain_matches(host, domain):
    return host == domain or host.endswith("." + domain)


def platform_of(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https") or parts.username is not None
                or parts.password is not None or parts.port not in (None, 80, 443)):
            return ""
        host = (parts.hostname or "").lower()
    except (TypeError, ValueError):
        return ""
    return next((name for name, domains in _SITES.items()
                 if any(_domain_matches(host, d) for d in domains)), "")


def media_headers(referer, cookie=""):
    return {"Referer": referer, "User-Agent": _UA, "Cookie": cookie or ""}


def stream_headers(stream_url, referer, cookie=""):
    # Signed CDN URLs usually require the source Referer. Account cookies
    # have a domain of their own and must follow browser scoping rules.
    site = platform_of(referer)
    parts = urlsplit(stream_url)
    host = parts.hostname or ""
    scoped = ""
    if site and parts.scheme == "https":
        if _domain_matches(host, _SITES[site][0]):
            scoped = cookie
        elif site == "douyin" and _domain_matches(host, "douyinvod.com"):
            # Douyin's player and yt-dlp use sid_tt for authenticated VOD.
            scoped = "; ".join(p.strip() for p in cookie.split(";") if p.strip().startswith("sid_tt="))
    return media_headers(referer, scoped)


def _add_cookies(jar, platform, cookie):
    if not platform or not cookie:
        return
    domain = "." + _SITES[platform][0]
    for part in cookie.split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and re.fullmatch(r"[!#$%&'*+.^_`|~A-Za-z0-9-]+", key):
            jar.set_cookie(Cookie(0, key, value.strip(), None, False, domain,
                                  True, True, "/", True, True, None, True, None, None, {}))


def _decode_body(data, coding):
    try:
        if coding in ("gzip", "x-gzip"):
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as archive:
                data = archive.read(_MAX_BODY + 1)
        elif coding == "deflate":
            decoder = zlib.decompressobj()
            try:
                decoded = decoder.decompress(data, _MAX_BODY + 1)
            except zlib.error:
                decoder = zlib.decompressobj(-zlib.MAX_WBITS)
                decoded = decoder.decompress(data, _MAX_BODY + 1)
            data = decoded
            if len(data) <= _MAX_BODY and (not decoder.eof or decoder.unused_data):
                raise ValueError("平台返回的 deflate 页面无效")
        elif coding not in ("", "identity"):
            raise ValueError(f"不支持的平台页面压缩格式：{coding}")
    except (EOFError, gzip.BadGzipFile, zlib.error) as exc:
        raise ValueError("平台返回的压缩页面无效") from exc
    if len(data) > _MAX_BODY:
        raise ValueError("平台页面超过读取上限")
    return data


def _read_page(response):
    # iter_bytes would decompress the whole incoming chunk before we can limit it.
    data = bytearray()
    for chunk in response.iter_raw():
        if len(data) + len(chunk) > _MAX_BODY:
            raise ValueError("平台页面超过读取上限")
        data.extend(chunk)
    for coding in reversed(response.headers.get("Content-Encoding", "").lower().split(",")):
        data = _decode_body(data, coding.strip())
    return data.decode(response.charset_encoding or "utf-8", errors="replace")


class _BorrowedTransport(httpx.BaseTransport):
    """Clients may close this handle. The app owns the underlying connections."""

    def __init__(self, transport):
        self.transport = transport

    def handle_request(self, request):
        return self.transport.handle_request(request)


class PagePool:
    """Service-lifetime TLS pool for Bilibili's public API, without any cookies."""

    def __init__(self):
        self.ssl_context = httpx.create_ssl_context(trust_env=False)
        self._transport = httpx.HTTPTransport(
            verify=self.ssl_context, trust_env=False,
            limits=httpx.Limits(max_keepalive_connections=4, keepalive_expiry=60))
        self.mounts = {"https://api.bilibili.com": _BorrowedTransport(self._transport)}

    def close(self):
        self._transport.close()


@contextmanager
def use_page_pool(pool):
    token = _PAGE_POOL.set(pool)
    try:
        yield
    finally:
        _PAGE_POOL.reset(token)


@contextmanager
def page_session():
    """One cookie-aware client per synchronous parse."""
    active = _PAGE_CLIENT.get()
    if active is not None:
        yield active
        return
    pool = _PAGE_POOL.get()
    with httpx.Client(timeout=12.0, trust_env=False, mounts=pool.mounts if pool else None,
                      verify=pool.ssl_context if pool else True) as client:
        token = _PAGE_CLIENT.set(client)
        try:
            yield client
        finally:
            _PAGE_CLIENT.reset(token)


_DROP_MARKERS = (
    "unexpected eof", "eof occurred in violation of protocol", "connection reset",
    "connection aborted", "econnreset", "winerror 10054", "winerror 10053",
    "disconnected without sending a response",
)


def _connection_dropped(exc):
    pending = [exc]
    seen = set()
    dropped = False
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        message = str(current).lower().replace("_", " ")
        if isinstance(current, ssl.SSLCertVerificationError) or "certificate verify failed" in message:
            return False
        if (isinstance(current, (ssl.SSLEOFError, ConnectionResetError, ConnectionAbortedError))
                or any(marker in message for marker in _DROP_MARKERS)):
            dropped = True
        pending.extend((current.__cause__, current.__context__))
    return dropped


def _fetch(url, headers, cookie_jar, *, read_body, stop_at=None):
    platform = platform_of(url)
    if not platform:
        raise ValueError("不支持的网页地址")
    outgoing = httpx.Headers({"User-Agent": _UA, "Accept-Encoding": "gzip, deflate"})
    outgoing.update(headers or {})
    cookie = outgoing.pop("cookie", "")
    if cookie_jar is None:
        cookie_jar = CookieJar()
        _add_cookies(cookie_jar, platform, cookie)

    with page_session() as client:
        # SPI and short links have separate jars from authenticated API calls.
        client.cookies = cookie_jar
        for attempt in range(2):
            target = httpx.URL(url)
            try:
                for hop in range(11):
                    address = str(target)
                    if platform_of(address) != platform:
                        raise ValueError("分享链接跳转到了其他站点")
                    if hop and stop_at and stop_at(address):
                        return address, ""
                    received_headers = False
                    with client.stream("GET", target, headers=outgoing) as response:
                        received_headers = True
                        if response.next_request is not None:
                            target = response.next_request.url
                            continue
                        if not response.is_success:
                            raise HTTPError(str(target), response.status_code, response.reason_phrase,
                                            response.headers, None)
                        return str(target), _read_page(response) if read_body else ""
                raise ValueError("分享链接跳转次数过多")
            except httpx.TimeoutException as exc:
                if attempt:
                    raise TimeoutError(f"平台请求超时（{type(exc).__name__}，已重试一次）") from exc
            except httpx.TransportError as exc:
                if not received_headers and _connection_dropped(exc):
                    if not attempt:
                        continue
                    raise URLError(f"平台连接提前中断（已重试一次）：{exc}") from exc
                raise URLError(exc) from exc


def fetch_page(url, *, headers=None, cookie_jar=None):
    return _fetch(url, headers, cookie_jar, read_body=True)


def resolve_url(url, *, headers=None, stop_at=None):
    final_url, _ = _fetch(url, headers, None, read_body=False, stop_at=stop_at)
    return final_url


def fetch_json(url, *, headers=None, params=None, cookie_jar=None):
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params)
    _, body = fetch_page(url, headers=headers, cookie_jar=cookie_jar)
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("平台返回了无效的 JSON 数据")
    return data


_STATE_ASSIGN = re.compile(
    r"(?:\b(?:__INITIAL_STATE__|__NEXT_DATA__|__INIT_PROPS__|_ROUTER_DATA|"
    r"__MODERN_ROUTER_DATA__|__INITIAL_DATA__|SIGI_STATE|RENDER_DATA)\s*=\s*)"
)
_JS_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|\bundefined\b')


def _decode_state(source):
    source = source.lstrip()
    if source.startswith("%"):
        source = unquote(source)
    try:
        return json.JSONDecoder().raw_decode(source)[0]
    except ValueError:
        # XHS serializes absent values as JS undefined. Preserve quoted text.
        if "undefined" in source:
            source = _JS_TOKEN.sub(lambda m: "null" if m[0] == "undefined" else m[0], source)
            try:
                return json.JSONDecoder().raw_decode(source)[0]
            except ValueError:
                pass
    return None


class _StateScripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.states = []
        self.script = None

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.script = dict(attrs)

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = None

    def handle_data(self, data):
        if self.script is None:
            return
        if (self.script.get("id") in {"RENDER_DATA", "__NEXT_DATA__", "SIGI_STATE",
                                      "__INITIAL_STATE__", "__INIT_PROPS__", "_ROUTER_DATA"}
                or self.script.get("type") == "application/json"):
            state = _decode_state(data)
            if isinstance(state, dict):
                self.states.append(state)
        for match in _STATE_ASSIGN.finditer(data):
            state = _decode_state(data[match.end():])
            if isinstance(state, dict):
                self.states.append(state)


def page_states(source):
    parser = _StateScripts()
    parser.feed(source)
    parser.close()
    return parser.states


def _seconds(value):
    try:
        result = float(value)
        return result if result >= 0 and math.isfinite(result) else 0.0
    except (ValueError, TypeError, OverflowError):
        return 0.0


def track(*, id, platform, title, author="", cover_url="", duration=0, url,
          stream_url, headers, group_title="", chapters=None):
    return {
        "id": str(id), "platform": platform, "title": str(title or id),
        "author": str(author or ""), "cover_url": str(cover_url or ""),
        "duration": _seconds(duration), "url": url, "stream_url": stream_url,
        "headers": headers, "group_title": str(group_title or ""), "chapters": chapters or [],
    }


def error(url, platform, message, detail=""):
    return {"url": redact(url), "platform": platform, "message": redact(message), "detail": redact(detail)}


def _from_ytdlp(info, ydl, url, platform, cookie, group, items, errors):
    if not isinstance(info, dict):
        errors.append(error(url, platform, "yt-dlp 未能读取这个条目"))
        return
    if info.get("_type") == "multi_video" or info.get("fragments"):
        errors.append(error(url, platform, "平台仅提供分段媒体，未找到完整的播放直链"))
        return
    if info.get("entries") is not None:
        for entry in info["entries"]:
            _from_ytdlp(entry, ydl, url, platform, cookie, info.get("title") or group, items, errors)
        return
    page = info.get("webpage_url") or url
    stream = info.get("url") or ""
    if urlsplit(stream).scheme not in ("https", "http") or info.get("acodec") == "none":
        errors.append(error(page, platform, "yt-dlp 未找到带音轨的媒体流"))
        return
    headers = stream_headers(stream, page, cookie)
    known = {"referer": "Referer", "user-agent": "User-Agent"}
    for key, value in (info.get("http_headers") or {}).items():
        if key.lower() != "cookie":
            headers[known.get(key.lower(), key)] = value
    headers["Cookie"] = ydl.cookiejar.get_cookie_header(stream) or headers["Cookie"]
    duration = _seconds(info.get("duration"))
    chapters = []
    for chapter in info.get("chapters") or ():
        start = _seconds(chapter.get("start_time"))
        end = _seconds(chapter.get("end_time")) or duration
        if end > start:
            chapters.append({"title": str(chapter.get("title") or ""), "start": start, "end": end})
    if not chapters and platform == "bilibili" and parse_qs(urlsplit(page).query).get("p", ["1"])[0] == "1":
        from .bilibili import parse_chapters
        chapters = parse_chapters(info.get("description") or "", duration)
    item_id = info.get("id") or page
    items.append(track(id=f"{platform}-{item_id}", platform=platform, title=info.get("title"),
                       author=info.get("channel") or info.get("uploader") or info.get("creator") or info.get("artist"),
                       cover_url=info.get("thumbnail"), duration=duration, url=page,
                       stream_url=stream, headers=headers, group_title=group, chapters=chapters))


def ytdlp_parse(url, platform, cookie=""):
    try:
        from yt_dlp import YoutubeDL
    except ImportError:
        return [], [error(url, platform, "当前 Python 环境缺少 yt-dlp，无法使用备用解析器")]

    items, errors = [], []
    # The app consumes one progressive HTTP resource. A manifest, a
    # fragment list or a video-only selection cannot be played by its proxy.
    filters = "[protocol~='^https?$']"
    if platform == "douyin":
        filters += "[format_note!*=?watermarked]"
    options = {
        "format": f"bestaudio{filters}/best{filters}", "skip_download": True, "quiet": True,
        "no_warnings": True, "cachedir": False, "socket_timeout": 8, "proxy": "",
        "retries": 1, "extractor_retries": 1, "ignoreerrors": False,
        "noplaylist": platform != "bilibili" or "p" in parse_qs(urlsplit(url).query),
    }
    try:
        with YoutubeDL(options) as ydl:
            _add_cookies(ydl.cookiejar, platform, cookie)
            result = ydl.extract_info(url, download=False)
            _from_ytdlp(result, ydl, url, platform, cookie, "", items, errors)
    except Exception as exc:
        errors.append(error(url, platform, "yt-dlp 解析失败：" + redact(exc, cookie)))
    if not items and not errors:
        errors.append(error(url, platform, "yt-dlp 没有返回可播放的条目"))
    return items, errors
