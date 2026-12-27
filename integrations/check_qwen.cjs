// Real offline Qwen in an isolated temporary project. No account or existing library.
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const { mkdirSync } = require("node:fs");
const path = require("node:path");
const { chromium } = require("../web/node_modules/playwright");
const root = path.resolve(__dirname, "..");
const out = path.join(root, "artifacts/local-eval");
const proc = spawn(
  path.join(root, ".venv/Scripts/python.exe"),
  ["-I", "-X", "utf8", path.join(__dirname, "local_qwen.py"), "--test"],
  { windowsHide: true, stdio: ["pipe", "pipe", "inherit"] },
);
async function run() {
  const lines = createInterface({ input: proc.stdout });
  const url = await new Promise((resolve, reject) => {
    const timer = setTimeout(
      () => reject(Error("Model startup timeout")),
      170000,
    );
    lines.on("line", (line) => {
      if (line.startsWith("http://127.0.0.1:")) {
        clearTimeout(timer);
        resolve(line);
      }
    });
    proc.on("exit", () => {
      clearTimeout(timer);
      reject(Error("Local server stopped"));
    });
  });
  const browser = await chromium.launch({
    channel: process.env.WENJIN_BROWSER || "chrome",
    headless: true,
  });
  try {
    mkdirSync(out, { recursive: true });
    const page = await browser.newPage({
      viewport: { width: 1200, height: 960 },
    });
    page.setDefaultTimeout(40000);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.route("**/*", (r) =>
      new URL(r.request().url()).origin === new URL(url).origin
        ? r.continue()
        : r.abort(),
    );
    const el = (id) => page.locator("#" + id);
    async function chat(selector, text) {
      if (text) await el("chatInput").fill(text);
      const pending = page.waitForResponse((r) => r.url().endsWith("/tutor"));
      await page.locator(selector).click();
      const response = await pending;
      assert.equal(response.status(), 200);
      const data = await response.json();
      assert(data.stage && data.reply);
      await page.waitForFunction(
        (stage) =>
          document.querySelector("#engine").textContent.includes(stage) &&
          !document.querySelector("#chatInput").disabled,
        data.stage,
      );
      console.log(data.stage, data.reply);
      return data;
    }
    async function revisionAfter(navigate) {
      const pending = page.waitForResponse((r) =>
        r.url().endsWith("/overview"),
      );
      await navigate();
      const data = await (await pending).json();
      assert(Number.isInteger(data.revision));
      return data.revision;
    }
    const version = await revisionAfter(() => page.goto(url));
    await el("startModel").waitFor();
    await page.screenshot({ path: path.join(out, "start430.png"), fullPage: true });
    const started = page.waitForResponse((r) => r.url().endsWith("/model/start"), {
      timeout: 180000,
    });
    await el("startModel").click();
    assert.equal((await started).status(), 200);
    await el("startModel").waitFor({ state: "hidden" });
    assert.match(await el("mode").innerText(), /本地模型/);
    await page.locator(".row").filter({ hasText: "平均数与中位数" }).click();
    const { reply } = await chat("#openTutor");
    const values = reply
      .split("依次为")
      .at(-1)
      .split("。")[0]
      .split("、")
      .map(Number)
      .sort((a, b) => a - b);
    assert(values.length === 5 && values.every(Number.isInteger));
    const total = values.reduce((a, b) => a + b, 0);
    await chat("#chatForm button", "中位数是把五个数据相加再除以五。");
    await chat("#ask", "我可能把两个概念弄混了，能给我一步提示吗？");
    await page.screenshot({ path: path.join(out, "qwen-coach.png") });
    const answer =
      "总和为" +
      total +
      "，所以平均数是" +
      total +
      "除以5等于" +
      total / 5 +
      "。从小到大为" +
      values.join("、") +
      "，取第三个数，中位数为" +
      values[2] +
      "。";
    const result = await chat("#chatForm button", answer);
    await page.screenshot({ path: path.join(out, "qwen-retry.png") });
    assert.equal(result.stage, "撤去提示再试");
    const unchanged=await page.evaluate(()=>document.querySelector("#version").textContent)
    assert(unchanged.startsWith("记录版本 "+version+" "))
    await el("savePractice").click()
    await page.getByText("接续已保存",{exact:false}).waitFor()
    await el("closeChat").click();
    await el("portrait").click()
    await el("time_budget").fill("每天 15 分钟")
    await el("preferences").fill("先用生活例子，再让我分步解释。")
    const savedVersion = await revisionAfter(() => el("saveProfile").click());
    assert.equal(savedVersion, version + 2);
    await el("portraitDialog").waitFor({state:"hidden"})
    await el("toast").filter({hasText:"学习画像已保存"}).waitFor();
    const reloaded = await revisionAfter(() => page.reload());
    await page.locator(".row").first().waitFor();
    assert.equal(reloaded, version+2);
    await el("resume").click()
    await el("conversation").waitFor()
    assert((await el("messages").innerText()).includes(answer))
    await el("closeChat").click()
    await el("check").click()
    await el("confirmCheck").click()
    await el("essay").fill("平均数和中位数都是零，因为所有数据之和为零。")
    await page.locator("#answerForm button").click()
    await page.waitForFunction(()=>document.querySelector("#receipt").innerText.includes("参考解答")&&!document.querySelector("#dismiss").disabled)
    await el("dismiss").click()
    assert.equal(await el("mistakeCount").innerText(),"1")
    await page.screenshot({path:path.join(out,"path426.png"),fullPage:true})
    await el("portrait").click()
    assert.equal(await el("time_budget").inputValue(),"每天 15 分钟")
    await page.screenshot({path:path.join(out,"portrait426.png")})
    await el("closePortrait").click()
    await el("mistakes").click()
    await page.locator("#cards article").waitFor()
    await page.screenshot({path:path.join(out,"mistakes426.png")})
    await page.setViewportSize({width:390,height:844})
    await page.screenshot({path:path.join(out,"mobile426.png")})
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await page.locator("#cards button").first().click()
    await page.waitForFunction(()=>document.querySelector("#messages").innerText.includes("巩固。练习不计分"))
    assert.deepEqual(errors, []);
    console.log("PASS: real Qwen practice, saved profile, resume, error review and mobile drill");
  } finally {
    await browser.close();
  }
}
run()
  .catch((e) => {
    console.error(e);
    process.exitCode = 1;
  })
  .finally(() => proc.stdin.end("\n"));
