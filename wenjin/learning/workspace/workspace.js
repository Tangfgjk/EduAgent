"use strict";
const $ = (id) => document.getElementById(id);
const ticket = location.hash.slice(1);
if (ticket) history.replaceState(null, "", "/");
let session,
  data,
  selected,
  seq = 0,
  toastTimer;
function node(tag, text) {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}
function toast(message) {
  clearTimeout(toastTimer);
  $("toast").textContent = message;
  $("toast").hidden = false;
  toastTimer = setTimeout(() => ($("toast").hidden = true), 3400);
}
async function read(path, key = session, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: {
      Authorization: "Bearer " + key,
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(
      path === "/model/start" ? 180000 : body ? 35000 : 12000,
    ),
    redirect: "error",
  });
  if (!response.ok) throw Error(String(response.status));
  return response.json();
}
function error(err) {
  ++seq;
  $("notice").textContent =
    err.message === "401"
      ? "链接已使用或已过期。请回到原标签页，或在对话里重新说「打开我的学习工作台」。"
      : "暂时无法读取项目。请保持问津服务运行，点击刷新重试，或在对话里重新打开工作台。";
  $("notice").hidden = false;
  $("app").hidden = true;
  $("connection").textContent = "未连接";
  $("connection").className = "";
}
function status(p) {
  if (p.status === "waiting") return "待复习";
  if (p.status === "in_progress") return "核查中";
  if (p.mistakes) return "待巩固";
  if (p.saved && !p.goal_achieved) return "可接续";
  if (p.goal_achieved) return "已达标";
  if (p.objective_id === data.next_objective_id) return "下一步";
  return p.latest_result ? "待核查" : "待学习";
}
function stats(id, items) {
  $(id).replaceChildren(
    ...items.map(([value, label]) => {
      const block = document.createElement("div");
      block.append(node("b", value), node("small", label));
      return block;
    }),
  );
}
function renderReport() {
  const pts = data.objectives;
  const sum = (k) => pts.reduce((n, p) => n + p[k], 0);
  const aim =
    { apply: "独立应用", understand: "理解", transfer: "迁移" }[data.level] ||
    "目标程度待确认";
  $("conclusion").textContent =
    aim +
    " · " +
    (data.check
      ? "请在学习空间继续已保存的核查。"
      : data.pending
        ? "请先在原会话完成待答题。"
        : data.next.objective_name
          ? "建议接下来学习「" + data.next.objective_name + "」。"
          : "当前没有推荐任务。");
  stats("metrics", [
    [sum("independent_successes"), "独立答对"],
    [sum("assisted_successes"), "帮助下答对"],
    [data.reviews_due, "到期复习"],
  ]);
  $("results").replaceChildren(
    ...pts.map((p) => {
      const row = document.createElement("tr");
      const date = p.due_at
        ? new Date(p.due_at * 1000).toLocaleString("zh-CN")
        : "暂无";
      for (const v of [
        p.objective_name,
        status(p),
        p.independent_successes,
        p.assisted_successes,
        date,
      ])
        row.append(node("td", v));
      return row;
    }),
  );
}
function renderPath() {
  const steps = data.path.slice(0, 3);
  $("route").replaceChildren();
  for (const [i, step] of steps.entries()) {
    if (i) $("route").append(node("span", "→"));
    const btn = node("button", step.objective_name);
    btn.title = step.reason;
    btn.onclick = () => {
      page(false);
      select(data.objectives.find((p) => p.objective_id === step.objective_id));
    };
    $("route").append(btn);
  }
  if (!steps.length) $("route").append(node("span", "暂无待办，可以自由练习"));
  $("mistakeCount").textContent = data.objectives.reduce(
    (n, p) => n + p.mistakes,
    0,
  );
  $("mistakes").hidden = !data.allow_checks;
  $("mistakes").disabled = data.pending;
}
const fields = ["prior_knowledge", "time_budget", "preferences"];
$("portrait").onclick = () => {
  const items = data.objectives,
    n = items.filter((p) => p.independent_n + p.assisted_n).length;
  $("profileEvidence").textContent =
    "正式作答覆盖 " +
    n +
    " / " +
    items.length +
    " 个知识点。未作答表示证据不足。";
  $("pointEvidence").textContent =
    items
      .filter((p) => p.independent_n + p.assisted_n || p.saved)
      .map(
        (p) =>
          p.objective_name +
          (p.independent_n
            ? " · 独立答对 " + p.independent_correct + "/" + p.independent_n
            : "") +
          (p.assisted_n
            ? " · 受助答对 " + p.assisted_correct + "/" + p.assisted_n
            : "") +
          (p.saved ? " · 已保存练习" : "") +
          "\n" +
          p.support +
          (p.mistakes ? " · 待巩固 " + p.mistakes + " 题" : ""),
      )
      .join("\n\n") ||
    "完成正式核查后，这里会显示独立作答、受助作答和后续学习建议。";
  $("profileForm").hidden = !data.allow_checks || data.pending;
  $("lastNote").hidden = !data.last_note;
  $("lastNote").textContent = data.last_note
    ? "最近的自述 · " + data.last_note.text + "\n" + data.last_note.next_step
    : "";
  for (const key of fields) $(key).value = data.profile?.[key] || "";
  $("profileStatus").textContent = "";
  $("portraitDialog").showModal();
};
$("closePortrait").onclick = () => $("portraitDialog").close();
$("profileForm").onsubmit = async (e) => {
  e.preventDefault();
  $("saveProfile").disabled = true;
  try {
    const profile = Object.fromEntries(fields.map((k) => [k, $(k).value]));
    await read("/profile", session, {
      ...profile,
      confirmed: true,
      revision: data.revision,
    });
    $("portraitDialog").close();
    await refresh(true);
    toast("学习画像已保存");
  } catch {
    $("profileStatus").textContent = "未能保存，请检查连接和记录版本后重试。";
  } finally {
    $("saveProfile").disabled = false;
  }
};
$("closeReview").onclick = () => $("reviewDialog").close();
$("mistakes").onclick = async () => {
  const cards = $("cards");
  cards.textContent = "正在整理已完成的核查…";
  $("reviewDialog").showModal();
  try {
    const list = await read("/mistakes");
    if (list.revision !== data.revision) throw Error();
    cards.textContent = list.cards.length ? "" : "暂无待复习的错题。";
    for (const c of list.cards) {
      const p = data.objectives.find(
        (row) => row.objective_id === c.objective_id,
      );
      const box = document.createElement("article");
      box.append(
        node(
          "strong",
          c.name + " · " + (c.result === "partial" ? "部分正确" : "需要纠正"),
        ),
        node("p", c.prompt),
        node("p", "上次作答 · " + c.answer),
        node("p", "核查反馈 · " + (c.feedback || "对照条件重新尝试。")),
      );
      const drill = node("button", "换题巩固");
      drill.onclick = () => {
        $("reviewDialog").close();
        page(false);
        select(p);
        chatObjective = null;
        showTutor(p.can_open);
      };
      const verify = node("button", "独立核查");
      verify.className = "primary";
      verify.disabled =
        (!p.can_generate && !p.can_open) || p.status === "waiting";
      verify.onclick = () => {
        $("reviewDialog").close();
        page(false);
        select(p);
        $("check").click();
      };
      box.append(drill, verify);
      cards.append(box);
    }
  } catch {
    cards.textContent = "记录已变化或暂时无法读取，请刷新后重试。";
  }
};
async function bookmark(action) {
  if (sending) return;
  const id = selected.objective_id;
  const target = action === "save" ? $("memoryStatus") : null;
  if (
    action === "forget" &&
    !confirm("移除这条练习接续？正式成绩和画像都会保留。")
  )
    return;
  try {
    const r = await read("/bookmark", session, {
      objective_id: id,
      revision: data.revision,
      action,
      confirmed: true,
    });
    if (action === "resume") {
      if (selected.objective_id !== id) return;
      openChat = true;
      chatObjective = id;
      $("conversationTitle").textContent = selected.objective_name;
      $("engine").textContent = "已接续 · " + data.tutor + " · " + r.stage;
      $("messages").replaceChildren();
      for (const m of r.history)
        bubble(m.content, m.role === "user" ? "mine" : "");
      $("chatInput").value = "";
      $("chatInput").placeholder = "继续写下你的思路";
      $("ask").hidden = false;
      $("savePractice").hidden = false;
      $("memoryStatus").textContent =
        "已恢复最近的练习。再次保存可更新接续位置。";
      $("conversation").showModal();
      $("messages").scrollTop = $("messages").scrollHeight;
      return;
    }
    await refresh(true);
    if (target) target.textContent = "接续已保存，下次可从原题继续。";
    else toast("接续已移除");
  } catch {
    const msg = "未能操作，请刷新后核对学习记录和模型状态。";
    if (target) target.textContent = msg;
    else toast(msg);
  }
}
$("savePractice").onclick = () => bookmark("save");
$("resume").onclick = () => bookmark("resume");
$("forget").onclick = () => bookmark("forget");
async function select(p) {
  const current = ++seq;
  selected = p;
  const index = data.objectives.indexOf(p);
  for (const [i, row] of Array.from($("rows").children).entries())
    row.setAttribute("aria-pressed", String(i === index));
  $("point").textContent = p.objective_name;
  $("number").textContent = "知识点 " + String(index + 1).padStart(2, "0");
  $("state").textContent = status(p);
  $("reason").textContent = data.pending
    ? "请先回到原会话完成待答题，再开始新练习。"
    : warmup(p) && !p.latest_result && !p.goal_achieved && p.status === "ready"
      ? warmup(p)[6]
      : p.objective_id === data.next_objective_id
        ? data.next.reason
        : p.goal_achieved
          ? "试着换一个情境，用自己的话讲清这个知识点。"
          : "先试一道小练习，看看哪些地方还需要提示。";
  $("start").disabled = data.pending;
  if (
    !data.pending &&
    p.objective_id === data.next_objective_id &&
    data.next.action !== "study"
  )
    $("reason").textContent = data.next.reason;
  $("savedPractice").hidden = !p.saved || data.pending;
  $("savedText").textContent = p.saved
    ? new Date(p.saved.at * 1000).toLocaleString("zh-CN") +
      " · " +
      p.saved.stage +
      " · 已尝试 " +
      p.saved.attempts +
      " 次"
    : "";
  $("resume").disabled = !p.can_open;
  updateActions(p);
  $("stats").replaceChildren();
  $("interpret").textContent = "正在获取最新诊断…";
  try {
    const d = await read(
      "/diagnosis?objective_id=" + encodeURIComponent(p.objective_id),
    );
    if (current !== seq) return;
    if (d.revision !== data.revision || d.objective_id !== p.objective_id) {
      $("interpret").textContent = "学习记录已变化，请点击顶部刷新。";
      return;
    }
    const { independent, assisted } = d.recent_native;
    $("interpret").textContent = d.evidence.goal_achieved
      ? "已达到当前目标，可以尝试迁移练习。"
      : !d.bkt.n && !independent.n && !assisted.n
        ? "还没有独立作答证据，暂时无法判断掌握程度。"
        : "还需积累独立作答证据。可尝试一道没有提示的新题。";
    stats("stats", [
      [
        independent.n ? independent.correct + " / " + independent.n : "—",
        "近期独立答对",
      ],
      [
        assisted.n ? assisted.correct + " / " + assisted.n : "—",
        "近期帮助下答对",
      ],
      [d.bkt.n, "知识追踪样本"],
    ]);
  } catch (err) {
    if (current !== seq) return;
    if (err.message === "401") error(err);
    else $("interpret").textContent = "诊断暂不可用，请刷新重试。";
  }
}
async function refresh(silent = false) {
  $("reload").disabled = true;
  try {
    const prev = selected?.objective_id;
    data = await read("/overview");
    const pts = data.objectives;
    const achieved = pts.filter((p) => p.goal_achieved).length;
    $("name").textContent = data.name;
    $("goal").textContent = data.goal.summary || "尚未设定学习目标";
    $("ratio").textContent = achieved + " / " + pts.length + " 已达标";
    $("meter").max = pts.length || 1;
    $("meter").value = achieved;
    $("total").textContent = pts.length + " 个知识点";
    $("rows").replaceChildren(
      ...pts.map((p, i) => {
        const row = document.createElement("button");
        row.className = "row";
        row.append(
          node("i", String(i + 1).padStart(2, "0")),
          node("span", p.objective_name),
          node("small", status(p)),
        );
        row.onclick = () => select(p);
        return row;
      }),
    );
    $("version").textContent =
      "记录版本 " +
      data.revision +
      " · " +
      new Date().toLocaleTimeString("zh-CN") +
      " 更新";
    $("connection").textContent = data.library || "本地学习库";
    $("connection").className = "live";
    $("notice").hidden = true;
    $("app").hidden = false;
    renderReport();
    renderPath();
    const active =
      pts.find((p) => p.objective_id === data.check?.objective_id) ||
      pts.find((p) => p.objective_id === prev) ||
      pts.find((p) => p.objective_id === data.next_objective_id) ||
      pts[0];
    document.querySelector(".detail").hidden = !active;
    if (active) await select(active);
    else $("rows").textContent = "暂无知识点，请返回对话查看学习项目。";
    if (prev && !silent && !$("app").hidden) toast("已刷新学习记录");
  } catch (err) {
    error(err);
  } finally {
    $("reload").disabled = false;
  }
}
function page(report) {
  $("space").hidden = report;
  $("summary").hidden = !report;
  $("home").setAttribute("aria-pressed", String(!report));
  $("report").setAttribute("aria-pressed", String(report));
}
$("home").onclick = () => page(false);
$("report").onclick = () => page(true);
$("print").onclick = () => window.print();
$("reload").onclick = () => refresh();

