/* Offline Wikipedia (ZIM files): the reader, the website it serves and
 * FireLine search.   node tests/zim.test.mjs
 * With python3 present, the site is added by the companion app itself
 * (offox/companion), as a user would. */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { ZimArchive } from "../../browser/components/offox/modules/OffoxZim.sys.mjs";
import { createOffox } from "../dev/preview-server.mjs";
import { NodeFS } from "../dev/node-adapters.mjs";
import { buildZim, sampleOldWikipedia, sampleWikipedia } from "./fixtures/zim-writer.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));

function check(cond, message) {
  if (!cond) throw new Error("Check failed: " + message);
  console.log("  ✓ " + message);
}

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "offox-zim-"));
const dec = new TextDecoder();

console.log("ZIM reader");
let zimPath = path.join(tmp, "wikipedia_en_all_nopic_2026-11.zim");
fs.writeFileSync(zimPath, sampleWikipedia());
let zim = await ZimArchive.open(NodeFS, zimPath);
check(zim.newNamespaces && zim.contentNamespace === "C", "current layout detected (namespace C)");
check((await zim.mainEntry()).url === "Main_Page", "main page found");
let redirect = await zim.find("C", "Einstein");
check(redirect.redirect !== null && (await zim.resolve(redirect)).url === "Albert_Einstein", "redirect followed");
check(dec.decode(await zim.content(redirect)).includes("Physicist"), "zstd-compressed article read");
check((await zim.content(await zim.find("C", "_assets_/photo.png")))[1] === 0x50, "uncompressed image read");
check((await zim.find("C", "Zürich")).title === "Zürich", "UTF-8 URLs found");
check((await zim.find("C", "Nope")) === null, "missing entries are null");
check((await zim.metadata("Language")) === "eng", "metadata read");
check((await zim.suggest("ein")).map(e => e.title).join() === "Einstein", "title search is case insensitive at the start");
check((await zim.suggest("a", 10)).map(e => e.title).join() === "AC/DC,Albert Einstein", "title search lists articles only");

let oldPath = path.join(tmp, "old.zim");
fs.writeFileSync(oldPath, sampleOldWikipedia());
let old = await ZimArchive.open(NodeFS, oldPath);
check(!old.newNamespaces && (await old.mainEntry()).url === "Main_Page", "old layout (namespace A) read");
check((await old.suggest("ber")).map(e => e.title).join() === "Berlin", "old layout title search");

let xzPath = path.join(tmp, "xz.zim");
let xz = Buffer.from(buildZim([{ ns: "C", url: "A", mime: "text/html", content: "<p>x</p>" }]));
let clusterPtr = Number(xz.readBigUInt64LE(48));
xz[Number(xz.readBigUInt64LE(clusterPtr))] = 4;
fs.writeFileSync(xzPath, xz);
let xzZim = await ZimArchive.open(NodeFS, xzPath);
let xzError = await xzZim.content(await xzZim.find("C", "A")).catch(e => e);
check(xzError.status === 501 && /XZ/.test(xzError.message), "old XZ files give a clear message");

let truncated = path.join(tmp, "truncated.zim");
fs.writeFileSync(truncated, sampleWikipedia().subarray(0, 300));
check(/truncated|not a ZIM/.test((await ZimArchive.open(NodeFS, truncated).then(z => z.find("C", "Main_Page")).catch(e => e)).message), "unfinished downloads are reported");

console.log("Offline Wikipedia website");
let root = path.join(tmp, "Offox Sites");
fs.mkdirSync(root);
let offox = await createOffox([root]);
let { router, fireline, registry } = offox;

let python = spawnSync("python3", ["--version"]).status === 0;
if (python) {
  let r = spawnSync("python3", ["-m", "offox_wiki", "--folder", root, "import", zimPath], {
    cwd: path.join(HERE, "../companion"),
    encoding: "utf8",
    env: { ...process.env, OFFOX_PROFILES: path.join(tmp, "none") },
  });
  check(r.status === 0, "the companion app added the ZIM file: " + (r.stdout || r.stderr).trim());
} else {
  let dir = path.join(root, "Wikipedia (English)");
  fs.mkdirSync(dir);
  fs.copyFileSync(zimPath, path.join(dir, path.basename(zimPath)));
  fs.writeFileSync(path.join(dir, "offox-site.json"), JSON.stringify({
    offox: 1, domain: "en.wikipedia.org", aliases: ["en.m.wikipedia.org"], title: "Wikipedia (English)",
    template: "zim", zim: path.basename(zimPath),
  }));
  console.log("  (python3 not found; site written by hand)");
}

