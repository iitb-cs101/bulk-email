import io
import unittest

import app as app_module


class CsvParsingTests(unittest.TestCase):
    def test_single_column_email_csv_does_not_misdetect_letter_as_delimiter(self):
        csv_bytes = (
            "Email\n"
            "student1@example.ac.in\n"
            "student2@example.ac.in\n"
            "student3@example.ac.in\n"
        ).encode("utf-8")

        headers, rows = app_module.parse_csv(io.BytesIO(csv_bytes))

        self.assertEqual(headers, ["Email"])
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["Email"], "student1@example.ac.in")

    def test_empty_trailing_columns_are_ignored(self):
        csv_bytes = (
            "Email,Name\n"
            "alice@example.test,Alice,,\n"
            "bob@example.test,Bob\n"
        ).encode("utf-8")

        headers, rows = app_module.parse_csv(io.BytesIO(csv_bytes))

        self.assertEqual(headers, ["Email", "Name"])
        self.assertEqual(rows, [
            {"Email": "alice@example.test", "Name": "Alice"},
            {"Email": "bob@example.test", "Name": "Bob"},
        ])

    def test_non_empty_extra_columns_raise_clear_error_with_row_number(self):
        csv_bytes = (
            "Email,Name\n"
            "alice@example.test,Alice\n"
            "bob@example.test,Bob,ExtraValue\n"
        ).encode("utf-8")

        with self.assertRaisesRegex(ValueError, "Row 3 has extra column"):
            app_module.parse_csv(io.BytesIO(csv_bytes))

    def test_semicolon_delimited_csv_still_parses(self):
        csv_bytes = (
            "Email;Name\n"
            "alice@example.test;Alice\n"
        ).encode("utf-8")

        headers, rows = app_module.parse_csv(io.BytesIO(csv_bytes))

        self.assertEqual(headers, ["Email", "Name"])
        self.assertEqual(rows, [{"Email": "alice@example.test", "Name": "Alice"}])

    def test_upload_endpoint_returns_first_3_rows_and_detects_bad_and_duplicate_emails(self):
        client = app_module.app.test_client()
        csv_bytes = (
            "Email,Name\n"
            "alice@example.test,Alice\n"
            "not-an-email,Bad\n"
            "ALICE@example.test,Alice Duplicate\n"
            ",Missing\n"
            "bob@example.test,Bob\n"
        ).encode("utf-8")

        res = client.post(
            "/api/upload",
            data={"csv": (io.BytesIO(csv_bytes), "students.csv")},
            content_type="multipart/form-data",
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        )

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json["row_count"], 5)
        self.assertEqual(len(res.json["preview"]), 3)
        check = res.json["email_check"]
        self.assertEqual(check["blank_rows"], [5])
        self.assertEqual(check["invalid"], [{"row": 3, "email": "not-an-email"}])
        self.assertEqual(check["duplicates"], [{"email": "alice@example.test", "rows": [2, 4]}])


if __name__ == "__main__":
    unittest.main()
