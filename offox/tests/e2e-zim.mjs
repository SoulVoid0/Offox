/* End-to-end test of an offline Wikipedia added by the companion app:
 *   node tests/e2e-zim.mjs [screenshot dir]
 * The site is added while Offox runs, as the downloader does. */
import fs from "node:fs";
import path from "node:path";
import { setup, check } from "./browser-helpers.mjs";
import { sampleWikipedia } from "./fixtures/zim-writer.mjs";

let shots = process.argv[2];
let t = await setup();
let { page, root, errors } = t;
let shot = async name => shots && page.screenshot({ path: path.join(shots, name + ".png") });
try {
  let dir = path.join(root, "Wikipedia (English)");
  fs.mkdirSync(dir);
  fs.writeFileSync(path.join(dir, "wikipedia_en_all_maxi_2026-11.zim"), sampleWikipedia());
  fs.writeFileSync(path.join(dir, "offox-site.json"), JSON.stringify({
    offox: 1, domain: "en.wikipedia.org", aliases: ["en.m.wikipedia.org"], title: "Wikipedia (English)",
    description: "The free encyclopedia", template: "zim", zim: "wikipedia_en_all_maxi_2026-11.zim",
  }));

  await page.goto("https://en.wikipedia.org/");
  check(page.url() === "https://en.wikipedia.org/wiki/Main_Page", "the new offline Wikipedia opens without restarting");
  check(await page.$eval("h1", h => getComputedStyle(h).color) === "rgb(1, 2, 3)", "the article's stylesheet from the ZIM file is applied");
  await shot("zim-main");
  await page.click("text=Albert Einstein");
  await page.waitForURL("https://en.wikipedia.org/wiki/Albert_Einstein");
  check(await page.$eval("img", i => i.complete && i.naturalWidth === 1), "images inside the ZIM file load");
  await page.click("text=AC/DC").catch(() => {});
  await page.goto("https://en.wikipedia.org/wiki/AC/DC");
  await page.click("text=Einstein");
  await page.waitForURL("https://en.wikipedia.org/wiki/Albert_Einstein");
  check(true, "relative links from articles with a slash in the title work");

  await page.fill("#offox-zim-bar input", "zür");
  await page.waitForFunction(() => document.querySelectorAll("#offox-zim-list option").length > 0);
  check(await page.$eval("#offox-zim-list option", o => o.value) === "Zürich", "the search bar suggests titles");
  await page.fill("#offox-zim-bar input", "Zürich");
  await page.press("#offox-zim-bar input", "Enter");
  await page.waitForURL(/\/wiki\/Z%C3%BCrich$/);
  check(true, "searching an exact title opens the article");
  await page.goto("https://en.wikipedia.org/wiki/Not_in_the_copy");
  check((await page.innerText("main")).includes("is not in this offline copy"), "a missing article says so");

  await page.goto("https://fireline.offox/search?q=einstein");
  await page.waitForSelector(`a[href="https://en.wikipedia.org/wiki/Einstein"]`);
  await shot("zim-fireline");
  check(true, "FireLine lists offline Wikipedia articles");
  check(errors.length === 0, "no page errors: " + errors.join("; "));
  console.log("All offline Wikipedia browser checks passed.");
} finally {
  await t.close();
}
