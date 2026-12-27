// Opt-in local probe. Codex handles all MCP requests; Playwright provides a test
// host for the iframe. This cannot establish whether the native desktop draws it.
const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const { mkdtempSync, mkdirSync, writeFileSync } = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const { pathToFileURL } = require("node:url");
const assert = require("node:assert/strict");
const { chromium } = require("../web/node_modules/playwright");

const learning = process.argv[2] === "--learning";
let project = learning ? "isolated" : process.argv[2];
assert(project && /^[\w-]{1,200}$/.test(project), "Pass a local project ID");
const root = path.resolve(__dirname, "..");
const home = mkdtempSync(path.join(os.tmpdir(), "wenjin-card-"));
const out = path.join(root, "artifacts", "card-preview");
const quote = JSON.stringify;
const python =
  process.env.WENJIN_TEST_PYTHON ||
  path.join(
    root,
    ".venv",
    process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
  );
const env = Object.fromEntries(
  Object.entries(process.env).filter(([k]) => !/^OPENAI_|^CODEX_/.test(k)),
);
env.CODEX_HOME = home;
delete env.WENJIN_TUTOR_PORT;
writeFileSync(
  path.join(home, "config.toml"),
  [
    'model_provider = "offline"',
    "[model_providers.offline]",
    'name = "offline"',
    'base_url = "http://127.0.0.1:1/v1"',
    'wire_api = "responses"',
    "[mcp_servers.wenjin]",
    "command = " + quote(python),
    "args = " +
      quote([
        "-I",
        path.join(__dirname, "run_mcp.py"),
        ...(learning ? ["--home", path.join(home, "test-library")] : []),
      ]),
  ].join("\n"),
);
const proc = spawn(
  process.env.WENJIN_TEST_CODEX || "codex.exe",
  ["app-server"],
  { cwd: home, env, windowsHide: true, stdio: ["pipe", "pipe", "ignore"] },
);
const waiters = new Map();
let seq = 0;
function rpc(method, params = {}, notify = false) {
  let id = ++seq;
  proc.stdin.write(
    JSON.stringify({ method, params, ...(notify ? {} : { id }) }) + "\n",
  );
  if (!notify)
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(Error("Timeout " + method)), 30000);
      waiters.set(id, (msg) => {
        clearTimeout(timer);
        if (msg.error) reject(Error(msg.error.message));
        else resolve(msg.result);
      });
    });
}
createInterface({ input: proc.stdout }).on("line", (line) => {
  const msg = JSON.parse(line);
  if (waiters.has(msg.id)) {
    waiters.get(msg.id)(msg);
    waiters.delete(msg.id);
  }
});
async function check() {
  await rpc("initialize", {
    clientInfo: { name: "wenjin_card_test", version: "0.4.0" },
    capabilities: { experimentalApi: true },
  });
  rpc("initialized", {}, true);
  const server = "wenjin";
  const threadId = (await rpc("thread/start", { cwd: home, ephemeral: true }))
    .thread.id;
  const status = await rpc("mcpServerStatus/list", {
    threadId,
    serverName: server,
    detail: "full",
  });
  const entry = status.data.find((s) => s.name === server);
  assert(entry, "Wenjin not listed");
  if (entry.toolsError) throw new Error(entry.toolsError);
  const uri = entry.tools.get_check_summary?._meta?.ui?.resourceUri;
  console.log(
    "Codex tools",
    Object.keys(entry.tools).length,
    "UI",
    uri,
    "resources",
    entry.resources.map((v) => v.uri),
  );
  assert(uri && entry.resources.some((r) => r.uri === uri));
  if (learning) {
    assert(entry.tools.open_learning_session);
    const created = await rpc("mcpServer/tool/call", {
      threadId,
      server,
      tool: "create_project",
      arguments: {
        name: "Python 基础语法学习项目",
        goal: "独立编写基础 Python 程序",
        objectives: ["变量", "条件判断", "循环", "函数"],
        confirmed: true,
        request_id: "isolated-workspace-test",
      },
    });
    assert(!created.isError);
    project = created.structuredContent.project_id;
  }
  const requests = [];
  let points;
  async function call({ name, arguments: args }) {
    assert.equal(args.project_id, project);
    assert(["get_check_summary", "get_diagnosis"].includes(name));
    if (name === "get_diagnosis")
      assert(points.some((p) => p.objective_id === args.objective_id));
    const response = await rpc("mcpServer/tool/call", {
      threadId,
      server,
      tool: name,
      arguments: args,
    });
    assert(!response.isError, "Tool failed " + name);
    assert.equal(response.structuredContent.space, "local");
    console.log(
      "Codex tool",
      name,
      "revision",
      response.structuredContent.revision,
    );
    requests.push(name);
    return response;
  }
  const first = await call({
    name: "get_check_summary",
    arguments: { project_id: project },
  });
  const data = first.structuredContent;
  points = data.objectives;
  assert(points.length > 0);
  console.log(
    "Result UI",
    first._meta?.ui?.resourceUri,
    "points",
    points.length,
  );
  const resource = await rpc("mcpServer/resource/read", {
    server,
    threadId,
    uri,
  });
  const item = resource.contents[0];
  assert.equal(item.mimeType, "text/html;profile=mcp-app");
  assert(item.text && !item.text.includes(project));
  console.log("Static resource", Buffer.byteLength(item.text), "bytes");
  const browser = await chromium.launch({
    channel: process.env.WENJIN_BROWSER || "msedge",
    headless: true,
  });
  try {
    if (learning) {
      const response = await rpc("mcpServer/tool/call", {
        threadId,
        server,
        tool: "open_learning_session",
        arguments: { project_id: project, confirmed: true },
      });
      assert(response.structuredContent.allow_checks);
      await require("./check_learning.cjs")(
        browser,
        response.structuredContent.workspace_url,
      );
      const after = (
        await call({
          name: "get_check_summary",
          arguments: { project_id: project },
        })
      ).structuredContent;
      const point = after.objectives[0];
      assert.equal(point.independent_successes, 1);
      assert.equal(point.status, "waiting");
      assert(!after.pending && !point.goal_achieved);
      const diagnosis = await call({
        name: "get_diagnosis",
        arguments: { project_id: project, objective_id: point.objective_id },
      });
      assert.equal(diagnosis.structuredContent.bkt.n, 1);
      console.log(
        "PASS: workspace -> V25 -> Codex, one independent answer, delayed review",
      );
      return;
    }
    if (process.argv.includes("--workspace")) {
      assert(entry.tools.open_workspace);
      const response = await rpc("mcpServer/tool/call", {
        threadId,
        server,
        tool: "open_workspace",
        arguments: { project_id: project },
      });
      assert(!response.isError, "open_workspace failed");
      await require("./check_workspace.cjs")(
        browser,
        response.structuredContent.workspace_url,
        data,
      );
      const after = await call({
        name: "get_check_summary",
        arguments: { project_id: project },
      });
      assert.deepEqual(after.structuredContent, data);
      console.log("PASS: workspace via Codex, project unchanged");
      return;
    }
    const page = await browser.newPage({
      viewport: { width: 560, height: 830 },
      deviceScaleFactor: 1,
    });
    await page.route("**/*", (r) =>
      r.request().url() === pathToFileURL(path.join(out, "preview.html")).href
        ? r.continue()
        : r.abort(),
    );
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.exposeFunction("readTool", call);
    // Use a synthetic origin for the isolated iframe, with no network traffic.
    await page.route("https://wenjin.test/", (route) =>
      route.fulfill({
        contentType: "text/html; charset=utf-8",
        body: '<style>body{margin:0}iframe{width:100%;height:700px;border:none}</style><iframe sandbox="allow-scripts"></iframe>',
      }),
    );
    await page.goto("https://wenjin.test/");
    function mount({ html, result, diagnoses }) {
      const frame = document.querySelector("iframe");
      const post = (packet) =>
        frame.contentWindow.postMessage({ jsonrpc: "2.0", ...packet }, "*");
      window.addEventListener("message", async (e) => {
        const m = e.data;
        if (e.source !== frame.contentWindow || m?.jsonrpc !== "2.0") return;
        if (m.method === "ui/initialize") {
          post({
            id: m.id,
            result: {
              protocolVersion: m.params.protocolVersion,
              hostInfo: { name: "Test bridge", version: "1" },
              hostContext: { theme: "light" },
              hostCapabilities: { serverTools: {} },
            },
          });
        } else if (m.method === "ui/notifications/initialized") {
          post({ method: "ui/notifications/tool-result", params: result });
        } else if (m.method === "ui/notifications/size-changed") {
          frame.style.height = m.params.height + "px";
        } else if (m.method === "tools/call" && diagnoses) {
          const answer =
            m.params.name === "get_check_summary"
              ? result
              : diagnoses[m.params.arguments.objective_id];
          post({ id: m.id, result: answer });
        } else if (m.method === "tools/call") {
          if (window.silentHost) return;
          try {
            post({ id: m.id, result: await window.readTool(m.params) });
          } catch {
            post({
              id: m.id,
              error: { code: -32000, message: "Request failed" },
            });
          }
        }
      });
      frame.srcdoc = html;
    }
    await page.evaluate(mount, { html: item.text, result: first });
    const frame = page.frameLocator("iframe");
    page.setDefaultTimeout(9000);
    await frame.getByText(data.name, { exact: true }).waitFor();
    assert.equal(await frame.locator(".row").count(), points.length);
    mkdirSync(out, { recursive: true });
    const shot = async (name) => {
      const box = await frame.locator("main").boundingBox();
      // The host applies the size notification asynchronously after tool results.
      await page.waitForFunction(
        (height) => document.querySelector("iframe").clientHeight === height,
        Math.ceil(box.height),
      );
      console.log("Snapshot", name, box);
      await page.screenshot({
        clip: box,
        scale: "css",
        path: path.join(out, name + ".png"),
      });
    };
    await shot("progress");
    await frame.getByText("刷新进度").click();
    await frame.getByText(/已刷新/).waitFor();
    await frame.getByText("查看诊断").click();
    await frame.locator("#details").waitFor();
    await shot("diagnosis");
    console.log(
      "Rendered",
      await frame.locator("#heading").textContent(),
      await frame.locator("#report").textContent(),
    );
    await page.setViewportSize({ width: 340, height: 800 });
    await frame.locator(".row").last().click();
    await frame.getByText("查看诊断").click();
    await frame
      .getByText(points.at(-1).objective_name + " · 学习诊断", { exact: true })
      .waitFor();
    assert(
      await frame
        .locator("main")
        .evaluate((el) => el.scrollWidth <= el.clientWidth),
    );
    await shot("mobile");
    await page.evaluate(() => { window.silentHost = true; });
    await frame.getByText("查看诊断").click();
    await frame.getByText(/历史快照/).waitFor({ timeout: 12000 });
    await frame.getByText(/未连接实时数据/).waitFor();
    await shot("offline430");
    await page.evaluate(() => { window.silentHost = false; });
    await frame.getByText("刷新进度").click();
    await frame.getByText(/已刷新/).waitFor();
    assert.deepEqual(requests, [
      "get_check_summary",
      "get_check_summary",
      "get_diagnosis",
      "get_diagnosis",
      "get_check_summary",
    ]);
    if (process.argv.includes("--snapshot")) {
      assert.equal(
        points.length,
        data.total,
        "Offline preview requires a single page",
      );
      const diagnoses = {};
      for (const { objective_id } of points) {
        const { structuredContent: d } = await call({
          name: "get_diagnosis",
          arguments: { project_id: project, objective_id },
        });
        assert.equal(d.revision, data.revision);
        diagnoses[objective_id] = {
          structuredContent: {
            space: d.space,
            revision: d.revision,
            objective_id,
            bkt: { n: d.bkt.n },
            recent_native: { independent: d.recent_native.independent },
            evidence: { goal_achieved: d.evidence.goal_achieved },
          },
        };
      }
      const payload = JSON.stringify({
        html: item.text
          .replace("刷新进度", "重载快照")
          .replace("已刷新", "已重载"),
        result: { structuredContent: data },
        diagnoses,
      }).replaceAll("<", "\\u003c");
      const preview = path.join(out, "preview.html");
      writeFileSync(
        preview,
        [
          '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
          "<title>问津 · 本地只读快照</title><style>body{margin:5vh auto;padding:0 12px;max-width:560px;background:#f4f7f6;color:#415c55;font:14px/1.6 system-ui}iframe{display:block;width:100%;border:0}</style>",
          '<p>本地只读快照 · 不连接学习库</p><iframe title="问津学习卡片" sandbox="allow-scripts"></iframe>',
          "<p>选中一个知识点，点击「查看诊断」。重载只会恢复本次快照。</p>",
          "<script>(" + mount.toString() + ")(" + payload + ")</script></html>",
        ].join("\n"),
      );
      await page.goto(pathToFileURL(preview).href);
      for (const [i, p] of points.entries()) {
        await frame.locator(".row").nth(i).click();
        await frame.getByText("查看诊断").click();
        await frame
          .getByText(p.objective_name + " · 学习诊断", { exact: true })
          .waitFor();
      }
      await frame.getByText("重载快照").click();
      await frame.getByText(/已重载/).waitFor();
      console.log("PASS: offline snapshot", preview);
    }
    assert.deepEqual(errors, []);
    console.log("PASS: live Codex MCP + test iframe; no model turn");
  } finally {
    await browser.close();
  }
}
check()
  .catch((err) => {
    console.error(err);
    process.exitCode = 1;
  })
  .finally(() => {
    proc.stdin.end();
    setTimeout(() => {
      if (proc.exitCode === null) proc.kill();
    }, 3500).unref();
  });
