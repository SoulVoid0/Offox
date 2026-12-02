// Writes small ZIM files for the tests (the reader is tested against
// these). Follows https://wiki.openzim.org/wiki/ZIM_file_format.
//
// entries: [{ ns, url, title?, mime?, content?: string|Uint8Array,
//             redirect?: [ns, url], compress?: boolean }]

import crypto from "node:crypto";
import zlib from "node:zlib";

const enc = new TextEncoder();

function cmp(a, b) {
  return Buffer.compare(Buffer.from(a), Buffer.from(b));
}

export function buildZim(entries, { major = 6, minor = 1, mainPage = null, titleListing = true } = {}) {
  entries = entries.map(e => ({ ...e }));
  if (titleListing && minor >= 1) {
    entries.push({ ns: "X", url: "listing/titleOrdered/v1", mime: "application/octet-stream", content: new Uint8Array(0), compress: false, listing: true });
  }
  for (let e of entries) {
    e.key = enc.encode(e.ns + e.url);
    e.titleKey = enc.encode(e.ns + (e.title || e.url));
  }
  entries.sort((a, b) => cmp(a.key, b.key));
  entries.forEach((e, i) => (e.index = i));
  let byKey = new Map(entries.map(e => [e.ns + e.url, e]));

  let listing = entries.find(e => e.listing);
  if (listing) {
    let articles = entries
      .filter(e => e.ns === "C" && (e.redirect || /^text\/html/.test(e.mime || "")))
      .sort((a, b) => cmp(enc.encode(a.title || a.url), enc.encode(b.title || b.url)));
    let buf = Buffer.alloc(articles.length * 4);
    articles.forEach((e, i) => buf.writeUInt32LE(e.index, i * 4));
    listing.content = new Uint8Array(buf);
  }

  let mimes = [];
  for (let e of entries) {
    if (!e.redirect && !mimes.includes(e.mime)) {
      mimes.push(e.mime);
    }
  }

  let clusters = [{ compress: true, blobs: [] }, { compress: false, blobs: [] }];
  for (let e of entries) {
    if (e.redirect) {
      continue;
    }
    let c = e.compress === false ? clusters[1] : clusters[0];
    e.cluster = c;
    e.blob = c.blobs.length;
    c.blobs.push(typeof e.content === "string" ? enc.encode(e.content) : e.content);
  }
  clusters = clusters.filter(c => c.blobs.length);
  clusters.forEach((c, i) => (c.n = i));

  let clusterBytes = clusters.map(c => {
    let offsets = Buffer.alloc((c.blobs.length + 1) * 4);
    let pos = offsets.length;
    c.blobs.forEach((b, i) => {
      offsets.writeUInt32LE(pos, i * 4);
      pos += b.length;
    });
    offsets.writeUInt32LE(pos, c.blobs.length * 4);
    let raw = Buffer.concat([offsets, ...c.blobs.map(b => Buffer.from(b))]);
    let body = c.compress ? zlib.zstdCompressSync(raw) : raw;
    return Buffer.concat([Buffer.from([c.compress ? 5 : 1]), body]);
  });

  let dirents = entries.map(e => {
    let strings = Buffer.concat([Buffer.from(e.url), Buffer.from([0]), Buffer.from(e.title || ""), Buffer.from([0])]);
    if (e.redirect) {
      let target = byKey.get(e.redirect[0] + e.redirect[1]);
      let h = Buffer.alloc(12);
      h.writeUInt16LE(0xffff, 0);
      h[3] = e.ns.charCodeAt(0);
      h.writeUInt32LE(target.index, 8);
      return Buffer.concat([h, strings]);
    }
    let h = Buffer.alloc(16);
    h.writeUInt16LE(mimes.indexOf(e.mime), 0);
    h[3] = e.ns.charCodeAt(0);
    h.writeUInt32LE(e.cluster.n, 8);
    h.writeUInt32LE(e.blob, 12);
    return Buffer.concat([h, strings]);
  });

  let mimeList = Buffer.concat([...mimes.map(m => Buffer.concat([Buffer.from(m), Buffer.from([0])])), Buffer.from([0])]);
  let mimeListPos = 80;
  let urlPtrPos = mimeListPos + mimeList.length;
  let titlePtrPos = urlPtrPos + entries.length * 8;
  let direntPos = titlePtrPos + entries.length * 4;
  let direntOffsets = [];
  let p = direntPos;
  for (let d of dirents) {
    direntOffsets.push(p);
    p += d.length;
  }
  let clusterPtrPos = p;
  let clusterStart = clusterPtrPos + clusters.length * 8;
  let clusterOffsets = [];
  p = clusterStart;
  for (let c of clusterBytes) {
    clusterOffsets.push(p);
    p += c.length;
  }
  let checksumPos = p;

  let urlPtrs = Buffer.alloc(entries.length * 8);
  direntOffsets.forEach((o, i) => urlPtrs.writeBigUInt64LE(BigInt(o), i * 8));
  let titleOrder = [...entries].sort((a, b) => cmp(a.titleKey, b.titleKey));
  let titlePtrs = Buffer.alloc(entries.length * 4);
  titleOrder.forEach((e, i) => titlePtrs.writeUInt32LE(e.index, i * 4));
  let clusterPtrs = Buffer.alloc(clusters.length * 8);
  clusterOffsets.forEach((o, i) => clusterPtrs.writeBigUInt64LE(BigInt(o), i * 8));

  let main = mainPage ? byKey.get(mainPage[0] + mainPage[1]).index : 0xffffffff;
  let header = Buffer.alloc(80);
  header.writeUInt32LE(72173914, 0);
  header.writeUInt16LE(major, 4);
  header.writeUInt16LE(minor, 6);
  crypto.randomFillSync(header, 8, 16);
  header.writeUInt32LE(entries.length, 24);
  header.writeUInt32LE(clusters.length, 28);
  header.writeBigUInt64LE(BigInt(urlPtrPos), 32);
  header.writeBigUInt64LE(BigInt(titlePtrPos), 40);
  header.writeBigUInt64LE(BigInt(clusterPtrPos), 48);
  header.writeBigUInt64LE(BigInt(mimeListPos), 56);
  header.writeUInt32LE(main, 64);
  header.writeUInt32LE(0xffffffff, 68);
  header.writeBigUInt64LE(BigInt(checksumPos), 72);

  let body = Buffer.concat([header, mimeList, urlPtrs, titlePtrs, ...dirents, clusterPtrs, ...clusterBytes]);
  let md5 = crypto.createHash("md5").update(body).digest();
  return Buffer.concat([body, md5]);
}

