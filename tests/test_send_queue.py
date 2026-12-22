import csv
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from campaign_store import CampaignStore
import app as app_module


class DurableSendQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.store = CampaignStore(root / "data", root / "db.sqlite3")
        self.run_id = "a" * 32
        rows = [
            {"Email": "one@example.test", "Name": "One"},
            {"Email": "two@example.test", "Name": "Two"},
            {"Email": "three@example.test", "Name": "Three"},
        ]
        common = [{"filename": "guide.pdf", "content": b"guide",
                   "maintype": "application", "subtype": "pdf"}]
        personal = {1: [{"filename": "two.pdf", "content": b"two",
                         "maintype": "application", "subtype": "pdf"}]}
        self.store.create_durable_run(self.run_id, None, "Quick Send", rows,
                                      "Hello {{Name}}", "Test", common, personal)

    def tearDown(self):
        self.temp.cleanup()

    def test_payload_and_attachments_survive_store_reopen(self):
        reopened = CampaignStore(Path(self.temp.name) / "data", Path(self.temp.name) / "db.sqlite3")
        payload = reopened.load_run_payload(self.run_id)
        self.assertEqual(payload["common"][0]["content"], b"guide")
        self.assertEqual(payload["personal"][1][0]["content"], b"two")
        self.assertEqual(len(payload["rows"]), 3)

    def test_recipient_state_and_retry_are_individual(self):
        self.store.set_recipient(self.run_id, 0, "sent", increment_attempt=True)
        self.store.set_recipient(self.run_id, 1, "failed", "temporary SMTP error", increment_attempt=True)
        self.assertEqual(self.store.get_run_counts(self.run_id),
                         {"total": 3, "sent": 1, "failed": 1, "bounced": 0, "pending": 1})
        self.store.reset_failed_recipients(self.run_id)
        rows = self.store.recipient_rows(self.run_id)
        self.assertEqual([r["status"] for r in rows], ["sent", "pending", "pending"])
        self.assertEqual(rows[1]["attempts"], 1)

    def test_bounce_marks_matching_recipient_and_is_not_retryable(self):
        self.store.set_recipient(self.run_id, 0, "sent", increment_attempt=True)
        changed = self.store.mark_bounced(self.run_id, "ONE@example.test", "Mailbox does not exist")
        self.assertEqual(changed, [0])
        self.assertEqual(self.store.recipient_rows(self.run_id)[0]["status"], "bounced")
        self.assertEqual(self.store.get_run_counts(self.run_id)["bounced"], 1)
        self.store.reset_failed_recipients(self.run_id)
        self.assertEqual(self.store.recipient_rows(self.run_id)[0]["status"], "bounced")

    def test_downloaded_history_log_uses_current_bounced_status(self):
        self.store.set_recipient(self.run_id, 0, "sent", increment_attempt=True)
        self.store.mark_bounced(self.run_id, "one@example.test", "Mailbox does not exist")
        log_dir = Path(self.temp.name) / "send_logs"
        log_dir.mkdir()
        log_path = log_dir / f"{self.run_id}.csv"
        log_path.write_text(
            "timestamp,row,email,attachment_count,status,error\n"
            "2026-01-01T10:00:00,1,one@example.test,1,sent,\n",
            encoding="utf-8",
        )
        self.store.set_run_status(self.run_id, "completed_with_errors", str(log_path), finished=True)

        with patch.object(app_module, "store", self.store), patch.object(app_module, "LOG_DIR", log_dir):
            response = app_module.app.test_client().get(f"/api/history/{self.run_id}/log")

        self.assertEqual(response.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["status"], "bounced")
        self.assertEqual(rows[0]["attachment_count"], "1")
        self.assertIn("Mailbox does not exist", rows[0]["error"])

    def test_interrupted_run_is_paused_not_restarted(self):
        self.store.set_run_status(self.run_id, "sending")
        self.store.mark_interrupted_runs_paused()
        self.assertEqual(self.store.get_run(self.run_id)["status"], "paused")
        self.assertEqual(self.store.get_run_counts(self.run_id)["pending"], 3)

    def test_history_has_pending_count_but_not_payload_contents(self):
        run = self.store.list_runs()[0]
        self.assertEqual(run["pending"], 3)
        self.assertTrue(run["payload_path"].endswith("payload.json"))
        self.assertEqual(run["subject"], "Test")

    def test_existing_history_subject_is_migrated_from_durable_payload(self):
        with self.store.connect() as conn:
            conn.execute("UPDATE send_runs SET subject='' WHERE id=?", (self.run_id,))

        reopened = CampaignStore(Path(self.temp.name) / "data", Path(self.temp.name) / "db.sqlite3")

        self.assertEqual(reopened.get_run(self.run_id)["subject"], "Test")

    def test_history_endpoint_includes_quick_send_subject(self):
        with patch.object(app_module, "store", self.store):
            response = app_module.app.test_client().get("/api/history")

        self.assertEqual(response.status_code, 200)
        run = response.get_json()["runs"][0]
        self.assertEqual(run["subject"], "Test")
        self.assertNotIn("payload_path", run)

    def test_history_delete_removes_recipient_rows_and_stored_files(self):
        log_dir = Path(self.temp.name) / "send_logs"
        log_dir.mkdir()
        log_path = log_dir / f"{self.run_id}.csv"
        log_path.write_text("timestamp,row,email,status,error\n", encoding="utf-8")
        self.store.set_run_status(self.run_id, "completed", str(log_path), finished=True)
        run_dir = self.store.run_files / self.run_id
        self.assertTrue(run_dir.exists())

        with patch.object(app_module, "store", self.store), \
                patch.object(app_module, "LOG_DIR", log_dir), \
                patch.object(app_module, "run_controls", {}):
            response = app_module.app.test_client().delete(f"/api/history/{self.run_id}")

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.store.get_run(self.run_id))
        self.assertEqual(self.store.recipient_rows(self.run_id), [])
        self.assertFalse(run_dir.exists())
        self.assertFalse(log_path.exists())

    def test_active_history_cannot_be_deleted(self):
        self.store.set_run_status(self.run_id, "sending")
        run_dir = self.store.run_files / self.run_id

        with patch.object(app_module, "store", self.store), \
                patch.object(app_module, "run_controls", {}):
            response = app_module.app.test_client().delete(f"/api/history/{self.run_id}")

        self.assertEqual(response.status_code, 409)
        self.assertIsNotNone(self.store.get_run(self.run_id))
        self.assertTrue(run_dir.exists())

    def test_status_reports_dynamic_eta_while_sending_and_total_time_when_finished(self):
        self.store.set_recipient(self.run_id, 0, "sent")
        self.store.set_run_status(self.run_id, "sending", finished=False)
        fake_controls = {
            self.run_id: {
                "run_started_mono": 100.0,
                "run_finished_mono": None,
                "paused_mono": None,
                "session_processed": 1,
                "recent_send_durations": [2.0],
                "in_flight_started_mono": None,
                "delay": 0.5,
                "batch_size": 2,
                "batch_pause": 1.0,
            }
        }
        with patch.object(app_module, "store", self.store), \
                patch.object(app_module, "run_controls", fake_controls), \
                patch("app.time.monotonic", return_value=105.0):
            res = app_module.app.test_client().get(f"/api/status/{self.run_id}")

        self.assertEqual(res.status_code, 200)
        # 2 pending * 2.0s send + 1 delay * 0.5s + 1 batch boundary * 1.0s = 5.5s
        self.assertEqual(res.json["elapsed_seconds"], 5.0)
        self.assertEqual(res.json["eta_seconds"], 5.5)
        self.assertEqual(res.json["send_stats"]["total_emails"], 3)
        self.assertEqual(res.json["send_stats"]["batch_count"], 2)
        self.assertEqual(res.json["send_stats"]["batch_size"], 2)
        self.assertEqual(res.json["send_stats"]["send_delay_seconds"], 0.5)
        self.assertEqual(res.json["send_stats"]["batch_pause_seconds"], 1.0)

        self.store.set_run_status(self.run_id, "completed", finished=True)
        fake_controls[self.run_id]["run_finished_mono"] = 112.4
        with patch.object(app_module, "store", self.store), \
                patch.object(app_module, "run_controls", fake_controls):
            done_res = app_module.app.test_client().get(f"/api/status/{self.run_id}")

        self.assertEqual(done_res.status_code, 200)
        self.assertEqual(done_res.json["elapsed_seconds"], 12.4)
        self.assertEqual(done_res.json["eta_seconds"], 0.0)

    def test_eta_includes_active_batch_pause_wait_countdown(self):
        # 2 of 3 emails sent (batch_size=2, delay=10s, batch_pause=30s, avg_send=7s)
        self.store.set_recipient(self.run_id, 0, "sent")
        self.store.set_recipient(self.run_id, 1, "sent")
        self.store.set_run_status(self.run_id, "sending", finished=False)
        fake_controls = {
            self.run_id: {
                "run_started_mono": 100.0,
                "run_finished_mono": None,
                "paused_mono": None,
                "session_processed": 2,
                "recent_send_durations": [7.0, 7.0],
                "in_flight_started_mono": None,
                "wait_until_mono": 177.0,
                "delay": 10.0,
                "batch_size": 2,
                "batch_pause": 30.0,
            }
        }
        with patch.object(app_module, "store", self.store), \
                patch.object(app_module, "run_controls", fake_controls), \
                patch("app.time.monotonic", return_value=152.0):
            res = app_module.app.test_client().get(f"/api/status/{self.run_id}")

        self.assertEqual(res.status_code, 200)
        # 25s remaining in current batch pause + 7s for final email = 32s
        self.assertEqual(res.json["elapsed_seconds"], 52.0)
        self.assertEqual(res.json["eta_seconds"], 32.0)


if __name__ == "__main__":
    unittest.main()
