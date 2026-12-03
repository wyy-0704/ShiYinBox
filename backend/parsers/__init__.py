"""Public parser API used by the application."""

import re
from urllib.parse import parse_qs, urlsplit, urlunsplit

from backend.core.parse_diagnostics import diagnostic_detail, redact

from . import bilibili, douyin, xiaohongshu
from .common import error, platform_of

__all__ = ["extract_urls", "parse_any"]

_BV = r"BV1[0-9A-Za-z]{9}"
_DOMAIN = (r"(?:[a-z0-9-]+\.)*(?:bilibili\.com|b23\.tv|bili2233\.cn|douyin\.com|iesdouyin\.com|"
           r"xiaohongshu\.com|xhslink\.com|xhs\.cn|rednote\.com)")
# Limit the URL token to URI characters so that trailing Chinese share copy
# (even without whitespace) does not become part of a signed URL.
_TOKEN = re.compile(
    rf"https?://[A-Za-z0-9%._~:/?#@!$&*+=-]+"
    rf"|(?<![A-Za-z0-9_./@-]){_DOMAIN}/[A-Za-z0-9%._~:/?#@!$&*+=-]*"
    rf"|(?<![A-Za-z0-9_./@-]){_BV}(?![A-Za-z0-9_])",
    re.I | re.ASCII,
)


def _normalize(token):
    if re.fullmatch(_BV, token, re.I):
        return "https://www.bilibili.com/video/BV" + token[2:]
    if "://" not in token:
        token = "https://" + token
    token = token.rstrip(".!;?")
    if not platform_of(token):
        return ""
    parts = urlsplit(token)
    if not parts.path.strip("/") and not parts.query:
        return ""
    return urlunsplit(("https", parts.hostname.lower(), parts.path, parts.query, ""))


def _identity(url):
    parts = urlsplit(url)
    platform = platform_of(url)
    if platform == "bilibili":
        video = re.fullmatch(rf"(?:/[a-z]{{2}}(?:-[A-Za-z0-9]+)*)?/video/({_BV})/?", parts.path, re.I)
        if video:
            # Bilibili parsing expands all parts even for links to a specific P.
            return platform, video[1]
    if platform == "douyin":
        video = re.fullmatch(r"/(?:share/)?(?:video|note|slides)/(\d+)/?", parts.path)
        if video:
            return platform, video[1]
    if platform == "xiaohongshu":
        note = re.fullmatch(r"/(?:explore|discovery/item)/([a-zA-Z0-9]+)/?", parts.path)
        if note:
            return platform, note[1]
    return parts.hostname, parts.path.rstrip("/"), parts.query


def extract_urls(raw_text: str) -> list[str]:
    """Extract supported links in first-seen order, retaining signed note URLs."""
    if not isinstance(raw_text, str):
        return []
    found = {}
    # Decode an HTML-escaped query separator without rewriting valid query
    # keys such as &copy_link as partial HTML character entities.
    raw_text = re.sub(r"&(?:amp|#0*38|#x0*26);", "&", raw_text, flags=re.I)
    for match in _TOKEN.finditer(raw_text):
        url = _normalize(match[0])
        if not url:
            continue
        key = _identity(url)
        if key not in found:
            found[key] = url
        elif platform_of(url) == "xiaohongshu":
            existing = parse_qs(urlsplit(found[key]).query)
            if "xsec_token" not in existing and "xsec_token" in parse_qs(urlsplit(url).query):
                found[key] = url
    return list(found.values())


def parse_any(url: str, cookies: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Parse one link, returning successes and per-source errors independently."""
    links = extract_urls(url)
    if len(links) != 1:
        message = "请传入单条分享链接" if links else "未识别到支持的平台链接或 BV 号"
        return [], [error("", "", message, diagnostic_detail("", "", "", [f"[提取链接] {message}"]))]
    source = links[0]
    platform = platform_of(source)
    cookie = (cookies or {}).get(platform, "") if isinstance(cookies, dict) else ""
    if isinstance(cookie, dict):
        cookie = "; ".join(f"{k}={v}" for k, v in cookie.items())
    if not isinstance(cookie, str) or "\n" in cookie or "\r" in cookie:
        return [], [error(source, platform, "Cookie 格式无效，请使用单行浏览器 Cookie",
                          diagnostic_detail(source, platform, cookie, ["[读取配置] Cookie 格式无效"]))]
    try:
        module = {"bilibili": bilibili, "douyin": douyin, "xiaohongshu": xiaohongshu}[platform]
        return module.parse(source, cookie)
    except Exception as exc:
        message = "解析失败：" + redact(exc, cookie)
        return [], [error(source, platform, message, diagnostic_detail(source, platform, cookie,
                          [f"[平台解析] {type(exc).__name__}：{message}"]))]
