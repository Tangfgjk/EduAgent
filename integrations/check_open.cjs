// All writes go to the temporary project made by open_demo.py.
const { spawn } = require("node:child_process");
const assert = require("node:assert/strict");
const path = require("node:path");
const { mkdirSync } = require("node:fs");
const { createInterface } = require("node:readline");
const { chromium } = require("../web/node_modules/playwright");
const root = path.resolve(__dirname, "..");
const out = path.join(root, "artifacts/open");
const cmd =
  process.env.WENJIN_TEST_PYTHON ||
  path.join(
    root,
    ".venv",
    process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
  );
const proc = spawn(
  cmd,
  ["-I", path.join(__dirname, "open_demo.py"), "--test"],
  { windowsHide: true, stdio: ["pipe", "pipe", "inherit"] },
);
async function run() {
  const lines = createInterface({ input: proc.stdout });
  const url = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(Error("No demo URL")), 20000);
    lines.on("line", (line) => {
      if (line.startsWith("http://127.0.0.1:")) {
        clearTimeout(timer);
        resolve(line);
      }
    });
    proc.on("exit", () => {
      clearTimeout(timer);
      reject(Error("Demo stopped"));
    });
  });
  const browser = await chromium.launch({
    channel: process.env.WENJIN_BROWSER || "msedge",
    headless: true,
  });
  try {
    mkdirSync(out, { recursive: true });
    const page = await browser.newPage({
      viewport: { width: 1180, height: 890 },
    });
    page.setDefaultTimeout(6500);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.route("**/*", (r) =>
      new URL(r.request().url()).origin === new URL(url).origin
        ? r.continue()
        : r.abort(),
    );
    const el = (id) => page.locator("#" + id);
    const click = (id) => el(id).click();
    const shot = (name) =>
      page.screenshot({ path: path.join(out, name + ".png") });
    const wait = async (id, text) =>
      page.waitForFunction(
        ({ id, text }) => document.getElementById(id).innerText.includes(text),
        { id, text },
      );
    async function submit(answer, expected) {
      await el("essay").fill(answer);
      await page.locator("#answerForm button").click();
      await wait("receipt", expected);
      await page.waitForFunction(
        () => !document.getElementById("dismiss").disabled,
      );
    }
    try {
      await page.goto(url);
      await page.locator("#stats b").first().waitFor();
      await click("openTutor");
      await wait("messages", "公交车");
      await click("clue");
      await wait("messages", "支撑物");
      await el("chatInput").fill("上身继续向前运动");
      await page.locator("#chatForm button").click();
      await wait("messages", "部分正确");
      await shot("practice");
      await click("closeChat");
      await click("check");
      await click("confirmCheck");
      await el("essay").waitFor();
      const prompt = await el("task").innerText();
      assert(!prompt.includes("公交车"));
      await submit("模拟断线", "暂时无法");
      assert.equal(await el("essay").inputValue(), "模拟断线");
      await submit("模拟低置信", "尚未计分");
      assert.equal(await el("essay").inputValue(), "模拟低置信");
      await shot("clarify");
      await page.reload();
      await page.locator("#stats b").first().waitFor();
      await click("check");
      assert.equal(await el("task").innerText(), prompt);
      assert.equal(await el("essay").inputValue(), "模拟低置信");
      await submit("下半身先减速，上身由于惯性继续向前运动", "回答正确");
      await shot("feedback");
      await click("dismiss");
      assert(await el("check").isDisabled());
      await page.setViewportSize({ width: 375, height: 812 });
      await page.locator(".row").nth(1).click();
      await click("check");
      await click("confirmCheck");
      await submit("放弃的兼职收入", "部分正确");
      await shot("mobile");
      assert(
        await el("assessment").evaluate((e) => e.scrollWidth <= e.clientWidth),
      );
      await click("dismiss");
      await click("report");
      assert.equal(await page.locator("#metrics b").first().innerText(), "1");
      assert.deepEqual(errors, []);
      console.log(
        "PASS: open practice, failed provider, clarification, resume, correct, partial, mobile, report",
      );
    } catch (e) {
      await shot("failure");
      console.error(errors);
      throw e;
    }
  } finally {
    await browser.close();
  }
}
run()
  .catch((err) => {
    console.error(err);
    process.exitCode = 1;
  })
  .finally(() => proc.stdin.end("\n"));
