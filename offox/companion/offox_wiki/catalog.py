"""The list of offline Wikipedias that can be downloaded.

The Kiwix library (https://library.kiwix.org) publishes an OPDS feed of
every ZIM file. If it cannot be reached, the plain file listing of
https://download.kiwix.org/zim/wikipedia/ is used instead.
"""

import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import List, Optional

from . import net

LIBRARY = os.environ.get("OFFOX_KIWIX_LIBRARY", "https://library.kiwix.org").rstrip("/")
DOWNLOADS = os.environ.get("OFFOX_KIWIX_DOWNLOADS", "https://download.kiwix.org/zim/wikipedia/")
PAGE_SIZE = 500

FLAVOURS = {
    "maxi": "Full, with images",
    "nopic": "Full, no images",
    "mini": "Introductions only",
}
FLAVOUR_ORDER = ["maxi", "nopic", "mini"]

SUBSETS = {
    "all": "Everything",
    "top": "Top articles",
    "100": "Top 100 articles",
    "medicine": "Medicine",
    "wp1-0.8": "Selection (WP 1.0)",
    "simple": "Simple English",
}

LANGUAGE_NAMES = {
    "af": "Afrikaans", "ar": "Arabic", "az": "Azerbaijani", "be": "Belarusian", "bg": "Bulgarian",
    "bn": "Bengali", "bs": "Bosnian", "ca": "Catalan", "cs": "Czech", "cy": "Welsh", "da": "Danish",
    "de": "German", "el": "Greek", "en": "English", "eo": "Esperanto", "es": "Spanish",
    "et": "Estonian", "eu": "Basque", "fa": "Persian", "fi": "Finnish", "fr": "French",
    "ga": "Irish", "gl": "Galician", "he": "Hebrew", "hi": "Hindi", "hr": "Croatian",
    "hu": "Hungarian", "hy": "Armenian", "id": "Indonesian", "is": "Icelandic", "it": "Italian",
    "ja": "Japanese", "ka": "Georgian", "kk": "Kazakh", "ko": "Korean", "la": "Latin",
    "lt": "Lithuanian", "lv": "Latvian", "mk": "Macedonian", "ml": "Malayalam", "mr": "Marathi",
    "ms": "Malay", "nl": "Dutch", "nn": "Norwegian (Nynorsk)", "no": "Norwegian", "pl": "Polish",
    "pt": "Portuguese", "ro": "Romanian", "ru": "Russian", "sh": "Serbo-Croatian", "simple": "Simple English",
    "sk": "Slovak", "sl": "Slovenian", "sq": "Albanian", "sr": "Serbian", "sv": "Swedish",
    "sw": "Swahili", "ta": "Tamil", "te": "Telugu", "th": "Thai", "tl": "Tagalog", "tr": "Turkish",
    "uk": "Ukrainian", "ur": "Urdu", "uz": "Uzbek", "vi": "Vietnamese", "zh": "Chinese",
}

FILE_RE = re.compile(
    r"^wikipedia_(?P<lang>[a-z][a-z0-9-]*?)_(?P<subset>[a-z0-9._\-]+?)"
    r"(?:_(?P<flavour>maxi|nopic|mini))?_(?P<date>\d{4}-\d{2})\.zim$"
)


@dataclass
class Edition:
    """One downloadable ZIM file."""

    name: str  # e.g. wikipedia_en_all (the same for every month)
    lang: str  # wiki language code from the file name, e.g. "en"
    subset: str  # all, top, medicine, ...
    flavour: str  # maxi, nopic, mini or ""
    date: str  # YYYY-MM
    url: str  # .zim (or .zim.meta4) address
    size: Optional[int] = None
    articles: Optional[int] = None
    media: Optional[int] = None
    title: str = "Wikipedia"
    description: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def filename(self) -> str:
        return urllib.parse.unquote(self.zim_url.rsplit("/", 1)[-1])

    @property
    def zim_url(self) -> str:
        return self.url[: -len(".meta4")] if self.url.endswith(".meta4") else self.url

    @property
    def key(self) -> str:
        """Identifies the edition independently of the month."""
        return f"{self.name}_{self.flavour}" if self.flavour else self.name

    @property
    def language_name(self) -> str:
        return language_name(self.lang)

    @property
    def flavour_label(self) -> str:
        return FLAVOURS.get(self.flavour, self.flavour or "Standard")

    @property
    def subset_label(self) -> str:
        return SUBSETS.get(self.subset, self.subset.replace("-", " ").replace("_", " ").capitalize())

    @property
    def domain(self) -> str:
        return wiki_domain(self.lang)

    def label(self) -> str:
        return f"{self.language_name}: {self.subset_label}, {self.flavour_label.lower()}"


def language_name(code: str) -> str:
    return LANGUAGE_NAMES.get(code, code)


def wiki_domain(lang: str) -> str:
    """The Wikipedia address an edition answers to, e.g. en.wikipedia.org."""
    lang = re.sub(r"[^a-z0-9-]", "", lang.lower()) or "xx"
    if lang == "simple":
        return "simple.wikipedia.org"
    return f"{lang}.wikipedia.org"


