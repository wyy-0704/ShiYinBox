"""Offline regression tests for the parser API. Run with unittest discovery."""

import json
import sys
import unittest
from email.message import Message
from http.cookiejar import CookieJar
from types import SimpleNamespace
from unittest.mock import ANY, Mock, patch
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request

from backend.parsers import bilibili, common, douyin, extract_urls, parse_any, xiaohongshu


BV = "BV1xx411c7DL"
B_PAGE = f"https://www.bilibili.com/video/{BV}"
DY_PAGE = "https://www.douyin.com/video/12345"
XHS_PAGE = "https://www.xiaohongshu.com/explore/abc123?xsec_token=s%2Bt&xsec_source=share"
FIELDS = {"id", "platform", "title", "author", "cover_url", "duration", "url",
          "stream_url", "headers", "group_title", "chapters"}
SPI_REPLY = {"code": 0, "data": {"b_3": "test-guest-three", "b_4": "test-guest-four+/="}}
GUEST = "buvid3=test-guest-three; buvid4=test-guest-four+/=; CURRENT_FNVAL=4048"


def router_html(*details):
    state = {"loaderData": {"video_(id)/page": {"videoInfoRes": {"item_list": details}}}}
    return "<script>window._ROUTER_DATA = " + json.dumps(state) + ";</script>"


