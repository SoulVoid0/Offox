"""Resumable, verified downloads of ZIM files.

A download is written to "<file>.part" and only renamed to its real name
once its size, its SHA-256 checksum (from the Kiwix mirror's metalink or
.sha256 file) and the MD5 checksum stored inside every ZIM file all match.
Stopping keeps the .part file, and the next start continues where it left
off (HTTP Range requests).
"""

import hashlib
import http.client
import os
import re
import shutil
import socket
import threading
import time
import urllib.error
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Callable, List, Optional

from . import net

CHUNK = 1024 * 1024
ZIM_MAGIC = (72173914).to_bytes(4, "little")
SPACE_MARGIN = 256 * 1024 * 1024
MAX_FAILURES = 8


class DownloadError(Exception):
    pass


class Stopped(Exception):
    """The download was paused or cancelled; the .part file is kept."""


@dataclass
class Progress:
    phase: str  # "preparing", "checking", "downloading", "verifying", "done"
    done: int = 0
    total: Optional[int] = None
    speed: float = 0.0  # bytes per second
    message: str = ""

    @property
    def fraction(self) -> Optional[float]:
        return self.done / self.total if self.total else None

    @property
    def eta(self) -> Optional[float]:
        if not self.total or self.speed <= 0:
            return None
        return (self.total - self.done) / self.speed


@dataclass
class Source:
    urls: List[str]
    size: Optional[int] = None
    sha256: Optional[str] = None


def parse_metalink(data: bytes) -> Source:
    root = ET.fromstring(data)
    urls, size, sha256 = [], None, None
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "size" and el.text:
            size = int(el.text.strip())
        elif tag == "hash" and (el.get("type") or "").lower() in ("sha-256", "sha256") and el.text:
            sha256 = el.text.strip().lower()
        elif tag == "url" and el.text:
            urls.append((int(el.get("priority") or 999999), el.text.strip()))
    urls.sort(key=lambda u: u[0])
    return Source([u for _, u in urls], size, sha256)


def parse_sha256_file(text: str) -> Optional[str]:
    m = re.search(r"\b([0-9a-fA-F]{64})\b", text)
    return m.group(1).lower() if m else None


def resolve_source(url: str, size: Optional[int] = None, sha256: Optional[str] = None, log=None) -> Source:
    """Finds mirrors, the size and the checksum of a .zim or .zim.meta4 address."""
    zim_url = url[: -len(".meta4")] if url.endswith(".meta4") else url
    source = Source([], size, sha256)
    if url.endswith(".meta4"):
        try:
            meta = parse_metalink(net.get_bytes(url))
            source.urls = meta.urls
            source.size = meta.size or size
            source.sha256 = meta.sha256 or sha256
        except Exception as e:  # noqa: BLE001
            if log:
                log(f"Could not read the mirror list ({e}); downloading from {zim_url}")
    if zim_url not in source.urls:
        source.urls.append(zim_url)
    if not source.sha256:
        try:
            source.sha256 = parse_sha256_file(net.get_bytes(zim_url + ".sha256", 4096).decode("ascii", "replace"))
        except Exception:  # noqa: BLE001
            if log:
                log("No SHA-256 checksum is published for this file; the ZIM file's own MD5 checksum is used.")
    return source


class _ZimChecksum:
    """MD5 of everything except the last 16 bytes, which hold the expected MD5."""

    def __init__(self):
        self.md5 = hashlib.md5()
        self.tail = b""

    def update(self, data):
        buf = self.tail + bytes(data)
        if len(buf) > 16:
            self.md5.update(buf[:-16])
            self.tail = buf[-16:]
        else:
            self.tail = buf

    def ok(self):
        return len(self.tail) == 16 and self.md5.digest() == self.tail


