"""Format shareable parser diagnostics without copying request credentials."""

import re
from urllib.parse import quote, unquote


_HIDDEN = "[已隐藏]"
# Libraries may format headers as dictionaries or as (bytes, bytes) pairs.
_QUOTED_VALUE = r"""(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*')"""
_COOKIE_HEADER = re.compile(
    r"""(?im)(?P<prefix>b?["'](?:set-cookie|cookie)["']\s*[:,：=]\s*b?)"""
    rf"(?P<quoted>{_QUOTED_VALUE})"
    r"""|(?<![\w-])["']?(?:set-cookie|cookie)["']?[ \t]*[:：=][ \t]*(?P<line>[^\r\n]*)"""
)
_COOKIE_NAMES = (
    "buvid3", "buvid4", "buvid_fp", "SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5",
    "CURRENT_FNVAL", "sid_tt", "sessionid", "sessionid_ss", "web_session", "a1",
)
# A common preference cookie can happen to equal a status code or locale.
# Only exempt these values where the surrounding syntax identifies their role.
_PUBLIC_SYNTAX = re.compile(
    r"(?im)^\[\d+\.\s+|\bHTTP(?:/\d(?:\.\d)?)?\s+(?:Error\s+)?[1-5]\d{2}\b"
    r"|\bhttps?://(?:www\.)?bilibili\.com/[a-z]{2}(?:-[a-z]{4})?(?:-[a-z]{2}|-\d{3})?(?=/)"
)


def redact(text, *cookies):
    def clean_header(match):
        if match["quoted"]:
            quote_char = match["quoted"][0]
            return match["prefix"] + quote_char + _HIDDEN + quote_char
        if match["line"].strip() in {"已配置", "未配置", "未配置(匿名游客票据)", "未配置（匿名游客票据）"}:
            return match[0]
        return "Cookie: " + _HIDDEN

    result = _COOKIE_HEADER.sub(clean_header, str(text))
    names = set(_COOKIE_NAMES)
    secrets = set()
    for cookie in cookies:
        if not isinstance(cookie, str):
            continue
        for part in cookie.split(";"):
            key, sep, value = part.strip().partition("=")
            value = value.strip().strip('"')
            if sep and key and value:
                names.add(key)
                secrets.update((value, unquote(value), quote(value, safe="")))
    # Also cover cookie pairs echoed by a library outside a Cookie header.
    keys = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    result = re.sub(rf"""(?i)(?<![\w-])(?:{keys})["']?\s*[:=]\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s;&,}}]+)""",
                    _HIDDEN, result)
    if not secrets:
        return result

    patterns = []
    for value in sorted(filter(None, secrets), key=len, reverse=True):
        # URI escape digits are case-insensitive. The actual credential is not.
        pattern = re.sub(r"%[0-9a-fA-F]{2}", lambda m: "(?i:" + m[0] + ")", re.escape(value))
        if len(value) <= 3:
            pattern = rf"(?<!\w){pattern}(?!\w)"
        patterns.append(pattern)
    public_spans = [m.span() for m in _PUBLIC_SYNTAX.finditer(result)]

    def hide_value(match):
        if any(start <= match.start() and match.end() <= end for start, end in public_spans):
            return match[0]
        return _HIDDEN

    return re.sub("|".join(patterns), hide_value, result)


def diagnostic_detail(url, platform, cookie, steps):
    status = "已配置" if cookie else "未配置"
    return "\n".join([
        "[链接] " + (redact(url, cookie) if url else "未识别"),
        f"[平台] {platform or '未识别'} | Cookie: {status}",
        *(redact(step, cookie) for step in steps),
    ])
