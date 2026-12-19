import unittest
from email.utils import parsedate_to_datetime

from email_sender import EmailSender, html_to_plain_text, wrap_html_document


class EmailSenderFormattingTests(unittest.TestCase):
    def test_emoji_email_includes_headers_matching_plain_text_and_quoted_printable(self):
        sender = EmailSender(
            "smtp.example.test", 587, "staff@example.test", "secret",
            "Course Staff <staff@example.test>", use_tls=True,
        )
        html_body = (
            "<p>Dear Learners,</p>"
            "<p>🚀 <strong>What will you get?</strong></p>"
            "<ul><li>💻 8 Weekly Hands-on Labs</li><li>🐍 Learn Python</li></ul>"
            "<p>Register: <a href=\"https://example.test/register\">https://example.test/register</a></p>"
            "<p>Details: <a href=\"https://example.test/course/\">Course Page</a></p>"
        )

        msg = sender.build_message(
            "learner@example.test",
            "8-Week Online Python Programming Course",
            html_body,
        )

        self.assertTrue(msg["Date"])
        parsedate_to_datetime(msg["Date"])

        self.assertTrue(msg["Message-ID"])
        self.assertTrue(msg["Message-ID"].startswith("<"))
        self.assertTrue(msg["Message-ID"].endswith("@example.test>"))

        plain_part = msg.get_body(preferencelist=("plain",))
        html_part = msg.get_body(preferencelist=("html",))
        self.assertIsNotNone(plain_part)
        self.assertIsNotNone(html_part)

        self.assertEqual(plain_part["Content-Transfer-Encoding"], "quoted-printable")
        self.assertEqual(html_part["Content-Transfer-Encoding"], "quoted-printable")

        plain_text = plain_part.get_content()
        self.assertNotIn("HTML-capable email client", plain_text)
        self.assertIn("Dear Learners,", plain_text)
        self.assertIn("🚀 What will you get?", plain_text)
        self.assertIn("- 💻 8 Weekly Hands-on Labs", plain_text)
        self.assertIn("https://example.test/register", plain_text)
        self.assertNotIn("(https://example.test/register)", plain_text)
        self.assertIn("Course Page (https://example.test/course/)", plain_text)

        html_text = html_part.get_content()
        self.assertIn("<!DOCTYPE html>", html_text)
        self.assertIn("<html>", html_text)
        self.assertIn("🚀 <strong>What will you get?</strong>", html_text)

    def test_wrap_html_document_does_not_double_wrap(self):
        full = "<html><body><p>Already wrapped</p></body></html>"
        self.assertEqual(wrap_html_document(full), full)

    def test_wrap_html_document_normalizes_quill_paragraph_margins(self):
        quill_html = (
            '<p>Line 1</p>'
            '<p><br></p>'
            '<p style="margin-bottom: 16px; color: #333;">Line 2</p>'
            '<pre>code</pre>'
        )
        wrapped = wrap_html_document(quill_html)
        self.assertIn('<p style="margin:0;">Line 1</p>', wrapped)
        self.assertIn('<p style="margin:0;"><br></p>', wrapped)
        self.assertIn('<p style="margin:0; color: #333;">Line 2</p>', wrapped)
        self.assertIn('<pre>code</pre>', wrapped)
        self.assertNotIn('margin-bottom', wrapped)

    def test_plain_text_collapses_quill_blank_paragraph_to_single_blank_line(self):
        quill_html = "<p>Line 1</p><p><br></p><p>Line 2</p>"
        self.assertEqual(html_to_plain_text(quill_html), "Line 1\n\nLine 2")

    def test_html_to_plain_text_ignores_style_and_script_tags(self):
        html = "<style>p { color: red; }</style><p>Hello <b>World</b></p><script>alert(1)</script>"
        self.assertEqual(html_to_plain_text(html), "Hello World")

    def test_attachments_preserved_with_multipart_alternative(self):
        sender = EmailSender(
            "smtp.example.test", 587, "staff@example.test", "secret",
            "staff@example.test", use_tls=True,
        )
        msg = sender.build_message(
            "student@example.test",
            "Grades",
            "<p>Your report is attached 📄</p>",
            attachments=[{
                "content": b"%PDF-1.4 sample",
                "maintype": "application",
                "subtype": "pdf",
                "filename": "report.pdf",
            }],
        )

        attachments = list(msg.iter_attachments())
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].get_filename(), "report.pdf")
        self.assertEqual(msg.get_body(preferencelist=("plain",)).get_content().strip(),
                         "Your report is attached 📄")


if __name__ == "__main__":
    unittest.main()