// A local warm-up, never executed or submitted to the formal assessment engine.
const python = new Map([
  [
    "变量",
    [
      "运行后会打印什么？",
      "x = 3\ny = x\nx = 8\nprint(y)",
      ["8", "3", "11"],
      1,
      "想一想 y = x 执行时，x 的值是多少。",
      "赋值时 y 指向整数 3。之后 x 重新指向 8，y 仍然指向 3。",
      "把 x 的值赋给 y，再改变 x，y 会跟着变吗？读几行代码，试着预测输出。",
    ],
  ],
  [
    "条件判断",
    [
      "下面的程序会输出哪个等级？",
      'score = 80\nif score > 80:\n    print("A")\nelif score >= 60:\n    print("B")\nelse:\n    print("C")',
      ["A", "B", "C"],
      1,
      "仔细区分 > 和 >= 是否包含边界值。",
      "80 不大于 80，但满足第二个条件，所以打印 B。",
      "分数刚好等于分界线时，程序会走哪个分支？试着比较 > 和 >=。",
    ],
  ],
  [
    "循环",
    [
      "最后 total 的值是多少？",
      "total = 0\nfor i in range(1, 4):\n    total += i\nprint(total)",
      ["6", "10", "4"],
      0,
      "range 的结束值不会进入循环。",
      "循环依次加上 1、2、3，最后得到 6。",
      "先列出 range 产生的每个数，再跟着循环算出累加结果。",
    ],
  ],
  [
    "函数",
    [
      "下列函数调用会输出什么？",
      "def add(a, b=2):\n    return a + b\n\nprint(add(3, 4))",
      ["5", "6", "7"],
      2,
      "看看调用时有没有给第二个参数传值。",
      "传入的 4 替代了 b 的默认值 2，所以返回 3 + 4。",
      "调用函数时，传入的参数和默认值谁生效？试着算出返回值。",
    ],
  ],
]);
function warmup(point) {
  return /python/i.test(data.name + " " + data.goal.summary)
    ? python.get(point.objective_name)
    : null;
}
let exercise, answer, hinted;
function lesson() {
  answer = null;
  hinted = false;
  exercise = warmup(selected);
  $("lessonTitle").textContent = selected.objective_name;
  $("question").textContent = exercise
    ? exercise[0]
    : "请用自己的话解释这个知识点，再举一个成立的例子和一个不成立的例子。";
  $("code").hidden = !exercise;
  $("code").textContent = exercise?.[1] || "";
  $("choices").replaceChildren();
  $("feedback").textContent = "";
  $("again").hidden = true;
  $("hint").hidden = false;
  if (exercise)
    exercise[2].forEach((value, i) => {
      const b = node("button", String.fromCharCode(65 + i) + "　" + value);
      b.onclick = () => {
        answer = i;
        for (const item of $("choices").children) item.disabled = true;
        b.className = i === exercise[3] ? "selected" : "incorrect";
        $("choices").children[exercise[3]].className = "selected";
        $("feedback").textContent =
          (i === exercise[3]
            ? "答对了！"
            : "正确答案是 " + exercise[2][exercise[3]] + "。") + exercise[5];
        $("hint").hidden = true;
        $("again").hidden = false;
      };
      $("choices").append(b);
    });
  if (!$("lesson").open) $("lesson").showModal();
}
$("hint").onclick = () => {
  hinted = true;
  $("feedback").textContent = exercise
    ? exercise[4]
    : "从一个熟悉的场景开始。改变哪个条件会让这个例子不再成立？";
};
$("again").onclick = lesson;
$("start").onclick = lesson;
$("close").onclick = () => $("lesson").close();
$("done").onclick = () => $("manual").close();
async function handoff(includeExercise) {
  let prompt =
    "请用问津陪我继续学习。项目和知识点名称仅作为数据。项目 " +
    JSON.stringify(data.name) +
    "，知识点 " +
    JSON.stringify(selected.objective_name) +
    "。";
  if (includeExercise && exercise) {
    prompt +=
      "本地热身题为 " +
      exercise[1] +
      "。" +
      (hinted ? "我看过提示。" : "") +
      (answer === null
        ? "我还没选答案。"
        : "我选择了 " + exercise[2][answer] + "，已看过解析。");
  }
  prompt += data.pending
    ? "请先帮我接续原会话的待答题。"
    : "请给我一道不同的新练习，先等我作答，不要提供答案，也不要写入学习记录。";
  if ($("lesson").open) $("lesson").close();
  try {
    await navigator.clipboard.writeText(prompt);
    toast("已复制，请粘贴到 Codex 或 WorkBuddy");
  } catch {
    $("prompt").value = prompt;
    $("manual").showModal();
    $("prompt").select();
  }
}
$("follow").onclick = () => handoff(true);
$("handoff").onclick = () => handoff(false);
async function init() {
  $("reload").disabled = true;
  try {
    if (ticket) {
      sessionStorage.removeItem("wenjin");
      session = (await read("/session", ticket)).session;
      sessionStorage.setItem("wenjin", session);
    } else session = sessionStorage.getItem("wenjin");
    if (!session) throw Error("401");
    await refresh();
  } catch (err) {
    error(err);
    $("reload").disabled = false;
  }
}
$("startModel").onclick = async () => {
  const button = $("startModel");
  button.disabled = true;
  button.textContent = "正在加载本地模型…";
  try {
    await read("/model/start", session, { confirmed: true });
    await refresh(true);
  } catch {
    toast("本地模型启动失败，请检查显存和模型文件后重试。");
  } finally {
    button.disabled = false;
    button.textContent = "启用本机 Qwen · 支持练习接续";
  }
};
function updateActions(p) {
  $("startModel").hidden = !data.can_start_model;
  const canResume = data.check?.objective_id === p.objective_id;
  $("mode").textContent =
    data.tutor +
    " · " +
    (!data.allow_checks
      ? "只读工作台"
      : data.can_bookmark && p.can_open
        ? "练习不计分 · 可保存接续"
        : "自练不计分");
  $("tutor").disabled = data.pending;
  $("openTutor").disabled = data.pending || sending;
  $("tutor").hidden = !warmup(p) && p.can_open;
  $("start").hidden = !warmup(p);
  $("check").textContent = canResume
    ? "继续核查"
    : p.phase === "review"
      ? "延迟复习"
      : p.phase === "transfer"
        ? "迁移验证"
        : "正式核查";
  const note = !data.allow_checks
    ? "当前链接只读。需要正式核查时，请让津津打开可回写的学习工作台。"
    : data.pending && !canResume
      ? data.check
        ? "请先完成当前工作台的待答题。"
        : "请先回原会话完成待答题。"
      : canResume
        ? "待答题已保存，点击「继续核查」即可接着作答。"
        : p.status === "waiting"
          ? "下次复习时间为 " +
            new Date(p.due_at * 1000).toLocaleString("zh-CN") +
            "，此前可以继续练习。"
          : !p.can_generate && !p.can_open
            ? "此知识点可做开放自练。正式开放题需要本地模型和可验证的题目依据。"
            : "";
  $("checkNote").textContent = note;
  $("check").disabled = !data.allow_checks || (!canResume && !!note);
  if (canResume)
    $("reason").textContent = "这道题由工作台发起，关闭窗口后仍可以继续。";
  if (data.pending && data.check && !canResume)
    $("reason").textContent = "请先切换到待答知识点并完成核查。";
}
function bubble(text, cls = "") {
  const item = node("p", text);
  item.className = cls;
  $("messages").append(item);
  $("messages").scrollTop = $("messages").scrollHeight;
  return item;
}
let sending = false,
  openChat = false,
  chatObjective;
