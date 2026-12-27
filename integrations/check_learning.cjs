// Isolated library only. Solve the displayed problem without reading the stored key.
const assert = require("node:assert/strict");
const { mkdirSync } = require("node:fs");
const path = require("node:path");
module.exports = async (browser, url) => {
  const out = path.resolve(__dirname, "../artifacts/learning");
  mkdirSync(out, { recursive: true });
  const origin = new URL(url).origin;
  assert(origin.startsWith("http://127.0.0.1:"));
  const page = await browser.newPage({
    viewport: { width: 1250, height: 880 },
  });
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/*", (r) =>
    new URL(r.request().url()).origin === origin ? r.continue() : r.abort(),
  );
  const click = (id) => page.locator("#" + id).click();
  const shot = (name) =>
    page.screenshot({ fullPage: true, path: path.join(out, name + ".png") });
  try {
    await page.goto(url);
    await page.locator("#stats b").first().waitFor();
    await shot("home");
    await click("tutor");
    await page.getByText(/这段 Python 代码/).waitFor();
    const first = await page.locator("#messages p").first().innerText();
    await click("clue");
    await page.locator("#chatInput").fill("999");
    await page.locator("#chatInput").press("Enter");
    await page.getByText(/还差一点/).waitFor();
    await shot("tutor");
    await click("explain");
    await page
      .locator("#messages")
      .getByText(/答案是/)
      .waitFor();
    await click("change");
    await page.waitForFunction(
      () => !document.getElementById("chatInput").disabled,
    );
    assert.notEqual(
      first,
      await page.locator("#messages p").last().innerText(),
    );
    await click("closeChat");
    await click("check");
    await click("confirmCheck");
    await page.locator("#response").waitFor();
    const prompt = await page.locator("#task").innerText();
    const m = prompt.match(
      /x = (\d+)\ny = x \+ (\d+)\nx = (\d+)\nprint\(y \+ x\)/,
    );
    assert(m, "Unexpected variable task");
    const answer = String(Number(m[1]) + Number(m[2]) + Number(m[3]));
    await click("dismiss");
    await page.reload();
    await page.locator("#stats b").first().waitFor();
    assert(await page.locator("#tutor").isDisabled());
    await click("check");
    assert.equal(await page.locator("#task").innerText(), prompt);
    await shot("check");
    await page.locator("#response").fill(answer);
    await page.locator("#answerForm button").click();
    await page
      .locator("#receipt")
      .getByText(/答对了/)
      .waitFor();
    await page.waitForFunction(
      () => !document.getElementById("dismiss").disabled,
    );
    await shot("receipt");
    await click("dismiss");
    assert(await page.locator("#check").isDisabled());
    await click("report");
    assert.equal(await page.locator("#metrics b").first().innerText(), "1");
    await shot("report");
    await click("home");
    await page.setViewportSize({ width: 375, height: 812 });
    await page.locator(".row").nth(1).click();
    await click("tutor");
    await page
      .locator("#messages")
      .getByText(/这段 Python 代码/)
      .waitFor();
    assert(
      await page
        .locator("#conversation")
        .evaluate((d) => d.scrollWidth <= d.clientWidth),
    );
    await shot("mobile");
    assert.deepEqual(errors, []);
    console.log(
      "PASS: tutor, hint, new task, reload, submit, report and mobile",
    );
  } catch (e) {
    await shot("failure");
    console.error(
      errors,
      await page
        .locator("#receipt")
        .textContent()
        .catch(() => ""),
    );
    throw e;
  }
};
