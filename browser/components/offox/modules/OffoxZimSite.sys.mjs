/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

// Serves a website whose offox-site.json names a ZIM file (an offline
// Wikipedia made by the Offox Wikipedia downloader). URLs follow Wikipedia,
// so links to https://en.wikipedia.org/wiki/Foo open the offline article:
//
//   /                          main page
//   /wiki/<article>            article or resource (namespace C, or A in old files)
//   /wiki/Special:Search?search=  and  /w/index.php?search=  title search
//   /w/index.php?title=<article>  article
//   /I/…  /-/…  /M/…            other namespaces of old ZIM files
//   /__offox/zim/suggest?q=     JSON title suggestions
//   /__offox/zim/info           JSON metadata

import { OffoxError, escapeHtml, parseRange, utf8Encode } from "./OffoxUtil.sys.mjs";

const SEARCH_LIMIT = 40;

export async function serveZim(zims, req, url, site) {
  if (req.method !== "GET" && req.method !== "HEAD") {
    throw new OffoxError(405, "An offline Wikipedia can not be changed");
  }
  let zim = await zims.get(site.zim);
  let path = url.pathname;
  let q = url.searchParams;

  if (path === "/" || path === "/wiki" || path === "/wiki/" || path === "/index.html") {
    let main = await zim.resolve(await zim.mainEntry());
    if (!main) {
      return searchPage(zim, site, "");
    }
    return redirect(articleHref(zim, main), 302);
  }
  if (path === "/__offox/zim/suggest") {
    let found = await zim.suggest(q.get("q") || "", Math.min(Number(q.get("limit")) || 10, 50));
    return json(found.map(e => ({ title: e.title, url: articleHref(zim, e) })));
  }
  if (path === "/__offox/zim/info") {
    let info = { file: site.zim.split(/[\\/]/).pop(), entries: zim.entryCount };
    for (let key of ["Title", "Description", "Language", "Date", "Creator", "Publisher", "Flavour", "Name"]) {
      info[key.toLowerCase()] = await zim.metadata(key).catch(() => null);
    }
    return json(info);
  }
  if (path === "/w/index.php" || path === "/w/index.php/" || path === "/wiki/Special:Search") {
    if (q.has("title") && !q.has("search")) {
      return redirect(`/wiki/${encodeTitle(q.get("title"))}`);
    }
    let query = q.get("search") || q.get("q") || "";
    if (q.get("fulltext") !== "1" && query) {
      let exact = await findArticle(zim, query);
      if (exact) {
        return redirect(articleHref(zim, exact), 302);
      }
    }
    return searchPage(zim, site, query);
  }
  if (path === "/search") {
    return redirect(`/wiki/Special:Search?search=${encodeURIComponent(q.get("q") || "")}`, 302);
  }

  let m = /^\/(wiki|A|C|I|J|-|M|W)\/(.+)$/.exec(path);
  if (!m) {
    throw new OffoxError(404, `${path} is not part of ${site.title}`);
  }
  let name;
  try {
    name = decodeURIComponent(m[2]);
  } catch (e) {
    throw new OffoxError(400, "Bad path encoding");
  }
  if (m[1] === "A" || (m[1] === "C" && zim.newNamespaces)) {
    return redirect(`/wiki/${m[2]}${url.search}`);
  }
  let ns = m[1] === "wiki" ? zim.contentNamespace : m[1];
  let entry = await zim.find(ns, name);
  if (!entry && m[1] === "wiki") {
    entry = await findArticle(zim, name);
    if (entry) {
      return redirect(articleHref(zim, entry));
    }
  }
  if (!entry) {
    if (m[1] === "wiki" && isDocument(req)) {
      let page = await searchPage(zim, site, name.replace(/_/g, " "), true);
      page.status = 404;
      return page;
    }
    throw new OffoxError(404, `${name} is not in ${site.title}`);
  }
  if (entry.redirect !== null) {
    return redirect(articleHref(zim, await zim.resolve(entry)));
  }
  let body = await zim.content(entry);
  let type = entry.mimeType || "application/octet-stream";
  if (/^text\/html/.test(type)) {
    type = "text/html; charset=utf-8";
    if (entry.namespace === zim.contentNamespace) {
      body = utf8Encode(addToolbar(new TextDecoder().decode(body), site));
    }
  } else if (/^(text\/|application\/(javascript|json))/.test(type) && !/charset/.test(type)) {
    type += "; charset=utf-8";
  }
  return bytes(req, body, type);
}

