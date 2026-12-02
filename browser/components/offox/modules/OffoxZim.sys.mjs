/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

// Reads Kiwix ZIM archives (offline Wikipedia and friends) straight from
// disk, through the same `fs` adapter as everything else. Only the parts that
// are needed are read: a page view costs a few small reads for the directory
// lookup and one cluster read. Portable (Gecko + Node).
//
// Format: https://wiki.openzim.org/wiki/ZIM_file_format

import { decompress as zstdDecompress } from "./vendor/fzstd.mjs";
import { OffoxError } from "./OffoxUtil.sys.mjs";

const MAGIC = 72173914;
const NO_PAGE = 0xffffffff;
const REDIRECT = 0xffff;
const LINK_TARGET = 0xfffe;
const DELETED = 0xfffd;
const COMPRESSION_NONE = 1;
const COMPRESSION_XZ = 4;
const COMPRESSION_ZSTD = 5;
const DIRENT_READ = 512;
const DIRENT_CACHE = 4096;
const CLUSTER_CACHE = 6;

const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8");

export class ZimArchive {
  /**
   * @param {object} fs    file system adapter (needs stat and read with offset/length)
   * @param {string} path  the .zim file
   */
  constructor(fs, path) {
    this.fs = fs;
    this.path = path;
    this._dirents = new Map();
    this._clusters = new Map();
    this._mimeTypes = [];
  }

  static async open(fs, path) {
    let zim = new ZimArchive(fs, path);
    await zim._readHeader();
    return zim;
  }

  async _read(offset, length) {
    let bytes = await this.fs.read(this.path, { offset, length });
    if (bytes.length < length) {
      throw new OffoxError(500, `${this.path} is truncated (is the download complete?)`);
    }
    return bytes;
  }

  async _readHeader() {
    let stat = await this.fs.stat(this.path);
    if (!stat || stat.type !== "file") {
      throw new OffoxError(404, `ZIM file not found: ${this.path}`);
    }
    this.size = stat.size;
    let h = view(await this._read(0, 80));
    if (h.getUint32(0, true) !== MAGIC) {
      throw new OffoxError(500, `${this.path} is not a ZIM file`);
    }
    this.majorVersion = h.getUint16(4, true);
    this.minorVersion = h.getUint16(6, true);
    this.entryCount = h.getUint32(24, true);
    this.clusterCount = h.getUint32(28, true);
    this.urlPtrPos = u64(h, 32);
    this.titlePtrPos = u64(h, 40);
    this.clusterPtrPos = u64(h, 48);
    this.mimeListPos = u64(h, 56);
    this.mainPage = h.getUint32(64, true);
    this.checksumPos = u64(h, 72);
    // Since 6.1 everything readers show lives in namespace C.
    this.newNamespaces = this.majorVersion >= 6 && this.minorVersion >= 1;
    let ends = [
      this.urlPtrPos + this.entryCount * 8,
      this.titlePtrPos + this.entryCount * 4,
      this.clusterPtrPos + this.clusterCount * 8,
      this.checksumPos ? this.checksumPos + 16 : 0,
    ];
    if (ends.some(end => end > this.size)) {
      throw new OffoxError(500, `${this.path} is truncated (is the download complete?)`);
    }
    this.contentNamespace = this.newNamespaces ? "C" : "A";

    let end = Math.min(this.urlPtrPos, this.mimeListPos + 64 * 1024);
    let list = await this._read(this.mimeListPos, end - this.mimeListPos);
    let start = 0;
    for (let i = 0; i < list.length; i++) {
      if (list[i] === 0) {
        if (i === start) {
          break;
        }
        this._mimeTypes.push(decoder.decode(list.subarray(start, i)));
        start = i + 1;
      }
    }
  }

  // ------------------------------------------------------------ entries

  async _urlPointer(index) {
    return u64(view(await this._read(this.urlPtrPos + index * 8, 8)), 0);
  }

