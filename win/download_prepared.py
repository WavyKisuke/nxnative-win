#!/usr/bin/env python3
"""Download a prepared game archive from a direct https link.

Used by the universal IPA workflow when prepared_build_url is given
instead of a WavyKisuke/Ports release tag. The URL is read from an
environment variable (never argv, so it cannot land in a process list
or a step's command echo) and is never printed: logs name only the
host, the byte count and the detected archive kind. The query string
may carry a download token, so it is masked with ::add-mask:: before
anything else can echo it.

Supported links:
- any direct https URL serving one archive file
  (.tar.zst / .tar / .tar.gz / .zip; the kind is sniffed from magic
  bytes, so extension-less links work too)
- Google Drive share links (drive.google.com/file/d/<id>/...,
  drive.google.com/open?id=<id>, .../uc?id=<id>): rewritten to the
  usercontent download endpoint, and the large-file virus-scan
  interstitial (an HTML form) is followed once if Drive serves it.
  The file must be shared "anyone with the link"; Drive's per-file
  download quota can still refuse very popular/large files.

Writes PREPARED_ARCHIVE (path) and PREPARED_ARCHIVE_KIND
(tar.zst|tar|tar.gz|zip) to --github-env, or stdout as KEY=VALUE.
Exit 0 on success, 1 on a download/validation error.
"""
import argparse
import http.cookiejar
import os
import re
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

CHUNK = 8 << 20
USER_AGENT = "Mozilla/5.0 (compatible; nxnative-universal-workflow)"
DRIVE_HOSTS = {"drive.google.com", "docs.google.com"}


class DownloadError(Exception):
    pass


def validate_url(url):
    """Return the parsed URL, or raise DownloadError. https only, no
    embedded credentials (user:pass@host), no whitespace."""
    if not url or any(c.isspace() for c in url):
        raise DownloadError("prepared_build_url is empty or contains whitespace.")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        raise DownloadError("prepared_build_url must be an https link.")
    if not parsed.hostname:
        raise DownloadError("prepared_build_url has no host.")
    if parsed.username or parsed.password:
        raise DownloadError(
            "prepared_build_url must not embed credentials (user:pass@host); "
            "use a public or token-in-query link instead.")
    return parsed


def drive_file_id(parsed):
    """Google Drive file id from a share link, else None."""
    if parsed.hostname not in DRIVE_HOSTS:
        return None
    m = re.search(r"/file/d/([A-Za-z0-9_-]+)", parsed.path)
    if m:
        return m.group(1)
    ids = urllib.parse.parse_qs(parsed.query).get("id")
    if ids and re.fullmatch(r"[A-Za-z0-9_-]+", ids[0]):
        return ids[0]
    return None


def drive_download_url(file_id):
    return ("https://drive.usercontent.google.com/download?id="
            + urllib.parse.quote(file_id) + "&export=download&confirm=t")


class _FormParser(HTMLParser):
    """First form's action + hidden fields (Drive's confirm page)."""

    def __init__(self):
        super().__init__()
        self.action = None
        self.fields = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and self.action is None:
            self.action = a.get("action")
        elif tag == "input" and a.get("name"):
            self.fields[a["name"]] = a.get("value", "")


def interstitial_url(html, base):
    """Follow-up download URL from a Drive virus-scan/confirm page."""
    parser = _FormParser()
    parser.feed(html)
    if parser.action:
        query = urllib.parse.urlencode(parser.fields)
        return urllib.parse.urljoin(base, parser.action) + (
            ("?" + query) if query else "")
    m = re.search(r'href="(/uc\?[^"]*confirm=[^"]*)"', html)
    if m:
        return urllib.parse.urljoin(base, m.group(1).replace("&amp;", "&"))
    return None


def sniff_kind(head):
    """Archive kind from magic bytes (head = first >=512 bytes)."""
    if head[:4] == b"\x28\xb5\x2f\xfd":
        return "tar.zst"
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        return "zip"
    if head[:3] == b"\x1f\x8b\x08":
        return "tar.gz"
    if len(head) > 262 and head[257:262] == b"ustar":
        return "tar"
    return None


def _open(opener, url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return opener.open(req, timeout=120)


def download(url, dest):
    """Stream url to dest; return (bytes, kind). Follows one Drive
    interstitial. Raises DownloadError with a token-free message."""
    parsed = validate_url(url)
    file_id = drive_file_id(parsed)
    target = drive_download_url(file_id) if file_id else url
    host = urllib.parse.urlsplit(target).hostname
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    for attempt in (1, 2):
        try:
            resp = _open(opener, target)
        except Exception as exc:  # HTTPError/URLError: message may hold the URL
            code = getattr(exc, "code", None)
            raise DownloadError(
                f"download from {host} failed"
                + (f" (HTTP {code})" if code else f" ({type(exc).__name__})")
                + "; check the link is public and not expired.")
        with resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            head = resp.read(512)
            kind = sniff_kind(head)
            if kind is None and "text/html" in ctype and attempt == 1:
                html = head.decode("utf-8", "replace") + resp.read(
                    1 << 20).decode("utf-8", "replace")
                follow = interstitial_url(html, resp.geturl())
                if follow:
                    print(f"[download] {host} served a confirm page; following it")
                    target = follow
                    host = urllib.parse.urlsplit(target).hostname
                    continue
                raise DownloadError(
                    f"{host} served a web page, not an archive. For Google "
                    "Drive the file must be shared 'anyone with the link'; "
                    "for other hosts use the direct file link, not a "
                    "landing page.")
            if kind is None:
                raise DownloadError(
                    f"download from {host} is not a .tar.zst/.tar/.tar.gz/"
                    ".zip archive (unrecognised magic bytes). Split "
                    ".part-* archives are not supported over a link; "
                    "upload one archive file.")
            total = len(head)
            next_mark = 512 << 20
            with open(dest, "wb") as out:
                out.write(head)
                while True:
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
                    total += len(chunk)
                    if total >= next_mark:
                        print(f"[download] {total / (1 << 30):.1f} GiB ...")
                        next_mark += 512 << 20
            return total, kind
    raise DownloadError(f"download from {host} did not produce an archive.")


def mask_url(url):
    """Register the URL (and its query) as masked in Actions logs."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::add-mask::{url}")
        query = urllib.parse.urlsplit(url).query
        if query:
            print(f"::add-mask::{query}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--url-env", default="PREPARED_URL",
                    help="environment variable holding the link")
    ap.add_argument("--out", required=True, help="archive file to write")
    ap.add_argument("--github-env", default="",
                    help="file to append PREPARED_ARCHIVE[_KIND] to")
    args = ap.parse_args(argv)

    url = os.environ.get(args.url_env, "").strip()
    mask_url(url)
    try:
        dest = Path(args.out)
        dest.parent.mkdir(parents=True, exist_ok=True)
        total, kind = download(url, dest)
    except DownloadError as exc:
        print(f"::error::{exc}")
        return 1
    print(f"[download] {total} bytes, kind={kind}, saved as {dest.name}")
    lines = f"PREPARED_ARCHIVE={dest}\nPREPARED_ARCHIVE_KIND={kind}\n"
    if args.github_env:
        with open(args.github_env, "a", encoding="utf-8") as fh:
            fh.write(lines)
    else:
        sys.stdout.write(lines)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