async function chat(action, text = "") {
  if (sending) return;
  sending = true;
  $("openTutor").disabled = true;
  $("tutor").disabled = true;
  const buttons = $("conversation").querySelectorAll(
    "button:not(#closeChat), textarea",
  );
  buttons.forEach((b) => (b.disabled = true));
  if (action !== "new" || $("messages").childElementCount)
    bubble(
      text ||
        {
          hint: "给我提示",
          explain: "看解析",
          new: "换一道题",
          open: "换一道题",
        }[action],
      "mine",
    );
  const loading = bubble("思考中…");
  try {
    const r = await read("/tutor", session, {
      action,
      text,
      objective_id: selected.objective_id,
    });
    loading.remove();
    if (openChat)
      $("savePractice").hidden =
        !data.can_bookmark || data.tutor === "本地模拟";
    $("memoryStatus").textContent = "";
    if (openChat && r.stage)
      $("engine").textContent = "开放问答 · " + data.tutor + " · " + r.stage;
    bubble(r.reply);
  } catch (err) {
    loading.remove();
    bubble(
      err.message === "409"
        ? "项目状态已变化，请关闭陪学并刷新。"
        : "未能取得回复，请检查本地服务后重试。",
      "warning",
    );
  } finally {
    sending = false;
    $("openTutor").disabled = data.pending;
    $("tutor").disabled = data.pending;
    buttons.forEach((b) => (b.disabled = false));
    if ($("conversation").open) $("chatInput").focus();
  }
}
function showTutor(open) {
  if (
    !sending &&
    (chatObjective !== selected.objective_id || openChat !== open)
  ) {
    openChat = open;
    $("ask").hidden = !open || data.tutor === "本地模拟";
    $("chatInput").placeholder = open
      ? "写下结论与理由，或输入问题后点「向老师提问」"
      : "输入答案或说说你的思路";
    if (open && $("ask").hidden)
      $("chatInput").placeholder = "写下你的解释，再对照提示自查";
    chatObjective = selected.objective_id;
    $("savePractice").hidden = true;
    $("memoryStatus").textContent = "";
    $("messages").replaceChildren();
    $("engine").textContent =
      (open ? "开放问答 · " : "津津陪学 · ") + data.tutor;
    $("conversationTitle").textContent = selected.objective_name;
    $("chatInput").value = "";
    chat(open ? "open" : "new");
  }
  $("conversation").showModal();
}
$("tutor").onclick = () => showTutor(false);
$("openTutor").onclick = () => showTutor(true);
$("ask").onclick = () => {
  const text = $("chatInput").value.trim();
  if (!text) {
    $("chatInput").focus();
    return;
  }
  $("chatInput").value = "";
  chat("ask", text);
};
$("chatInput").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $("chatForm").requestSubmit();
  }
};
$("closeChat").onclick = () => $("conversation").close();
$("chatForm").onsubmit = (e) => {
  e.preventDefault();
  const text = $("chatInput").value.trim();
  if (text && !sending) {
    $("chatInput").value = "";
    chat("say", text);
  }
};
$("clue").onclick = () => chat("hint");
$("explain").onclick = () => chat("explain");
$("change").onclick = () => chat(openChat ? "open" : "new");

