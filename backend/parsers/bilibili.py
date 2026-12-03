"""Bilibili public videos, multipart submissions, favorites and space collections."""

from __future__ import annotations

import html
import json
import math
import re
from copy import copy
from http.cookiejar import CookieJar
from threading import Lock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from backend.core.parse_diagnostics import diagnostic_detail, redact

from .common import (
    _add_cookies, error, fetch_json, fetch_page, media_headers, page_session, resolve_url,
    stream_headers, track, ytdlp_parse,
)

PLATFORM = "bilibili"
HOME = "https://www.bilibili.com"
API = "https://api.bilibili.com"
MAX_LIST_PAGES = 3
PAGE_SIZE = 20
NOMINAL_BITRATE = {"30216": 64000, "30232": 132000, "30280": 192000,
                   "30250": 384000, "30251": 1000000}
VIDEO_ID = re.compile(r"(?:BV[0-9A-Za-z]{10}|av[0-9]+)")
CHAPTER_LINE = re.compile(
    r"^\s*(?:[-•*]\s*|\d{1,3}[.)、]\s*)?[\[【(（]?\s*"
    r"(?P<stamp>\d{1,4}:\d{2}(?::\d{2})?)(?![\d:])"
    r"\s*[\]】)）]?\s*(?:[-–—|丨、]\s*)?(?P<title>\S.*?)\s*$"
)


def _number(value) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) and result > 0 else 0.0
    except (ValueError, TypeError, OverflowError):
        return 0.0


def parse_chapters(description: str, duration: float) -> list[dict]:
    """Convert chapter starts to ordered, non-overlapping intervals in seconds."""
    length = _number(duration)
    starts = {}
    lines = re.split(r"<br\s*/?>|\r\n?|\n", html.unescape(description or ""), flags=re.I)
    for line in lines:
        match = CHAPTER_LINE.match(line.replace("：", ":"))
        if not match:
            continue
        parts = [int(x) for x in match["stamp"].split(":")]
        if any(x >= 60 for x in parts[1:]):
            continue
        start = float(sum(value * (60 ** i) for i, value in enumerate(reversed(parts))))
        if length and start >= length:
            continue
        title = match["title"].strip(" \t-–—|丨、")
        if title:
            starts.setdefault(start, title)
    timestamps = sorted(starts)
    return [
        {"title": starts[start], "start": start, "end": end}
        for start, end in zip(timestamps, [*timestamps[1:], length])
        if end > start
    ]


class _AccessLimited(ValueError):
    """A platform-wide rate limit or a verification challenge."""

    issue = None


class _Trace:
    def __init__(self, url, cookie):
        self.url = url
        self.cookie = cookie
        self.jar = CookieJar()
        _add_cookies(self.jar, PLATFORM, cookie)
        self.effective_cookie = cookie
        self.steps = []

    def branch(self):
        trace = copy(self)
        trace.steps = self.steps.copy()
        return trace

    def record(self, step, status):
        if isinstance(status, Exception):
            status = f"失败（{type(status).__name__}） {status}"
        self.steps.append(f"[{len(self.steps) + 1}. {step}] {status}")

    def issue(self, url, message):
        cookies = "; ".join(f"{entry.name}={entry.value}" for entry in self.jar)
        secrets = (self.cookie, self.effective_cookie, cookies)
        steps = [redact(step, *secrets) for step in self.steps]
        detail = diagnostic_detail(redact(self.url, *secrets), PLATFORM, self.cookie, steps)
        return error(redact(url, *secrets), PLATFORM, redact(message, *secrets), detail)


def _check_http_limit(exc):
    if exc.code in (412, 429):
        exc.close()
        raise _AccessLimited(f"B站限制访问（HTTP {exc.code}），请稍后重试") from exc


def _api(path, params, headers, cookie_jar=None):
    try:
        response = fetch_json(API + path, params=params, headers=headers, cookie_jar=cookie_jar)
    except HTTPError as exc:
        _check_http_limit(exc)
        raise
    if not isinstance(response, dict):
        raise ValueError("B站接口未返回 JSON 对象")
    code = response.get("code", 0)
    if code in (-352, -412, -799):
        raise _AccessLimited(f"B站限制访问（{code}），请稍后重试")
    if code:
        message = response.get("message") or "请求失败"
        raise ValueError(f"B站接口返回 {code}，{message}")
    data = response.get("data")
    if not isinstance(data, dict):
        raise ValueError("B站接口未返回可用数据")
    return data