class Downloader:
    def __init__(
        self,
        url: str,
        dest: str,
        size: Optional[int] = None,
        sha256: Optional[str] = None,
        on_progress: Optional[Callable[[Progress], None]] = None,
        stop: Optional[threading.Event] = None,
        log: Optional[Callable[[str], None]] = None,
        retry_delay: float = 2.0,
    ):
        self.url = url
        self.dest = dest
        self.part = dest + ".part"
        self.size = size
        self.sha256 = sha256
        self.on_progress = on_progress or (lambda p: None)
        self.stop = stop or threading.Event()
        self.log = log or (lambda m: None)
        self.retry_delay = retry_delay
        self._last_report = 0.0

    def _report(self, progress: Progress, force=False):
        now = time.monotonic()
        if force or now - self._last_report >= 0.25:
            self._last_report = now
            self.on_progress(progress)

    def _check_stop(self):
        if self.stop.is_set():
            raise Stopped()

    def run(self) -> str:
        self._report(Progress("preparing", message="Finding the fastest mirror…"), True)
        source = resolve_source(self.url, self.size, self.sha256, self.log)
        total = source.size
        os.makedirs(os.path.dirname(os.path.abspath(self.dest)), exist_ok=True)

        sha = hashlib.sha256()
        zim_md5 = _ZimChecksum()
        offset = 0
        if os.path.exists(self.part):
            offset = os.path.getsize(self.part)
            if total and offset > total:
                os.remove(self.part)
                offset = 0
            else:
                self._hash_existing(offset, total, sha, zim_md5)
        if total:
            check_space(os.path.dirname(os.path.abspath(self.dest)), total - offset)

        failures = 0
        mirror = 0
        refused = set()
        started = time.monotonic()
        start_offset = offset
        while total is None or offset < total:
            self._check_stop()
            url = source.urls[mirror % len(source.urls)]
            try:
                headers = {"Range": f"bytes={offset}-"} if offset else {}
                with net.open_url(url, headers) as r:
                    status = r.status
                    if offset and status == 200:
                        self.log("The server does not support resuming; starting again from the beginning.")
                        offset = start_offset = 0
                        sha, zim_md5 = hashlib.sha256(), _ZimChecksum()
                        open(self.part, "wb").close()
                    elif offset and status == 206:
                        m = re.match(r"bytes (\d+)-\d+/(\d+|\*)", r.headers.get("Content-Range", ""))
                        if not m or int(m.group(1)) != offset:
                            raise DownloadError("The server sent the wrong part of the file")
                        if m.group(2) != "*":
                            total = total or int(m.group(2))
                    elif status not in (200, 206):
                        raise DownloadError(f"HTTP {status}")
                    if total is None and r.headers.get("Content-Length"):
                        total = offset + int(r.headers["Content-Length"])
                        check_space(os.path.dirname(os.path.abspath(self.dest)), total - offset)
                    with open(self.part, "ab") as f:
                        while True:
                            self._check_stop()
                            chunk = r.read(CHUNK)
                            if not chunk:
                                break
                            try:
                                f.write(chunk)
                            except OSError as e:
                                raise DownloadError(_disk_error(e)) from e
                            sha.update(chunk)
                            zim_md5.update(chunk)
                            offset += len(chunk)
                            failures = 0
                            elapsed = max(time.monotonic() - started, 1e-6)
                            self._report(Progress("downloading", offset, total, (offset - start_offset) / elapsed))
                if total is None:
                    total = offset
                elif offset < total:
                    raise ConnectionError("The connection closed early")
            except (urllib.error.URLError, http.client.HTTPException, ConnectionError, socket.timeout, TimeoutError) as e:
                if isinstance(e, urllib.error.HTTPError) and e.code == 416 and total and offset >= total:
                    break
                if isinstance(e, urllib.error.HTTPError) and 400 <= e.code < 500 and e.code not in (408, 429):
                    refused.add(url)
                    if len(refused) >= len(source.urls):
                        raise DownloadError(f"The file could not be downloaded: {e}") from e
                failures += 1
                mirror += 1
                if failures > MAX_FAILURES:
                    raise DownloadError(f"The download keeps failing: {e}") from e
                delay = min(self.retry_delay * 2 ** (failures - 1), 60)
                self.log(f"Connection problem ({e}); trying again in {delay:.0f} s.")
                if self.stop.wait(delay):
                    raise Stopped()

        self._report(Progress("verifying", offset, total, message="Checking the file…"), True)
        if total is not None and offset != total:
            raise DownloadError(f"Expected {total} bytes but got {offset}")
        with open(self.part, "rb") as f:
            if f.read(4) != ZIM_MAGIC:
                os.remove(self.part)
                raise DownloadError("The downloaded file is not a ZIM file")
        if source.sha256 and sha.hexdigest() != source.sha256:
            os.remove(self.part)
            raise DownloadError("The SHA-256 checksum does not match; the broken download was deleted. Please try again.")
        if not zim_md5.ok():
            os.remove(self.part)
            raise DownloadError("The ZIM file's own checksum does not match; the broken download was deleted. Please try again.")
        os.replace(self.part, self.dest)
        self._report(Progress("done", offset, total), True)
        return self.dest

    def _hash_existing(self, length, total, sha, zim_md5):
        done = 0
        with open(self.part, "rb") as f:
            while done < length:
                self._check_stop()
                chunk = f.read(min(8 * CHUNK, length - done))
                if not chunk:
                    break
                sha.update(chunk)
                zim_md5.update(chunk)
                done += len(chunk)
                self._report(Progress("checking", done, length, message="Checking the part downloaded earlier…"))


def check_space(folder: str, needed: int):
    free = shutil.disk_usage(folder).free
    if needed + SPACE_MARGIN > free:
        raise DownloadError(
            f"Not enough free space in {folder}: {format_size(needed)} needed, {format_size(free)} free."
        )


def _disk_error(e: OSError) -> str:
    import errno

    if e.errno == errno.ENOSPC:
        return "The disk is full. Free some space, then resume the download."
    if e.errno == errno.EFBIG:
        return "The drive cannot hold files this large (FAT32 allows at most 4 GB per file). Use an NTFS, exFAT or ext4 drive."
    return f"Could not write the file: {e}"


def format_size(n: Optional[float]) -> str:
    if n is None:
        return "unknown size"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "–"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"
