"""The downloader window (Tkinter, part of Python)."""

import os
import queue
import shutil
import subprocess
import sys
import threading

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # pragma: no cover - depends on the Python build
    tk = None

from . import __version__, catalog, library
from .download import DownloadError, Stopped, format_duration, format_size
from .jobs import cancel_download, download_edition

LARGE = 20 * 1024**3


class App:
    def __init__(self, master, folder=None):
        self.master = master
        self.events = queue.Queue()
        self.editions = []
        self.job = None
        self.stop = None
        master.title(f"Offox Wikipedia downloader {__version__}")
        master.minsize(760, 520)
        master.geometry("940x620")

        top = ttk.Frame(master, padding=(12, 10, 12, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Download Wikipedia to read it offline in Offox", font=("TkDefaultFont", 13, "bold")).pack(anchor="w")
        row = ttk.Frame(top)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Offox storage folder:").pack(side="left")
        self.root_var = tk.StringVar()
        self.root_box = ttk.Combobox(row, textvariable=self.root_var)
        self.root_box.pack(side="left", fill="x", expand=True, padx=6)
        self.root_box.bind("<<ComboboxSelected>>", lambda e: self.refresh_local())
        self.root_box.bind("<FocusOut>", lambda e: self.refresh_local())
        ttk.Button(row, text="Choose…", command=self.choose_root).pack(side="left")
        self.space_var = tk.StringVar()
        ttk.Label(top, textvariable=self.space_var, foreground="#555").pack(anchor="w", pady=(4, 0))

        tabs = ttk.Notebook(master)
        tabs.pack(fill="both", expand=True, padx=12, pady=6)
        self.tabs = tabs
        tabs.add(self._download_tab(tabs), text="Download")
        tabs.add(self._installed_tab(tabs), text="On this computer")

        bottom = ttk.Frame(master, padding=(12, 0, 12, 10))
        bottom.pack(fill="x")
        self.job_var = tk.StringVar(value="Nothing is downloading.")
        ttk.Label(bottom, textvariable=self.job_var).pack(anchor="w")
        bar = ttk.Frame(bottom)
        bar.pack(fill="x", pady=4)
        self.progress = ttk.Progressbar(bar, maximum=1000)
        self.progress.pack(side="left", fill="x", expand=True)
        self.pause_btn = ttk.Button(bar, text="Pause", command=self.pause, state="disabled")
        self.pause_btn.pack(side="left", padx=(8, 0))
        self.cancel_btn = ttk.Button(bar, text="Cancel", command=self.cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=(6, 0))
        self.status_var = tk.StringVar()
        ttk.Label(bottom, textvariable=self.status_var, foreground="#555").pack(anchor="w")

        roots = library.find_roots()
        if folder:
            roots = [folder] + [r for r in roots if r != folder]
        if not roots:
            roots = [library.default_root()]
        self.root_box["values"] = roots
        self.root_var.set(roots[0])
        self.refresh_local()
        self.load_catalog()
        master.after(100, self._poll)
        master.protocol("WM_DELETE_WINDOW", self.close)

    # ------------------------------------------------------------ layout

    def _download_tab(self, parent):
        f = ttk.Frame(parent, padding=8)
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="Language:").pack(side="left")
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *a: self.fill_catalog())
        ttk.Entry(row, textvariable=self.filter_var, width=24).pack(side="left", padx=6)
        self.subsets_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Show topic selections (medicine, top articles, …)", variable=self.subsets_var,
                        command=self.fill_catalog).pack(side="left", padx=8)
        ttk.Button(row, text="Reload list", command=self.load_catalog).pack(side="right")

        body = ttk.Frame(f)
        body.pack(fill="both", expand=True, pady=6)
        cols = ("language", "edition", "articles", "date", "size", "status")
        self.catalog_tree = ttk.Treeview(body, columns=cols, show="headings", selectmode="browse")
        for col, text, width, anchor in (
            ("language", "Language", 150, "w"), ("edition", "Edition", 250, "w"), ("articles", "Articles", 100, "e"),
            ("date", "Date", 80, "w"), ("size", "Download size", 110, "e"), ("status", "", 150, "w"),
        ):
            self.catalog_tree.heading(col, text=text)
            self.catalog_tree.column(col, width=width, anchor=anchor, stretch=col in ("edition", "status"))
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.catalog_tree.yview)
        self.catalog_tree.configure(yscrollcommand=scroll.set)
        self.catalog_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        self.catalog_tree.bind("<<TreeviewSelect>>", lambda e: self.describe())
        self.catalog_tree.bind("<Double-1>", lambda e: self.start_download())

        row = ttk.Frame(f)
        row.pack(fill="x")
        self.detail_var = tk.StringVar(value="Loading the list of Wikipedias…")
        ttk.Label(row, textvariable=self.detail_var, wraplength=640, justify="left").pack(side="left", fill="x", expand=True)
        self.download_btn = ttk.Button(row, text="Download", command=self.start_download, state="disabled")
        self.download_btn.pack(side="right")
        return f

    def _installed_tab(self, parent):
        f = ttk.Frame(parent, padding=8)
        cols = ("address", "title", "date", "size", "state")
        self.local_tree = ttk.Treeview(f, columns=cols, show="headings", selectmode="browse")
        for col, text, width in (("address", "Address in Offox", 200), ("title", "Name", 220), ("date", "Date", 80),
                                 ("size", "Size", 100), ("state", "", 200)):
            self.local_tree.heading(col, text=text)
            self.local_tree.column(col, width=width, anchor="e" if col == "size" else "w")
        self.local_tree.pack(fill="both", expand=True)
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="Update", command=self.update_selected).pack(side="left")
        ttk.Button(row, text="Resume", command=self.resume_selected).pack(side="left", padx=6)
        ttk.Button(row, text="Copy address", command=self.copy_address).pack(side="left")
        ttk.Button(row, text="Open folder", command=self.open_folder).pack(side="left", padx=6)
        ttk.Button(row, text="Add a .zim file…", command=self.import_zim).pack(side="left")
        ttk.Button(row, text="Delete", command=self.delete_selected).pack(side="right")
        return f

    # ------------------------------------------------------------ data

    @property
    def root(self):
        return self.root_var.get().strip()

    def roots(self):
        return list(dict.fromkeys([self.root] + list(self.root_box["values"])))

    def choose_root(self):
        path = filedialog.askdirectory(title="Choose your Offox storage folder", initialdir=self.root or os.path.expanduser("~"))
        if path:
            values = list(dict.fromkeys([path] + list(self.root_box["values"])))
            self.root_box["values"] = values
            self.root_var.set(path)
            self.refresh_local()

    def free_space(self):
        path = self.root
        while path and not os.path.isdir(path):
            parent = os.path.dirname(path)
            if parent == path:
                return None
            path = parent
        try:
            return shutil.disk_usage(path).free
        except OSError:
            return None

    def refresh_local(self):
        free = self.free_space()
        note = "" if library.is_root(self.root) else "  This folder is not used by Offox yet: add it in Offox settings (about:offox)."
        self.space_var.set(f"Free space: {format_size(free)}.{note}")
        self.installed = library.installed(self.roots())
        self.pending = library.unfinished(self.roots())
        self.local_tree.delete(*self.local_tree.get_children())
        newest = {e.key: e for e in self.editions}
        for i, w in enumerate(self.installed):
            state = "Installed"
            latest = newest.get(w.key)
            if latest and latest.date > w.date:
                state = f"Update available ({latest.date})"
            self.local_tree.insert("", "end", iid=f"w{i}", values=(f"https://{w.domain}/", w.title, w.date, format_size(w.size), state))
        for i, p in enumerate(self.pending):
            done = f"{format_size(p['done'])} of {format_size(p.get('size'))}"
            self.local_tree.insert("", "end", iid=f"p{i}", values=(f"https://{p.get('domain')}/", p["filename"], "", done, "Unfinished download"))
        self.fill_catalog()

    def load_catalog(self):
        self.detail_var.set("Loading the list of Wikipedias…")

        def work():
            try:
                self.events.put(("catalog", catalog.fetch(log=lambda m: self.events.put(("log", m)))))
            except Exception as e:  # noqa: BLE001
                self.events.put(("catalog-error", e))

        threading.Thread(target=work, daemon=True).start()

    def fill_catalog(self):
        if not hasattr(self, "catalog_tree"):
            return
        text = self.filter_var.get().strip().lower()
        installed = {w.key: w for w in getattr(self, "installed", [])}
        self.catalog_tree.delete(*self.catalog_tree.get_children())
        for i, e in enumerate(self.editions):
            if not self.subsets_var.get() and e.subset not in ("all", "simple"):
                continue
            if text and text not in e.language_name.lower() and text != e.lang:
                continue
            status = ""
            w = installed.get(e.key)
            if w:
                status = "Installed" if w.date >= e.date else "Update available"
            self.catalog_tree.insert("", "end", iid=str(i), values=(
                f"{e.language_name} ({e.lang})", f"{e.subset_label}: {e.flavour_label}",
                f"{e.articles:,}" if e.articles else "", e.date, format_size(e.size), status))

    def selected_edition(self):
        sel = self.catalog_tree.selection()
        return self.editions[int(sel[0])] if sel else None

    def describe(self):
        e = self.selected_edition()
        if not e:
            return
        free = self.free_space()
        lines = [f"{e.label()}, {e.date}. Download size {format_size(e.size)}; it needs the same space on disk."]
        lines.append(f"Opens in Offox at https://{e.domain}/ (and links to Wikipedia open the offline copy).")
        if e.size and free is not None and e.size > free:
            lines.append(f"Not enough free space: only {format_size(free)} free on this drive.")
        elif e.size and e.size > LARGE:
            lines.append("This is a very large download and can take many hours. It can be paused and resumed.")
        self.detail_var.set(" ".join(lines))
        self.download_btn["state"] = "normal" if not self.job else "disabled"

    # ------------------------------------------------------------ actions

    def start_download(self, edition=None):
        e = edition or self.selected_edition()
        if not e or self.job:
            return
        if not self.root:
            messagebox.showerror("Offox", "Choose your Offox storage folder first.")
            return
        free = self.free_space()
        if e.size and free is not None and e.size > free:
            messagebox.showerror("Not enough space", f"{e.label()} needs {format_size(e.size)}, but only {format_size(free)} is free.")
            return
        warning = (
            f"Download {e.label()} ({e.date})?\n\nSize: {format_size(e.size)}\nFree space: {format_size(free)}\n"
            f"Folder: {self.root}\n\n"
        )
        if e.size and e.size > 4 * 1024**3:
            warning += "Files over 4 GB do not fit on FAT32 drives (many USB sticks); use NTFS, exFAT or ext4.\n"
        if e.size and e.size > LARGE:
            warning += "This will take a long time. You can pause it and continue later, even after closing this program.\n"
        if any(w.domain == e.domain for w in self.installed):
            warning += f"\nIt replaces your current copy of https://{e.domain}/ when it is finished (the old copy stays usable until then)."
        if not messagebox.askokcancel("Download Wikipedia", warning):
            return
        self._run(e, self.root)

    def _run(self, e, root):
        self.stop = threading.Event()
        self.job = e
        self.download_btn["state"] = "disabled"
        self.pause_btn["state"] = "normal"
        self.cancel_btn["state"] = "normal"
        self.job_var.set(f"Downloading {e.label()} ({e.date})")
        roots = self.roots()
        stop = self.stop

        def work():
            try:
                folder = download_edition(e, root, roots, lambda p: self.events.put(("progress", p)), stop,
                                          log=lambda m: self.events.put(("log", m)))
                self.events.put(("done", (e, folder)))
            except Stopped:
                self.events.put(("stopped", e))
            except Exception as err:  # noqa: BLE001
                self.events.put(("failed", (e, err)))

        threading.Thread(target=work, daemon=True).start()

    def pause(self):
        if self.stop:
            self.stop.set()
            self.status_var.set("Pausing…")

    def cancel(self):
        if not self.job:
            return
        if messagebox.askyesno("Cancel download", "Stop and delete what was downloaded so far?"):
            self._cancel_after_stop = self.job
            self.stop.set()

    def _local_selection(self):
        sel = self.local_tree.selection()
        if not sel:
            return None, None
        kind, i = sel[0][0], int(sel[0][1:])
        return kind, (self.installed[i] if kind == "w" else self.pending[i])

    def resume_selected(self):
        kind, item = self._local_selection()
        if kind == "p" and not self.job:
            self._run(library.edition_from_state(item), item["root"])

    def update_selected(self):
        kind, item = self._local_selection()
        if kind != "w":
            return
        latest = next((e for e in self.editions if e.key == item.key), None)
        if not latest:
            messagebox.showinfo("Offox", "This copy is not in the Kiwix library list, so it cannot be updated from here.")
        elif latest.date <= item.date:
            messagebox.showinfo("Offox", f"{item.title} is up to date ({item.date}).")
        else:
            self.start_download(latest)

    def copy_address(self):
        kind, item = self._local_selection()
        if item:
            self.master.clipboard_clear()
            self.master.clipboard_append(f"https://{item.domain if kind == 'w' else item.get('domain')}/")

    def open_folder(self):
        kind, item = self._local_selection()
        path = (item.dir if kind == "w" else item["dir"]) if item else self.root
        if not path or not os.path.isdir(path):
            return
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa: S606
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])

    def import_zim(self):
        path = filedialog.askopenfilename(title="Choose a ZIM file", filetypes=[("ZIM files", "*.zim"), ("All files", "*")])
        if not path:
            return
        try:
            folder = library.import_file(self.root, self.roots(), path)
            messagebox.showinfo("Offox", f"Added. It is in {folder}")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Offox", str(e))
        self.refresh_local()

    def delete_selected(self):
        kind, item = self._local_selection()
        if not item:
            return
        if kind == "p":
            if self.job:
                messagebox.showinfo("Offox", "Pause the current download first.")
            elif messagebox.askyesno("Delete", f"Delete the unfinished download of {item['filename']}?"):
                cancel_download(item["dir"])
        elif messagebox.askyesno("Delete", f"Delete {item.title} ({format_size(item.size)}) from this computer?\n\n{item.dir}"):
            library.remove(item)
        self.refresh_local()

    def close(self):
        if self.job and not messagebox.askyesno("Offox", "A download is running. Pause it and quit? It continues the next time."):
            return
        if self.stop:
            self.stop.set()
        self.master.destroy()

    # ------------------------------------------------------------ events

    def _finish_job(self):
        self.job = None
        self.stop = None
        self.pause_btn["state"] = "disabled"
        self.cancel_btn["state"] = "disabled"
        self.progress["value"] = 0
        self.describe()
        self.refresh_local()

    def _poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                getattr(self, "_on_" + kind.replace("-", "_"))(value)
        except queue.Empty:
            pass
        self.master.after(150, self._poll)

    def _on_catalog(self, editions):
        self.editions = editions
        self.detail_var.set(f"{len(editions)} editions. Choose one and press Download.")
        self.refresh_local()

    def _on_catalog_error(self, err):
        self.detail_var.set(f"The list of Wikipedias could not be loaded: {err}. Check the internet connection and press Reload list.")

    def _on_log(self, message):
        self.status_var.set(message)

    def _on_progress(self, p):
        if p.fraction is not None:
            self.progress["value"] = p.fraction * 1000
        if p.phase == "downloading":
            self.status_var.set(f"{format_size(p.done)} of {format_size(p.total)}, {format_size(p.speed)}/s, {format_duration(p.eta)} left")
        elif p.phase == "checking":
            self.status_var.set(f"{p.message} {format_size(p.done)} of {format_size(p.total)}")
        else:
            self.status_var.set(p.message)

    def _on_done(self, value):
        e, folder = value
        self.job_var.set(f"Finished: {e.label()}. Open https://{e.domain}/ in Offox.")
        self.status_var.set(f"Saved in {folder}")
        self._finish_job()

    def _on_stopped(self, e):
        cancelled = getattr(self, "_cancel_after_stop", None)
        self._cancel_after_stop = None
        if cancelled:
            folder = next((p["dir"] for p in library.unfinished(self.roots()) if p.get("domain") == e.domain), None)
            if folder:
                cancel_download(folder)
            self.job_var.set("Download cancelled.")
            self.status_var.set("")
        else:
            self.job_var.set(f"Paused: {e.label()}. Resume it on the \"On this computer\" tab.")
        self._finish_job()

    def _on_failed(self, value):
        e, err = value
        self.job_var.set(f"Download failed: {e.label()}")
        self.status_var.set(str(err))
        self._finish_job()
        if isinstance(err, (DownloadError, library.SiteConflict, OSError)):
            messagebox.showerror("Download failed", str(err))
        else:
            messagebox.showerror("Download failed", repr(err))


def main(folder=None):
    if tk is None:
        print("The window needs Tkinter (Fedora: sudo dnf install python3-tkinter). Use the commands instead; see --help.")
        return 1
    master = tk.Tk()
    try:
        ttk.Style(master).theme_use("clam" if not sys.platform.startswith("win") else "vista")
    except tk.TclError:
        pass
    App(master, folder)
    master.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
