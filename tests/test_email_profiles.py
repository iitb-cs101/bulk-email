import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app as app_module
from campaign_store import CampaignStore
from email_sender import EmailSender
from imap_bounce_monitor import IMAPBounceMonitor


class EmailProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.store = CampaignStore(root / "campaign_data", root / "database.sqlite3")
        self.store_patch = patch.object(app_module, "store", self.store)
        self.store_patch.start()
        default_profile = self.store.save_email_profile("a" * 32, "Default", {
            "smtp_host": "smtp.primary.test", "smtp_port": 587, "smtp_use_tls": True,
            "smtp_username": "primary@example.test", "smtp_password": "smtp-secret",
            "from_address": "primary@example.test", "imap_host": "imap.primary.test",
            "imap_port": 993, "imap_security": "SSL_TLS", "imap_username": "primary@example.test",
            "imap_password": "imap-secret", "imap_mailbox": "INBOX", "imap_poll_seconds": 60,
        })
        self.store.set_default_email_profile(default_profile["id"])
        self.monitors_patch = patch.object(app_module, "profile_bounce_monitors", {})
        self.monitors_patch.start()
        self.sync_patch = patch.object(app_module, "sync_profile_bounce_monitors")
        self.sync_patch.start()
        self.jobs_patch = patch.object(app_module, "jobs", {})
        self.jobs_patch.start()
        self.client = app_module.app.test_client()

    def tearDown(self):
        self.jobs_patch.stop()
        self.sync_patch.stop()
        self.monitors_patch.stop()
        self.store_patch.stop()
        self.temp.cleanup()

    def test_profiles_keep_passwords_private_and_preserve_blank_password_updates(self):
        response = self.client.get("/api/profiles")
        self.assertEqual(response.status_code, 200)
        default_profile = response.json["profiles"][0]
        self.assertTrue(default_profile["smtp_password_set"])
        self.assertTrue(default_profile["imap_password_set"])
        self.assertNotIn("smtp-secret", response.get_data(as_text=True))
        self.assertNotIn("imap-secret", response.get_data(as_text=True))

        created = self.client.post("/api/profiles", json={
            "name": "Secondary", "clone_from_id": default_profile["id"],
        })
        self.assertEqual(created.status_code, 201)
        profile = created.json["profile"]
        update = dict(profile)
        update.update({
            "name": "Secondary sender", "smtp_username": "secondary@example.test",
            "from_address": "secondary@example.test", "smtp_password": "",
            "clear_smtp_password": False, "imap_password": "", "clear_imap_password": False,
        })
        saved = self.client.put(f"/api/profiles/{profile['id']}", json=update)

        self.assertEqual(saved.status_code, 200)
        stored = self.store.get_email_profile(profile["id"])
        self.assertEqual(stored["smtp_username"], "secondary@example.test")
        self.assertEqual(stored["smtp_password"], "smtp-secret")
        self.assertEqual(stored["imap_password"], "imap-secret")
        self.assertNotIn("smtp_password", saved.json["profile"])

    def test_profile_passwords_can_be_cleared_independently(self):
        profile = self.client.get("/api/profiles").json["profiles"][0]
        update = dict(profile)
        update.update({
            "smtp_password": "", "clear_smtp_password": True,
            "imap_password": "", "clear_imap_password": False,
        })

        response = self.client.put(f"/api/profiles/{profile['id']}", json=update)

        self.assertEqual(response.status_code, 200)
        stored = self.store.get_email_profile(profile["id"])
        self.assertEqual(stored["smtp_password"], "")
        self.assertEqual(stored["imap_password"], "imap-secret")

    def test_selected_profile_is_persisted_with_send_run(self):
        profiles = self.client.get("/api/profiles").json["profiles"]
        primary_id = profiles[0]["id"]
        secondary = self.client.post("/api/profiles", json={
            "name": "Second account", "clone_from_id": primary_id,
        }).json["profile"]
        app_module.jobs["upload-token"] = {
            "reviewed": True,
            "headers": ["Email"],
            "rows": [{"Email": "recipient@example.test"}],
            "attachment_report": {},
            "common_attachments": [],
            "personalised_mapping": {},
        }

        with patch.object(app_module, "start_durable_worker") as start_worker:
            response = self.client.post("/api/send", json={
                "token": "upload-token", "body": "<p>Hello</p>", "subject": "Test",
                "profile_id": secondary["id"],
            })

        self.assertEqual(response.status_code, 200)
        run = self.store.get_run(response.json["job_id"])
        self.assertEqual(run["profile_id"], secondary["id"])
        self.assertEqual(run["profile_name"], "Second account")
        start_worker.assert_called_once_with(run["id"])

    def test_email_sender_uses_profile_sender_address(self):
        profile = {
            "smtp_host": "smtp.example.test", "smtp_port": 587,
            "smtp_username": "sender@example.test", "smtp_password": "secret",
            "from_address": "alias@example.test", "smtp_use_tls": 1,
        }

        sender = EmailSender.from_profile(profile)

        self.assertEqual(sender.from_address, "alias@example.test")
        self.assertEqual(sender.host, "smtp.example.test")

    def test_smtp_uses_certificate_verifying_tls(self):
        sender = EmailSender(
            "smtp.example.test", 587, "sender@example.test", "secret",
            "sender@example.test", use_tls=True,
        )
        with patch("email_sender.smtplib.SMTP") as smtp_factory:
            sender.send("recipient@example.test", "Subject", "<p>Hello</p>")

        context = smtp_factory.return_value.__enter__.return_value.starttls.call_args.kwargs["context"]
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_smtp_tls_cannot_be_disabled_for_authenticated_profiles(self):
        profile = {
            "smtp_host": "smtp.example.test", "smtp_port": 587,
            "smtp_username": "sender@example.test", "smtp_password": "secret",
            "from_address": "sender@example.test", "smtp_use_tls": False,
        }

        with self.assertRaisesRegex(RuntimeError, "Enable SMTP TLS"):
            EmailSender.from_profile(profile)

    def test_imap_uses_certificate_verifying_tls(self):
        config = {
            "host": "imap.example.test", "port": 993, "security": "SSL_TLS",
            "username": "sender@example.test", "password": "secret",
            "mailbox": "INBOX", "interval": 60,
        }
        client = Mock()
        client.select.return_value = ("OK", [])
        monitor = IMAPBounceMonitor(None, lambda: config)

        with patch("imap_bounce_monitor.imaplib.IMAP4_SSL", return_value=client) as imap_factory:
            monitor._connect()

        context = imap_factory.call_args.kwargs["ssl_context"]
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_bounce_monitor_only_updates_runs_from_its_profile(self):
        primary_id = self.client.get("/api/profiles").json["profiles"][0]["id"]
        second_profile = self.client.post("/api/profiles", json={
            "name": "Second account", "clone_from_id": primary_id,
        }).json["profile"]
        for run_id, profile_id, name in (
            ("a" * 32, primary_id, "Default"),
            ("b" * 32, second_profile["id"], "Second account"),
        ):
            self.store.create_durable_run(
                run_id, None, None, [{"Email": "same@example.test"}], "<p>Hi</p>", "Subject",
                [], {}, profile_id, name,
            )
            self.store.set_recipient(run_id, 0, "sent")

        monitor = IMAPBounceMonitor(self.store, profile_id=primary_id)
        monitor._mark_latest_matching_run("same@example.test", "Mailbox unavailable")

        self.assertEqual(self.store.recipient_rows("a" * 32)[0]["status"], "bounced")
        self.assertEqual(self.store.recipient_rows("b" * 32)[0]["status"], "sent")

    def test_profile_used_by_recoverable_run_cannot_be_deleted(self):
        primary_id = self.client.get("/api/profiles").json["profiles"][0]["id"]
        second_profile = self.client.post("/api/profiles", json={
            "name": "Second account", "clone_from_id": primary_id,
        }).json["profile"]
        run_id = "c" * 32
        self.store.create_durable_run(
            run_id, None, None, [{"Email": "recipient@example.test"}], "<p>Hi</p>", "Subject",
            [], {}, second_profile["id"], "Second account",
        )
        self.store.set_run_status(run_id, "paused")

        response = self.client.delete(f"/api/profiles/{second_profile['id']}")

        self.assertEqual(response.status_code, 409)
        self.assertIsNotNone(self.store.get_email_profile(second_profile["id"]))

    def test_create_profile_directly_with_full_settings_does_not_copy_existing_password(self):
        response = self.client.post("/api/profiles", json={
            "name": "Course Staff",
            "smtp_host": "smtp.course.test", "smtp_port": 587, "smtp_use_tls": True,
            "smtp_username": "course@example.test", "smtp_password": "",
            "from_address": "course@example.test",
            "imap_host": "imap.course.test", "imap_port": 993, "imap_security": "SSL_TLS",
            "imap_username": "course@example.test", "imap_password": "",
            "imap_mailbox": "INBOX", "imap_poll_seconds": 60,
        })

        self.assertEqual(response.status_code, 201)
        created = response.json["profile"]
        self.assertEqual(created["name"], "Course Staff")
        self.assertEqual(created["smtp_host"], "smtp.course.test")
        self.assertEqual(created["smtp_username"], "course@example.test")
        self.assertFalse(created["smtp_password_set"])
        self.assertFalse(created["imap_password_set"])
        stored = self.store.get_email_profile(created["id"])
        self.assertEqual(stored["smtp_password"], "")
        self.assertEqual(stored["imap_password"], "")


if __name__ == "__main__":
    unittest.main()