class ParserTests(unittest.TestCase):
    def setUp(self):
        cache = patch.object(bilibili, "_GUEST_COOKIE_CACHE", {})
        cache.start()
        self.addCleanup(cache.stop)

    def assert_contract(self, item):
        self.assertEqual(set(item) - {"stream_backups"}, FIELDS)
        if "stream_backups" in item:
            self.assertIsInstance(item["stream_backups"], list)
            self.assertTrue(item["stream_backups"])
            self.assertTrue(all(isinstance(url, str) for url in item["stream_backups"]))
        for field in FIELDS - {"duration", "headers", "chapters"}:
            self.assertIsInstance(item[field], str, field)
        self.assertIsInstance(item["duration"], float)
        self.assertIsInstance(item["chapters"], list)
        self.assertTrue({"Referer", "User-Agent", "Cookie"} <= set(item["headers"]))
        self.assertTrue(item["headers"]["User-Agent"])
        self.assertTrue(item["headers"]["Referer"].startswith("https://"))
        for chapter in item["chapters"]:
            self.assertEqual(set(chapter), {"title", "start", "end"})
            self.assertIsInstance(chapter["start"], float)
            self.assertIsInstance(chapter["end"], float)
            self.assertLess(chapter["start"], chapter["end"])

    def test_chinese_mixed_share_order_and_dedup(self):
        raw = (f"3.14 复制打开抖音，看看【现场】v.douyin.com/a1B2/，然后 "
               f"小红书（xhslink.com/o/abcd）。B 站：{BV}；{B_PAGE}/?p=2 "
               f"还有 b23.tv/Ab9。重复 https://v.douyin.com/a1B2/ 点击查看！")
        self.assertEqual(extract_urls(raw), ["https://v.douyin.com/a1B2/",
                         "https://xhslink.com/o/abcd", B_PAGE, "https://b23.tv/Ab9"])

    def test_signed_note_keeps_token_and_order(self):
        raw = ("https://www.xiaohongshu.com/discovery/item/abc123 中文 "
               f"{DY_PAGE} {XHS_PAGE.replace('&', '&amp;')}复制本条信息")
        self.assertEqual(extract_urls(raw), [XHS_PAGE, DY_PAGE])

    def test_invalid_links_are_not_dispatched(self):
        text = (f"https://example.org/{BV} https://notb23.tv/a "
                "https://b23.tv.evil.example/a https://b23.tv@another.example/a BV12")
        self.assertEqual(extract_urls(text), [])
        self.assertEqual(extract_urls(""), [])
        items, errors = parse_any(text)
        self.assertEqual(items, [])
        self.assertIn("未识别", errors[0]["message"])

    def test_adjacent_links_and_query_entity_names(self):
        short = "https://xhslink.com/o/abc?token=1&copy_link=2"
        self.assertEqual(extract_urls(f"{short};{DY_PAGE}"), [short, DY_PAGE])

    def test_cookie_selection_and_unhandled_platform_error(self):
        with patch.object(douyin, "parse", side_effect=ValueError("读取失败")) as call:
            items, errors = parse_any(DY_PAGE, {"bilibili": "unused=1", "douyin": "sid=2"})
        call.assert_called_once_with(DY_PAGE, "sid=2")
        self.assertEqual(items, [])
        self.assertEqual(errors[0]["platform"], "douyin")
        self.assertIn("读取失败", errors[0]["message"])

    def test_chapters_seconds_bounds_and_duplicate_starts(self):
        desc = ("简介并非歌名 02:20\n[1:00:00] 安可\n00：00 开场<br>03:21 - 第二首\n"
                "03:21 重复条目\n03:99 无效秒\n01:30:00 超出时长")
        self.assertEqual(bilibili.parse_chapters(desc, 3700), [
            {"title": "开场", "start": 0.0, "end": 201.0},
            {"title": "第二首", "start": 201.0, "end": 3600.0},
            {"title": "安可", "start": 3600.0, "end": 3700.0},
        ])
        self.assertEqual(bilibili.parse_chapters("普通介绍", 10), [])

    def test_bilibili_shortlink_multipart_flac_and_durl(self):
        def api(url, *, headers, params, cookie_jar):
            if url.endswith("/spi"):
                return SPI_REPLY
            request = Request(url)
            cookie_jar.add_cookie_header(request)
            self.assertEqual(request.get_header("Cookie"), "SESSDATA=test; " + GUEST)
            if url.endswith("/view"):
                self.assertEqual(params["bvid"], BV)
                data = {"bvid": BV, "title": "演出", "owner": {"name": "录音者"},
                        "pic": "//i0.hdslb.com/cover.jpg", "desc": "00:00 开场\n00:10 曲一",
                        "pages": [{"cid": 11, "page": 1, "part": "上半场", "duration": 60},
                                  {"cid": 22, "page": 2, "part": "下半场", "duration": 40}]}
            elif params["cid"] == 11:
                data = {"dash": {"audio": [{"bandwidth": 192000, "baseUrl": "https://cdn.test/hi",
                                            "backupUrl": ["https://cdn.test/hi-backup"]},
                                           {"bandwidth": 64000, "base_url": "https://cdn.test/low"}],
                                 "flac": {"audio": {"bandwidth": 800000,
                                                    "base_url": "https://cdn.test/lossless",
                                                    "backupUrl": ["https://cdn.test/lossless", "//cdn.test/mirror1"],
                                                    "backup_url": ["https://cdn.test/mirror1",
                                                                   "https://cdn.test/mirror2"]}}}}
            else:
                data = {"durl": [{"url": "https://cdn.test/full.mp4", "backup_url": [
                    "javascript:void(0)", "https://[invalid", "https://cdn.test/full-backup.mp4"]}]}
            return {"code": 0, "data": data}

        with patch.object(bilibili, "resolve_url", return_value=B_PAGE + "/?p=2"), \
                patch.object(bilibili, "fetch_page", return_value=(B_PAGE, "")), \
                patch.object(bilibili, "fetch_json", side_effect=api):
            items, errors = parse_any("b23.tv/test", {"bilibili": "SESSDATA=test"})
        self.assertEqual(errors, [])
        self.assertEqual([item["title"] for item in items], ["上半场", "下半场"])
        self.assertEqual([item["duration"] for item in items], [60.0, 40.0])
        self.assertEqual([item["group_title"] for item in items], ["演出", "演出"])
        self.assertEqual([item["stream_url"] for item in items],
                         ["https://cdn.test/lossless", "https://cdn.test/full.mp4"])
        self.assertEqual(items[0]["stream_backups"], ["https://cdn.test/mirror1", "https://cdn.test/mirror2"])
        self.assertEqual(items[1]["stream_backups"], ["https://cdn.test/full-backup.mp4"])
        self.assertEqual(len({item["id"] for item in items}), 2)
        self.assertEqual(items[0]["chapters"][-1]["end"], 60.0)
        self.assertEqual(items[1]["chapters"], [])
        for item in items:
            self.assertEqual(item["author"], "录音者")
            self.assert_contract(item)

    def test_bilibili_localized_anonymous_api_first_and_cached_guest(self):
        localized = f"https://www.bilibili.com/zh-Hans/video/{BV}/?share_source=copy_web"
        share = f"【【Hi-Res无损音质】｜《晴天》】 {localized}"
        endpoints = []

        def api(url, *, params, headers, cookie_jar):
            name = url.rsplit("/", 1)[1]
            endpoints.append(name)
            if name == "spi":
                return SPI_REPLY
            request = Request(url)
            cookie_jar.add_cookie_header(request)
            self.assertEqual(request.get_header("Cookie"), GUEST)
            self.assertEqual(params["bvid"], BV)
            if name == "view":
                return {"data": {"bvid": BV, "cid": 7, "title": "《晴天》", "duration": 12}}
            self.assertEqual((params["cid"], params["fnval"], params["qn"]), (7, 4048, 127))
            return {"data": {"dash": {"audio": [{"id": 30216, "baseUrl": "https://cdn.test/low"},
                                              {"id": 30280, "baseUrl": "https://cdn.test/high"}]}}}

        with patch.object(bilibili, "fetch_json", side_effect=api), patch.object(bilibili, "fetch_page") as page, \
                patch.object(bilibili, "ytdlp_parse") as fallback:
            for _ in range(2):
                items, errors = parse_any(share)
                self.assertEqual(errors, [])
                self.assertEqual((items[0]["title"], items[0]["stream_url"]), ("《晴天》", "https://cdn.test/high"))
                self.assertEqual(items[0]["headers"]["Cookie"], "")
                self.assertNotIn("stream_backups", items[0])
        self.assertEqual(endpoints, ["spi", "view", "playurl", "view", "playurl"])
        page.assert_not_called()
        fallback.assert_not_called()

    def test_bilibili_explicit_query_video_id_and_shortlink(self):
        base = "https://www.bilibili.com/list/watchlater?"
        short = "https://www.bili2233.cn/test"
        for source, video_id in [(base + "bvid=" + BV, BV), (base + "aid=1357", "av1357"),
                                 (base + "aid=av1357", "av1357"), (B_PAGE + "?aid=1357", BV), (short, BV)]:
            with self.subTest(source=source), patch.object(bilibili, "_video", return_value=([], [])) as video, \
                    patch.object(bilibili, "resolve_url", return_value=base + "bvid=" + BV) as resolve:
                parse_any(source)
                self.assertEqual(video.call_args.args[0], video_id)
                self.assertEqual(video.call_args.args[1].url, source)
                self.assertEqual(resolve.call_count, int(source == short))
                if source == short:
                    stop_at = resolve.call_args.kwargs["stop_at"]
                    self.assertTrue(stop_at(B_PAGE))
                    self.assertTrue(stop_at("https://space.bilibili.com/99/favlist?fid=765"))
                    self.assertFalse(stop_at("https://www.bilibili.com/blackboard/redirect"))
                    self.assertFalse(stop_at("https://b23.tv/go?bvid=" + BV))
        with patch.object(bilibili, "_listing", return_value=([], [])) as listing, patch.object(bilibili, "_video") as video:
            parse_any("https://space.bilibili.com/99/favlist?fid=765&bvid=" + BV)
            listing.assert_called_once()
            video.assert_not_called()
        for query in ("bvid=" + BV + "extra", "bvid=invalid", "aid=123extra", "aid=0", "unrelated=" + BV):
            with self.subTest(query=query), patch.object(bilibili, "_video") as video:
                items, errors = parse_any(base + query)
                self.assertEqual(items, [])
                self.assertIn("无法识别", errors[0]["message"])
                video.assert_not_called()

    def test_bilibili_guest_fallback_and_diagnostics_hide_all_cookies(self):
        localized = f"https://www.bilibili.com/zh-Hans/video/{BV}/?share_source=copy_web"
        for configured in ("", "SESSDATA=private-account-token", "buvid3=private-device-token"):
            with self.subTest(configured=bool(configured)):
                def api(url, **kwargs):
                    if url.endswith("/spi"):
                        return SPI_REPLY
                    raise TimeoutError("view 读取超时")

                def backup(url, platform, cookie):
                    values = [part.partition("=")[2] for part in cookie.split("; ")]
                    return [], [{"message": "yt-dlp 失败 " + " ".join(values)}]

                with patch.object(bilibili, "fetch_json", side_effect=api) as fetch, \
                        patch.object(bilibili, "fetch_page", side_effect=TimeoutError("网页超时")), \
                        patch.object(bilibili, "ytdlp_parse", side_effect=backup) as fallback:
                    items, errors = parse_any(localized, {"bilibili": configured})
                self.assertEqual(items, [])
                expected = configured if configured.startswith("buvid3=") else "; ".join(filter(None, [configured, GUEST]))
                fallback.assert_called_once_with(B_PAGE + "/", "bilibili", expected)
                if configured.startswith("buvid3="):
                    self.assertFalse(any(call.args[0].endswith("/spi") for call in fetch.call_args_list))
                issue, = errors
                self.assertEqual(issue["platform"], "bilibili")
                for marker in (localized, "spi游客票据", "view接口", "网页播放器", "playurl", "yt-dlp兜底",
                               "view 读取超时", "网页超时", "已配置" if configured else "未配置"):
                    self.assertIn(marker, issue["detail"])
                for secret in ("test-guest-three", "test-guest-four", "private-account-token", "private-device-token"):
                    self.assertNotIn(secret, str(issue))

    def test_bilibili_invalid_spi_data_cannot_poison_guest_cache(self):
        invalid_tokens = ["", "bad;token", "bad,token", 'bad"token', "bad\\token", "bad token",
                          "bad\r\nInjected: header", "bad\x00token", "bad\x7ftoken", "非ASCII"]
        for payload in (Mock(), {"data": {"b_3": Mock(), "b_4": "dummy"}},
                        *({"data": {"b_3": "valid", "b_4": value}} for value in invalid_tokens)):
            with patch.object(bilibili, "fetch_json", return_value=payload):
                trace = bilibili._Trace(B_PAGE, "")
                bilibili._ensure_guest_cookies(trace)
            self.assertFalse(bilibili._GUEST_COOKIE_CACHE)
            self.assertFalse(list(trace.jar))
        with patch.object(bilibili, "fetch_json", return_value=SPI_REPLY):
            bilibili._ensure_guest_cookies(trace)
        self.assertEqual(trace.effective_cookie, GUEST)

    def test_bilibili_warmup_recovers_then_reuses_valid_guest(self):
        trace = bilibili._Trace(B_PAGE, "")
        with patch.object(bilibili, "fetch_json", side_effect=[TimeoutError(), SPI_REPLY]) as fetch:
            self.assertFalse(bilibili.warm_guest_cookies())
            self.assertFalse(bilibili._GUEST_COOKIE_CACHE)
            self.assertTrue(bilibili.warm_guest_cookies())
            self.assertTrue(bilibili.warm_guest_cookies())
            bilibili._ensure_guest_cookies(trace)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(trace.effective_cookie, GUEST)

    def test_bilibili_favorite_pagination_partial_success(self):
        page = "https://space.bilibili.com/99/favlist?fid=765"
        numbers = []

        def api(url, *, params, headers, cookie_jar):
            if url.endswith("/spi"):
                return SPI_REPLY
            if url.endswith("/fav/resource/list"):
                numbers.append(params["pn"])
                if params["pn"] > 1:
                    return {"code": -404, "message": "第二页不可用"}
                return {"code": 0, "data": {"has_more": True, "info": {"title": "公开歌单"},
                                             "medias": [{"bvid": BV}, {"bvid": BV}]}}
            if url.endswith("/view"):
                return {"code": 0, "data": {"bvid": BV, "cid": 2, "title": "一首歌", "duration": 10}}
            return {"code": 0, "data": {"dash": {"audio": [
                {"bandwidth": 80000, "baseUrl": "https://cdn.test/song.m4a"}]}}}

        with patch.object(bilibili, "fetch_page", return_value=(B_PAGE, "")), \
                patch.object(bilibili, "fetch_json", side_effect=api):
            items, errors = parse_any(page)
        self.assertEqual(numbers, [1, 2])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["group_title"], "公开歌单")
        self.assertIn("2", errors[0]["message"])

    def test_bilibili_public_player_page_when_api_unavailable(self):
        view = {"videoData": {"bvid": BV, "title": "直播回放", "cid": 17, "duration": 4}}
        play = {"data": {"dash": {"audio": [
            {"id": 30216, "baseUrl": "https://cdn.test/low"},
            {"id": 30280, "backupUrl": ["https://cdn.test/high"]}]}}}
        html = (f"<script>window.__INITIAL_STATE__ = {json.dumps(view)};</script>"
                f"<script>window.__playinfo__ = {json.dumps(play)};</script>")
        with patch.object(bilibili, "fetch_json", side_effect=[SPI_REPLY, TimeoutError()]) as api, \
                patch.object(bilibili, "fetch_page", return_value=(B_PAGE, html)):
            items, errors = parse_any(BV)
        self.assertEqual(errors, [])
        self.assert_contract(items[0])
        self.assertEqual(items[0]["stream_url"], "https://cdn.test/high")
        self.assertEqual([call.args[0].rsplit("/", 1)[1] for call in api.call_args_list], ["spi", "view"])

    def test_bilibili_web_cookie_reused_for_multipart_playurl(self):
        view = {"videoData": {"bvid": BV, "title": "歌单", "pages": [
            {"page": 1, "cid": 11, "part": "第一首"}, {"page": 2, "cid": 22, "part": "第二首"}]}}
        play = {"data": {"dash": {"audio": [{"baseUrl": "https://cdn.test/p1"}]}}}
        body = (f"<script>window.__INITIAL_STATE__={json.dumps(view)};</script>"
                f"<script>window.__playinfo__={json.dumps(play)};</script>")

        def page(url, *, headers, cookie_jar):
            request = Request(url)
            cookie_jar.add_cookie_header(request)
            self.assertIsNone(request.get_header("Cookie"))
            response_headers = Message()
            response_headers["Set-Cookie"] = "buvid3=anonymous-session; Domain=.bilibili.com; Path=/; Secure"
            cookie_jar.extract_cookies(SimpleNamespace(info=lambda: response_headers), request)
            return url, body

        def api(url, *, params, headers, cookie_jar):
            if url.endswith(("/spi", "/view")):
                raise TimeoutError("读取超时")
            self.assertTrue(url.endswith("/playurl"))
            self.assertEqual(params["cid"], 22)
            request = Request(url)
            cookie_jar.add_cookie_header(request)
            self.assertEqual(request.get_header("Cookie"), "buvid3=anonymous-session")
            return {"data": {"dash": {"audio": [{"baseUrl": "https://cdn.test/p2"}]}}}

        with patch.object(bilibili, "fetch_json", side_effect=api) as fetch_api, \
                patch.object(bilibili, "fetch_page", side_effect=page) as fetch_page:
            items, errors = parse_any(BV)
        self.assertEqual(errors, [])
        self.assertEqual([item["stream_url"] for item in items], ["https://cdn.test/p1", "https://cdn.test/p2"])
        self.assertTrue(all(item["headers"]["Cookie"] == "" for item in items))
        self.assertEqual([call.args[0].rsplit("/", 1)[1] for call in fetch_api.call_args_list],
                         ["spi", "view", "playurl"])
        fetch_page.assert_called_once()

    def test_bilibili_view_or_playurl_412_attempts_ytdlp_before_friendly_error(self):
        view = {"videoData": {"bvid": BV, "cid": 11, "title": "网页标题"}}
        for has_view in (False, True):
            body = f"<script>window.__INITIAL_STATE__={json.dumps(view)};</script>" if has_view else ""
            for succeeds in (False, True):
                with self.subTest(has_view=has_view, succeeds=succeeds):
                    backup = common.track(id="backup", platform="bilibili", title="备选", url=B_PAGE,
                                          stream_url="https://cdn.test/full", headers=common.media_headers(B_PAGE))
                    result = ([backup], []) if succeeds else ([], [{"message": "yt-dlp: extraction failed"}])
                    blocked = HTTPError(B_PAGE, 412, "Precondition Failed", {}, None)
                    with patch.object(bilibili, "fetch_page", return_value=(B_PAGE, body)), \
                            patch.object(bilibili, "fetch_json", side_effect=blocked) as api, \
                            patch.object(bilibili, "ytdlp_parse", return_value=result) as fallback:
                        items, errors = parse_any(BV)
                    self.assertTrue(api.call_args.args[0].endswith("/playurl" if has_view else "/view"))
                    fallback.assert_called_once_with(B_PAGE + "/", "bilibili", "")
                    if succeeds:
                        self.assertEqual(errors, [])
                        self.assertEqual(items[0]["stream_url"], "https://cdn.test/full")
                        self.assertEqual(items[0]["title"], "网页标题" if has_view else "备选")
                    else:
                        self.assertEqual(items, [])
                        self.assertEqual(errors[0]["message"], "B站限制访问（HTTP 412），请稍后重试")

    def test_bilibili_multipart_keeps_completed_part_and_first_limit(self):
        view = {"videoData": {"bvid": BV, "pages": [{"cid": 11}, {"cid": 22}]}}
        play = {"data": {"dash": {"audio": [{"baseUrl": "https://cdn.test/p1"}]}}}
        first = (f"<script>window.__INITIAL_STATE__={json.dumps(view)};</script>"
                 f"<script>window.__playinfo__={json.dumps(play)};</script>")
        with patch.object(bilibili, "fetch_page", side_effect=[
                (B_PAGE, first), HTTPError(B_PAGE, 412, "Precondition Failed", {}, None)]), \
                patch.object(bilibili, "fetch_json", side_effect=HTTPError(B_PAGE, 429, "Rate limit", {}, None)), \
                patch.object(bilibili, "ytdlp_parse", return_value=([], [])) as fallback:
            items, errors = parse_any(BV)
        fallback.assert_called_once_with(B_PAGE + "/?p=2", "bilibili", "")
        self.assertEqual([item["stream_url"] for item in items], ["https://cdn.test/p1"])
        self.assertEqual(errors[0]["message"], "B站限制访问（HTTP 429），请稍后重试")

    def test_bilibili_does_not_use_first_durl_fragment_as_full_track(self):
        def api(url, *, params, headers, cookie_jar):
            if url.endswith("/spi"):
                return SPI_REPLY
            if url.endswith("/view"):
                return {"data": {"bvid": BV, "title": "完整现场", "cid": 9, "duration": 20}}
            return {"data": {"durl": [{"url": "https://cdn.test/1"}, {"url": "https://cdn.test/2"}]}}

        fallback_track = common.track(id="bk", platform="bilibili", title="完整现场", duration=20,
                                      url=B_PAGE, stream_url="https://cdn.test/full", headers=common.media_headers(B_PAGE))
        with patch.object(bilibili, "fetch_json", side_effect=api), \
                patch.object(bilibili, "fetch_page", return_value=(B_PAGE, "")), \
                patch.object(bilibili, "ytdlp_parse", return_value=([fallback_track], [])) as fallback:
            items, errors = parse_any(B_PAGE)
        self.assertEqual(errors, [])
        self.assert_contract(items[0])
        self.assertEqual(items[0]["stream_url"], "https://cdn.test/full")
        fallback.assert_called_once()

    def test_bilibili_season_pagination_cap(self):
        page = "https://space.bilibili.com/99/lists/765?type=season"
        numbers = []

        def api(url, *, params, headers, cookie_jar):
            if url.endswith("/spi"):
                return SPI_REPLY
            self.assertTrue(url.endswith("/seasons_archives_list"))
            self.assertEqual(str(params["season_id"]), "765")
            numbers.append(params["page_num"])
            return {"code": 0, "data": {"archives": [{"bvid": BV}], "meta": {"name": "录音集"},
                                         "page": {"total": 1000, "page_size": 20}}}

        with patch.object(bilibili, "fetch_json", side_effect=api), \
                patch.object(bilibili, "_video", return_value=([{"id": BV}], [])) as video:
            items, errors = parse_any(page)
        self.assertEqual(numbers, list(range(1, bilibili.MAX_LIST_PAGES + 1)))
        self.assertEqual(items, [{"id": BV}])
        video.assert_called_once_with(BV, ANY, "录音集")
        self.assertIn("页", errors[0]["message"])

    def test_douyin_shortlink_selects_complete_audio(self):
        audio = "https://v.douyinvod.com/audio.m4a"
        video = {"duration": 12750, "play_addr": {"url_list": ["https://v.douyinvod.com/full.mp4"]},
                 "cover": {"url_list": ["https://pic.test/c.jpg"]},
                 "bit_rate_audio": [{"audio_meta": {"bitrate": 192000, "url_list": {"main_url": audio}}}]}
        detail = {"aweme_id": "12345", "desc": "现场收音", "author": {"nickname": "作者"}, "video": video}
        other = {**detail, "aweme_id": "999", "desc": "无关的推荐"}
        with patch.object(douyin, "fetch_page", return_value=(DY_PAGE, router_html(detail, other))) as fetch:
            items, errors = parse_any("https://v.douyin.com/abc/", {"douyin": "sessionid=test"})
        self.assertEqual(fetch.call_args.kwargs["headers"]["Cookie"], "sessionid=test")
        self.assertEqual(errors, [])
        item, = items
        self.assert_contract(item)
        self.assertEqual((item["title"], item["author"], item["duration"]), ("现场收音", "作者", 12.75))
        self.assertEqual(item["stream_url"], audio)
        self.assertEqual(item["headers"]["Cookie"], "")

    def test_douyin_complete_video_over_backing_song_and_watermark(self):
        clean = "https://play.douyin.com/full.mp4"
        detail = {"aweme_id": "12345", "music": {"play_url": {"url_list": ["https://cdn.test/bgm"]}},
                  "video": {"play_addr": {"url_list": ["https://cdn.test/playwm/a", clean]}}}
        encoded = quote(json.dumps({"awemeDetail": detail}))
        body = f'<script id="RENDER_DATA" type="application/json">{encoded}</script>'
        with patch.object(douyin, "fetch_page", return_value=(DY_PAGE, body)):
            items, errors = parse_any(DY_PAGE, {"douyin": "sessionid=test"})
        self.assertEqual(errors, [])
        self.assertEqual(items[0]["stream_url"], clean)
        self.assertEqual(items[0]["headers"]["Cookie"], "sessionid=test")

    def test_douyin_playback_cookie_on_vod_host(self):
        cookie = "sessionid=web; sid_tt=player"
        self.assertEqual(common.stream_headers("https://v.douyinvod.com/s", DY_PAGE, cookie)["Cookie"], "sid_tt=player")
        self.assertEqual(common.stream_headers("https://other.test/s", DY_PAGE, cookie)["Cookie"], "")

    def test_douyin_note_sound_and_cookie_fallback(self):
        page = DY_PAGE.replace("/video/", "/note/")
        detail = {"aweme_id": "12345", "images": [{"url_list": ["https://cdn.test/cover"]}],
                  "music": {"play_url": {"url_list": ["https://cdn.test/music.mp3"]}, "duration": 20}}
        with patch.object(douyin, "fetch_page", return_value=(page, router_html(detail))):
            items, errors = parse_any(page)
        self.assertEqual(errors, [])
        self.assert_contract(items[0])
        self.assertEqual(items[0]["stream_url"], "https://cdn.test/music.mp3")
        with patch.object(douyin, "fetch_page", return_value=(page, '<script src="/captcha.js"></script>')), \
                patch.object(douyin, "ytdlp_parse", return_value=(items, [])) as fallback:
            result, errors = parse_any(page, {"douyin": "sid=1"})
        self.assertEqual((result, errors), (items, []))
        fallback.assert_called_once_with(DY_PAGE, "douyin", "sid=1")

    def test_douyin_challenge(self):
        with patch.object(douyin, "fetch_page", return_value=(DY_PAGE, "<title>抖音安全验证</title>")):
            items, errors = parse_any(DY_PAGE)
        self.assertEqual(items, [])
        self.assertEqual(errors[0]["message"], "触发抖音风控，请在设置中填入浏览器 Cookie 后重试")

    def test_xhs_signed_shortlink_audio_and_metadata(self):
        stream = "https://v.xhscdn.com/best.m4a"
        note = {"noteId": "abc123", "title": "寺院钟声", "user": {"nickname": "听风"},
                "imageList": [{"urlDefault": "https://img.xhscdn.com/cover.jpg"}],
                "video": {"media": {"stream": {"h264": [{"masterUrl": "https://v.xhscdn.com/v.mp4"}],
                                   "audio": [{"masterUrl": stream, "avgBitrate": 192000, "duration": 63900}]}}}}
        state = {"note": {"noteDetailMap": {"other": {"note": {}}, "abc123": {"note": note}}}}
        body = "<script>window.__INITIAL_STATE__=" + json.dumps(state)[:-1] + ',"unused":undefined}</script>'
        with patch.object(xiaohongshu, "fetch_page", return_value=(XHS_PAGE, body)):
            items, errors = parse_any("https://xhslink.com/o/xxx", {"xiaohongshu": "web_session=test"})
        self.assertEqual(errors, [])
        item, = items
        self.assert_contract(item)
        self.assertEqual((item["title"], item["author"], item["duration"]), ("寺院钟声", "听风", 63.9))
        self.assertEqual(item["stream_url"], stream)
        self.assertEqual(item["url"], XHS_PAGE)
        self.assertEqual(item["cover_url"], "https://img.xhscdn.com/cover.jpg")

    def test_xhs_og_video_and_discovery_item(self):
        page = XHS_PAGE.replace("/explore/", "/discovery/item/")
        body = ('<meta property="og:title" content="鸟鸣"><meta property="og:image" content="//img.test/c">'
                '<meta property="og:video" content="https://cdn.test/bird.mp4?x=a&amp;y=b">')
        with patch.object(xiaohongshu, "fetch_page", return_value=(page, body)):
            items, errors = parse_any(page)
        self.assertEqual(errors, [])
        self.assert_contract(items[0])
        self.assertEqual(items[0]["stream_url"], "https://cdn.test/bird.mp4?x=a&y=b")

    def test_xhs_fallback_and_challenge(self):
        backup = common.track(id="xiaohongshu-abc123", platform="xiaohongshu", title="备选",
                              url=XHS_PAGE, stream_url="https://cdn.test/audio", headers=common.media_headers(XHS_PAGE))
        with patch.object(xiaohongshu, "fetch_page", side_effect=TimeoutError()), \
                patch.object(xiaohongshu, "ytdlp_parse", return_value=([backup], [])) as fallback:
            self.assertEqual(parse_any(XHS_PAGE, {"xiaohongshu": "web_session=ok"}), ([backup], []))
        fallback.assert_called_once_with(XHS_PAGE, "xiaohongshu", "web_session=ok")
        with patch.object(xiaohongshu, "fetch_page", return_value=(XHS_PAGE, "<h1>请输入验证码</h1>")), \
                patch.object(xiaohongshu, "ytdlp_parse", return_value=([], [])):
            items, errors = parse_any(XHS_PAGE)
        self.assertEqual(items, [])
        self.assertIn("触发小红书风控", errors[0]["message"])

    def test_ytdlp_selected_format_headers_chapters_and_cookie_scope(self):
        class Jar(CookieJar):
            def get_cookie_header(self, url):
                req = Request(url)
                self.add_cookie_header(req)
                return req.get_header("Cookie")

        class FakeYDL:
            def __init__(self, options):
                self.options = options
                self.cookiejar = Jar()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def extract_info(self, page, *, download):
                assert not download and self.options["format"].startswith("bestaudio[")
                assert self.options["proxy"] == ""
                assert self.cookiejar.get_cookie_header(page) == "session=sample"
                return {"id": BV, "title": "备用音轨", "webpage_url": page, "duration": 30,
                        "url": "https://other.example/stream.m4a", "description": "00:00 开场\n00:12 正曲",
                        "http_headers": {"User-Agent": "player agent", "Cookie": "must-not-forward"}}

        with patch.dict(sys.modules, {"yt_dlp": SimpleNamespace(YoutubeDL=FakeYDL)}):
            items, errors = common.ytdlp_parse(B_PAGE, "bilibili", "session=sample")
        self.assertEqual(errors, [])
        self.assert_contract(items[0])
        self.assertEqual(items[0]["headers"], {"Referer": B_PAGE, "User-Agent": "player agent", "Cookie": ""})
        self.assertEqual(items[0]["chapters"][-1], {"start": 12.0, "end": 30.0, "title": "正曲"})


if __name__ == "__main__":
    unittest.main()