def _http_url(value):
    if not isinstance(value, str):
        return ""
    if value.startswith("//"):
        value = "https:" + value
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme in ("http", "https") and parsed.hostname else ""
    except ValueError:
        return ""


def _source_urls(source):
    if not isinstance(source, dict):
        return []
    primary = next((url for key in ("baseUrl", "base_url", "url") if (url := _http_url(source.get(key)))), "")
    urls = [primary] if primary else []
    for key in ("backupUrl", "backup_url"):
        mirrors = source.get(key)
        if not isinstance(mirrors, list):
            continue
        for value in mirrors:
            url = _http_url(value)
            if url and url not in urls:
                urls.append(url)
    return urls


def _stream(play_info):
    dash = play_info.get("dash") or {}
    sources = list(dash.get("audio") or [])
    for group in ("flac", "dolby"):
        extra = (dash.get(group) or {}).get("audio") or []
        sources.extend(extra if isinstance(extra, list) else [extra])
    candidates = []
    for source in sources:
        urls = _source_urls(source)
        if urls:
            # Older player data can omit bandwidth while retaining the
            # audio quality ID. Use its nominal bitrate only in that case.
            bitrate = _number(source.get("bandwidth")) or NOMINAL_BITRATE.get(str(source.get("id")), 0)
            candidates.append((bitrate, urls))
    if candidates:
        return max(candidates, key=lambda entry: entry[0])[1]
    # Multiple durl entries are successive segments, not interchangeable mirrors.
    segments = play_info.get("durl") or []
    if len(segments) == 1:
        return _source_urls(segments[0])
    return []


def _fallback(url, trace, reason):
    try:
        items, issues = ytdlp_parse(url, PLATFORM, trace.effective_cookie)
    except Exception as exc:
        items, issues = [], [{"message": str(exc) or type(exc).__name__}]
    if not items and not issues:
        issues = [{"message": "未返回可播放音轨"}]
    errors = []
    for issue in issues:
        attempt = trace.branch()
        attempt.record("yt-dlp兜底", f"失败，{issue['message']}")
        message = str(reason) if isinstance(reason, _AccessLimited) else "B站未能完整解析该视频，请展开详情"
        errors.append(attempt.issue(issue.get("url") or url, message))
    if not items and isinstance(reason, _AccessLimited):
        reason.issue = errors[0]
        raise reason
    return items, errors


def _web_video(url, cookie_jar):
    """Read the metadata and player response embedded in the normal video page."""
    try:
        final, body = fetch_page(url, headers=media_headers(url), cookie_jar=cookie_jar)
    except HTTPError as exc:
        _check_http_limit(exc)
        raise
    part = parse_qs(urlsplit(url).query).get("p")
    if part and part != ["1"] and part != parse_qs(urlsplit(final).query).get("p"):
        raise ValueError("B站网页未打开请求的分集")
    states = {}
    for match in re.finditer(r"\bwindow\.(__INITIAL_STATE__|__playinfo__)\s*=\s*", body):
        try:
            value = json.JSONDecoder().raw_decode(body, match.end())[0]
        except ValueError:
            continue
        if isinstance(value, dict):
            states[match[1]] = value
    initial = states.get("__INITIAL_STATE__", {})
    play = states.get("__playinfo__", {}).get("data") or {}
    return initial.get("videoData") or initial.get("videoInfo") or {}, play


def _playback(page_url, trace, params, embedded):
    # The first page may already have been read because the view API failed.
    if embedded and (urls := _stream(embedded)):
        trace.record("网页播放器", "OK，使用页面内音轨")
        return urls, embedded
    headers = media_headers(page_url)
    reason = ValueError("未找到完整的 B站音视频流")
    requests = [("playurl", params), ("playurl HTML5", {**params, "fnval": 0, "qn": 64, "platform": "html5"})]
    for name, query in requests:
        try:
            play = _api("/x/player/playurl", query, headers, trace.jar)
            if urls := _stream(play):
                trace.record(name, "OK，已读取可播放音轨")
                return urls, play
            trace.record(name, "未返回完整可播放音轨")
        except Exception as exc:
            trace.record(name, exc)
            reason = exc
            break
    if embedded is None:
        try:
            _, play = _web_video(page_url, trace.jar)
            if urls := _stream(play):
                trace.record("网页播放器", "OK，已读取页面内音轨")
                return urls, play
            trace.record("网页播放器", "页面未提供完整可播放音轨")
        except Exception as exc:
            trace.record("网页播放器", exc)
            if isinstance(exc, _AccessLimited) and not isinstance(reason, _AccessLimited):
                reason = exc
    raise reason


