"""HTTP helpers (standard library only; proxy settings come from the environment)."""

import urllib.request

from . import __version__

USER_AGENT = f"OffoxWikipediaDownloader/{__version__} (+https://github.com/soulvoid0/offox)"
TIMEOUT = 60


def request(url, headers=None, method="GET"):
    h = {"User-Agent": USER_AGENT}
    h.update(headers or {})
    return urllib.request.Request(url, headers=h, method=method)


def open_url(url, headers=None, method="GET", timeout=TIMEOUT):
    return urllib.request.urlopen(request(url, headers, method), timeout=timeout)


def get_bytes(url, limit=64 * 1024 * 1024):
    with open_url(url) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise IOError(f"{url} is unexpectedly large")
    return data
