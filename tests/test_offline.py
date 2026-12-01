import json
import sys
import unittest
from contextlib import ExitStack, closing, redirect_stdout
from datetime import datetime, timezone
from http.client import HTTPConnection
from io import StringIO
from pathlib import Path
from socket import socket
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from PIL import Image

import ai_classifier_v3
import ai_client
import ai_database
import ai_events
import ai_news_reader
import ai_pipeline
import auto_update
import collector
import database
import generate_dashboard
import main
import news
import news_preprocessor
import news_reader


CONFIG = {
    "articles_per_source": 20,
    "max_workers": 1,
    "collection_interval": 1800,
    "sources": [{
        "name": "合成新闻源",
        "type": "rss",
        "category": "AI科技",
        "url": "https://example.invalid/feed",
        "language": "zh",
    }],
}
USAGE = {
    "request_id": "offline-test",
    "prompt_tokens": 100,
    "completion_tokens": 20,
    "prompt_cache_hit_tokens": 0,
    "prompt_cache_miss_tokens": 100,
    "estimated_usd_peak": 0.000054,
    "estimated_usd_off_peak": 0.000027,
}


def fake_completion(system, user, **options):
    payload = json.loads(user)
    if "pairs" in payload:
        return {"items": [
            {"pair_id": pair["pair_id"], "decision": "duplicate", "reason": "合成的同一事件"}
            for pair in payload["pairs"]
        ]}, USAGE
    return {"items": [
        {
            "group_id": article["group_id"],
            "title_zh": article["title"],
            "primary_category": "AI科技",
            "tags": ["电池", "储能"],
            "importance_score": 90,
            "relevance_score": 85,
            "exploration_score": 75,
            "recommended": True,
            "confidence": "high",
            "reason": "合成新闻",
            "exploration_reason": "合成探索理由",
        }
        for article in payload["articles"]
    ]}, USAGE


class OfflinePipelineTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.db_path = self.root / "news.db"
        self.pending = self.root / "preprocessed_auto_pending.json"
        self.snapshot = self.root / "ai_dashboard.json"
        self.image = self.root / "dashboard.png"
        stack.enter_context(redirect_stdout(StringIO()))
        stack.enter_context(patch("socket.create_connection", side_effect=AssertionError("external network")))
        for module, settings in (
            (database, {"DB_PATH": self.db_path}),
            (news_reader, {"DB_PATH": self.db_path}),
            (ai_database, {"BASE_DIR": self.root, "DB_PATH": self.db_path}),
            (auto_update, {"PENDING_INPUT": self.pending, "TEMP_INPUT": self.root / "pending.tmp.json"}),
            (ai_classifier_v3, {"PROFILE_PATH": self.root / "user_profile.json"}),
            (ai_pipeline, {"BASE_DIR": self.root, "JOB_DIR": self.root / "ai_jobs"}),
            (ai_news_reader, {"BASE_DIR": self.root, "OUTPUT": self.snapshot}),
            (generate_dashboard, {"OUTPUT": self.image, "TEMP": self.root / "dashboard_temp.png"}),
            (main, {"IMAGE_PATH": self.image}),
        ):
            stack.enter_context(patch.multiple(module, **settings))
        (self.root / "user_profile.json").write_text('{"interests":["储能"]}', encoding="utf-8")
        self.steps = []
        stack.enter_context(patch("subprocess.run", side_effect=self.dispatch))

    def dispatch(self, command, **options):
        self.assertEqual(command[0], sys.executable)
        self.assertTrue(options["check"])
        script = next(Path(arg) for arg in command[1:] if str(arg).endswith(".py"))
        self.assertEqual(script.parent, options["cwd"])
        module = {
            "news_preprocessor": news_preprocessor,
            "ai_pipeline": ai_pipeline,
            "ai_classifier_v3": ai_classifier_v3,
            "ai_database": ai_database,
            "ai_events": ai_events,
            "ai_news_reader": ai_news_reader,
        }[script.stem]
        self.steps.append(script.stem)
        args = command[command.index(str(script)) + 1:]
        with patch.object(sys, "argv", [str(script), *args]):
            module.main()

    def test_update_recovers_and_reuses_both_caches(self):
        timestamp = datetime.now(timezone.utc).isoformat()
        entries = [
            {"title": title, "url": f"https://example.invalid/{i}", "published": timestamp}
            for i, title in enumerate(("合成储能电池试点今日启动", "合成储能电池试点正式启动", "合成储能电池试点今日启动"))
        ]
        ai_news_reader.publish_dashboard({
            "as_of_utc": timestamp,
            "pages": {"AI科技": [{"title": "合成上一版快照", "source": "合成新闻源"}]},
        })
        previous = self.snapshot.read_bytes()

        with patch.object(news, "fetch_rss", return_value=entries), \
                patch.object(ai_classifier_v3, "complete_json", side_effect=ai_client.DeepSeekError("模拟 401")):
            with self.assertRaises(ai_client.DeepSeekError):
                auto_update.update_once(CONFIG, Event())
        self.assertEqual(self.snapshot.read_bytes(), previous)
        held = json.loads(self.pending.read_text(encoding="utf-8"))
        self.assertEqual(len(held["groups"]), 2)
        self.assertEqual(sorted(group["article_count"] for group in held["groups"]), [1, 2])

        self.steps.clear()
        with patch.object(news, "fetch_rss", return_value=entries), \
                patch.object(ai_classifier_v3, "complete_json", side_effect=fake_completion) as classifier, \
                patch.object(ai_events, "complete_json", side_effect=fake_completion) as event_model:
            auto_update.update_once(CONFIG, Event())
            classifier.assert_called_once()
            event_model.assert_called_once()
            self.assertEqual(self.steps, [
                "ai_pipeline", "ai_classifier_v3", "ai_database", "ai_events", "ai_news_reader",
            ])
            self.assertFalse(self.pending.exists())

            auto_update.update_once(CONFIG, Event())
            classifier.assert_called_once()
            event_model.assert_called_once()

        published = ai_news_reader.load_dashboard()
        self.assertEqual(published["candidate_count"], 2)
        self.assertEqual(published["event_duplicate_count"], 1)
        self.assertEqual(published["selected_count"], 1)
        self.assertEqual(len(published["pages"]["AI科技"][0]["related_reports"]), 1)

        with closing(news_reader.connect_readonly()) as conn:
            for table, count in (
                ("articles", 3), ("collection_runs", 3), ("source_checks", 3),
                ("ai_runs", 1), ("ai_analysis", 2), ("ai_analysis_articles", 3),
                ("ai_event_pairs", 1),
            ):
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], count, table)

    def test_render_and_http_only_serves_dashboard(self):
        ai_news_reader.publish_dashboard({
            "as_of_utc": "2026-01-01T12:00:00+00:00",
            "pages": {"AI科技": [{"title": "合成离线新闻", "source": "合成来源"}]},
        })
        generate_dashboard.generate_dashboard()
        with Image.open(self.image) as image:
            self.assertEqual(image.size, (1072, 1448))
            self.assertEqual(image.mode, "L")
            self.assertEqual(image.getextrema(), (0, 255))
        self.assertFalse(generate_dashboard.TEMP.exists())

        # A loopback-only connection exercises the handler and HTTP headers.
        with patch("main.DashboardHandler.log_message"):
            with main.ThreadingHTTPServer(("127.0.0.1", 0), main.DashboardHandler) as server:
                thread = Thread(target=server.serve_forever)
                thread.start()
                try:
                    sock = socket()
                    with sock:
                        sock.settimeout(3)
                        sock.connect(server.server_address)
                        client = HTTPConnection(*server.server_address, timeout=3)
                        client.sock = sock
                        client.request("GET", "/dashboard.png?refresh=1")
                        response = client.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.getheader("Cache-Control"), "no-store")
                        self.assertEqual(response.getheader("Content-Type"), "image/png")
                        self.assertEqual(response.read(), self.image.read_bytes())
                        client.close()

                    for path, status in (("/.env", 404), ("/dashboard.png", 503)):
                        self.image.unlink(missing_ok=True)
                        with socket() as sock:
                            sock.settimeout(3)
                            sock.connect(server.server_address)
                            client = HTTPConnection(*server.server_address, timeout=3)
                            client.sock = sock
                            client.request("GET", path)
                            response = client.getresponse()
                            self.assertEqual(response.status, status)
                            response.read()
                            client.close()
                finally:
                    server.shutdown()
                    thread.join()

    def test_api_key_is_only_read_from_project_env_file(self):
        path = self.root / ".env"
        with patch.object(ai_client, "ENV_FILE", path), \
                patch.dict("os.environ", {"DEEPSEEK_API_KEY": "stale-test-value"}):
            with self.assertRaises(ai_client.DeepSeekError):
                ai_client.get_api_key()
            path.write_text('DEEPSEEK_API_KEY="synthetic-test-value"\n', encoding="utf-8-sig")
            self.assertEqual(ai_client.get_api_key(), "synthetic-test-value")


if __name__ == "__main__":
    unittest.main()