_GUEST_COOKIE_CACHE: dict[str, str] = {}
_GUEST_LOCK = Lock()
# RFC 6265 cookie-octet. SPI can return base64 including '+', '/' and '='.
_GUEST_TOKEN = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+")


def _guest_cookie():
    with _GUEST_LOCK:
        cached = _GUEST_COOKIE_CACHE.get("cookie")
        if isinstance(cached, str) and cached:
            return cached, "OK，使用缓存票据"
        data = _api("/x/frontend/finger/spi", {}, media_headers(HOME + "/"))
        b3, b4 = data.get("b_3"), data.get("b_4")
        if not all(isinstance(token, str) and _GUEST_TOKEN.fullmatch(token) for token in (b3, b4)):
            raise ValueError("接口未返回有效游客票据")
        guest = f"buvid3={b3}; buvid4={b4}; CURRENT_FNVAL=4048"
        _GUEST_COOKIE_CACHE["cookie"] = guest
        return guest, "OK，已领取匿名票据"


def warm_guest_cookies() -> bool:
    """Prefetch the first anonymous ticket without making service readiness depend on SPI."""
    try:
        _guest_cookie()
        return True
    except Exception:
        return False


def _ensure_guest_cookies(trace):
    if re.search(r"(?:^|;)\s*buvid3=[^;\s]+", trace.effective_cookie):
        trace.record("spi游客票据", "已具备游客票据，跳过领取")
        return
    try:
        guest, status = _guest_cookie()
        _add_cookies(trace.jar, PLATFORM, guest)
        # Only explicitly configured and SPI-issued cookies are passed to yt-dlp.
        supplied = [part.strip() for part in trace.cookie.split(";") if part.strip()
                    and part.strip().partition("=")[0] not in {"buvid3", "buvid4", "CURRENT_FNVAL"}]
        trace.effective_cookie = "; ".join([*supplied, guest])
        trace.record("spi游客票据", status)
    except Exception as exc:
        trace.record("spi游客票据", exc)


def _has_cid(view):
    return view.get("cid") or any(p.get("cid") for p in view.get("pages") or [] if isinstance(p, dict))


def _video(video_id, trace, list_title=""):
    source = f"{HOME}/video/{video_id}/"
    _ensure_guest_cookies(trace)
    identity = {"aid": video_id[2:]} if video_id.startswith("av") else {"bvid": video_id}
    first_play = None
    view_limit = None
    try:
        view = _api("/x/web-interface/view", identity, media_headers(source), trace.jar)
        if not _has_cid(view):
            raise ValueError("接口未返回视频 cid")
        trace.record("view接口", "OK，已读取视频信息")
    except Exception as api_error:
        trace.record("view接口", api_error)
        if isinstance(api_error, _AccessLimited):
            view_limit = api_error
        try:
            view, first_play = _web_video(source, trace.jar)
            if not _has_cid(view):
                raise ValueError("页面未返回视频 cid")
            trace.record("网页播放器", "OK，已读取视频信息")
        except Exception as web_error:
            trace.record("网页播放器", web_error)
            trace.record("playurl", "跳过，缺少视频 cid")
            items, errors = _fallback(source, trace, view_limit or web_error)
            if list_title:
                for item in items:
                    item["group_title"] = list_title
            return items, errors

    bvid = view.get("bvid") or video_id
    source = f"{HOME}/video/{bvid}/"
    title = view.get("title") or bvid
    author = (view.get("owner") or {}).get("name", "")
    cover = _http_url(view.get("pic"))
    pages = view.get("pages") or [{"cid": view.get("cid"), "duration": view.get("duration")}]
    multipart = len(pages) > 1
    group_title = list_title or (title if multipart else "")
    items, errors = [], []
    for index, page in enumerate(pages, start=1):
        attempt = trace.branch()
        part = page.get("page") or index
        cid = page.get("cid")
        page_url = f"{source}?p={part}" if multipart else source
        if multipart:
            attempt.record("分集", f"P{part}")
        part_title = (page.get("part") or f"P{part}") if multipart else title
        duration = _number(page.get("duration"))
        if not multipart and not duration:
            duration = _number(view.get("duration"))
        # A submission's description is shared by all parts. Do not duplicate its
        # timeline on unrelated parts unless the API gives them their own text.
        desc = page.get("desc") or (view.get("desc", "") if index == 1 else "")
        try:
            if not cid:
                attempt.record("playurl", "跳过，缺少分集 cid")
                raise ValueError("缺少分集 cid")
            params = {**identity, "cid": cid, "fnval": 4048, "fourk": 1, "qn": 127}
            urls, play = _playback(page_url, attempt, params, first_play if index == 1 else None)
            stream, *backups = urls
            duration = _number(play.get("timelength")) / 1000 or duration
            item = track(
                id=f"{bvid}-{cid}", platform=PLATFORM, title=part_title, author=author,
                cover_url=cover, duration=duration, url=page_url, stream_url=stream,
                headers=stream_headers(stream, page_url, trace.effective_cookie), group_title=group_title,
                chapters=parse_chapters(desc, duration),
            )
            if backups:
                item["stream_backups"] = backups
            items.append(item)
        except Exception as exc:
            try:
                reason = (view_limit if index == 1 else None) or exc
                backup, issues = _fallback(page_url, attempt, reason)
            except _AccessLimited as limit:
                if not items:
                    raise
                errors.append(limit.issue)
                break
            for item in backup:
                item.update(
                    id=f"{bvid}-{cid or part}", title=part_title, group_title=group_title,
                    url=page_url, author=author or item["author"], cover_url=cover or item["cover_url"],
                )
                item["duration"] = item["duration"] or duration
                item["chapters"] = parse_chapters(desc, item["duration"]) or item["chapters"]
            items.extend(backup)
            errors.extend(issues)
    return items, errors


