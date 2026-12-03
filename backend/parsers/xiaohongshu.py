"""Parse audio and video from public Xiaohongshu note pages."""

import math
import re
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from backend.core.parse_diagnostics import diagnostic_detail

from .common import error, fetch_page, media_headers, page_states, stream_headers, track, ytdlp_parse


PLATFORM = "xiaohongshu"
HOME = "https://www.xiaohongshu.com/"
RISK_MESSAGE = "触发小红书风控，请在设置中填入浏览器 Cookie 后重试"
NOTE_PATH = re.compile(r"/(?:explore|discovery/item)/([a-zA-Z0-9]+)/*$")
RISK_MARKERS = (
    "验证码", "安全验证", "访问受限", "访问频繁", "访问过于频繁", "请先登录", "登录后查看",
    "captcha", "/website-login", "/login", "verifycenter", "/verify",
    "http error 403", "http error 429", "http error 461", "http error 471",
)


class _PageMeta(HTMLParser):
    """Read Open Graph values and the page title without interpreting scripts."""

    def __init__(self):
        super().__init__()
        self.values = {}
        self.title = ""
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            attrs = dict(attrs)
            key = attrs.get("property") or attrs.get("name")
            if key and attrs.get("content"):
                self.values.setdefault(key.lower(), attrs["content"].strip())

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return result if math.isfinite(result) and result > 0 else 0.0


def _url(*values):
    for value in values:
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("//"):
                value = "https:" + value
            if value.startswith(("http://", "https://")) and urlsplit(value).hostname:
                return value
        elif isinstance(value, list):
            candidate = _url(*value)
            if candidate:
                return candidate
    return ""


def _note_for_id(states, note_id):
    for state in states:
        branch = _mapping(state.get("note"))
        entry = _mapping(_mapping(branch.get("noteDetailMap")).get(note_id))
        note = _mapping(entry.get("note"))
        if note:
            return note
        # The mobile share page uses noteData.data.noteData instead of a map.
        data = _mapping(_mapping(state.get("noteData")).get("data"))
        note = _mapping(data.get("noteData"))
        if note and str(note.get("noteId") or note.get("id") or note_id) == note_id:
            return note
    return {}


def _select_stream(note):
    video = _mapping(note.get("video"))
    media = _mapping(video.get("media"))
    groups = dict(_mapping(media.get("stream")))
    if "audio" not in groups:
        groups["audio"] = media.get("audio") or note.get("audio")

    streams = []
    for group, formats in groups.items():
        if not isinstance(formats, list):
            formats = [formats]
        for entry in formats:
            fmt = _mapping(entry)
            address = _url(fmt.get("masterUrl"), fmt.get("url"), fmt.get("backupUrls"))
            if not address:
                continue
            audio_only = (
                group.lower() in {"audio", "aac", "mp3", "m4a", "opus", "flac"}
                or str(fmt.get("videoCodec", "")).lower() == "none"
                or urlsplit(address).path.lower().endswith((".m4a", ".mp3", ".aac", ".opus", ".flac"))
            )
            if str(fmt.get("audioCodec", "")).lower() == "none":
                continue
            bitrate = _number(fmt.get("avgBitrate") or fmt.get("videoBitrate"))
            audio_bitrate = _number(fmt.get("audioBitrate")) or (bitrate if audio_only else 0)
            streams.append(((audio_only, audio_bitrate, bitrate), address, _number(fmt.get("duration")) / 1000))

    if streams:
        _, address, duration = max(streams, key=lambda item: item[0])
        if not duration:
            duration = next((seconds for _, _, seconds in streams if seconds), 0.0)
        return address, duration
    return "", 0.0


def _cover(note, meta):
    for image in note.get("imageList") or []:
        image = _mapping(image)
        variants = [_mapping(variant).get("url") for variant in image.get("infoList") or []]
        cover = _url(image.get("urlDefault"), image.get("urlPre"), image.get("url"), variants)
        if cover:
            return cover
    return _url(meta.get("og:image"))


