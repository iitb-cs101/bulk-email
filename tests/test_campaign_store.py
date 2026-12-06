import tempfile
import unittest
from pathlib import Path

from campaign_store import CampaignStore


class CampaignStoreTests(unittest.TestCase):
    def test_save_load_preserves_rows_and_attachments(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "campaign_data"
            db = Path(tmp) / "test.sqlite3"
            store = CampaignStore(root, db)
            common = {"filename": "instructions.pdf", "content": b"common-pdf",
                      "maintype": "application", "subtype": "pdf", "size": 10}
            personal = {"filename": "A001.pdf", "content": b"student-pdf",
                        "maintype": "application", "subtype": "pdf", "size": 11}
            job = {
                "headers": ["CandidateID", "Email", "Name"],
                "rows": [{"CandidateID": "A001", "Email": "a@example.test", "Name": "A"}],
                "filename": "recipients.csv", "common_attachments": [common],
                "personalised_files": [personal], "personalised_mapping": {0: [personal]},
                "attachment_identifier": "CandidateID",
                "attachment_report": {"unmatched": [], "ambiguous": []},
                "additional_data_reports": [{"filename": "lab.csv", "matched": 1, "missing_count": 0, "columns_added": ["LabVenue"]}],
            }
            campaign_id = store.save("Recruitment shortlist", job, "Hello {{Name}}", "<p>Hi</p>")
            loaded = store.load(campaign_id)
            self.assertEqual(loaded["campaign"]["name"], "Recruitment shortlist")
            self.assertEqual(loaded["job"]["rows"], job["rows"])
            self.assertEqual(loaded["job"]["common_attachments"][0]["content"], b"common-pdf")
            self.assertEqual(loaded["job"]["personalised_mapping"][0][0]["content"], b"student-pdf")
            self.assertEqual(loaded["job"]["additional_data_reports"][0]["filename"], "lab.csv")
            self.assertEqual(len(store.list_campaigns()), 1)

    def test_delete_campaign_keeps_send_history_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = CampaignStore(Path(tmp) / "campaign_data", Path(tmp) / "test.sqlite3")
            job = {"headers": ["Email"], "rows": [{"Email": "a@example.test"}],
                   "common_attachments": [], "personalised_files": [],
                   "personalised_mapping": {}, "filename": "a.csv"}
            campaign_id = store.save("Test", job, "Subject", "Body")
            store.add_send_run("run-1", campaign_id, "Test", 1)
            store.delete(campaign_id)
            self.assertEqual(store.list_campaigns(), [])
            self.assertIsNone(store.get_run("run-1")["campaign_id"])


if __name__ == "__main__":
    unittest.main()