/** A tiny offline Wikipedia in the current (namespace C) layout. */
export function sampleWikipedia() {
  let png = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
    "base64"
  );
  let page = (title, body) =>
    `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${title}</title><link rel="stylesheet" href="./_assets_/style.css"></head><body><h1>${title}</h1>${body}</body></html>`;
  return buildZim(
    [
      { ns: "C", url: "Main_Page", title: "Main Page", mime: "text/html", content: page("Main Page", '<p>Welcome. Read about <a href="./Albert_Einstein">Albert Einstein</a> or <a href="./AC/DC">AC/DC</a>.</p>') },
      { ns: "C", url: "Albert_Einstein", title: "Albert Einstein", mime: "text/html", content: page("Albert Einstein", '<p>Physicist, relativity.</p><img src="./_assets_/photo.png">') },
      { ns: "C", url: "Einstein", title: "Einstein", redirect: ["C", "Albert_Einstein"] },
      { ns: "C", url: "AC/DC", title: "AC/DC", mime: "text/html", content: page("AC/DC", '<p>A rock band. See <a href="../Albert_Einstein">Einstein</a>.</p>') },
      { ns: "C", url: "Zürich", title: "Zürich", mime: "text/html", content: page("Zürich", "<p>A city.</p>") },
      { ns: "C", url: "_assets_/style.css", mime: "text/css", content: "h1{color:rgb(1, 2, 3)}" },
      { ns: "C", url: "_assets_/photo.png", mime: "image/png", content: new Uint8Array(png), compress: false },
      { ns: "M", url: "Title", mime: "text/plain", content: "Wikipedia" },
      { ns: "M", url: "Language", mime: "text/plain", content: "eng" },
      { ns: "M", url: "Date", mime: "text/plain", content: "2026-11-01" },
      { ns: "W", url: "mainPage", redirect: ["C", "Main_Page"] },
    ],
    { mainPage: ["C", "Main_Page"] }
  );
}

/** The same in the older layout (articles in A, images in I). */
export function sampleOldWikipedia() {
  return buildZim(
    [
      { ns: "A", url: "Main_Page", title: "Main Page", mime: "text/html", content: '<html><body><h1>Old main</h1><a href="Berlin">Berlin</a><img src="../I/x.png"></body></html>' },
      { ns: "A", url: "Berlin", title: "Berlin", mime: "text/html", content: "<html><body><h1>Berlin</h1></body></html>" },
      { ns: "I", url: "x.png", mime: "image/png", content: new Uint8Array([137, 80, 78, 71]), compress: false },
      { ns: "M", url: "Title", mime: "text/plain", content: "Old Wikipedia" },
    ],
    { major: 5, minor: 0, mainPage: ["A", "Main_Page"], titleListing: false }
  );
}