def _from_page(url, note_id, html, cookie):
    note = _note_for_id(page_states(html), note_id)
    page = _PageMeta()
    page.feed(html)
    meta = page.values
    stream, duration = _select_stream(note)
    if not stream:
        stream = _url(meta.get("og:audio:secure_url"), meta.get("og:audio"), meta.get("og:audio:url"),
                      meta.get("og:video:secure_url"), meta.get("og:video:url"), meta.get("og:video"))
    if not stream:
        # Match visible verification pages, not a dormant captcha widget in JS.
        visible = re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", "", html, flags=re.I | re.S)
        if not note and _restricted(re.sub(r"<[^>]*>", " ", visible)):
            raise ValueError(RISK_MESSAGE)
        if note.get("type") == "normal":
            raise ValueError("这是一篇图文笔记，未找到可播放的音视频")
        raise ValueError("小红书笔记中未找到可播放的音视频")
    user = _mapping(note.get("user"))
    description = str(note.get("desc") or "").strip().splitlines()
    title = note.get("title") or meta.get("og:title") or (description and description[0]) or page.title
    return track(
        id=f"xiaohongshu-{note_id}", platform=PLATFORM, title=title or f"小红书笔记 {note_id}",
        author=user.get("nickname") or user.get("nickName") or meta.get("author", ""),
        cover_url=_cover(note, meta), duration=duration or _number(meta.get("og:video:duration")),
        url=url, stream_url=stream, headers=stream_headers(stream, url, cookie),
    )


def _restricted(message):
    return any(marker in message.lower() for marker in RISK_MARKERS)


def _host_is(url, domain):
    host = (urlsplit(url).hostname or "").lower()
    return host == domain or host.endswith("." + domain)


def parse(url: str, cookie: str = "") -> tuple[list[dict], list[dict]]:
    target = url
    steps = []

    def failure(message, step):
        return [], [error(url, PLATFORM, message, diagnostic_detail(url, PLATFORM, cookie, [*steps, step]))]

    stage = "链接校验"
    try:
        short = _host_is(url, "xhslink.com") or _host_is(url, "xhs.cn")
        note_site = _host_is(url, "xiaohongshu.com") or _host_is(url, "rednote.com")
        if not (short or note_site) or urlsplit(url).scheme not in ("https", "http"):
            return failure("小红书链接未指向有效的笔记页面", "[链接校验] 域名或协议无效")
        if note_site and not NOTE_PATH.fullmatch(urlsplit(url).path):
            return failure("请提供小红书笔记分享链接", "[链接校验] 缺少笔记编号")
        stage = "笔记网页"
        final_url, html = fetch_page(url, headers=media_headers(HOME, cookie))
        steps.append("[笔记网页] 已读取")
        stage = "页面播放器"
        if _restricted(urlsplit(final_url).path):
            raise ValueError(RISK_MESSAGE)
        match = NOTE_PATH.fullmatch(urlsplit(final_url).path)
        if not match or not (_host_is(final_url, "xiaohongshu.com") or _host_is(final_url, "rednote.com")):
            raise ValueError("小红书分享链接未跳转到笔记")
        target = final_url
        return [_from_page(target, match[1], html, cookie)], []
    except Exception as exc:
        steps.append(f"[{stage}] {type(exc).__name__} {exc}".rstrip())
        if isinstance(exc, HTTPError):
            problem = f"HTTP Error {exc.code}"
        elif isinstance(exc, (URLError, TimeoutError, ConnectionError)):
            problem = "连接小红书失败，请检查网络后重试"
        else:
            problem = str(exc)

    try:
        items, errors = ytdlp_parse(target, PLATFORM, cookie)
        if items:
            for issue in errors:
                issue["detail"] = diagnostic_detail(url, PLATFORM, cookie,
                    [*steps, "[yt-dlp 兜底] " + issue["message"]])
            return items, errors
        details = " ".join(str(e.get("message", "")) for e in errors)
    except Exception as exc:
        details = f"{type(exc).__name__} {exc}".rstrip()
    if RISK_MESSAGE in problem or _restricted(f"{problem} {details}"):
        problem = RISK_MESSAGE
    elif problem.startswith("HTTP Error 404"):
        problem = "小红书笔记不存在或已删除"
    elif "图文笔记" not in problem and "未找到" not in problem and "检查网络" not in problem:
        problem = "小红书笔记读取失败，请确认分享链接有效后重试"
    return failure(problem, "[yt-dlp 兜底] " + (details or "没有返回可播放的条目"))