function get(url, headers = {}) {
  return router.handle({
    method: "GET",
    url,
    headers: { "sec-fetch-dest": "document", "sec-fetch-site": "none", ...headers },
    isDocument: true,
    readBody: async () => new Uint8Array(0),
  });
}
let res = await get("https://en.wikipedia.org/");
check(res.status === 302 && res.headers.Location === "/wiki/Main_Page", "new site found without a restart; / goes to the main page");
res = await get("https://en.wikipedia.org/wiki/Albert_Einstein");
let html = dec.decode(res.body);
check(res.status === 200 && /text\/html/.test(res.headers["Content-Type"]) && html.includes("Physicist"), "article served at the Wikipedia address");
check(html.includes('id="offox-zim-bar"') && html.indexOf("offox-zim-bar") > html.indexOf("<body"), "search bar added to articles");
res = await get("https://en.wikipedia.org/wiki/Einstein");
check(res.status === 301 && res.headers.Location === "/wiki/Albert_Einstein", "redirect pages redirect");
res = await get("https://en.wikipedia.org/wiki/AC/DC");
check(res.status === 200 && dec.decode(res.body).includes("rock band"), "titles with a slash");
res = await get("https://en.wikipedia.org/wiki/Z%C3%BCrich");
check(res.status === 200, "percent-encoded titles");
res = await get("https://en.wikipedia.org/wiki/albert_Einstein");
check(res.status === 301 && res.headers.Location === "/wiki/Albert_Einstein", "first letter is case insensitive, like Wikipedia");
res = await get("https://en.wikipedia.org/wiki/_assets_/photo.png", { "sec-fetch-dest": "image" });
check(res.status === 200 && res.headers["Content-Type"] === "image/png", "images served with their type");
res = await get("https://en.wikipedia.org/wiki/_assets_/style.css", { "sec-fetch-dest": "style", range: "bytes=0-1" });
check(res.status === 206 && dec.decode(res.body) === "h1" && res.headers["Content-Range"] === "bytes 0-1/22", "Range requests");
res = await get("https://en.m.wikipedia.org/wiki/Albert_Einstein");
check(res.status === 200, "mobile address works too");
res = await get("https://en.wikipedia.org/w/index.php?title=AC/DC");
check(res.status === 301 && res.headers.Location === "/wiki/AC/DC", "/w/index.php?title=");
res = await get("https://en.wikipedia.org/wiki/Special:Search?search=einstein");
check(res.status === 302 && res.headers.Location === "/wiki/Albert_Einstein", "search for an exact title opens it");
res = await get("https://en.wikipedia.org/w/index.php?search=al&fulltext=1");
check(res.status === 200 && dec.decode(res.body).includes("/wiki/Albert_Einstein"), "search results page");
res = await get("https://en.wikipedia.org/wiki/Nothing_here");
check(res.status === 404 && dec.decode(res.body).includes("is not in this offline copy"), "missing article page");
res = await get("https://en.wikipedia.org/__offox/zim/suggest?q=z%C3%BC", { "sec-fetch-dest": "empty" });
check(JSON.parse(dec.decode(res.body))[0].url === "/wiki/Z%C3%BCrich", "suggestions API");
res = await get("https://en.wikipedia.org/__offox/zim/info", { "sec-fetch-dest": "empty" });
check(JSON.parse(dec.decode(res.body)).date === "2026-11-01", "info API");
res = await router.handle({ method: "POST", url: "https://en.wikipedia.org/wiki/A", headers: {}, readBody: async () => new Uint8Array(0) });
check(res.status === 405, "the offline copy is read only");
res = await get("https://wikipedia.org/");
check(res.status === 200 && res.file && res.file.path.includes("Offpedia"), "wikipedia.org is still the user's own Offpedia");
res = await get("https://de.wikipedia.org/wiki/Berlin");
check(res.status === 404 && dec.decode(res.body).includes("Offox Wikipedia downloader"), "a Wikipedia that is not downloaded points to the downloader");
res = await get("https://example.com/");
check(!dec.decode(res.body).includes("Wikipedia downloader") && !dec.decode(res.body).includes("{{HINT}}"), "other unknown sites do not");

console.log("FireLine");
let site = registry.lookup("en.wikipedia.org");
check(site.template === "zim" && site.zim.endsWith(".zim"), "registry knows the ZIM file");
let found = await fireline.search("einstein");
check(found.results.some(r => r.url === "https://en.wikipedia.org/wiki/Einstein" && r.kind === "article"), "FireLine finds offline articles");
found = await fireline.search("wikipedia english");
check(found.results[0].url === "https://en.wikipedia.org/", "FireLine finds the offline Wikipedia itself");

fs.rmSync(tmp, { recursive: true, force: true });
console.log("All ZIM checks passed.");
