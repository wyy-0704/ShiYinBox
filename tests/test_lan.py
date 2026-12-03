import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from mutagen.mp3 import MP3

from backend.app import create_app
from backend.core.config_mgr import ConfigManager
from tests.test_backend import COVER, GOOD_URL, SOURCE_HEADERS, media_server, parsed_track, sample_wav


class LanTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.save = root / "exports"
        self.config = ConfigManager(root / "data")
        self.settings = self.config.update({
            "save_dir": str(self.save),
            "cookies": {"bilibili": SOURCE_HEADERS["Cookie"]},
        })
        self.client = self.enterContext(TestClient(create_app(root / "data", lan=True)))

    def test_local_folders_and_settings_are_private_in_lan_mode(self):
        config = self.client.get("/api/config").json()
        self.assertTrue(config["lan"])
        self.assertFalse(config["save_dir"])
        self.assertFalse(config.get("cookies"))
        other_dir = str(self.save.parent / "other")
        requests = [
            ("/api/config", {"save_dir": other_dir, "cookies": {"bilibili": "changed"}}),
            ("/api/folders/pick", {}),
            ("/api/folders/create", {"parent_dir": other_dir, "name": "new"}),
            ("/api/folders/open", {"path": other_dir}),
        ]
        with patch("backend.app.folder_mgr") as folders:
            for url, body in requests:
                with self.subTest(url=url):
                    response = self.client.post(url, json=body)
                    self.assertEqual(response.status_code, 403, response.text)
            self.assertFalse(folders.mock_calls)
        self.assertEqual(self.config.get(), self.settings)

    def test_mobile_parse_and_export_use_private_cached_source_and_pc_directory(self):
        resources = {"/audio": (sample_wav(), "audio/wav"), "/cover.png": (COVER, "image/png")}
        with media_server(resources) as cdn:
            track = parsed_track(cdn + "/audio", cdn + "/cover.png")
            track["stream_backups"] = [cdn + "/backup?signature=private"]
            with patch("backend.parsers.parse_any", return_value=([track], [])) as parse:
                response = self.client.post("/api/parse", json={"text": GOOD_URL})
            parse.assert_called_once_with(GOOD_URL, self.settings["cookies"])
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["errors"], [])
            item, = response.json()["items"]
            for key in ("headers", "stream_url", "stream_backups", "url"):
                self.assertNotIn(key, item)
                self.assertEqual(self.client.app.state.track_cache[item["id"]][key], track[key])
            self.assertNotIn(cdn, response.text)
            self.assertNotIn(SOURCE_HEADERS["Cookie"], response.text)
            self.assertEqual(self.client.get(item["cover_url"]).content, COVER)
            task = {
                "track_id": item["id"], "title": item["title"],
                "format": "mp3", "start_sec": 0.25, "end_sec": 0.85,
                "save_dir": self.client.get("/api/config").json()["save_dir"],
                "subfolder": item["group_title"],
            }
            submitted = self.client.post("/api/download", json={"tasks": [task]})
            self.assertEqual(submitted.status_code, 200, submitted.text)
            task_id, = submitted.json()["task_ids"]
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                row, = self.client.get("/api/tasks").json()["tasks"]
                if row["status"] in {"done", "error"}:
                    break
                time.sleep(0.025)
            else:
                self.fail("手机提交的导出任务超时")
        self.assertEqual((row["id"], row["status"]), (task_id, "done"), row)
        history_row, = self.client.get("/api/history").json()["history"]
        self.assertEqual(history_row["id"], task_id)
        for record in (row, history_row):
            self.assertNotIn("output_path", record)
        exported = self.save / item["group_title"] / (item["title"] + ".mp3")
        self.assertAlmostEqual(MP3(exported).info.length, 0.6, delta=0.07)

    def test_mobile_download_requires_cached_source_and_configured_save_directory(self):
        track = parsed_track("https://media.invalid/parsed")
        self.client.app.state.track_cache[track["id"]] = track
        task = {"track_id": track["id"], "format": "mp3"}
        for field, value in {
            "save_dir": str(self.save.parent / "other"),
            "stream_url": "https://media.invalid/other",
            "url": GOOD_URL,
            "cover_url": "https://media.invalid/other-cover",
            "headers": {"User-Agent": "other-client"},
        }.items():
            with self.subTest(field=field):
                response = self.client.post("/api/download", json={"tasks": [task, {**task, field: value}]})
                self.assertEqual(response.status_code, 403, response.text)
        response = self.client.post("/api/download", json={"tasks": [{"track_id": "unknown"}]})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self.client.get("/api/tasks").json()["tasks"], [])