  /** The directory entry with this index (in URL order). */
  async entry(index) {
    if (index < 0 || index >= this.entryCount) {
      throw new OffoxError(404, "No such entry");
    }
    let cached = this._dirents.get(index);
    if (cached) {
      return cached;
    }
    let offset = await this._urlPointer(index);
    let length = Math.min(DIRENT_READ, this.size - offset);
    let bytes = await this._read(offset, length);
    let d = view(bytes);
    let mime = d.getUint16(0, true);
    let entry = {
      index,
      namespace: String.fromCharCode(bytes[3]),
      mimeType: null,
      redirect: null,
      cluster: null,
      blob: null,
    };
    let pos;
    if (mime === REDIRECT) {
      entry.redirect = d.getUint32(8, true);
      pos = 12;
    } else if (mime === LINK_TARGET || mime === DELETED) {
      pos = 8;
    } else {
      entry.mimeType = this._mimeTypes[mime] || "application/octet-stream";
      entry.cluster = d.getUint32(8, true);
      entry.blob = d.getUint32(12, true);
      pos = 16;
    }
    let urlEnd = bytes.indexOf(0, pos);
    let titleEnd = urlEnd === -1 ? -1 : bytes.indexOf(0, urlEnd + 1);
    if (titleEnd === -1) {
      if (length >= this.size - offset) {
        throw new OffoxError(500, "Damaged ZIM directory entry");
      }
      bytes = await this._read(offset, Math.min(64 * 1024, this.size - offset));
      urlEnd = bytes.indexOf(0, pos);
      titleEnd = bytes.indexOf(0, urlEnd + 1);
    }
    entry.urlBytes = bytes.slice(pos, urlEnd);
    entry.url = decoder.decode(entry.urlBytes);
    entry.title = decoder.decode(bytes.subarray(urlEnd + 1, titleEnd)) || entry.url;
    if (this._dirents.size >= DIRENT_CACHE) {
      this._dirents.delete(this._dirents.keys().next().value);
    }
    this._dirents.set(index, entry);
    return entry;
  }

