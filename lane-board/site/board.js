"use strict";
// Draws the lane board from data/model.json (written by lane_board.py tick, copied in by lane_board_task.py).
// Every string from the model goes in with textContent, never as markup.
const STATES = [
  ["blocked", "Blocked"], ["ready", "Ready for Jonathan"], ["working", "Working"], ["done", "Done"], ["idle", "Idle"],
];
const COLORS = {blocked: "#e5484d", ready: "#f5a524", working: "#3b82f6", done: "#30a46c", idle: "#6b7280"};
const STALE_SECONDS = 15 * 60;
const LINE_MAX = 96;
const BLOCKED_DAYS = 7;  // a blocked report older than this is history, not a request
const READY_DAYS = 3;    // so is a "ready for him" older than this

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}

function ageText(t) {
  const s = Math.max(0, Math.floor(Date.now() / 1000 - t));
  if (s < 60) return "just now";
  if (s < 3600) return Math.floor(s / 60) + " min ago";
  if (s < 86400) return Math.floor(s / 3600) + " h ago";
  return Math.floor(s / 86400) + " d ago";
}

function firstWord(line) {
  const m = /^\s*([A-Z][A-Z-]*(?: EMPTY)?)/.exec(line || "");
  return m ? m[1] : "";
}

// blocked and ready-for-him sort first; the group the board already computed decides, the report word settles idle lanes
function classify(row) {
  const word = firstWord(row.report_line1);
  if (row.group === "working") return "working";
  // A lane with no report line, or an old one, is not asking for him: the top of the page is for what needs him now.
  const age = row.report_time ? Date.now() / 1000 - row.report_time : Infinity;
  if (!row.report_line1) return "idle";
  if (row.group === "failed" || word === "BLOCKED") return age <= BLOCKED_DAYS * 86400 ? "blocked" : "idle";
  if (row.group === "waiting") return age <= READY_DAYS * 86400 ? "ready" : "idle";
  if (word === "DONE" || word === "QUEUE EMPTY" || row.state === "done") return "done";
  return "idle";
}

function cut(line) {
  const text = (line || "no report line").replace(/\s+/g, " ").trim();
  return text.length > LINE_MAX ? text.slice(0, LINE_MAX - 1) + "…" : text;
}

function tile(row, state) {
  const t = el("article", "tile s-" + state);
  t.title = row.report_line1 || "";
  const top = el("div", "top");
  top.append(el("span", "name", row.name), el("span", "badge", STATES.find(s => s[0] === state)[1]));
  const meta = el("div", "meta", [row.repo, row.model].filter(Boolean).join(" · "));
  t.append(top, meta, el("div", "line", cut(row.report_line1)));
  if (typeof row.context_k === "number" && typeof row.recycle_k === "number" && row.recycle_k > 0) {
    const ctx = el("div", "ctx");
    ctx.title = "context " + row.context_k + "K of " + row.recycle_k + "K";
    const fill = el("i");
    fill.style.width = Math.min(100, Math.round(100 * row.context_k / row.recycle_k)) + "%";
    ctx.append(fill);
    t.append(ctx);
  }
  if (row.report_time) t.append(el("div", "age", "report " + ageText(row.report_time)));
  return t;
}

function ring(percent, projected, color) {
  const ns = "http://www.w3.org/2000/svg";
  const r = 34, c = 2 * Math.PI * r;
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", "86"); svg.setAttribute("height", "86"); svg.setAttribute("viewBox", "0 0 86 86");
  const make = (cls, pct, col) => {
    const k = document.createElementNS(ns, "circle");
    k.setAttribute("cx", "43"); k.setAttribute("cy", "43"); k.setAttribute("r", String(r));
    k.setAttribute("fill", "none"); k.setAttribute("stroke-width", "10"); k.setAttribute("stroke", col);
    k.setAttribute("transform", "rotate(-90 43 43)");
    k.setAttribute("stroke-dasharray", (c * Math.max(0, Math.min(100, pct)) / 100) + " " + c);
    return k;
  };
  svg.append(make("track", 100, "#2a2e36"));
  if (typeof projected === "number") { const p = make("proj", projected, "#ffffff22"); svg.append(p); }
  if (typeof percent === "number") svg.append(make("val", percent, color));
  return svg;
}

function segments(parts, total) {
  const bar = el("div", "bar");
  for (const [label, value, color] of parts) {
    if (!(value > 0) || !(total > 0)) continue;
    const seg = el("i");
    seg.style.width = (100 * value / total) + "%";
    seg.style.background = color;
    seg.title = label + " " + value;
    bar.append(seg);
  }
  return bar;
}

function gauge(label, visual, big, sub) {
  const g = el("div", "gauge");
  const txt = el("div", "txt");
  txt.append(el("div", "label", label));
  if (big) txt.append(el("div", "big", big));
  if (visual && visual.tagName !== "svg") txt.append(visual);
  if (sub) txt.append(el("div", "sub", sub));
  if (visual && visual.tagName === "svg") g.append(visual);
  g.append(txt);
  return g;
}

