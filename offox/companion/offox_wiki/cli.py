"""Command line interface: offox-wiki <command> (see --help)."""

import argparse
import os
import sys
import threading

from . import __version__, catalog, library
from .download import DownloadError, Progress, Stopped, format_duration, format_size
from .jobs import cancel_download, download_edition


def _roots(args):
    roots = library.find_roots()
    if args.folder:
        roots = [args.folder] + [r for r in roots if os.path.abspath(r) != os.path.abspath(args.folder)]
    return roots


def _root(args):
    roots = _roots(args)
    if not roots:
        sys.exit(
            "No Offox storage folder was found. Start Offox and choose one in its settings, "
            "or pass --folder <path of your storage folder>."
        )
    root = roots[0]
    if not library.is_root(root):
        print(f"Note: {root} is not yet an Offox storage folder. Add it in Offox settings (about:offox) to see the download there.")
    os.makedirs(root, exist_ok=True)
    return root, roots


def cmd_folders(args):
    roots = _roots(args)
    if not roots:
        print("No Offox storage folder found. Default would be:", library.default_root())
    for r in roots:
        print(r, "" if library.is_root(r) else "(not used by Offox yet)")


def cmd_catalog(args):
    editions = catalog.fetch(log=lambda m: print(m, file=sys.stderr))
    if args.lang:
        editions = [e for e in editions if e.lang == args.lang or e.language_name.lower() == args.lang.lower()]
    if not args.all_subsets:
        editions = [e for e in editions if e.subset in ("all", "simple")]
    print(f"{'ID':45} {'LANGUAGE':18} {'EDITION':28} {'DATE':8} {'SIZE':>10}")
    for e in editions:
        print(f"{e.filename[:-4]:45} {e.language_name[:18]:18} {(e.subset_label + ', ' + e.flavour_label.lower())[:28]:28} {e.date:8} {format_size(e.size):>10}")


def _find_edition(editions, wanted, flavour):
    wanted = wanted.lower().removesuffix(".zim")
    for e in editions:
        if e.filename[:-4].lower() == wanted or e.key.lower() == wanted:
            return e
    matches = [
        e for e in editions
        if (e.lang == wanted or e.language_name.lower() == wanted) and e.subset == "all" and e.flavour == flavour
    ]
    return matches[0] if matches else None


def _progress_printer():
    def show(p: Progress):
        if p.phase == "downloading":
            pct = f"{100 * p.fraction:5.1f}%" if p.fraction is not None else "     "
            line = f"{pct}  {format_size(p.done)} of {format_size(p.total)}  {format_size(p.speed)}/s  {format_duration(p.eta)} left"
        elif p.phase == "checking":
            line = f"Checking the part downloaded earlier: {format_size(p.done)} of {format_size(p.total)}"
        else:
            line = p.message or p.phase
        sys.stdout.write("\r" + line.ljust(78)[:78])
        sys.stdout.flush()
        if p.phase == "done":
            sys.stdout.write("\n")

    return show


def cmd_download(args):
    root, roots = _root(args)
    editions = catalog.fetch(log=lambda m: print(m, file=sys.stderr))
    edition = _find_edition(editions, args.edition, args.flavour)
    if not edition:
        sys.exit(f"No Wikipedia edition matches {args.edition!r}. Run 'catalog' to see them.")
    print(f"{edition.label()} ({edition.date}): {format_size(edition.size)}")
    print(f"It will be saved in {root} and open in Offox at https://{edition.domain}/")
    if edition.size and not args.yes:
        if input(f"Download {format_size(edition.size)}? [y/N] ").strip().lower() not in ("y", "yes"):
            return
    _run(edition, root, roots, args)


def _run(edition, root, roots, args):
    stop = threading.Event()
    try:
        folder = download_edition(
            edition, root, roots, _progress_printer(), stop, log=lambda m: print("\n" + m), keep_old=args.keep_old
        )
    except KeyboardInterrupt:
        stop.set()
        print("\nPaused. Run the same command again (or 'resume') to continue.")
        sys.exit(130)
    except Stopped:
        print("\nPaused.")
        sys.exit(130)
    except (DownloadError, library.SiteConflict, OSError) as e:
        sys.exit(f"\n{e}")
    print(f"Done. Open https://{edition.domain}/ in Offox. (Folder: {folder})")


