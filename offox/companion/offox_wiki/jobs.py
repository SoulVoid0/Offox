"""Downloading an edition into Offox, shared by the window and the command line."""

import os
import threading
from typing import Callable, List, Optional

from . import catalog, library
from .download import Downloader, Progress


def download_edition(
    edition: catalog.Edition,
    root: str,
    roots: List[str],
    on_progress: Optional[Callable[[Progress], None]] = None,
    stop: Optional[threading.Event] = None,
    log: Optional[Callable[[str], None]] = None,
    keep_old: bool = False,
) -> str:
    """Downloads (or resumes) an edition and installs it. Returns the site folder."""
    folder = library.prepare_folder(root, list(dict.fromkeys(roots + [root])), edition)
    library.save_download_state(folder, edition)
    target = os.path.join(folder, edition.filename)
    if not os.path.exists(target):
        Downloader(edition.url, target, edition.size, on_progress=on_progress, stop=stop, log=log).run()
    library.install(folder, edition.filename, edition, keep_old=keep_old)
    return folder


def cancel_download(folder: str):
    """Deletes what a stopped download left behind."""
    state = os.path.join(folder, library.DOWNLOAD_STATE)
    for name in os.listdir(folder):
        if name.endswith(".part"):
            os.remove(os.path.join(folder, name))
    if os.path.exists(state):
        os.remove(state)
    if not os.path.exists(os.path.join(folder, library.SITE_MANIFEST)) and not os.listdir(folder):
        os.rmdir(folder)