function gauges(model) {
  const box = document.getElementById("gauges");
  box.replaceChildren();
  const week = (model.gauges && model.gauges.week) || {};
  const head = week.headline || {};
  const used = typeof head.percent === "number" ? head.percent : null;
  const color = used === null ? "#6b7280" : used >= 80 ? COLORS.blocked : used >= 60 ? COLORS.ready : COLORS.done;
  const sub = [week.days_left != null ? week.days_left + " days left" : null,
               typeof week.projected === "number" ? "heading for " + Math.round(week.projected) + "%" : null]
    .filter(Boolean).join(" · ");
  box.append(gauge("Week used", ring(used, week.projected, color), used === null ? "no reading" : Math.round(used) + "%", sub));

  const spend = (model.gauges && model.gauges.spend) || {};
  const lanes = (spend.lanes || []).filter(l => l.usd > 0).sort((a, b) => b.usd - a.usd);
  const palette = ["#3b82f6", "#a78bfa", "#22d3ee", "#f472b6", "#fbbf24", "#9ca3af"];
  const top = lanes.slice(0, 5).map((l, i) => [l.name, l.usd, palette[i]]);
  const rest = lanes.slice(5).reduce((s, l) => s + l.usd, 0);
  if (rest > 0) top.push(["other lanes", rest, palette[5]]);
  const total = lanes.reduce((s, l) => s + l.usd, 0);
  const hub = typeof spend.hub_usd === "number" ? spend.hub_usd : 0;
  const bar = segments([["hub", hub, "#e5e7eb"]].concat(top), hub + total);
  box.append(gauge("Spent today", bar, spend.no_spend ? "none yet" : "$" + (hub + total).toFixed(0),
                   "hub $" + hub.toFixed(0) + " · lanes $" + total.toFixed(0)));

  const cards = model.cards || [];
  const bucket = s => /progress|active|process/i.test(s) ? 0 : /next|pending/i.test(s) ? 1 : /complet/i.test(s) ? 3 : 2;
  const counts = [0, 0, 0, 0];
  for (const c of cards) counts[bucket(c.stack || "")]++;
  const deckBar = segments([["in progress", counts[0], COLORS.working], ["next", counts[1], COLORS.ready],
                            ["backlog", counts[2], COLORS.idle], ["completed", counts[3], COLORS.done]], cards.length);
  box.append(gauge("Deck cards", deckBar, String(cards.length),
                   counts[0] + " in progress · " + counts[1] + " next · " + counts[3] + " completed"));

  const console_ = (model.gauges && model.gauges.console) || null;
  const ok = console_ && console_.ok && !console_.stale;
  const g = gauge("Console key", null, console_ ? (ok ? "● ok" : "● " + (console_.status_word || "check")) : "● no reading",
                  console_ && console_.as_of ? "checked " + ageText(console_.as_of) : "");
  g.querySelector(".big").style.color = ok ? COLORS.done : console_ ? COLORS.blocked : COLORS.idle;
  box.append(g);
}

function render(model) {
  document.getElementById("machine").textContent = model.machine || "";
  const rows = (model.lanes || []).map(r => [r, classify(r)]);
  const rank = Object.fromEntries(STATES.map((s, i) => [s[0], i]));
  rows.sort((a, b) => rank[a[1]] - rank[b[1]] || (b[0].report_time || 0) - (a[0].report_time || 0));
  const chips = document.getElementById("chips");
  chips.replaceChildren();
  for (const [key, label] of STATES) {
    const n = rows.filter(r => r[1] === key).length;
    const chip = el("span", "chip");
    chip.style.setProperty("--c", COLORS[key]);
    chip.append(el("b", null, String(n)), document.createTextNode(label));
    chips.append(chip);
  }
  const needs = document.getElementById("needs"), rest = document.getElementById("rest");
  needs.replaceChildren(); rest.replaceChildren();
  for (const [row, state] of rows) (state === "blocked" || state === "ready" ? needs : rest).append(tile(row, state));
  document.getElementById("needs-title").hidden = needs.children.length === 0;
  document.getElementById("rest-title").hidden = rest.children.length === 0;
  gauges(model);
  const checked = model.checked_at || model.built_at || 0;
  document.getElementById("updated").textContent = "updated " + ageText(checked);
  document.getElementById("stopped").hidden = Date.now() / 1000 - checked <= STALE_SECONDS;
}

async function refresh() {
  try {
    const res = await fetch("data/model.json?" + Date.now(), {cache: "no-store"});
    if (!res.ok) throw new Error("HTTP " + res.status);
    render(await res.json());
  } catch (err) {
    document.getElementById("updated").textContent = "cannot read the board data (" + err.message + ")";
    document.getElementById("stopped").hidden = false;
  }
}
refresh();
setInterval(refresh, 60000);
