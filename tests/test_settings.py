import smtplib
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app as app_module
from campaign_store import CampaignStore
from imap_bounce_monitor import IMAPBounceMonitor


class ApplicationSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.store = CampaignStore(root / "campaign_data", root / "database.sqlite3")
        self.store_patch = patch.object(app_module, "store", self.store)
        self.store_patch.start()
        self.legacy_env_patch = patch.object(app_module, "LEGACY_ENV_FILE", root / ".env")
        self.legacy_env_patch.start()
        self.previous_max_upload = app_module.app.config["MAX_CONTENT_LENGTH"]
        self.client = app_module.app.test_client()

    def tearDown(self):
        app_module.app.config["MAX_CONTENT_LENGTH"] = self.previous_max_upload
        self.legacy_env_patch.stop()
        self.store_patch.stop()
        self.temp.cleanup()

    def settings_payload(self):
        return {
            "send_delay_seconds": "1.0", "batch_size": "25",
            "batch_pause_seconds": "5", "max_upload_bytes": "1048576",
        }

    def test_settings_are_read_from_database_without_profile_secrets(self):
        response = self.client.get("/api/settings")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["settings"]["send_delay_seconds"], "0.5")
        self.assertEqual(response.json["settings"]["max_upload_bytes"], str(300 * 1024 * 1024))
        self.assertFalse(response.json["settings"]["smtp_password_set"])
        self.assertNotIn("smtp_password", response.json["settings"])
        self.assertNotIn("imap_password", response.json["settings"])

    def test_global_send_controls_persist_in_database(self):
        response = self.client.put("/api/settings", json=self.settings_payload())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.store.get_global_settings(), {
            "send_delay_seconds": "1.0", "batch_size": "25",
            "batch_pause_seconds": "5.0", "max_upload_bytes": "1048576",
        })
        self.assertEqual(app_module.app.config["MAX_CONTENT_LENGTH"], 1048576)

        reopened = CampaignStore(self.store.root, self.store.database)
        self.assertEqual(reopened.get_global_settings(), self.store.get_global_settings())

    def test_global_controls_do_not_overwrite_email_profiles(self):
        profile = self.client.get("/api/profiles").json["profiles"][0]

        response = self.client.put("/api/settings", json=self.settings_payload())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.store.get_email_profile(profile["id"])["name"], profile["name"])
        self.assertEqual(self.store.get_email_profile(profile["id"])["smtp_host"], profile["smtp_host"])

    def test_invalid_global_settings_are_not_saved(self):
        before = self.store.get_global_settings()
        payload = self.settings_payload()
        payload["batch_size"] = "0"

        response = self.client.put("/api/settings", json=payload)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.store.get_global_settings(), before)

    def test_requests_from_non_loopback_clients_are_rejected(self):
        response = self.client.get(
            "/api/settings", environ_base={"REMOTE_ADDR": "192.0.2.10"}
        )

        self.assertEqual(response.status_code, 403)

    def test_cross_origin_state_changes_are_rejected(self):
        response = self.client.put(
            "/api/settings", json=self.settings_payload(),
            headers={"Origin": "http://attacker.example"},
        )

        self.assertEqual(response.status_code, 403)

    def test_csv_values_are_html_escaped_before_message_preview(self):
        source = "<p>{{Name}} and #Name</p>"
        row = {"Name": "<img src=x onerror=alert(1)>"}

        rendered = app_module.replace_variables(source, row)
        subject = app_module.replace_variables("Hi {{Name}}", row, escape_values=False)

        self.assertEqual(
            rendered,
            "<p>&lt;img src=x onerror=alert(1)&gt; and &lt;img src=x onerror=alert(1)&gt;</p>",
        )
        self.assertEqual(subject, "Hi <img src=x onerror=alert(1)>")

    def test_legacy_env_values_migrate_once_to_database(self):
        self.legacy_env_patch.stop()
        legacy_path = Path(self.temp.name) / ".env"
        legacy_path.write_text(
            "SMTP_HOST=smtp.legacy.test\n"
            "SMTP_USERNAME=legacy@example.test\n"
            "SMTP_PASSWORD=legacy-secret\n"
            "FROM_ADDRESS=legacy@example.test\n"
            "IMAP_HOST=imap.legacy.test\n"
            "IMAP_USERNAME=legacy@example.test\n"
            "IMAP_PASSWORD=imap-secret\n"
            "SEND_DELAY_SECONDS=1.25\n"
            "BATCH_SIZE=12\n"
            "BATCH_PAUSE_SECONDS=3\n"
            "MAX_UPLOAD_BYTES=2097152\n",
            encoding="utf-8",
        )
        self.legacy_env_patch = patch.object(app_module, "LEGACY_ENV_FILE", legacy_path)
        self.legacy_env_patch.start()

        app_module.migrate_legacy_settings()

        profile = self.store.list_email_profiles()[0]
        self.assertEqual(profile["smtp_host"], "smtp.legacy.test")
        self.assertEqual(profile["smtp_password"], "legacy-secret")
        self.assertEqual(self.store.get_global_settings(), {
            "send_delay_seconds": "1.25", "batch_size": "12",
            "batch_pause_seconds": "3.0", "max_upload_bytes": "2097152",
        })

        legacy_path.write_text("SEND_DELAY_SECONDS=9\n", encoding="utf-8")
        app_module.migrate_legacy_settings()
        self.assertEqual(self.store.get_global_settings()["send_delay_seconds"], "1.25")

    def test_fresh_install_defaults_match_expected_settings(self):
        response = self.client.get("/api/settings")
        self.assertEqual(response.status_code, 200)
        settings = response.json["settings"]
        self.assertEqual(settings["smtp_host"], "smtp.cse.iitb.ac.in")
        self.assertEqual(settings["smtp_port"], "25")
        self.assertTrue(settings["smtp_use_tls"])
        self.assertEqual(settings["smtp_username"], "example@cse.iitb.ac.in")
        self.assertFalse(settings["smtp_password_set"])
        self.assertEqual(settings["from_address"], "example@cse.iitb.ac.in")
        self.assertEqual(settings["imap_host"], "imap.cse.iitb.ac.in")
        self.assertEqual(settings["imap_port"], "993")
        self.assertEqual(settings["imap_security"], "SSL_TLS")
        self.assertEqual(settings["imap_username"], "example@cse.iitb.ac.in")
        self.assertFalse(settings["imap_password_set"])
        self.assertEqual(settings["imap_mailbox"], "INBOX")
        self.assertEqual(settings["imap_poll_seconds"], "60")
        self.assertEqual(settings["send_delay_seconds"], "0.5")
        self.assertEqual(settings["batch_size"], "50")
        self.assertEqual(settings["batch_pause_seconds"], "1")
        self.assertEqual(settings["max_upload_bytes"], str(300 * 1024 * 1024))

    def test_settings_test_connection_uses_unsaved_form_values_and_saved_password_fallback(self):
        profile_id = self.client.get("/api/profiles").json["profiles"][0]["id"]
        self.store.save_email_profile(profile_id, "Default", {
            "smtp_host": "smtp.old.test", "smtp_port": 25, "smtp_use_tls": True,
            "smtp_username": "saved@example.test", "smtp_password": "saved-password",
            "from_address": "saved@example.test",
            "imap_host": "imap.old.test", "imap_port": 993, "imap_security": "SSL_TLS",
            "imap_username": "saved@example.test", "imap_password": "saved-password",
            "imap_mailbox": "INBOX", "imap_poll_seconds": 60,
        })

        with patch("app.EmailSender.test_connection", return_value={"ok": True}) as smtp_test, \
             patch("app.IMAPBounceMonitor.test_connection", return_value={"ok": True}) as imap_test:
            res = self.client.post("/api/settings/test-connection", json={
                "profile_id": profile_id,
                "name": "Default",
                "smtp_host": "smtp.new.test", "smtp_port": 587, "smtp_use_tls": True,
                "smtp_username": "new@example.test", "smtp_password": "",
                "from_address": "new@example.test",
                "imap_host": "imap.new.test", "imap_port": 993, "imap_security": "SSL_TLS",
                "imap_username": "new@example.test", "imap_password": "",
                "imap_mailbox": "INBOX", "imap_poll_seconds": 60,
            })

        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json["ok"])
        self.assertIn("smtp.new.test:587", res.json["smtp"]["message"])
        self.assertIn("imap.new.test:993 / INBOX", res.json["imap"]["message"])
        smtp_test.assert_called_once()
        imap_test.assert_called_once()
        # Testing must not overwrite the saved profile in SQLite
        self.assertEqual(self.store.get_email_profile(profile_id)["smtp_host"], "smtp.old.test")

    def test_settings_test_connection_translates_auth_and_dns_errors_to_plain_english(self):
        with patch("app.EmailSender.test_connection", side_effect=smtplib.SMTPAuthenticationError(535, b"Auth failed")), \
             patch("app.IMAPBounceMonitor.test_connection", side_effect=socket.gaierror(8, "nodename")):
            res = self.client.post("/api/settings/test-connection", json={
                "name": "Default",
                "smtp_host": "smtp.example.test", "smtp_port": 25, "smtp_use_tls": True,
                "smtp_username": "user@example.test", "smtp_password": "wrong",
                "from_address": "user@example.test",
                "imap_host": "imap.typo.test", "imap_port": 993, "imap_security": "SSL_TLS",
                "imap_username": "user@example.test", "imap_password": "wrong",
                "imap_mailbox": "INBOX", "imap_poll_seconds": 60,
            })

        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json["ok"])
        self.assertIn("Login rejected", res.json["smtp"]["message"])
        self.assertIn("Could not find host imap.typo.test", res.json["imap"]["message"])

    def test_settings_self_test_email_sends_to_profile_address(self):
        with patch("app.EmailSender.send") as send_mock:
            res = self.client.post("/api/settings/test-email", json={
                "name": "Default",
                "smtp_host": "smtp.example.test", "smtp_port": 25, "smtp_use_tls": True,
                "smtp_username": "user@example.test", "smtp_password": "secret",
                "from_address": "user@example.test",
                "imap_host": "imap.example.test", "imap_port": 993, "imap_security": "SSL_TLS",
                "imap_username": "user@example.test", "imap_password": "secret",
                "imap_mailbox": "INBOX", "imap_poll_seconds": 60,
            })

        self.assertEqual(res.status_code, 200)
        self.assertIn("Test email sent to user@example.test", res.json["message"])
        send_mock.assert_called_once()
        self.assertEqual(send_mock.call_args.kwargs["to_address"], "user@example.test")

    def test_settings_self_test_email_accepts_sender_display_name(self):
        with patch("app.EmailSender.send") as send_mock:
            res = self.client.post("/api/settings/test-email", json={
                "name": "Default",
                "smtp_host": "smtp.example.test", "smtp_port": 25, "smtp_use_tls": True,
                "smtp_username": "user@example.test", "smtp_password": "secret",
                "from_address": "CS101 Course Staff <user@example.test>",
                "imap_host": "imap.example.test", "imap_port": 993, "imap_security": "SSL_TLS",
                "imap_username": "user@example.test", "imap_password": "secret",
                "imap_mailbox": "INBOX", "imap_poll_seconds": 60,
            })

        self.assertEqual(res.status_code, 200)
        self.assertIn("Test email sent to user@example.test", res.json["message"])
        self.assertEqual(send_mock.call_args.kwargs["to_address"], "user@example.test")


class BounceMonitorLifecycleTests(unittest.TestCase):
    def test_start_clears_stop_signal_when_thread_is_still_alive(self):
        monitor = IMAPBounceMonitor(None)
        monitor.configured = Mock(return_value=True)
        monitor.thread = Mock()
        monitor.thread.is_alive.return_value = True
        monitor.stop_event.set()

        self.assertTrue(monitor.start())
        self.assertFalse(monitor.stop_event.is_set())


if __name__ == "__main__":
    unittest.main()