def cmd_resume(args):
    roots = _roots(args)
    pending = library.unfinished(roots)
    if not pending:
        print("No unfinished downloads.")
        return
    for state in pending:
        edition = library.edition_from_state(state)
        print(f"Resuming {state['filename']} ({format_size(state['done'])} of {format_size(state.get('size'))})")
        _run(edition, state["root"], roots, args)


def cmd_cancel(args):
    for state in library.unfinished(_roots(args)):
        cancel_download(state["dir"])
        print(f"Deleted the unfinished download of {state['filename']}")


def cmd_list(args):
    roots = _roots(args)
    wikis = library.installed(roots)
    if not wikis:
        print("No offline Wikipedia is installed yet.")
    for w in wikis:
        print(f"https://{w.domain}/  {w.title}  {w.date}  {format_size(w.size)}  {w.dir}")
    for state in library.unfinished(roots):
        print(f"(unfinished) {state['filename']}  {format_size(state['done'])} of {format_size(state.get('size'))}  {state['dir']}")


def cmd_remove(args):
    for w in library.installed(_roots(args)):
        if w.domain == args.domain.lower():
            if args.yes or input(f"Delete {w.dir} ({format_size(w.size)})? [y/N] ").strip().lower() in ("y", "yes"):
                library.remove(w)
                print("Deleted.")
            return
    sys.exit(f"No offline Wikipedia answers to {args.domain}")


def cmd_import(args):
    root, roots = _root(args)
    folder = library.import_file(root, roots, args.file, move=args.move, domain=args.domain)
    print(f"Added in {folder}")


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="offox-wiki",
        description="Download Wikipedia to read it offline in Offox. Without a command, the window opens.",
    )
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--folder", help="Offox storage folder to use (default: the first one set in Offox)")
    sub = p.add_subparsers(dest="command")
    sub.add_parser("folders", help="show the Offox storage folders").set_defaults(func=cmd_folders)
    c = sub.add_parser("catalog", help="list the Wikipedias that can be downloaded")
    c.add_argument("--lang", help="language code or name, e.g. en or German")
    c.add_argument("--all-subsets", action="store_true", help="also show topic selections such as medicine")
    c.set_defaults(func=cmd_catalog)
    d = sub.add_parser("download", help="download a Wikipedia into Offox")
    d.add_argument("edition", help="an ID from 'catalog' (wikipedia_en_all_nopic_2026-11) or a language code (en)")
    d.add_argument("--flavour", default="nopic", choices=["maxi", "nopic", "mini"],
                   help="with a language code: maxi = with images, nopic = no images (default), mini = introductions only")
    d.add_argument("--keep-old", action="store_true", help="keep the older copy after an update")
    d.add_argument("-y", "--yes", action="store_true", help="do not ask before downloading")
    d.set_defaults(func=cmd_download)
    r = sub.add_parser("resume", help="continue unfinished downloads")
    r.add_argument("--keep-old", action="store_true")
    r.set_defaults(func=cmd_resume)
    sub.add_parser("cancel", help="delete unfinished downloads").set_defaults(func=cmd_cancel)
    sub.add_parser("list", help="show installed offline Wikipedias").set_defaults(func=cmd_list)
    rm = sub.add_parser("remove", help="delete an offline Wikipedia")
    rm.add_argument("domain", help="its address, e.g. en.wikipedia.org")
    rm.add_argument("-y", "--yes", action="store_true")
    rm.set_defaults(func=cmd_remove)
    i = sub.add_parser("import", help="add a .zim file you already have")
    i.add_argument("file")
    i.add_argument("--move", action="store_true", help="move instead of copy")
    i.add_argument("--domain", help="address to use (default: from the file name, e.g. en.wikipedia.org)")
    i.set_defaults(func=cmd_import)
    args = p.parse_args(argv)
    if not args.command:
        from . import gui

        return gui.main(args.folder)
    return args.func(args)
