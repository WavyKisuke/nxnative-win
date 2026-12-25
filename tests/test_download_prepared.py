#!/usr/bin/env python3
"""Synthetic tests for win/download_prepared.py (no network, no game data)."""
import io
import sys
import tarfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "win"))
import download_prepared as dl


class FakeResp:
    def __init__(self, body, ctype="application/octet-stream", url="https://x.test/f"):
        self._buf = io.BytesIO(body)
        self.headers = {"Content-Type": ctype}
        self._url = url

    def read(self, n=-1):
        return self._buf.read(n)

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def tar_bytes():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        data = b"hello"
        info = tarfile.TarInfo("a.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def zip_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.txt", "hello")
    return buf.getvalue()


class Validate(unittest.TestCase):
    def test_https_ok(self):
        self.assertEqual(dl.validate_url("https://example.com/g.tar.zst?token=abc").hostname,
                         "example.com")

    def test_rejects_http_credentials_and_space(self):
        for bad in ("http://example.com/g.tar", "https://user:pass@example.com/g.tar",
                    "https://example.com/a b.tar", "", "example.com/g.tar"):
            with self.assertRaises(dl.DownloadError):
                dl.validate_url(bad)


class Drive(unittest.TestCase):
    def test_share_link_forms(self):
        for url in ("https://drive.google.com/file/d/AbC_123-xyz/view?usp=sharing",
                    "https://drive.google.com/open?id=AbC_123-xyz",
                    "https://drive.google.com/uc?id=AbC_123-xyz&export=download"):
            self.assertEqual(dl.drive_file_id(urllib.parse.urlsplit(url)), "AbC_123-xyz")

    def test_non_drive(self):
        self.assertIsNone(dl.drive_file_id(
            urllib.parse.urlsplit("https://example.com/file/d/AbC_123")))


class Sniff(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(dl.sniff_kind(b"\x28\xb5\x2f\xfd" + b"\0" * 600), "tar.zst")
        self.assertEqual(dl.sniff_kind(zip_bytes()[:512]), "zip")
        self.assertEqual(dl.sniff_kind(b"\x1f\x8b\x08" + b"\0" * 600), "tar.gz")
        self.assertEqual(dl.sniff_kind(tar_bytes()[:512]), "tar")
        self.assertIsNone(dl.sniff_kind(b"<html>" + b" " * 600))


class Interstitial(unittest.TestCase):
    def test_form_follow(self):
        html = ('<form action="https://drive.usercontent.google.com/download" '
                'method="get"><input type="hidden" name="id" value="X1">'
                '<input type="hidden" name="confirm" value="t">'
                '<input type="hidden" name="uuid" value="u-2"></form>')
        url = dl.interstitial_url(html, "https://drive.google.com/uc?id=X1")
        self.assertTrue(url.startswith("https://drive.usercontent.google.com/download?"))
        self.assertIn("uuid=u-2", url)

    def test_no_form(self):
        self.assertIsNone(dl.interstitial_url("<html>nope</html>", "https://x.test/"))


class Download(unittest.TestCase):
    def run_download(self, responses, url="https://example.com/g?token=secret"):
        calls = []

        def fake_open(opener, target):
            calls.append(target)
            return responses.pop(0)

        orig = dl._open
        dl._open = fake_open
        try:
            import tempfile
            dest = Path(tempfile.mkdtemp()) / "archive"
            total, kind = dl.download(url, dest)
            return total, kind, dest.read_bytes(), calls
        finally:
            dl._open = orig

    def test_direct_tar(self):
        body = tar_bytes()
        total, kind, saved, calls = self.run_download([FakeResp(body)])
        self.assertEqual((total, kind, saved), (len(body), "tar", body))

    def test_drive_link_rewritten_and_interstitial_followed(self):
        body = zip_bytes()
        html = ('<form action="https://drive.usercontent.google.com/download">'
                '<input name="id" value="F1"><input name="confirm" value="t"></form>')
        total, kind, saved, calls = self.run_download(
            [FakeResp(html.encode(), "text/html"), FakeResp(body)],
            url="https://drive.google.com/file/d/F1/view?usp=sharing")
        self.assertEqual(kind, "zip")
        self.assertIn("drive.usercontent.google.com", calls[0])
        self.assertIn("confirm=t", calls[0])
        self.assertIn("id=F1", calls[1])

    def test_html_landing_page_refused_without_leaking_query(self):
        with self.assertRaises(dl.DownloadError) as ctx:
            self.run_download([FakeResp(b"<html>landing</html>", "text/html")])
        self.assertNotIn("secret", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
