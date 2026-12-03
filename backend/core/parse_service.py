"""Adapt the optional platform parsers to the local HTTP contract."""

import asyncio
from importlib import import_module
from inspect import isawaitable, iscoroutinefunction

from pydantic import BaseModel, Field

from .parse_diagnostics import diagnostic_detail, redact


class Chapter(BaseModel):
    title: str
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(ge=0, allow_inf_nan=False)


class TrackItem(BaseModel):
    id: str = Field(min_length=1)
    platform: str
    title: str
    author: str = ""
    cover_url: str = ""
    duration: float = Field(default=0, ge=0, allow_inf_nan=False)
    url: str
    stream_url: str = Field(min_length=1)
    stream_backups: list[str] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    group_title: str = ""
    chapters: list[Chapter] = Field(default_factory=list)


async def _call(function, *args):
    if iscoroutinefunction(function):
        return await function(*args)
    result = await asyncio.to_thread(function, *args)
    return await result if isawaitable(result) else result


async def parse_text(text, cookies, cache, slots):
    def issue(url, platform, message, step, detail=""):
        cookie = cookies.get(platform, "")
        detail = detail or diagnostic_detail(url, platform, cookie, [step])
        return {"url": redact(url, cookie), "platform": platform,
                "message": redact(message, cookie), "detail": redact(detail, cookie)}

    def failure(message, step):
        return {"items": [], "errors": [issue("", "", message, step)]}

    try:
        parser = await asyncio.to_thread(import_module, "backend.parsers")
        extract, parse = parser.extract_urls, parser.parse_any
    except (ImportError, AttributeError):
        return failure("解析组件尚未就绪，请在 backend/parsers 安装完成后重试。", "[加载解析组件] 失败")

    try:
        urls = list(dict.fromkeys(await _call(extract, text)))
    except Exception as exc:
        return failure("无法读取分享内容。", f"[提取链接] {type(exc).__name__}：{exc}")
    if not urls:
        return failure("未识别到支持的分享链接或 BV 号。", "[提取链接] 没有匹配的分享链接或 BV 号")

    async def parse_one(url):
        items, errors = [], []
        platform = parser.platform_of(url) if hasattr(parser, "platform_of") else ""
        try:
            async with slots:
                result = await _call(parse, url, cookies)
            if isinstance(result, tuple):
                tracks, issues = result
            elif isinstance(result, dict) and ("items" in result or "errors" in result):
                tracks, issues = result.get("items", []), result.get("errors", [])
            elif isinstance(result, dict):
                tracks, issues = [result], []
            else:
                tracks, issues = result, []
            for problem in issues:
                message = problem["message"]
                errors.append(issue(problem.get("url") or url, problem.get("platform") or platform, message,
                                    f"[平台解析] {message}", problem.get("detail")))
            for data in tracks:
                try:
                    item = TrackItem(**data)
                    items.append(item.dict(exclude=None if item.stream_backups else {"stream_backups"}))
                except (ValueError, TypeError):
                    errors.append(issue(url, platform, "解析组件返回的音轨字段无效。", "[校验音轨] 字段无效"))
            if not items and not errors:
                errors.append(issue(url, platform, "没有找到可播放的音轨。", "[校验音轨] 平台返回 0 条音轨"))
        except Exception as exc:
            errors.append(issue(url, platform, "平台解析失败，请展开详情查看原因。", f"[平台解析] {type(exc).__name__}：{exc}"))
        return items, errors

    items, errors = [], []
    for tracks, issues in await asyncio.gather(*(parse_one(url) for url in urls)):
        items.extend(tracks)
        errors.extend(issues)
    cache.update((item["id"], item) for item in items)
    return {"items": items, "errors": errors}