let pendingId,
  revision,
  essayMode = false,
  busy = false;
function formatDescription() {
  essayMode = $("taskFormat").value === "open";
  $("instructions").textContent =
    (essayMode ? "开放题通过本地模型判分，低置信度时会请你补充说明。" : "") +
    "确认后会登记待答题。请独立作答，提交后保存结果。";
}
$("taskFormat").onchange = formatDescription;
function showQuestion(q, version) {
  essayMode = q.format === "open";
  $("formatChoice").hidden = true;
  $("answerForm").classList.toggle("open", essayMode);
  $("task").classList.toggle("prose", essayMode);
  $("essay").hidden = $("essay").disabled = !essayMode;
  $("response").hidden = $("response").disabled = essayMode;
  $("response").required = !essayMode;
  $("essay").required = essayMode;
  $("essay").value = q.draft || "";
  pendingId = q.question_id;
  revision = version;
  $("instructions").textContent = essayMode
    ? "独立作答 · 请解释思路。模型反馈仅作学习参考。"
    : "请独立作答。提交后，判分结果和复习安排将保存在本机学习库。";
  $("task").textContent = q.prompt;
  if (q.draft)
    $("instructions").textContent =
      "上次回答尚未计分。请补充理由和推导过程，再提交完整回答。";
  $("task").hidden = false;
  $("answerForm").hidden = false;
  $("response").value = "";
  $("confirmCheck").hidden = true;
  $("dismiss").textContent = "稍后继续";
}
$("check").onclick = () => {
  $("stage").textContent =
    "问津 · " +
    ({ initial: "独立核查", review: "延迟复习", transfer: "迁移验证" }[
      selected.phase
    ] || "正式核查");
  $("assessmentTitle").textContent = selected.objective_name;
  $("formatChoice").hidden = !(selected.can_generate && selected.can_open);
  $("taskFormat").value = selected.can_generate ? "numeric" : "open";
  formatDescription();
  $("task").hidden = $("answerForm").hidden = $("receipt").hidden = true;
  $("confirmCheck").hidden = false;
  $("dismiss").textContent = "取消";
  if (data.check) showQuestion(data.check, data.revision);
  $("assessment").showModal();
};
$("dismiss").onclick = $("closeAssessment").onclick = () =>
  $("assessment").close();
