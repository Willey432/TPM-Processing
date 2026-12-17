// The portal's Update pop-up (run by test_portal_update.py): it stays open while the server checks GitHub, then
// offers Install Now, and follows the install until the server is back. Prints what it saw.
const { chromium, devices } = require("playwright");
const out = process.argv[2]; const B = process.argv[3];
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ ...devices["iPhone 13"] });
  const page = await ctx.newPage();
  const errs = []; page.on("pageerror", (e) => errs.push(e.message));
  let r = await ctx.request.post(B + "/api/users", { headers: { "X-TPM": "1" }, data: { name: "Sam", password: "pw1234" } });
  console.log("login", r.status());
  await page.goto(B + "/#status");
  await page.waitForFunction(() => typeof S !== "undefined" && S.me);
  page.evaluate(() => updateServer()).catch(() => {});   // (its pop-up stays open to the end)
  await page.waitForSelector("#uc");
  await page.click("#uc");
  await page.waitForFunction(() => /Checking GitHub/.test(document.querySelector("#um").textContent));
  console.log("checking", await page.locator("#um").textContent(), "| spinner", await page.locator("#um .spin").count());
  await page.screenshot({ path: out + "/1_checking.png" });
  await page.waitForFunction(() => /Downloading/.test(document.querySelector("#um").textContent), null, { timeout: 20000 });
  console.log("downloading", await page.locator("#um").textContent());
  await page.waitForFunction(() => !document.querySelector("#ui").classList.contains("hidden"), null, { timeout: 20000 });
  console.log("open", await page.locator(".veil").count(), "| ready", await page.locator("#um").textContent(), "| button", await page.locator("#ui").textContent());
  console.log("warn", await page.locator("#uw").textContent());
  await page.screenshot({ path: out + "/2_ready.png" });
  await page.click("#ui");
  await page.waitForFunction(() => /Updated/.test(document.querySelector("#um").textContent), null, { timeout: 30000 });
  console.log("done", await page.locator("#um").textContent(), "| open", await page.locator(".veil").count());
  await page.screenshot({ path: out + "/3_done.png" });
  console.log("errors", JSON.stringify(errs));
  await browser.close();
})().catch((e) => { console.log("FAILED", e.message); process.exit(1); });