  /** Finds an entry by namespace and URL (exact match), or null. */
  async find(namespace, url) {
    let key = encoder.encode(namespace + url);
    let lo = 0;
    let hi = this.entryCount - 1;
    while (lo <= hi) {
      let mid = (lo + hi) >>> 1;
      let e = await this.entry(mid);
      let c = compareBytes(concatKey(e.namespace, e.urlBytes), key);
      if (c === 0) {
        return e;
      }
      if (c < 0) {
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    return null;
  }

  /** Follows redirects to the entry that holds content. */
  async resolve(entry) {
    for (let hops = 0; entry && entry.redirect !== null; hops++) {
      if (hops > 50) {
        throw new OffoxError(500, "Redirect loop in ZIM file");
      }
      entry = await this.entry(entry.redirect);
    }
    return entry;
  }

  async mainEntry() {
    if (this.mainPage !== NO_PAGE && this.mainPage < this.entryCount) {
      return this.entry(this.mainPage);
    }
    return (await this.find("W", "mainPage")) || null;
  }

  /** Text of a metadata entry such as "Title", "Language" or "Date". */
  async metadata(name) {
    let e = await this.resolve(await this.find("M", name));
    return e && e.cluster !== null ? decoder.decode(await this.content(e)) : null;
  }

  // ------------------------------------------------------------ content

  async _clusterOffset(n) {
    return u64(view(await this._read(this.clusterPtrPos + n * 8, 8)), 0);
  }

  async _clusterEnd(n) {
    if (n + 1 < this.clusterCount) {
      return this._clusterOffset(n + 1);
    }
    return this.checksumPos || this.size;
  }

  /** The bytes of a content entry. */
  async content(entry) {
    entry = await this.resolve(entry);
    if (!entry || entry.cluster === null) {
      throw new OffoxError(404, "Entry has no content");
    }
    let start = await this._clusterOffset(entry.cluster);
    let info = (await this._read(start, 1))[0];
    let compression = info & 0x0f;
    let offsetSize = info & 0x10 ? 8 : 4;

    if (compression === COMPRESSION_NONE || compression === 0) {
      let base = start + 1;
      let first = readOffset(view(await this._read(base, offsetSize)), 0, offsetSize);
      let blobs = first / offsetSize - 1;
      if (entry.blob >= blobs) {
        throw new OffoxError(500, "Damaged ZIM cluster");
      }
      let pair = view(await this._read(base + entry.blob * offsetSize, offsetSize * 2));
      let from = readOffset(pair, 0, offsetSize);
      let to = readOffset(pair, offsetSize, offsetSize);
      return this._read(base + from, to - from);
    }

    let data = this._clusters.get(entry.cluster);
    if (!data) {
      if (compression === COMPRESSION_XZ) {
        throw new OffoxError(
          501,
          "This ZIM file uses the old XZ compression. Download a newer copy with the Offox Wikipedia downloader."
        );
      }
      if (compression !== COMPRESSION_ZSTD) {
        throw new OffoxError(501, `Unsupported ZIM compression ${compression}`);
      }
      let end = await this._clusterEnd(entry.cluster);
      let packed = await this._read(start + 1, end - start - 1);
      data = zstdDecompress(packed);
      if (this._clusters.size >= CLUSTER_CACHE) {
        this._clusters.delete(this._clusters.keys().next().value);
      }
      this._clusters.set(entry.cluster, data);
    }
    let v = view(data);
    let blobs = readOffset(v, 0, offsetSize) / offsetSize - 1;
    if (entry.blob >= blobs) {
      throw new OffoxError(500, "Damaged ZIM cluster");
    }
    let from = readOffset(v, entry.blob * offsetSize, offsetSize);
    let to = readOffset(v, (entry.blob + 1) * offsetSize, offsetSize);
    return data.subarray(from, to);
  }

  // ------------------------------------------------------------- search

  async _titleOrderList() {
    if (this._titleList !== undefined) {
      return this._titleList;
    }
    this._titleList = null;
    let listing = this.newNamespaces ? await this.find("X", "listing/titleOrdered/v1") : null;
    if (listing && listing.cluster !== null) {
      let bytes = await this.content(listing);
      this._titleList = { kind: "articles", bytes: bytes.slice(), count: bytes.length / 4 };
    }
    return this._titleList;
  }

  async _titleIndex(list, i) {
    if (list) {
      return view(list.bytes).getUint32(i * 4, true);
    }
    return view(await this._read(this.titlePtrPos + i * 4, 4)).getUint32(0, true);
  }

  /**
   * Articles whose title starts with `prefix`, in title order. Titles are
   * case sensitive, so "einstein" is also tried as "Einstein".
   */
  async suggest(prefix, limit = 10) {
    prefix = String(prefix || "").trim();
    if (!prefix) {
      return [];
    }
    let variants = [...new Set([
      prefix,
      prefix[0].toUpperCase() + prefix.slice(1),
      prefix.replace(/(^|\s)(\p{L})/gu, (m, s, c) => s + c.toUpperCase()),
      prefix.toLowerCase(),
    ])];
    let out = [];
    let seen = new Set();
    for (let variant of variants) {
      for (let e of await this._titlePrefix(variant, limit)) {
        if (!seen.has(e.index) && out.length < limit) {
          seen.add(e.index);
          out.push(e);
        }
      }
    }
    return out;
  }

  async _titlePrefix(prefix, limit) {
    let list = await this._titleOrderList();
    let count = list ? list.count : this.entryCount;
    let ns = this.contentNamespace;
    let target = encoder.encode(list ? prefix : ns + prefix);
    let keyOf = async i => {
      let e = await this.entry(await this._titleIndex(list, i));
      let t = encoder.encode(e.title);
      return { e, key: list ? t : concatKey(e.namespace, t) };
    };
    let lo = 0;
    let hi = count;
    while (lo < hi) {
      let mid = (lo + hi) >>> 1;
      if (compareBytes((await keyOf(mid)).key, target) < 0) {
        lo = mid + 1;
      } else {
        hi = mid;
      }
    }
    let out = [];
    for (let i = lo; i < count && out.length < limit; i++) {
      let { e, key } = await keyOf(i);
      if (!startsWith(key, target)) {
        break;
      }
      if (e.namespace !== ns) {
        continue;
      }
      if (e.redirect === null && !/^text\/html/.test(e.mimeType || "")) {
        continue;
      }
      out.push(e);
    }
    return out;
  }
}

/** Opens each ZIM file once and keeps it open while it does not change. */
export class ZimCache {
  constructor(fs) {
    this.fs = fs;
    this._open = new Map();
  }

  async get(path) {
    let stat = await this.fs.stat(path);
    let cached = this._open.get(path);
    if (cached && stat && cached.size === stat.size && cached.modified === stat.lastModified) {
      return cached.archive;
    }
    let archive = ZimArchive.open(this.fs, path);
    this._open.set(path, { archive, size: stat?.size, modified: stat?.lastModified });
    try {
      return await archive;
    } catch (e) {
      this._open.delete(path);
      throw e;
    }
  }
}

function view(bytes) {
  return new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
}

function u64(dv, offset) {
  return dv.getUint32(offset, true) + dv.getUint32(offset + 4, true) * 0x100000000;
}

function readOffset(dv, offset, size) {
  return size === 8 ? u64(dv, offset) : dv.getUint32(offset, true);
}

function concatKey(namespace, bytes) {
  let out = new Uint8Array(bytes.length + 1);
  out[0] = namespace.charCodeAt(0);
  out.set(bytes, 1);
  return out;
}

function compareBytes(a, b) {
  let n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) {
    if (a[i] !== b[i]) {
      return a[i] - b[i];
    }
  }
  return a.length - b.length;
}

function startsWith(bytes, prefix) {
  if (bytes.length < prefix.length) {
    return false;
  }
  for (let i = 0; i < prefix.length; i++) {
    if (bytes[i] !== prefix[i]) {
      return false;
    }
  }
  return true;
}