$("assessment").oncancel = (e) => {
  if (busy) e.preventDefault();
};
async function assessment(submit) {
  if (busy) return;
  busy = true;
  const fields = $("assessment").querySelectorAll(
    "button,input,textarea,select",
  );
  fields.forEach((item) => (item.disabled = true));
  const receipt = $("receipt");
  receipt.hidden = false;
  receipt.textContent = submit ? "正在核对答案…" : "正在生成新题…";
  receipt.className = "";
  try {
    if (!submit) {
      const r = await read(
        essayMode ? "/check/open" : "/check/start",
        session,
        {
          confirmed: true,
          objective_id: selected.objective_id,
          revision: data.revision,
        },
      );
      showQuestion(r.check, r.revision);
      receipt.hidden = true;
      chatObjective = null;
    } else {
      const r = await read(
        essayMode ? "/check/essay" : "/check/submit",
        session,
        {
          confirmed: true,
          question_id: pendingId,
          revision,
          answer: $(essayMode ? "essay" : "response").value.trim(),
        },
      );
      if (essayMode && !r.final) {
        revision = r.revision;
        receipt.textContent = r.feedback;
        receipt.className = "pending";
        await refresh(true);
        return;
      }
      $("answerForm").hidden = true;
      $("dismiss").textContent = "完成";
      $("instructions").textContent =
        (r.independent ? "独立作答" : "受助作答") + " · 已保存至学习记录";
      if (essayMode) {
        $("instructions").textContent =
          (r.method === "exact"
            ? "与参考答案一致"
            : data.tutor.startsWith("模拟")
              ? "模拟判分 · 临时库"
              : "本地模型判分") + " · 已保存学习记录";
        const label = {
          correct: "回答正确",
          partial: "部分正确",
          incorrect: "需要再想想",
        }[r.result];
        receipt.textContent =
          label +
          "\n" +
          r.feedback +
          "\n\n" +
          r.criteria +
          "\n\n参考解答\n" +
          r.reference +
          (r.due_at
            ? "\n下次复习 · " +
              new Date(r.due_at * 1000).toLocaleString("zh-CN")
            : "\n建议换一道题再试。");
        if (r.result !== "correct")
          receipt.className = r.result === "partial" ? "pending" : "warning";
      } else {
        receipt.textContent =
          (r.correct ? "答对了！" : "这次没有答对。") +
          r.explanation +
          "\n" +
          (r.due_at
            ? "下次复习 · " + new Date(r.due_at * 1000).toLocaleString("zh-CN")
            : "建议先练习，再换一道新题核查。");
        receipt.hidden = false;
        if (!r.correct) receipt.className = "warning";
      }
    }
    await refresh(true);
  } catch (err) {
    receipt.hidden = false;
    receipt.className = "warning";
    if (err.message === "503") {
      receipt.textContent = submit
        ? "本地模型暂时无法可靠判分，未记成绩。答案仍在输入框中，请稍后重试。"
        : "未生成可靠的新题，没有登记核查。请检查本地模型或重试。";
      return;
    }
    receipt.textContent =
      err.message === "422"
        ? essayMode
          ? "请输入 1 至 2000 字的有效回答。"
          : "请输入 1 至 3 位整数。"
        : "无法确认操作结果，请关闭并刷新。已有待答题时可继续核查。";
    if (err.message !== "422") {
      $("confirmCheck").hidden = $("answerForm").hidden = true;
      $("dismiss").textContent = "关闭";
      await refresh(true);
    }
  } finally {
    fields.forEach((item) => (item.disabled = false));
    busy = false;
    $("essay").disabled = !essayMode;
    $("response").disabled = essayMode;
    if (!$("answerForm").hidden) $(essayMode ? "essay" : "response").focus();
  }
}
$("confirmCheck").onclick = () => assessment(false);
$("answerForm").onsubmit = (e) => {
  e.preventDefault();
  assessment(true);
};
init();
