"""Offox storage folders and the offline Wikipedias installed in them.

An offline Wikipedia is an ordinary Offox website folder:

    <storage folder>/Wikipedia (English)/offox-site.json
    <storage folder>/Wikipedia (English)/wikipedia_en_all_maxi_2026-11.zim

offox-site.json names the ZIM file ("zim") and the address it answers to
("domain", e.g. en.wikipedia.org). Offox reads the ZIM file directly; it
picks up new or changed folders by itself.
"""

import glob
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional

from . import catalog

SITE_MANIFEST = "offox-site.json"
ROOT_MANIFEST = "offox-storage.json"
ROOTS_PREF = "offox.storage.roots"
DOWNLOAD_STATE = "offox-download.json"
DEFAULT_ROOT_NAME = "Offox Sites"


@dataclass
class InstalledWiki:
    root: str
    dir: str
    domain: str
    title: str
    zim: Optional[str]
    info: dict

    @property
    def zim_path(self) -> Optional[str]:
        return os.path.join(self.dir, self.zim) if self.zim else None

    @property
    def size(self) -> int:
        p = self.zim_path
        return os.path.getsize(p) if p and os.path.exists(p) else 0

    @property
    def key(self) -> Optional[str]:
        return self.info.get("key")

    @property
    def date(self) -> str:
        return self.info.get("date", "")


# ------------------------------------------------------------ storage folders


def profile_dirs() -> List[str]:
    """Folders where Offox keeps its profiles on this computer."""
    home = os.path.expanduser("~")
    bases = []
    if sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA", os.path.join(home, "AppData", "Roaming"))
        bases += [os.path.join(appdata, "Mozilla", "Offox"), os.path.join(appdata, "Offox")]
        local = os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local"))
        bases += [os.path.join(local, "Programs", "Offox", "Data")]
    elif sys.platform == "darwin":
        bases += [os.path.join(home, "Library", "Application Support", "Offox")]
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config"))
        bases += [
            os.path.join(home, ".offox"),
            os.path.join(home, ".mozilla", "offox"),
            os.path.join(xdg, "offox"),
            os.path.join(xdg, "mozilla", "offox"),
        ]
    extra = os.environ.get("OFFOX_PROFILES")
    if extra:
        bases = extra.split(os.pathsep) + bases
    return [b for b in bases if os.path.isdir(b)]


def _prefs_files(base: str) -> List[str]:
    found = []
    for depth in ("*", os.path.join("*", "*"), os.path.join("*", "*", "*")):
        found += glob.glob(os.path.join(base, depth, "prefs.js"))
    return found


def _roots_from_prefs(path: str) -> List[str]:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return []
    m = re.search(r'user_pref\("offox\.storage\.roots",\s*"((?:[^"\\]|\\.)*)"\);', text)
    if not m:
        return []
    try:
        raw = json.loads('"' + m.group(1) + '"')
        roots = json.loads(raw)
    except ValueError:
        return []
    out = []
    for r in roots if isinstance(roots, list) else []:
        if not isinstance(r, str):
            continue
        if r.startswith("app:"):
            # Portable install: relative to the Offox folder, which holds Data/.
            parts = os.path.normpath(path).split(os.sep)
            if "Data" in parts:
                app = os.sep.join(parts[: len(parts) - 1 - parts[::-1].index("Data")])
                out.append(os.path.join(app, r[4:]))
            continue
        out.append(r)
    return out