def _list_ref(path, query):
    """Return (kind, list ID, owner ID) for old and current public list links."""
    path = path.rstrip("/")
    ml = re.fullmatch(r"/(?:medialist/(?:play|detail)|list)/ml(\d+)", path)
    if ml:
        return "favorite", ml[1], ""
    if path.endswith("/favlist") and query.get("fid", "").isdigit():
        return "favorite", query["fid"], ""
    space = re.fullmatch(r"/(\d+)/(?:lists/(\d+)|channel/(collectiondetail|seriesdetail))", path)
    if space:
        list_id = space[2] or query.get("sid", "")
        if list_id.isdigit():
            series = space[3] == "seriesdetail" or query.get("type") == "series"
            return ("series" if series else "season"), list_id, space[1]
    player = re.fullmatch(r"/(?:list|medialist/play)/(\d+)", path)
    if player:
        if query.get("business") == "collection" and query.get("business_id", "").isdigit():
            return "favorite", query["business_id"], ""
        list_id = query.get("sid") or query.get("business_id") or ""
        if list_id.isdigit():
            season = query.get("business") == "space_collection" or query.get("type") == "season"
            return ("season" if season else "series"), list_id, player[1]
    return None


def _list_page(kind, list_id, mid, page_number, headers, jar):
    if kind == "favorite":
        data = _api("/x/v3/fav/resource/list",
                    {"media_id": list_id, "pn": page_number, "ps": PAGE_SIZE}, headers, jar)
        entries = data.get("medias") or []
        info = data.get("info") or {}
        more = data.get("has_more")
        if more is None:
            more = (page_number * PAGE_SIZE < _number(info["media_count"])
                    if "media_count" in info else len(entries) == PAGE_SIZE)
        return entries, info.get("title"), more
    if kind == "series":
        data = _api("/x/series/archives",
                    {"mid": mid, "series_id": list_id, "pn": page_number, "ps": PAGE_SIZE}, headers, jar)
    else:
        data = _api("/x/polymer/web-space/seasons_archives_list", {
            "mid": mid, "season_id": list_id, "page_num": page_number, "page_size": PAGE_SIZE,
        }, headers, jar)
    entries = data.get("archives") or []
    paging = data.get("page") or {}
    page_size = _number(paging.get("page_size") or paging.get("size")) or PAGE_SIZE
    more = (page_number * page_size < _number(paging["total"])
            if "total" in paging else len(entries) == page_size)
    return entries, (data.get("meta") or {}).get("name"), more


