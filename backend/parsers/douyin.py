"""Extract the soundtrack of a Douyin post from its public player data."""

import re
from urllib.parse import parse_qs, urlsplit

from backend.core.parse_diagnostics import diagnostic_detail

from .common import (
    error, fetch_page, media_headers, page_states, platform_of, stream_headers,
    track, ytdlp_parse,
)


_RISK_MESSAGE = "触发抖音风控，请在设置中填入浏览器 Cookie 后重试"
_RISK = re.compile(
    r"验证码|安全验证|滑块验证|访问过于频繁|captcha|verifycenter|__ac_signature"
    r"|fresh cookies|cookies? (?:are )?(?:needed|required)|HTTP Error (?:401|403|429)",
    re.I,
)
_POST_PATH = re.compile(r"^/(?:share/)?(video|note|slides)/(\d+)(?:/|$)")
_WATERMARK = re.compile(r"/playwm(?:/|$)|[?&](?:watermark|wm)=(?:1|true)(?:&|$)", re.I)
_URL_KEYS = (
    "url_list", "urlList", "UrlList", "main_url", "mainUrl", "backup_url",
    "backupUrl", "fallback_url", "fallbackUrl", "play_addr", "playAddr", "PlayAddr",
    "play_url", "playUrl", "src", "url",
)


def _address(*values):
    """Read only media address fields, skipping invalid or watermarked mirrors."""
    for value in values:
        if isinstance(value, str):
            address = value.strip()
            if address.startswith("//"):
                address = "https:" + address
            try:
                parts = urlsplit(address)
                if (parts.scheme in ("http", "https") and parts.hostname
                        and parts.username is None and not _WATERMARK.search(address)):
                    return address
            except ValueError:
                continue
        elif isinstance(value, dict):
            address = _address(*(value.get(key) for key in _URL_KEYS if key in value))
            if address:
                return address
        elif isinstance(value, list):
            address = _address(*value)
            if address:
                return address
    return ""