PROJECT_RE = re.compile(
    r"^(wikipedia|wiktionary|wikivoyage|wikibooks|wikiquote|wikisource|wikinews|wikiversity|wikispecies)_([a-z][a-z0-9-]*)_"
)


def guess_domain(filename: str) -> str:
    """An address for any ZIM file, e.g. wiktionary_fr_all_2026-01.zim -> fr.wiktionary.org."""
    name = filename.lower()
    m = PROJECT_RE.match(name)
    if m:
        if m.group(1) == "wikipedia":
            return wiki_domain(m.group(2))
        return f"{m.group(2)}.{m.group(1)}.org"
    stem = re.sub(r"(_\d{4}-\d{2})?\.zim$", "", name)
    stem = re.sub(r"[^a-z0-9]+", "-", stem).strip("-")[:60].strip("-") or "zim"
    return f"{stem}.offline"


def parse_filename(filename: str) -> Optional[dict]:
    m = FILE_RE.match(filename)
    if not m:
        return None
    d = m.groupdict()
    d["flavour"] = d["flavour"] or ""
    d["name"] = f"wikipedia_{d['lang']}_{d['subset']}"
    return d


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name):
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _text(el, name, default=""):
    c = _child(el, name)
    return (c.text or "").strip() if c is not None and c.text else default


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_opds(xml_bytes: bytes, base: str = LIBRARY) -> (List[Edition], int):
    """Parses one page of the Kiwix OPDS feed. Returns (editions, total)."""
    root = ET.fromstring(xml_bytes)
    total = _int(_text(root, "totalResults")) or 0
    out = []
    for entry in root:
        if _local(entry.tag) != "entry":
            continue
        link = None
        for c in entry:
            if _local(c.tag) == "link" and "acquisition" in (c.get("rel") or "") and "zim" in (c.get("type") or ""):
                link = c
                break
        if link is None or not link.get("href"):
            continue
        url = urllib.parse.urljoin(base + "/", link.get("href"))
        filename = urllib.parse.unquote(url.rsplit("/", 1)[-1]).replace(".meta4", "")
        info = parse_filename(filename)
        if not info:
            continue
        flavour = _text(entry, "flavour") or info["flavour"]
        out.append(
            Edition(
                name=_text(entry, "name") or info["name"],
                lang=info["lang"],
                subset=info["subset"],
                flavour=flavour if flavour in FLAVOURS else info["flavour"],
                date=info["date"],
                url=url,
                size=_int(link.get("length")),
                articles=_int(_text(entry, "articleCount")),
                media=_int(_text(entry, "mediaCount")),
                title=_text(entry, "title", "Wikipedia"),
                description=_text(entry, "summary"),
                extra={"iso639_3": _text(entry, "language")},
            )
        )
    return out, total


SIZE_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
LISTING_RE = re.compile(
    r'<a href="(?P<href>wikipedia_[^"]+?\.zim)">.*?</a>\s+\S+\s+\S+\s+(?P<size>[\d.]+)(?P<unit>[KMGT]?)',
    re.I,
)


def parse_listing(html: str, base: str = DOWNLOADS) -> List[Edition]:
    """Parses the Apache file listing of download.kiwix.org."""
    out = []
    for m in LISTING_RE.finditer(html):
        filename = urllib.parse.unquote(m.group("href"))
        info = parse_filename(filename)
        if not info:
            continue
        size = int(float(m.group("size")) * SIZE_UNITS[m.group("unit").upper()])
        out.append(
            Edition(
                name=info["name"],
                lang=info["lang"],
                subset=info["subset"],
                flavour=info["flavour"],
                date=info["date"],
                url=urllib.parse.urljoin(base, m.group("href")),
                size=size,
                extra={"approximateSize": True},
            )
        )
    return out


def newest(editions: List[Edition]) -> List[Edition]:
    """Keeps only the newest month of each edition."""
    best = {}
    for e in editions:
        if e.key not in best or e.date > best[e.key].date:
            best[e.key] = e
    return sorted(best.values(), key=sort_key)


def sort_key(e: Edition):
    subset_rank = list(SUBSETS).index(e.subset) if e.subset in SUBSETS else len(SUBSETS)
    flavour_rank = FLAVOUR_ORDER.index(e.flavour) if e.flavour in FLAVOUR_ORDER else len(FLAVOUR_ORDER)
    return (e.language_name.lower(), subset_rank, e.subset, flavour_rank)


def fetch(library: str = LIBRARY, downloads: str = DOWNLOADS, log=None) -> List[Edition]:
    """Downloads the list of Wikipedia editions (newest month of each)."""
    try:
        editions = []
        start = 0
        while True:
            query = urllib.parse.urlencode({"category": "wikipedia", "count": PAGE_SIZE, "start": start})
            page, total = parse_opds(net.get_bytes(f"{library}/catalog/v2/entries?{query}"), library)
            editions += page
            start += PAGE_SIZE
            if not page or start >= total:
                break
        if editions:
            return newest(editions)
    except Exception as e:  # noqa: BLE001 - any failure falls back to the listing
        if log:
            log(f"The Kiwix library could not be read ({e}); using the file listing instead.")
    html = net.get_bytes(downloads).decode("utf-8", "replace")
    return newest(parse_listing(html, downloads))
