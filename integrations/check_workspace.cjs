// Called by check_card.cjs --workspace against a real local project.
const assert = require("node:assert/strict");
const { mkdirSync } = require("node:fs");
const path = require("node:path");
module.exports = async (browser, url, data) => {
  const out = path.resolve(__dirname, "../artifacts/workspace");
  mkdirSync(out, { recursive: true });
  const origin = new URL(url).origin;
  assert(origin.startsWith("http://127.0.0.1:"));
  const page = await browser.newPage({
    viewport: { width: 1280, height: 900 },
  });
  page.setDefaultTimeout(7000);
  const errors = [];
  page.on("pageerror", (err) => errors.push(err.message));
  page.on("console", (msg) => {
    if (msg.type() === "error") console.log(msg.text().slice(0, 140));
  });
  await page.route("**/*", (r) =>
    new URL(r.request().url()).origin === origin ? r.continue() : r.abort(),
  );
  // Keep browser tests from overwriting the learner's system clipboard.
  await page.addInitScript(() =>
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: async (v) => (window.copied = v) },
    }),
  );
  const click = (id) => page.locator("#" + id).click();
  const shot = (name) =>
    page.screenshot({ fullPage: true, path: path.join(out, name + ".png") });
  try {
    await page.goto(url);
    await page.locator("#stats b").first().waitFor();
    assert.equal(page.url(), origin + "/");
    assert.equal(await page.locator("#name").textContent(), data.name);
    assert.equal(await page.locator(".row").count(), data.total);
    await shot("desktop");
    for (const [i, p] of data.objectives.entries()) {
      const changed = page.waitForResponse(
        (r) => new URL(r.url()).pathname === "/diagnosis",
      );
      await page.locator(".row").nth(i).click();
      const response = await changed;
      assert.equal((await response.json()).objective_id, p.objective_id);
      await page.locator("#stats b").first().waitFor();
      if (data.pending) continue;
      await click("start");
      await click("hint");
      if (await page.locator("#choices button").count()) {
        await page.locator("#choices button").first().click();
        assert((await page.locator("#feedback").innerText()).length > 5);
        if (i === 0) await shot("lesson");
        await click("again");
        await page.locator("#choices button").last().click();
      }
      await click("follow");
      assert(
        (await page.evaluate(() => window.copied)).includes(p.objective_name),
      );
    }
    await click("reload");
    await page.getByText("已刷新学习记录").waitFor();
    await click("report");
    assert.equal(await page.locator("#results tr").count(), data.total);
    await page.locator("#toast").waitFor({ state: "hidden" });
    await shot("report");
    await page.reload();
    await page.locator("#stats b").first().waitFor();
    await page.setViewportSize({ width: 375, height: 812 });
    await shot("mobile");
    for (const name of ["home", "report"]) {
      await click(name);
      assert(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      );
    }
    const other = await browser.newPage();
    await other.goto(url);
    await other.getByText(/链接已使用/).waitFor({ timeout: 5000 });
    assert.deepEqual(errors, []);
    console.log(
      "PASS: diagnosis, practice, copy, refresh, report, mobile, reload, one-use link",
    );
  } catch (err) {
    await shot("failure");
    console.error(
      errors,
      await page
        .locator("#notice")
        .textContent({ timeout: 1000 })
        .catch(() => ""),
    );
    throw err;
  }
};
