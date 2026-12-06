import unittest
from bounce_utils import extract_bounce_details, human_bounce_reason


class BounceParsingTests(unittest.TestCase):
    def test_extracts_postfix_bounce_from_plain_text(self):
        text = (
            "Final-Recipient: rfc822; firya87@gmail.com.comdotha\n"
            "Action: failed\nStatus: 5.4.4\n"
            "Diagnostic-Code: X-Postfix; Host or domain name not found. "
            "Name service error for name=gmail.comdotha type=A: Host not found\n"
        )
        recipient, diagnostic, status = extract_bounce_details(text.encode(), text)
        self.assertEqual(recipient, "firya87@gmail.com.comdotha")
        self.assertEqual(status, "5.4.4")
        self.assertIn("Host or domain name not found", diagnostic)
        self.assertIn("domain could not be found", human_bounce_reason(diagnostic, status))

    def test_unknown_reason_is_still_human_readable(self):
        self.assertIn("mail server returned", human_bounce_reason("", "5.7.1"))


if __name__ == "__main__":
    unittest.main()