def _listing(url, ref, trace):
    kind, list_id, mid = ref
    headers = media_headers(url)
    _ensure_guest_cookies(trace)
    label = {"favorite": "收藏夹", "season": "合集", "series": "视频列表"}[kind]
    group = f"{label} {list_id}"
    if kind == "series":
        try:
            meta = _api("/x/series/series", {"series_id": list_id}, headers, trace.jar)
            group = (meta.get("meta") or {}).get("name") or group
            trace.record("视频列表元数据", "OK，已读取")
        except Exception as exc:
            trace.record("视频列表元数据", exc)
            if isinstance(exc, _AccessLimited):
                return [], [trace.issue(url, str(exc))]
    seen = set()
    items, errors = [], []
    for page_number in range(1, MAX_LIST_PAGES + 1):
        try:
            entries, title, more = _list_page(kind, list_id, mid, page_number, headers, trace.jar)
            trace.record(f"{label}第 {page_number} 页", f"OK，读取 {len(entries)} 个条目")
        except Exception as exc:
            trace.record(f"{label}第 {page_number} 页", exc)
            errors.append(trace.issue(url, f"{label}第 {page_number} 页读取失败"))
            break
        group = title or group
        for entry in entries:
            if not isinstance(entry, dict) or (kind == "favorite" and entry.get("type", 2) != 2):
                continue
            aid = entry.get("aid") or entry.get("id")
            video_id = entry.get("bvid") or entry.get("bv_id") or (f"av{aid}" if aid else "")
            if not VIDEO_ID.fullmatch(video_id) or video_id in seen:
                continue
            seen.add(video_id)
            entry_url = f"{HOME}/video/{video_id}/"
            attempt = trace.branch()
            attempt.record("视频条目", video_id)
            try:
                new_items, issues = _video(video_id, attempt, group)
            except _AccessLimited as exc:
                errors.append(exc.issue or attempt.issue(entry_url, str(exc)))
                return items, errors
            except Exception as exc:
                attempt.record("视频条目解析", exc)
                errors.append(attempt.issue(entry_url, "视频条目解析失败"))
                continue
            items.extend(new_items)
            errors.extend(issues)
        if not more or not entries:
            break
        if page_number == MAX_LIST_PAGES:
            errors.append(trace.issue(url, f"本次仅解析{label}前 {MAX_LIST_PAGES} 页"))
    if not items and not errors:
        errors.append(trace.issue(url, f"{label}中没有可解析的公开视频"))
    return items, errors


def _media_ref(url):
    parsed = urlsplit(str(url))
    host = parsed.hostname or ""
    if host != "bilibili.com" and not host.endswith(".bilibili.com"):
        return None
    query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
    path = re.sub(r"^/[a-z]{2}(?:-[a-z0-9]{2,8})*(?=/)", "", parsed.path, flags=re.I)
    ref = _list_ref(path, query)
    if ref:
        return "list", ref
    video = re.fullmatch(r"/video/([^/]+)/?", path)
    if video and VIDEO_ID.fullmatch(video[1]):
        return "video", video[1]
    bvid = query.get("bvid", "")
    if bvid.startswith("BV1") and VIDEO_ID.fullmatch(bvid):
        return "video", bvid
    aid = query.get("aid", "").removeprefix("av")
    if re.fullmatch(r"[1-9][0-9]*", aid):
        return "video", "av" + aid
    return None


def _is_media_url(url):
    return _media_ref(url) is not None


@page_session()
def parse(url: str, cookie: str = "") -> tuple[list[dict], list[dict]]:
    trace = _Trace(url, cookie)
    try:
        if VIDEO_ID.fullmatch(url):
            return _video(url, trace)
        if urlsplit(url).hostname in ("b23.tv", "www.b23.tv", "bili2233.cn", "www.bili2233.cn"):
            try:
                url = resolve_url(url, headers=media_headers(HOME + "/"), stop_at=_is_media_url)
            except Exception as exc:
                trace.record("短链接跳转", exc)
                return [], [trace.issue(url, "B站短链接跳转失败")]
            trace.record("短链接跳转", "OK，已取得目标地址")
        media = _media_ref(url)
        if not media:
            raise ValueError("无法识别 B站视频、合集或公开收藏夹链接")
        kind, ref = media
        if kind == "list":
            return _listing(url, ref, trace)
        return _video(ref, trace)
    except _AccessLimited as exc:
        return [], [exc.issue or trace.issue(url, str(exc))]
    except Exception as exc:
        trace.record("B站链接解析", exc)
        return [], [trace.issue(url, str(exc) or "B站链接解析失败")]