def _number(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _audio(video):
    candidates = []
    for entry in video.get("bit_rate_audio") or video.get("bitRateAudio") or ():
        if not isinstance(entry, dict):
            continue
        meta = entry.get("audio_meta") or entry.get("audioMeta") or entry
        if isinstance(meta, dict) and (url := _address(meta)):
            candidates.append((_number(meta.get("bitrate")), url))
    if candidates:
        return max(candidates, key=lambda pair: pair[0])[1]
    return _address(video.get("play_addr_audio"), video.get("playAddrAudio"),
                    video.get("audio_play_addr"), video.get("audioPlayAddr"), video.get("audio"))


def _post(url):
    parts = urlsplit(url)
    match = _POST_PATH.match(parts.path)
    if match:
        return match.groups()
    for key in ("modal_id", "aweme_id", "item_id"):
        values = parse_qs(parts.query).get(key, [])
        if values and re.fullmatch(r"[0-9]+", values[0]):
            return "video", values[0]
    return "", ""


def _matching_details(states, post_id):
    # Some player pages also embed recommended posts. Match the requested ID.
    pending = list(states)
    while pending:
        obj = pending.pop()
        if isinstance(obj, dict):
            candidate = obj.get("aweme_id") or obj.get("awemeId") or obj.get("id")
            if str(candidate) == post_id and any(k in obj for k in ("video", "music", "images")):
                yield obj
            pending.extend(v for v in obj.values() if isinstance(v, (dict, list)))
        elif isinstance(obj, list):
            pending.extend(obj)


def _item(detail, kind, post_id, cookie):
    video = detail.get("video") or {}
    music = detail.get("music") or {}
    images = detail.get("images") or []
    is_note = kind in ("note", "slides") or bool(images)
    stream = _audio(video)
    if not stream:
        # Music metadata on a video often identifies a backing song without the
        # creator's narration. Use a muxed playback URL for the complete mix.
        stream = _address(video.get("play_addr"), video.get("playAddr"), video.get("play_addr_h264"),
                          video.get("bit_rate"), video.get("bitRate"), video.get("bitrateInfo"))
    duration = _number(video.get("duration") or detail.get("duration")) / 1000
    if not stream and is_note:
        stream = _address(music.get("play_url"), music.get("playUrl"))
        duration = _number(music.get("duration")) or duration
    if not stream:
        return None
    canonical = "https://www.douyin.com/{}/{}".format("note" if is_note else "video", post_id)
    author = detail.get("author") or detail.get("authorInfo") or {}
    cover = _address(video.get("cover"), video.get("origin_cover"), video.get("originCover"),
                     images[0] if images else None, music.get("cover_medium"))
    title = detail.get("desc") or detail.get("title") or f"抖音作品 {post_id}"
    nickname = author.get("nickname") if isinstance(author, dict) else author
    return track(
        id=f"douyin-{post_id}", platform="douyin", title=title, author=nickname,
        url=canonical, stream_url=stream, duration=duration, cover_url=cover,
        headers=stream_headers(stream, canonical, cookie),
    )


def parse(url: str, cookie: str = "") -> tuple[list[dict], list[dict]]:
    steps = []

    def failure(message, step):
        return [], [error(url, "douyin", message, diagnostic_detail(url, "douyin", cookie, [*steps, step]))]

    if platform_of(url) != "douyin":
        return failure("请输入抖音作品或分享短链接", "[链接校验] 域名不受支持")
    kind, post_id = _post(url)
    if not post_id and urlsplit(url).hostname != "v.douyin.com":
        return failure("未在链接中找到抖音作品编号", "[链接校验] 缺少作品编号")

    stage = "作品网页"
    try:
        final_url, source = fetch_page(url, headers=media_headers("https://www.douyin.com/", cookie))
        steps.append("[作品网页] 已读取")
        stage = "页面播放器"
        if platform_of(final_url) != "douyin":
            return failure("分享链接跳转到了其他站点", "[链接跳转] 目标不在抖音域内")
        final_kind, final_id = _post(final_url)
        if not post_id:
            kind, post_id = final_kind, final_id
        if post_id:
            for detail in _matching_details(page_states(source), post_id):
                item = _item(detail, kind, post_id, cookie)
                if item:
                    return [item], []
        # A normal share page can preload captcha.js before rendering any post.
        visible = re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", "", source, flags=re.I | re.S)
        visible = re.sub(r"<[^>]*>", " ", visible)
        if "__ac_signature" in source or _RISK.search(visible) or _RISK.search(urlsplit(final_url).path):
            return failure(_RISK_MESSAGE, "[页面播放器] 返回了访问验证页")
        steps.append("[页面播放器] 没有找到匹配作品的可播放音轨")
    except Exception as exc:
        steps.append(f"[{stage}] {type(exc).__name__} {exc}".rstrip())
        if getattr(exc, "code", None) in (401, 403, 429) or _RISK.search(str(exc)):
            return failure(_RISK_MESSAGE, "[访问验证] 平台限制访问")

    # yt-dlp's Douyin extractor accepts /video/{id} for its detail API.
    fallback = f"https://www.douyin.com/video/{post_id}" if post_id else url
    try:
        items, errors = ytdlp_parse(fallback, "douyin", cookie)
        if items:
            for item in items:
                if _WATERMARK.search(item.get("stream_url", "")):
                    continue
                if kind in ("note", "slides") and post_id:
                    item["url"] = f"https://www.douyin.com/note/{post_id}"
                for problem in errors:
                    problem["detail"] = diagnostic_detail(url, "douyin", cookie,
                        [*steps, "[yt-dlp 兜底] " + problem["message"]])
                return [item], errors
            return failure("此作品未提供可用的无水印播放流", "[yt-dlp 兜底] 返回的播放流均带水印")
        message = "；".join(str(e.get("message") or "") for e in errors)
    except Exception as exc:
        message = f"{type(exc).__name__} {exc}".rstrip()
    summary = _RISK_MESSAGE if _RISK.search(message) else "未找到此抖音作品的可播放音视频"
    return failure(summary, "[yt-dlp 兜底] " + (message or "没有返回可播放的条目"))