def default_root() -> str:
    home = os.path.expanduser("~")
    docs = os.path.join(home, "Documents")
    if not sys.platform.startswith("win"):
        try:
            with open(os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config")), "user-dirs.dirs")) as f:
                m = re.search(r'XDG_DOCUMENTS_DIR="([^"]+)"', f.read())
                if m:
                    docs = m.group(1).replace("$HOME", home)
        except OSError:
            pass
    return os.path.join(docs, DEFAULT_ROOT_NAME)


def find_roots() -> List[str]:
    """Offox storage folders: the ones set in Offox, then the default one."""
    roots = []
    for base in profile_dirs():
        for prefs in _prefs_files(base):
            roots += _roots_from_prefs(prefs)
    default = default_root()
    if os.path.isfile(os.path.join(default, ROOT_MANIFEST)):
        roots.append(default)
    seen, out = set(), []
    for r in roots:
        key = os.path.normcase(os.path.abspath(r))
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def is_root(path: str) -> bool:
    return os.path.isfile(os.path.join(path, ROOT_MANIFEST))


# ------------------------------------------------------------ installed wikis


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(value, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def sites(root: str) -> List[dict]:
    """Every Offox website in a storage folder: [{dir, manifest}]."""
    out = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for name in names:
        d = os.path.join(root, name)
        m = _read_json(os.path.join(d, SITE_MANIFEST)) if os.path.isdir(d) else None
        if isinstance(m, dict):
            out.append({"dir": d, "manifest": m})
    return out


def installed(roots: List[str]) -> List[InstalledWiki]:
    out = []
    for root in roots:
        for s in sites(root):
            m = s["manifest"]
            if m.get("template") != "zim":
                continue
            out.append(
                InstalledWiki(root, s["dir"], str(m.get("domain", "")), str(m.get("title", "")), m.get("zim"), m.get("zimInfo") or {})
            )
    return out


def domain_owner(roots: List[str], domain: str) -> Optional[dict]:
    domain = domain.lower()
    for root in roots:
        for s in sites(root):
            m = s["manifest"]
            names = [str(m.get("domain", "")).lower()] + [str(a).lower() for a in m.get("aliases") or []]
            if domain in names:
                return s
    return None


def safe_folder_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().rstrip(". ")
    return cleaned[:80] or "Wikipedia"


def site_title(edition: catalog.Edition) -> str:
    title = f"Wikipedia ({edition.language_name})"
    if edition.subset != "all":
        title = f"{title} {edition.subset_label}"
    return title


class SiteConflict(Exception):
    pass


def prepare_folder(root: str, roots: List[str], edition: catalog.Edition) -> str:
    """The folder an edition is downloaded into (made if needed).

    The folder of an offline Wikipedia that already answers to the same
    address is reused, so a newer month or another flavour replaces it.
    """
    owner = domain_owner(roots, edition.domain)
    if owner:
        if owner["manifest"].get("template") != "zim":
            raise SiteConflict(
                f"Another Offox website already uses https://{edition.domain}. Change its address in Offox settings first."
            )
        return owner["dir"]
    for name in os.listdir(root) if os.path.isdir(root) else []:
        d = os.path.join(root, name)
        state = _read_json(os.path.join(d, DOWNLOAD_STATE))
        if state and state.get("domain") == edition.domain and not os.path.exists(os.path.join(d, SITE_MANIFEST)):
            return d
    base = safe_folder_name(site_title(edition))
    name, i = base, 2
    while os.path.exists(os.path.join(root, name)):
        name = f"{base} ({i})"
        i += 1
    d = os.path.join(root, name)
    os.makedirs(d)
    return d


def save_download_state(folder: str, edition: catalog.Edition):
    _write_json(
        os.path.join(folder, DOWNLOAD_STATE),
        {
            "url": edition.url,
            "filename": edition.filename,
            "size": edition.size,
            "domain": edition.domain,
            "edition": edition_info(edition),
        },
    )


def unfinished(roots: List[str]) -> List[dict]:
    """Downloads that were stopped before they finished."""
    out = []
    for root in roots:
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            d = os.path.join(root, name)
            state = _read_json(os.path.join(d, DOWNLOAD_STATE))
            if state and state.get("filename"):
                part = os.path.join(d, state["filename"] + ".part")
                state["dir"] = d
                state["root"] = root
                state["done"] = os.path.getsize(part) if os.path.exists(part) else 0
                out.append(state)
    return out


def edition_from_state(state: dict) -> catalog.Edition:
    e = dict(state.get("edition") or {})
    return catalog.Edition(
        name=e.get("name", ""),
        lang=e.get("lang", "en"),
        subset=e.get("subset", "all"),
        flavour=e.get("flavour", ""),
        date=e.get("date", ""),
        url=state["url"],
        size=state.get("size"),
        articles=e.get("articles"),
        media=e.get("media"),
        title=e.get("title", "Wikipedia"),
        description=e.get("description", ""),
    )


def edition_info(edition: catalog.Edition) -> dict:
    return {
        "key": edition.key,
        "name": edition.name,
        "lang": edition.lang,
        "subset": edition.subset,
        "flavour": edition.flavour,
        "date": edition.date,
        "articles": edition.articles,
        "media": edition.media,
        "title": edition.title,
        "description": edition.description,
        "source": edition.zim_url,
    }


def install(folder: str, zim_filename: str, edition: catalog.Edition, keep_old: bool = False) -> str:
    """Points the website in `folder` at a downloaded ZIM file.

    Writes offox-site.json (Offox then serves the site), removes the
    download state and, unless keep_old, older ZIM files in the folder.
    """
    manifest_path = os.path.join(folder, SITE_MANIFEST)
    manifest = _read_json(manifest_path) or {}
    aliases = [f"{edition.lang}.m.wikipedia.org"] if edition.domain != "simple.wikipedia.org" else ["simple.m.wikipedia.org"]
    description = edition.description or "The free encyclopedia"
    count = f"{edition.articles:,} articles, " if edition.articles else ""
    manifest.update(
        {
            "offox": 1,
            "domain": edition.domain,
            "aliases": sorted(set((manifest.get("aliases") or []) + aliases)),
            "title": manifest.get("title") or site_title(edition),
            "description": f"{description} ({count}offline copy of {edition.date})",
            "template": "zim",
            "zim": zim_filename,
            "zimInfo": edition_info(edition),
            "searchRules": [],
        }
    )
    manifest.setdefault("created", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"))
    manifest["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    _write_json(manifest_path, manifest)
    state = os.path.join(folder, DOWNLOAD_STATE)
    if os.path.exists(state):
        os.remove(state)
    if not keep_old:
        for name in os.listdir(folder):
            if name.lower().endswith((".zim", ".zim.part")) and name not in (zim_filename,):
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass
    return manifest_path


def import_file(root: str, roots: List[str], path: str, move: bool = False, domain: Optional[str] = None) -> str:
    """Adds a ZIM file that is already on this computer. Returns its folder."""
    filename = os.path.basename(path)
    with open(path, "rb") as f:
        if f.read(4) != (72173914).to_bytes(4, "little"):
            raise ValueError(f"{filename} is not a ZIM file")
    info = catalog.parse_filename(filename)
    stem = re.sub(r"\.zim$", "", filename, flags=re.I)
    if info:
        edition = catalog.Edition(info["name"], info["lang"], info["subset"], info["flavour"], info["date"], path)
    else:
        edition = catalog.Edition(stem, "", "all", "", "", path, title=stem)
    domain = (domain or (edition.domain if info else catalog.guess_domain(filename))).lower()
    owner = domain_owner(roots, domain)
    if owner and owner["manifest"].get("template") != "zim":
        raise SiteConflict(f"Another Offox website already uses https://{domain}.")
    if owner:
        folder = owner["dir"]
    else:
        base = safe_folder_name(site_title(edition) if info else stem)
        name, i = base, 2
        while os.path.exists(os.path.join(root, name)):
            name = f"{base} ({i})"
            i += 1
        folder = os.path.join(root, name)
        os.makedirs(folder)
    target = os.path.join(folder, filename)
    if os.path.abspath(target) != os.path.abspath(path):
        (shutil.move if move else shutil.copyfile)(path, target)
    manifest_path = install(folder, filename, edition)
    if not info or domain != edition.domain:
        m = _read_json(manifest_path)
        m["domain"] = domain
        m["aliases"] = []
        if not info:
            m["title"] = m.get("title") if owner else stem.replace("_", " ")
            m["description"] = "Offline copy"
        _write_json(manifest_path, m)
    return folder


def remove(wiki: InstalledWiki):
    shutil.rmtree(wiki.dir)
