import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import digest_transport as transport


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.file = self.root / "approved.pptm"
        self.data = b"already validated file bytes"
        self.file.write_bytes(self.data)
        self.record = {"schema": "cm21-digest-attachment/1", "mime_type": transport.MIME,
                       "attachment_path": str(self.file),
                       "content": {"sha256": hashlib.sha256(self.data).hexdigest(),
                                   "bytes": len(self.data)}}
        self.manifest = self.root / "manifest.json"

    def check(self, inferred=transport.MIME):
        self.manifest.write_text(json.dumps(self.record))
        with mock.patch.object(transport.mimetypes, "guess_type", return_value=(inferred, None)):
            return transport.check(self.manifest)

    def test_exact_verified_file_and_explicit_raw_verification_requirement(self):
        result = self.check(transport.MIME.lower())
        self.assertEqual(result["attachment_files"], [str(self.file)])
        self.assertTrue(result["raw_sent_verification_required"])
        self.assertEqual(self.file.read_bytes(), self.data)

    def test_missing_or_generic_host_mime_blocks_before_sending(self):
        for mime in (None, "application/octet-stream", "application/zip"):
            with self.subTest(mime=mime), self.assertRaises(ValueError):
                self.check(mime)

    def test_modified_bytes_are_rejected_even_with_correct_mime(self):
        self.file.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.check()

    def test_wrong_prepared_type_and_renamed_extension_are_rejected(self):
        self.record["mime_type"] = "application/octet-stream"
        with self.assertRaises(ValueError):
            self.check()
        self.record["mime_type"] = transport.MIME
        other = self.root / "renamed.pptx"
        self.file.rename(other)
        self.record["attachment_path"] = str(other)
        with self.assertRaises(ValueError):
            self.check()

    def test_unknown_manifest_is_rejected(self):
        self.record["schema"] = "unrelated"
        with self.assertRaises(ValueError):
            self.check()


if __name__ == "__main__":
    unittest.main()
