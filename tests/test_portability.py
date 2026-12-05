import os
import unicodedata
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT_EXT = {".py", ".md", ".json", ".toml", ".txt", ".js", ".yml", ".yaml", ".gitattributes"}


def walk():
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d not in {".git", "__pycache__", ".venv"}]
        for f in fn:
            yield Path(dp) / f


class PortabilityTests(unittest.TestCase):
    """Guards that keep the repo usable on macOS / Linux, not just Windows."""

    def test_text_files_use_lf(self):
        bad = []
        for p in walk():
            if p.suffix.lower() not in TEXT_EXT and p.name != ".gitattributes":
                continue
            data = p.read_bytes()
            if b"\r\n" in data:
                bad.append(str(p.relative_to(ROOT)))
        self.assertEqual(bad, [], "CRLF found (use LF): %s" % bad)

    def test_no_bom_outside_csv(self):
        bad = []
        for p in walk():
            if p.suffix.lower() == ".csv":
                continue
            if p.suffix.lower() not in TEXT_EXT and p.name != ".gitattributes":
                continue
            if p.read_bytes().startswith(b"\xef\xbb\xbf"):
                bad.append(str(p.relative_to(ROOT)))
        self.assertEqual(bad, [], "UTF-8 BOM found: %s" % bad)

    def test_filenames_are_nfc(self):
        bad = [str(p.relative_to(ROOT)) for p in walk()
               if unicodedata.normalize("NFC", p.name) != p.name]
        self.assertEqual(bad, [], "non-NFC filenames (macOS will see different names): %s" % bad)

    def test_no_case_only_collisions(self):
        seen = {}
        for p in walk():
            key = str(p.relative_to(ROOT)).lower()
            if key in seen and seen[key] != str(p):
                self.fail("case-only collision: %s vs %s" % (seen[key], p))
            seen[key] = str(p)


if __name__ == "__main__":
    unittest.main()
