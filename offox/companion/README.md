# Offox Wikipedia downloader

A small companion program for [Offox](../../README.md) that downloads the
**whole of Wikipedia**, in your language, so you can read it in Offox without an
internet connection.

Offox itself never goes online, so it cannot download anything. This program
does the downloading (only when you press **Download**), saves Wikipedia into
your Offox storage folder, and Offox then shows it at its real address:

- `https://en.wikipedia.org/` (or `de.wikipedia.org`, `fr.wikipedia.org`, ...)
  opens your offline copy, starting at its main page.
- Links to Wikipedia from any of your websites, and addresses you type, such as
  `https://en.wikipedia.org/wiki/Albert_Einstein`, open the offline article.
  `en.m.wikipedia.org` works too.
- A search bar at the top of every article finds articles by title, with
  suggestions as you type. **FireLine** also lists matching articles.
- `https://wikipedia.org/` stays **Offpedia**, your own wiki.

The copies come from [Kiwix](https://www.kiwix.org/), which publishes Wikipedia
as single `.zim` files every month (the same files the Kiwix apps use). Offox
reads `.zim` files directly; nothing else needs to be installed or running.

## Mind the size

Wikipedia is big. The program shows the exact size of every edition before you
download it, checks that there is enough free space, and refuses if there is
not. Rough sizes (they grow a little every month; the program shows the real one):

| Edition | English | German / French | Smaller languages |
|---|---|---|---|
| **Full, with images** (`maxi`) | **over 100 GB** | 35 to 45 GB | from a few hundred MB |
| **Full, no images** (`nopic`) | about 50 GB | 15 to 20 GB | from tens of MB |
| **Introductions only** (`mini`) | about 12 GB | 4 to 6 GB | from a few MB |

Things to know:

- **Time.** At 100 Mbit/s, 100 GB takes about 2.5 hours; at 20 Mbit/s, more
  than 11 hours. You can pause at any time, close the program, and resume
  later; it continues where it stopped.
- **Updates need room for two copies.** When you update to a newer month, the
  old copy keeps working until the new one is complete and checked, then the old
  file is deleted. So an update needs the new file's size in free space.
- **USB sticks and FAT32.** Drives formatted as FAT32 (common on USB sticks)
  cannot hold files over 4 GB. Use a drive formatted as NTFS, exFAT or ext4 for
  the large editions.
- **The download is checked.** The file is verified against the SHA-256
  checksum published by Kiwix and the checksum stored inside every `.zim` file.
  A damaged download is deleted and never shown in Offox.
- **Your data usage.** If your internet plan has a data cap, a full download
  may use all of it.

## Get it

From the [Releases page](https://github.com/SoulVoid0/Offox/releases/latest),
next to Offox:

- **Windows:** `Offox-Wikipedia-Downloader-<version>.exe`. Run it; there is
  nothing to install. SmartScreen may warn because it is not signed: click
  *More info*, then *Run anyway*.
- **Linux:** `Offox-Wikipedia-Downloader-<version>-x86_64`. Make it executable
  (`chmod +x Offox-Wikipedia-Downloader-*`) and run it.

Or run it from this folder with Python 3.9 or newer (no extra packages; the
window needs Tkinter, on Fedora `sudo dnf install python3-tkinter`):

```sh
python3 offox/companion/offox-wiki.py
```

## Use it

1. Start Offox once and add a storage folder in `about:offox`, if you have not
   already. The downloader finds your storage folders by itself (from Offox's
   settings, also for portable installs). You can also choose a folder with
   **Choose...**; if Offox does not use that folder yet, add it in
   `about:offox` afterwards.
2. On the **Download** tab, type your language (for example `English` or
   `en`), pick an edition and press **Download**. The dialog shows the size and
   the free space before anything starts.
3. Watch the progress at the bottom. **Pause** stops and keeps what was
   downloaded; **Cancel** stops and deletes it.
4. When it says *Finished*, open `https://en.wikipedia.org/` (your language) in
   Offox. Offox notices the new copy by itself; there is no need to restart it.

The **On this computer** tab lists your offline Wikipedias and unfinished
downloads: **Update** fetches a newer month when Kiwix has one, **Resume**
continues a paused download, **Delete** removes a copy, and **Add a .zim
file...** adds a `.zim` file you already have (from Kiwix or a friend's drive).
Other Kiwix files work too: `wiktionary_*` files open at
`<language>.wiktionary.org`, and any other `.zim` file at `<name>.offline`.

Tick **Show topic selections** to see smaller editions such as *Medicine* or
*Top articles*.

## Command line

The same program has commands, which are handy on servers or for scripting
(on Windows, run them with Python, as the `.exe` has no console):

```sh
offox-wiki folders                       # the Offox storage folders it found
offox-wiki catalog --lang en             # editions for a language, with sizes
offox-wiki download en --flavour nopic   # English without images (asks first; -y to skip)
offox-wiki download wikipedia_de_all_maxi_2026-11
offox-wiki resume                        # continue paused or interrupted downloads
offox-wiki list                          # installed copies and unfinished downloads
offox-wiki remove en.wikipedia.org
offox-wiki import ~/Downloads/wikipedia_fr_all_mini_2026-10.zim [--move] [--domain ...]
offox-wiki --folder /media/usb/Offox download simple -y   # into a given storage folder
```

Press Ctrl+C to pause a download; `offox-wiki resume` continues it.

## How it fits together

```
 library.kiwix.org (list)  ─┐
 download.kiwix.org (file) ─┴─► Offox Wikipedia downloader ──► <storage folder>/Wikipedia (English)/
                                 (resume, checksums)               offox-site.json   {"template": "zim", "zim": "...zim",
                                                                                      "domain": "en.wikipedia.org"}
                                                                   wikipedia_en_all_maxi_2026-11.zim
                                                                           │
 Offox (no network) ── https://en.wikipedia.org/wiki/... ──► OffoxRouter ─► OffoxZim reads the article from the .zim
```

- The list of editions comes from the Kiwix library feed
  (`https://library.kiwix.org/catalog/v2/entries?category=wikipedia`); if that
  is unreachable, from the file listing of `https://download.kiwix.org/zim/wikipedia/`.
- Downloads go to `<file>.zim.part` next to an `offox-download.json` that
  remembers what is being downloaded, so a download can be resumed after a
  restart. Only a complete, verified file is renamed to `.zim`, and only then
  is `offox-site.json` written, which is what makes Offox show the site.
- In Offox, `browser/components/offox/modules/OffoxZim.sys.mjs` reads ZIM files
  (directory lookups by binary search, zstd clusters through a bundled
  decompressor) and `OffoxZimSite.sys.mjs` maps Wikipedia's URLs onto them.
  When Offox is asked for an address it does not know, it re-reads the storage
  folders (at most every 3 seconds), so a new copy shows up without a restart.
- Very old `.zim` files that use XZ compression (from before 2021) are not
  supported; Offox says so. Download a current copy instead.
- Full-text search inside articles is not available; search finds articles by
  the start of their title.

Settings for testing or mirrors: `OFFOX_KIWIX_LIBRARY` and
`OFFOX_KIWIX_DOWNLOADS` change the two addresses above; `OFFOX_PROFILES` adds
folders to look for Offox profiles in. The program honours the usual
`HTTPS_PROXY` setting.

## Tests

```sh
python3 -m unittest discover -s offox/companion/tests -v   # downloader, against a fake Kiwix server
node offox/tests/zim.test.mjs                               # Offox reading ZIM files (uses the downloader to add one)
node offox/tests/e2e-zim.mjs                                # the same in Chromium (needs Playwright)
```

The tests make small ZIM files with `offox/tests/fixtures/zim-writer.mjs`.
