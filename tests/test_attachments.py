import io
import tarfile
import unittest
import zipfile

from attachments import build_mapping, unpack_archive


class AttachmentArchiveTests(unittest.TestCase):
    files = [("260010001.pdf", b"pdf-one"), ("260010002.txt", b"text-two")]

    def make_archive(self, archive_type):
        stream = io.BytesIO()
        if archive_type == "zip":
            with zipfile.ZipFile(stream, "w") as archive:
                for name, content in self.files:
                    archive.writestr("nested/" + name, content)
        else:
            modes = {"tar": "w", "tgz": "w:gz", "tbz2": "w:bz2", "txz": "w:xz"}
            with tarfile.open(fileobj=stream, mode=modes[archive_type]) as archive:
                for name, content in self.files:
                    info = tarfile.TarInfo("nested/" + name)
                    info.size = len(content)
                    archive.addfile(info, io.BytesIO(content))
        return stream.getvalue()

    def test_supported_archive_formats(self):
        for archive_type in ("zip", "tar", "tgz", "tbz2", "txz"):
            with self.subTest(archive_type=archive_type):
                result = unpack_archive("files." + archive_type, self.make_archive(archive_type))
                self.assertEqual([x["filename"] for x in result], [x[0] for x in self.files])

    def test_exact_identifier_mapping(self):
        rows = [
            {"RollNumber": "260010001", "Email": "one@example.test"},
            {"RollNumber": "260010002", "Email": "two@example.test"},
        ]
        files = [{"filename": name, "content": content} for name, content in self.files]
        result = build_mapping(rows, "RollNumber", files)
        self.assertEqual(len(result["mapping"][0]), 1)
        self.assertEqual(len(result["mapping"][1]), 1)
        self.assertFalse(result["unmatched"])
        self.assertFalse(result["ambiguous"])

    def test_duplicate_identifier_is_ambiguous(self):
        rows = [{"CandidateID": "A17"}, {"CandidateID": "A17"}]
        result = build_mapping(rows, "CandidateID", [{"filename": "A17.pdf", "content": b"x"}])
        self.assertEqual(len(result["ambiguous"]), 1)
        self.assertFalse(result["mapping"][0])

    def test_unmatched_files_are_reported(self):
        rows = [{"RollNumber": "260010001"}]
        result = build_mapping(rows, "RollNumber", [{"filename": "unknown.pdf", "content": b"x"}])
        self.assertEqual(result["unmatched"], ["unknown.pdf"])


if __name__ == "__main__":
    unittest.main()
