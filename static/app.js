const $ = (s, r = document) => r.querySelector(s);
let tab = "today";

// Build DOM safely: notes are user text, so never use innerHTML with them.
function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) n.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) n.append(k instanceof Node ? k : document.createTextNode(k ?? ""));
  return n;
}
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (r.status === 204) return null;
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || "Something went wrong.");
  return data;
}
const fmtDue = (d) => {
  if (!d) return null;
  const diff = Math.round((new Date(d) - new Date(new Date().toISOString().slice(0, 10))) / 864e5);
  const label = new Date(d + "T00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
  return { label, diff };
};

async function patch(id, body) { await api(`/api/tasks/${id}`, { method: "PATCH", body: JSON.stringify(body) }); render(); }

function taskRow(t, { showWhy = false, showSource = false } = {}) {
  const due = fmtDue(t.due);
  const meta = el("div", { class: "meta" },
    t.owner ? el("span", {}, "👤 " + t.owner)
            : el("button", { class: "flag-btn", onclick: () => { const o = prompt("Who owns this?"); if (o) patch(t.id, { owner: o.trim() }); } }, "no owner – assign"),
    due ? el("span", { class: t.status === "open" && due.diff < 0 ? "overdue" : "" }, "📅 " + due.label + (t.status === "open" && due.diff < 0 ? " (overdue)" : ""))
        : el("button", { class: "flag-btn", onclick: () => { const d = prompt("Due date (YYYY-MM-DD)?"); if (d) patch(t.id, { due: d.trim() }).catch(e => alert(e.message)); } }, "no date – set"),
    t.priority === "high" ? el("span", { class: "high" }, "high priority") : null,
    t.project ? el("span", {}, "📁 " + t.project) : null);
  return el("li", { class: "task" + (t.status === "done" ? " done" : "") },
    el("input", { type: "checkbox", checked: t.status === "done", "aria-label": "Mark done: " + t.text, onchange: (e) => patch(t.id, { status: e.target.checked ? "done" : "open" }) }),
    el("span", { class: "t" }, t.text),
    el("button", { class: "del", title: "Delete task", "aria-label": "Delete task", onclick: async () => { await api(`/api/tasks/${t.id}`, { method: "DELETE" }); render(); } }, "✕"),
    meta,
    showWhy && t.why.length ? el("div", { class: "why" }, "Ranked here: " + t.why.join(", ")) : null,
    showSource && t.source ? el("div", { class: "src" }, "From: “" + t.source + "”") : null);
}

async function renderToday() {
  const p = await api("/api/plan");
  const v = $("#view"); v.replaceChildren();
  if (!p.focus.length && !p.waiting_on.length && !p.later.length && p.done) {
    v.append(el("p", { class: "empty" }, `All caught up: ${p.done} task(s) done. Open "By project" to review them, or untick one to reopen it.`));
    return;
  }
  if (!p.focus.length && !p.waiting_on.length && !p.later.length) {
    v.append(el("p", { class: "empty" }, "Nothing here yet. Paste notes on the left and your action items will land here, ranked."));
    return;
  }
  v.append(el("p", { class: "stats" },
    el("span", { class: p.overdue ? "bad" : "" }, el("b", {}, p.overdue), " overdue"),
    el("span", { class: p.needs_attention ? "bad" : "" }, el("b", {}, p.needs_attention), " missing an owner or date"),
    el("span", {}, el("b", {}, p.waiting_on.length), " waiting on others")));
  v.append(el("h2", {}, "Focus for today"));
  v.append(p.focus.length ? el("ul", { class: "tasks" }, p.focus.map(t => taskRow(t, { showWhy: true })))
                          : el("p", { class: "empty" }, "Nothing assigned to you. Nice."));
  if (p.later.length) { v.append(el("h3", {}, "Later")); v.append(el("ul", { class: "tasks" }, p.later.map(t => taskRow(t, { showWhy: true })))); }
  if (p.waiting_on.length) { v.append(el("h3", {}, "Waiting on others")); v.append(el("ul", { class: "tasks" }, p.waiting_on.map(t => taskRow(t)))); }
}

async function renderProjects() {
  const tasks = await api("/api/tasks");
  const v = $("#view"); v.replaceChildren();
  if (!tasks.length) { v.append(el("p", { class: "empty" }, "No tasks yet.")); return; }
  const groups = {};
  for (const t of tasks) (groups[t.project || "No project"] ||= []).push(t);
  for (const [name, list] of Object.entries(groups)) {
    const open = list.filter(t => t.status === "open").sort((a, b) => b.score - a.score);
    const done = list.filter(t => t.status === "done");
    v.append(el("h3", {}, `${name} (${open.length} open, ${done.length} done)`));
    v.append(el("ul", { class: "tasks" }, [...open, ...done].map(t => taskRow(t, { showSource: true }))));
  }
}

function renderAsk() {
  const v = $("#view"); v.replaceChildren();
  const input = el("input", { type: "text", placeholder: "e.g. What did we decide about pricing?", "aria-label": "Question" });
  const out = el("div", {});
  const go = async () => {
    if (!input.value.trim()) return;
    out.replaceChildren(el("p", { class: "empty" }, "Thinking…"));
    try { const r = await api("/api/ask", { method: "POST", body: JSON.stringify({ question: input.value }) }); out.replaceChildren(el("div", { class: "answer" }, r.answer)); }
    catch (e) { out.replaceChildren(el("p", { class: "msg err" }, e.message)); }
  };
  input.addEventListener("keydown", e => e.key === "Enter" && go());
  v.append(el("div", { class: "ask-box" }, input, el("button", { class: "primary", onclick: go }, "Ask")), out);
}

function render() { ({ today: renderToday, projects: renderProjects, ask: renderAsk })[tab](); }

document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => {
  tab = b.dataset.tab;
  document.querySelectorAll(".tabs button").forEach(x => x.setAttribute("aria-selected", x === b));
  render();
}));

$("#extract").addEventListener("click", async () => {
  const btn = $("#extract"), msg = $("#msg"), text = $("#notes").value;
  msg.className = "msg"; msg.textContent = "";
  btn.disabled = true; btn.textContent = "Extracting…";
  try {
    const r = await api("/api/notes", { method: "POST", body: JSON.stringify({ text, title: $("#title").value }) });
    const res = $("#result"); res.replaceChildren();
    if (r.summary) res.append(el("p", { class: "summary" }, r.summary));
    msg.textContent = `Added ${r.tasks.length} task(s)` + (r.duplicates_skipped ? `, skipped ${r.duplicates_skipped} duplicate(s)` : "") + ".";
    if (!r.tasks.length && !r.duplicates_skipped) msg.textContent = "No action items found in these notes.";
    if (r.warning) { msg.className = "msg err"; msg.textContent += " " + r.warning; }
    res.append(el("ul", { class: "tasks" }, r.tasks.map(t => taskRow(t, { showSource: true }))));
    $("#notes").value = ""; $("#title").value = "";
    render();
  } catch (e) { msg.className = "msg err"; msg.textContent = e.message; }
  finally { btn.disabled = false; btn.textContent = "Extract tasks"; }
});

$("#sample").addEventListener("click", () => {
  $("#title").value = "Project Apollo sync";
  $("#notes").value = `Project: Apollo kickoff sync
Attendees: Priya, Sipho, me

We agreed the client wants phase one live before the end of the month.
Sipho will send the revised quote to the client by Friday.
Priya to book the venue, urgent - deadline is 12 Jan.
I need to review the design mockups tomorrow.
Someone should look at the invoice bug.
Maybe update the website copy when possible.`;
});

render();