async function findArticle(zim, text) {
  let title = String(text).trim();
  let candidates = [
    title,
    title.replace(/ /g, "_"),
    title.replace(/_/g, " "),
  ];
  for (let c of [...candidates]) {
    if (c) {
      candidates.push(c[0].toUpperCase() + c.slice(1));
    }
  }
  for (let c of new Set(candidates)) {
    let e = c && (await zim.find(zim.contentNamespace, c));
    if (e) {
      return zim.resolve(e);
    }
  }
  let [first] = await zim.suggest(title, 1);
  if (first && first.title.toLowerCase() === title.replace(/_/g, " ").toLowerCase()) {
    return zim.resolve(first);
  }
  return null;
}

function encodeTitle(title) {
  return String(title).trim().replace(/ /g, "_").split("/").map(encodeURIComponent).join("/");
}

function articleHref(zim, entry) {
  let path = entry.url.split("/").map(encodeURIComponent).join("/");
  if (entry.namespace === zim.contentNamespace) {
    return `/wiki/${path}`;
  }
  return `/${encodeURIComponent(entry.namespace)}/${path}`;
}

const TOOLBAR_STYLE = `#offox-zim-bar{all:initial;position:sticky;top:0;z-index:2147483647;display:flex;gap:.6rem;align-items:center;padding:.35rem .8rem;background:#f8f9fa;border-bottom:1px solid #c8ccd1;font:14px system-ui,sans-serif;color:#202122}
#offox-zim-bar a{color:#36c;text-decoration:none;font-weight:600;white-space:nowrap}
#offox-zim-bar form{display:flex;flex:1;max-width:32rem;margin:0}
#offox-zim-bar input{flex:1;font:inherit;padding:.25rem .5rem;border:1px solid #a2a9b1;border-radius:2px;background:#fff;color:#202122;min-width:0}
#offox-zim-bar button{font:inherit;margin-left:.3rem;padding:.25rem .7rem;border:1px solid #a2a9b1;border-radius:2px;background:#fff;color:#202122;cursor:pointer}
#offox-zim-bar span{opacity:.65;font-size:12px;white-space:nowrap}
@media(prefers-color-scheme:dark){#offox-zim-bar{background:#202122;color:#eaecf0;border-color:#54595d}#offox-zim-bar a{color:#88a3e8}#offox-zim-bar input,#offox-zim-bar button{background:#101418;color:#eaecf0;border-color:#72777d}}
@media(max-width:600px){#offox-zim-bar span{display:none}}`;

function toolbar(site, query = "") {
  return `<div id="offox-zim-bar" role="search"><a href="/">${escapeHtml(site.title)}</a><form action="/wiki/Special:Search" method="get"><input type="search" name="search" value="${escapeHtml(query)}" placeholder="Search ${escapeHtml(site.title)}" aria-label="Search" list="offox-zim-list" autocomplete="off"><datalist id="offox-zim-list"></datalist><button type="submit">Search</button></form><span>Offline copy</span></div>`;
}

const SUGGEST_SCRIPT = `(function(){var i=document.querySelector('#offox-zim-bar input'),l=document.getElementById('offox-zim-list'),t;if(!i)return;i.addEventListener('input',function(){clearTimeout(t);t=setTimeout(function(){if(!i.value.trim()){l.textContent='';return;}fetch('/__offox/zim/suggest?limit=8&q='+encodeURIComponent(i.value)).then(function(r){return r.json()}).then(function(a){l.textContent='';a.forEach(function(s){var o=document.createElement('option');o.value=s.title;l.appendChild(o)})}).catch(function(){})},150)})})();`;

function addToolbar(markup, site) {
  let bar = `<style>${TOOLBAR_STYLE}</style>${toolbar(site)}<script>${SUGGEST_SCRIPT}</script>`;
  let m = /<body[^>]*>/i.exec(markup);
  if (m) {
    let at = m.index + m[0].length;
    return markup.slice(0, at) + bar + markup.slice(at);
  }
  return bar + markup;
}

async function searchPage(zim, site, query, missing = false) {
  let results = query ? await zim.suggest(query, SEARCH_LIMIT) : [];
  let items = results
    .map(e => `<li><a href="${escapeHtml(articleHref(zim, e))}">${escapeHtml(e.title)}</a></li>`)
    .join("");
  let heading = missing
    ? `<p>The article <b>${escapeHtml(query)}</b> is not in this offline copy.</p>`
    : "";
  let list = query
    ? results.length
      ? `<p>Articles starting with <b>${escapeHtml(query)}</b>:</p><ul>${items}</ul>`
      : `<p>No article titles start with <b>${escapeHtml(query)}</b>. Titles are searched from their first letters.</p>`
    : "";
  let body = `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${escapeHtml(query ? `${query} - Search` : "Search")} - ${escapeHtml(site.title)}</title><meta name="fireline" content="noindex">
<style>${TOOLBAR_STYLE}
body{margin:0;font:16px system-ui,sans-serif;background:#fff;color:#202122}main{max-width:52rem;margin:1.5rem auto;padding:0 1rem}a{color:#36c}li{margin:.3rem 0}
@media(prefers-color-scheme:dark){body{background:#101418;color:#eaecf0}a{color:#88a3e8}}</style></head>
<body>${toolbar(site, query)}<main><h1>Search</h1>${heading}${list}</main><script>${SUGGEST_SCRIPT}</script></body></html>`;
  let out = utf8Encode(body);
  return {
    status: 200,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Content-Length": String(out.length),
      "Cache-Control": "no-store",
    },
    body: out,
  };
}

function bytes(req, body, type) {
  let headers = {
    "Content-Type": type,
    "Accept-Ranges": "bytes",
    "Cache-Control": "max-age=3600",
    "X-Content-Type-Options": "nosniff",
  };
  let size = body.length;
  let range = req.headers.range ? parseRange(req.headers.range, size) : null;
  if (range && range.unsatisfiable) {
    headers["Content-Range"] = `bytes */${size}`;
    return { status: 416, headers, body: new Uint8Array(0) };
  }
  if (range) {
    let part = body.subarray(range.start, range.end + 1);
    headers["Content-Range"] = `bytes ${range.start}-${range.end}/${size}`;
    headers["Content-Length"] = String(part.length);
    return { status: 206, headers, body: req.method === "HEAD" ? new Uint8Array(0) : part };
  }
  headers["Content-Length"] = String(size);
  return { status: 200, headers, body: req.method === "HEAD" ? new Uint8Array(0) : body };
}

function json(value) {
  let body = utf8Encode(JSON.stringify(value));
  return {
    status: 200,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Content-Length": String(body.length),
      "Cache-Control": "no-store",
    },
    body,
  };
}

function redirect(location, status = 301) {
  return {
    status,
    headers: { Location: location, "Content-Length": "0", "Cache-Control": "no-store" },
    body: new Uint8Array(0),
  };
}

function isDocument(req) {
  let dest = req.headers["sec-fetch-dest"];
  if (dest) {
    return dest === "document" || dest === "iframe" || dest === "frame";
  }
  return req.isDocument || /text\/html/.test(req.headers.accept || "");
}
