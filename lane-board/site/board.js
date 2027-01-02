"use strict";
// Draws the lane board from data/model.json (written by lane_board.py tick, copied in by lane_board_task.py) and
// data/next.json (what moves each blocked lane forward, read from the lane's report by lane_board_next.py).
// Every string from the data goes in with textContent, never as markup; a link is used only if it is an https address.
const LABELS = {blocked: "Blocked", ready: "Handed over", working: "Working", done: "Done", parked: "Parked", idle: "Idle", past: "Past run"};
const COLORS = {blocked: "#e5484d", ready: "#f5a524", working: "#3b82f6", done: "#30a46c", parked: "#8b5cf6", idle: "#6b7280", past: "#4b5563"};
// A headless engine's lane is one run: it exits and cannot be talked to again. Only a lane with a live window can be reused.
const HEADLESS_ENGINES = ["codex", "copilot", "agy", "opencode", "local"];
const STALE_SECONDS = 15 * 60;
const REFRESH_MS = 60 * 1000;       // the page re-reads its data every minute (the data itself is rebuilt every 5 minutes)
const FETCH_TIMEOUT_MS = 15 * 1000; // one read that gets no answer is given up after this
const LINE_MAX = 110;
const DAY = 86400;
const BLOCKED_DAYS = 7;   // a blocked report older than this is history, not a request
const READY_DAYS = 3;     // so is a "ready for him" older than this
const RED_DAYS = 3;       // blocked longer than this goes red at the top
const DONE_SHOW_DAYS = 2; // done lanes older than this fold into a count

const WORKING_TARGET = 5; // lanes working at once
const NEEDS_TARGET = 3;   // lanes waiting on Jonathan at once
const BLOCKER_UNKNOWN = "The report does not say";

const info = new WeakMap();   // tile element -> what its tooltip says
let nextData = {};
let aboutData = {};

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}

// ---- drawing in place ----
// A refresh never clears a list. Each fresh element carries data-key (a lane name, a group name, a gauge label); reconcile()
// keeps the element already on the page when its markup is identical, replaces it when it changed, adds the new ones and removes
// the gone ones, so focus, a text selection, the hover and every open section stay as they are and nothing flashes.
const TIP_ITEMS = ".tile, .chip-lane";
function carryInfo(oldEl, freshEl) {
  const olds = [oldEl, ...oldEl.querySelectorAll(TIP_ITEMS)].filter(e => e.matches(TIP_ITEMS));
  const news = [freshEl, ...freshEl.querySelectorAll(TIP_ITEMS)].filter(e => e.matches(TIP_ITEMS));
  olds.forEach((e, i) => { if (news[i] && info.has(news[i])) info.set(e, info.get(news[i])); });
}

// Returns the element that should stand in the old one's place.
function settle(oldEl, freshEl) {
  if (oldEl.outerHTML === freshEl.outerHTML) { carryInfo(oldEl, freshEl); return oldEl; }
  if (oldEl.className === freshEl.className && (oldEl.classList.contains("grid") || oldEl.classList.contains("chips") || oldEl.classList.contains("ggroup"))) {
    reconcile(oldEl, [...freshEl.children]);
    return oldEl;
  }
  if (oldEl.className === freshEl.className && oldEl.classList.contains("group") && oldEl.children.length === freshEl.children.length) {
    [...freshEl.children].forEach((fc, i) => {
      const oc = oldEl.children[i];
      const same = settle(oc, fc);
      if (same !== oc) oc.replaceWith(same);
    });
    return oldEl;
  }
  return freshEl;
}

function reconcile(parent, fresh) {
  const old = new Map();
  for (const c of parent.children) if (c.dataset.key) old.set(c.dataset.key, c);
  const gone = new Set(old.values());
  let prev = null;
  for (const f of fresh) {
    const o = old.get(f.dataset.key);
    let use = f;
    if (o) {
      use = settle(o, f);
      if (use === o) gone.delete(o);
    }
    const want = prev ? prev.nextSibling : parent.firstChild;
    if (use !== want) parent.insertBefore(use, want);
    prev = use;
  }
  for (const o of gone) if (o.parentNode === parent) o.remove();
}

function setText(node, text) { if (node.textContent !== text) node.textContent = text; }

function ageText(t) {
  const s = Math.max(0, Math.floor(Date.now() / 1000 - t));
  if (s < 60) return "just now";
  if (s < 3600) return Math.floor(s / 60) + " min ago";
  if (s < DAY) return Math.floor(s / 3600) + " h ago";
  return Math.floor(s / DAY) + " d ago";
}

// A stopped headless lane is as old as its last log line, not its report.
function ageDays(row) {
  const t = row.state === "stopped" && row.stopped_since ? row.stopped_since : row.report_time;
  return t ? (Date.now() / 1000 - t) / DAY : Infinity;
}

function firstWord(line) {
  const m = /^\s*([A-Z][A-Z-]*(?: EMPTY)?)/.exec(line || "");
  return m ? m[1] : "";
}

function isDoneWord(word) { return word === "DONE" || word === "SUPERSEDED"; }

// A PARKED line says when the lane wakes ("PARKED until Wed 9 Dec 11 AM reset | ..."). Returns {text, passed}: the words after "until"
// as written, and whether a day and month in them (with a time when given) is already behind us.
// With no year written, it is last, this or next year: one whose weekday matches the written one if any does, and of those the nearest to now.
const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const DAY_NAMES = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
function wakeOf(row) {
  const m = /\buntil\s+(.+?)(?=\s*(?:[|;(]|$))/i.exec(row.report_line1 || "");
  if (!m) return {text: "", passed: false};
  const text = m[1].trim();
  const d = /(?:\b(sun|mon|tue|wed|thu|fri|sat)(?:day|sday|nesday|rsday|urday)?,?\s+)?(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:,?\s+(\d{4})\b)?(?:\s+(\d{1,2})(?::(\d\d))?\s*(am|pm))?/i.exec(text);
  let passed = false;
  if (d) {
    const [, weekday, day, month, year, h, min, half] = d;
    const now = new Date();
    let hour = 23, minute = 59;
    if (h) { hour = Number(h) % 12 + (/pm/i.test(half) ? 12 : 0); minute = Number(min || 0); }
    const mon = MONTHS.indexOf(month.toLowerCase());
    const years = year ? [Number(year)] : [-1, 0, 1].map(n => now.getFullYear() + n);
    // a 29 Feb that rolls into March is not that date
    const dates = years.map(y => new Date(y, mon, Number(day), hour, minute)).filter(t => t.getMonth() === mon);
    const named = weekday ? dates.filter(t => t.getDay() === DAY_NAMES.indexOf(weekday.toLowerCase())) : [];
    const [wake] = (named.length ? named : dates).sort((a, b) => Math.abs(a - now) - Math.abs(b - now));
    passed = !!wake && wake.getTime() < now.getTime();
  }
  return {text, passed};
}

// The group the board already computed decides; the report word and its age settle the rest.
// Returns [state, why] where why says (for idle) what put it there.
function classify(row) {
  const word = firstWord(row.report_line1);
  const age = ageDays(row);
  // Jonathan closed it (report line 1 starts CLOSED), or a dead try was relaunched under another name: ended wins over everything,
  // including working and blocked
  if (word === "CLOSED") return ["idle", "closed: its report line 1 starts CLOSED"];
  const ended = nextData[row.name] && nextData[row.name].ended;
  if (ended) return ["idle", "ended: " + ended];
  // a BLOCKED line 1 is Blocked even while the lane's window is busy (13 Dec 2026, issue 227: a card sat under Working and read BLOCKED)
  if (word === "BLOCKED") {
    return age <= BLOCKED_DAYS ? ["blocked", ""] : ["idle", "blocked or failed more than " + BLOCKED_DAYS + " days ago"];
  }
  if (row.group === "working") return ["working", ""];
  // Jonathan, 11 Dec 2026, "piling up 23 as blocked isn't progressed": a card sits where the first word of its report line 1 puts it,
  // and only BLOCKED is Blocked (and flashes). WORKING counts when a process of the lane is alive in any worktree (the builder sets live).
  if (word === "WORKING" && row.live) return ["working", ""];
  if (word === "PARKED") return ["parked", ""];
  if (isDoneWord(word)) return ["done", ""];
  if (word === "BLOCKED") {
    return age <= BLOCKED_DAYS ? ["blocked", ""] : ["idle", "blocked or failed more than " + BLOCKED_DAYS + " days ago"];
  }
  if (!row.report_line1 && row.state !== "stopped") return ["idle", "no report line: it never wrote one"];
  if (row.group === "failed") {
    // a one-shot run (or a lane with no process left) that failed is a past run; a failed lane with a live window still needs a look
    if (!reusable(row)) return ["past", (word === "FAILED" ? "failed: " : "stopped without a finishing line: ") + (row.state || "no window")];
    return age <= BLOCKED_DAYS ? ["blocked", ""] : ["idle", "blocked or failed more than " + BLOCKED_DAYS + " days ago"];
  }
  if (row.group === "waiting") {
    if (age > READY_DAYS) return ["idle", "ready for him more than " + READY_DAYS + " days ago"];
    // a READY line whose next step is a merge the hub runs (next.json says who) is the hub's, not Jonathan's: it sits in Blocked, where the hub starts
    if (nextData[row.name] && nextData[row.name].who === "the hub") return ["blocked", ""];
    return ["ready", ""];
  }
  // a READY lane whose report and cards ask nothing of him (the board builder says so) is idle, with that as the reason
  if (row.idle_why) return ["idle", row.idle_why];
  if (word === "QUEUE EMPTY") return ["done", ""];
  if (row.state === "done") return reusable(row) ? ["done", ""] : ["past", "finished and exited: a headless run cannot be picked up again"];
  return ["idle", "no live window and no finished report"];
}

// ---- the check-engine light ----
// Jonathan, 11 Dec 2026: "if something is blocked on the board it should be flashing like a check engine light". A lane whose report.md
// line 1 starts BLOCKED (and is not closed, ended or older than BLOCKED_DAYS) shows a lamp on its card and is counted in the header.
// The lamp flashes (about 0.8 a second, under the WCAG 2.3.1 limit of 3) while the lane has a live window; with no window nobody can
// act on it from there, so it is a dim lamp that says so. Under prefers-reduced-motion the lit lamp is steady red.
const CLIENT_LANE = /^(coop|cd|he|harmonic|eduity)(-|$)/i;
const CLIENT_REPO = /^(CD|harmonic-egg|Chattanooga-Digital|Eduity|cd-.+)$/i;
function isClient(row) { return CLIENT_LANE.test(row.name || "") || CLIENT_REPO.test(row.repo || ""); }
// a Claude lane has a window unless its index state says stopped or no window; a headless run has one only while its process works
function hasWindow(row) {
  if (HEADLESS_ENGINES.includes(row.engine)) return row.state === "working";
  return row.state !== "stopped" && row.state !== "no window";
}
// "lit", "dim" or "" for a lane the page has placed in state (blocked, working or ready; a closed, ended or old one is idle: no lamp)
function lampFor(row, state) {
  if (firstWord(row.report_line1) !== "BLOCKED") return "";
  if (state !== "blocked" && state !== "working" && state !== "ready") return "";
  return hasWindow(row) ? "lit" : "dim";
}
function lampNode(kind) {
  const d = el("div", "lamp lamp-" + kind);
  const bulb = el("i");
  bulb.setAttribute("aria-hidden", "true");
  d.append(bulb, el("span", null, kind === "lit" ? "BLOCKED" : "blocked, no window"));
  return d;
}
// One number for blocked, the same as the Blocked count; how many of them have a window to go to is said beside it.
function renderEngine(rows) {
  const all = rows.length, open = rows.filter(hasWindow).length, client = rows.filter(isClient).length;
  const node = document.getElementById("engine");
  node.className = "engine " + (open ? "lit" : all ? "dim" : "off");
  setText(document.getElementById("engine-n"), String(all));
  const words = !all ? "nothing blocked" : (all === 1 ? "lane" : "lanes") + " blocked" + (open === all ? "" : open ? ": " + open + " with an open window, " + (all - open) + " without" : ", none with an open window") + (client ? " · " + client + " client or co-op" : "");
  setText(document.getElementById("engine-t"), words);
  node.setAttribute("aria-label", "Check engine light: " + all + " " + words + ". Opens the Blocked list.");
  document.title = (all ? "(" + all + " blocked) " : "") + "Lane board";
}

function cut(line, max) {
  const text = (line || "no report line").replace(/\s+/g, " ").trim();
  return text.length > max ? text.slice(0, max - 1) + "…" : text;
}

function safeLink(url) {
  try {
    const u = new URL(url, location.href);
    if (u.protocol === "https:") return u;
    // a read-only copy served by this same page, nothing else on this address
    if (u.origin === location.origin && u.pathname.startsWith("/data/files/")) return u;
    return null;
  } catch (e) { return null; }
}

// Segments are [words] or [words, address]; an address is used only if safeLink accepts it, and words always go in as text.
function addSegs(parent, segments, fallback) {
  const list = Array.isArray(segments) && segments.length ? segments : [[fallback || ""]];
  for (const seg of list) {
    const link = seg[1] ? safeLink(seg[1]) : null;
    if (link) {
      const a = el("a", null, seg[0]);
      a.href = link.href; a.target = "_blank"; a.rel = "noopener noreferrer";
      parent.append(a);
    } else {
      parent.append(document.createTextNode(seg[0]));
    }
  }
  return parent;
}

function nextFor(row) {
  const n = nextData[row.name];
  return n || {next: "unknown (no next-action data)", who: "unknown", link: "", cause: "Other", blocker: BLOCKER_UNKNOWN};
}

function aboutFor(row) { return aboutData[row.name] || null; }

function workedText(started) {
  if (!started) return "does not say";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - started));
  if (s < 3600) return Math.max(1, Math.floor(s / 60)) + " min";
  if (s < DAY) return Math.floor(s / 3600) + " h";
  return Math.floor(s / DAY) + " d " + Math.floor((s % DAY) / 3600) + " h";
}

// Every link the lane's work needs, as labelled chips: drafts, pull requests, issues, cards, pages and files, each opening in a new tab.
// The address list comes from the lane's whole report (de-duplicated by the builder); the page only checks each address and draws it.
const LINK_KINDS = ["draft", "mail", "pr", "issue", "card", "file", "page"];
function linkRow(about) {
  if (!about) return null;
  const p = el("div", "links");
  const seen = new Set();
  const add = (kind, text, url) => {
    const link = safeLink(url);
    if (!link || seen.has(link.href)) return;
    seen.add(link.href);
    const a = el("a", "lk lk-" + (LINK_KINDS.includes(kind) ? kind : "page"), text);
    a.href = link.href; a.target = "_blank"; a.rel = "noopener noreferrer";
    a.title = (LINK_KINDS.includes(kind) ? kind : "page") + ": " + text;
    p.append(a);
  };
  for (const l of about.links || []) add(l.kind, l.label, l.url);
  for (const f of about.files || []) add("file", f.name, f.url);
  if (about.report) add("file", "report.md", about.report);
  return p.childNodes.length ? p : null;
}

// A lane on the other machine is marked far; every card still names its own machine.
function isFar(row) { return !!(row.machine && lastModel && lastModel.machine && row.machine !== lastModel.machine); }

// The machine strip: one chip per machine, what it is running, and how fresh the board's reading of it is.
function machineText(m) {
  const n = (k, w) => m[k] + " " + w;
  const parts = [m.lanes + (m.lanes === 1 ? " lane" : " lanes")];
  // the page's own piles, so that the machines add up to the counts above
  if (m.pile) for (const [k, w] of [["working", "working"], ["blocked", "blocked"], ["ready", "handed over"]]) if (m.pile[k]) parts.push(m.pile[k] + " " + w);
  if (!m.pile) for (const k of ["working", "waiting", "failed"]) if (m[k]) parts.push(n(k, k));
  const secs = s => ageText(Date.now() / 1000 - s);
  if (m.this) return parts.join(" · ");
  if (m.state === "fresh") return parts.join(" · ") + " · list " + secs(m.list_age);
  if (m.state === "stale") return parts.join(" · ") + " · last seen " + secs(m.list_age) + ", the list is old";
  if (m.state === "heartbeat") return "up, " + m.heartbeat_lanes + (m.heartbeat_lanes === 1 ? " lane" : " lanes") + " by its heartbeat " + secs(m.heartbeat_age) + " · no lane list yet";
  return "no reading";
}
function machineChip(m) {
  const c = el("span", "machine-chip" + (m.this ? "" : " far") + (m.state === "stale" || m.state === "none" ? " old" : ""));
  c.dataset.key = m.name;
  c.append(el("b", null, m.name), document.createTextNode(" " + machineText(m)));
  return c;
}

function tile(row, state, asked) {
  const t = el("article", "tile s-" + state);
  t.dataset.key = row.name;
  t.tabIndex = 0;
  const old = state === "blocked" && ageDays(row) > RED_DAYS;
  if (old) t.classList.add("old");
  const top = el("div", "top");
  const about = aboutFor(row);
  const nameEl = el("span", "name");
  const reportLink = about && about.report ? safeLink(about.report) : null;
  if (reportLink) { const a = el("a", null, row.name); a.href = reportLink.href; a.target = "_blank"; a.rel = "noopener noreferrer"; nameEl.append(a); }
  else nameEl.textContent = row.name;
  top.append(nameEl, el("span", "badge", LABELS[state]));
  t.append(top);
  const lamp = lampFor(row, state);
  if (lamp) { t.classList.add("lamp-" + lamp); t.append(lampNode(lamp)); }
  const meta = el("div", "meta");
  // every card names its machine (13 Dec 2026, issue 227); a lane on the other machine is also marked far
  if (isFar(row)) t.classList.add("far");
  if (row.machine) meta.append(el("span", "mach", row.machine), document.createTextNode(" · "));
  meta.append(document.createTextNode([row.repo, row.model].filter(Boolean).join(" · ")));
  t.append(meta);
  if (row.route) t.append(el("div", "meta", row.route));   // weekly plan or Console key, and why, as lane.sh wrote it at the start
  // the hub hand-off items that name this lane are drawn here, on its one card, never as cards of their own
  for (const item of asked || []) t.append(...askLine(item));
  // a card that waits on Jonathan puts what he needs to open first, so he can act from the card
  const links = linkRow(about);
  const step = state === "ready" || /^STEP-FOR-JONATHAN/.test(row.report_line1 || "");
  if (step) t.classList.add("step");
  if (links && step) t.append(links);
  if (window.LaneAsks && asked && !asked.length) {
    const line = el("div", "line ask-line");
    t.append(line, ...LaneAsks.draw(line, LaneAsks.ofLane(row.name, nextData[row.name], row.report_line1, state === "blocked")));
  }
  if (state !== "working") t.append(addSegs(el("div", "line"), about && about.line1, cut(row.report_line1, LINE_MAX)));
  if (state === "working") {
    // plain words: what the lane is for, what it is doing, how long it has worked, what it hands over
    const act = el("dl", "act about");
    const dd = text => el("dd", /^does not say/.test(text) ? "unk" : "", text);
    act.append(el("dt", null, "For"), dd(about ? about.for : "does not say"));
    act.append(el("dt", null, "Doing now"), dd(about ? about.now : "does not say"));
    act.append(el("dt", null, "Worked"), dd(about ? workedText(about.started) : "does not say"));
    act.append(el("dt", null, "Hands over"), dd(about ? about.hands : "does not say"));
    t.append(act);
    if (row.report_line1) t.append(addSegs(el("div", "line"), about && about.line1, cut(row.report_line1, LINE_MAX)));
  }
  if (state === "parked") {
    const w = wakeOf(row);
    const act = el("dl", "act");
    act.append(el("dt", null, "Wakes"), el("dd", w.text ? "" : "unk", w.text ? w.text + (w.passed ? " (date has passed: look at it)" : "") : "the line gives no date"));
    t.append(act);
  }
  if (state === "blocked") {
    const n = nextFor(row);
    const act = el("dl", "act");
    const dd = (text, unknown) => el("dd", unknown ? "unk" : "", text);
    const moves = el("dd", /^unknown/.test(n.next) ? "unk" : "");
    addSegs(moves, about && about.next, n.next);
    act.append(el("dt", null, "Moves it"), moves);
    act.append(el("dt", null, "Takes it"), dd(n.who, n.who === "unknown"));
    act.append(el("dt", null, "Re-check"), dd(n.recheck || "none named (the hub looks 2 days after the report)", !n.recheck));
    const link = safeLink(n.link);
    const last = el("dd", link ? "" : "unk");
    if (link) {
      const a = el("a", null, link.host + link.pathname);
      a.href = link.href; a.target = "_blank"; a.rel = "noopener noreferrer";
      last.append(a);
    } else {
      last.textContent = "none in the report";
    }
    act.append(el("dt", null, "Link"), last);
    t.append(act);
  }
  if (state === "working" && typeof row.context_k === "number" && typeof row.recycle_k === "number" && row.recycle_k > 0) {
    const ctx = el("div", "ctx");
    const fill = el("i");
    fill.style.width = Math.min(100, Math.round(100 * row.context_k / row.recycle_k)) + "%";
    ctx.append(fill);
    t.append(ctx);
  }
  if (row.state === "stopped" && row.stopped_since) t.append(el("div", "age", "stopped, no process since " + new Date(row.stopped_since * 1000).toLocaleDateString(undefined, {month: "short", day: "numeric"})));
  else if (row.report_time) t.append(el("div", "age", (state === "blocked" ? "blocked, reported " : "report ") + ageText(row.report_time)));
  if (links && !step) t.append(links);
  info.set(t, {row, state, why: ""});
  return t;
}

// One hub hand-off item on a lane's card: its number and its words, and under them what can be opened, copied or answered (asks.js).
function askLine(item) {
  const line = el("div", "line ask-line");
  line.append(el("b", null, "Hub hand-off #" + String(item.n) + ": "));
  if (window.LaneAsks) return [line, ...LaneAsks.fill(line, item)];
  const link = safeLink(item.url);
  if (link) {
    const a = el("a", null, item.text || "");
    a.href = link.href; a.target = "_blank"; a.rel = "noopener noreferrer";
    line.append(a);
  } else {
    line.append(document.createTextNode(item.text || ""));
  }
  return [line];
}

// A session that waits for his OK in its own window: who, and for how long. He answers it there.
function windowNode(w) {
  const t = el("article", "tile s-need need-handoff"), top = el("div", "top"), line = el("div", "line");
  t.dataset.key = "window:" + w.name;
  t.tabIndex = 0;
  const min = Math.floor((Date.now() - w.since) / 60000);
  top.append(el("span", "name", w.name), el("span", "badge", "waited " + (min < 1 ? "under a minute" : min < 60 ? min + " min" : Math.floor(min / 60) + " h " + min % 60 + " min")));
  const under = LaneAsks.draw(line, w.list);
  if (w.what !== undefined) top.append(el("span", "meta", w.what || LaneAsks.HUB + " hasn't said what this lane is"));
  t.append(top, line, ...under);
  return t;
}

// What the office has beside the list above: a prompt for the hub that waits for his yes, or a question that a session stopped on.
function extraNode(x) {
  const t = el("article", "tile s-need need-handoff"), top = el("div", "top"), line = el("div", "line"), card = x.list[0].ask.card;
  t.dataset.key = "extra:" + x.key;
  t.tabIndex = 0;
  top.append(el("span", "name", x.from), el("span", "badge", card ? "Waits for your answer" : "For " + LaneAsks.HUB));
  const under = LaneAsks.draw(line, x.list);
  t.append(top, line, ...under);
  return t;
}

function handoffNeedNode(item, lane) {
  const t = el("article", "tile s-need need-handoff");
  t.dataset.key = "handoff:" + String(item.n);
  t.tabIndex = 0;
  const top = el("div", "top");
  top.append(el("span", "name", "#" + String(item.n)), el("span", "badge", "Hub hand-off"));
  const line = el("div", "line");
  const link = safeLink(item.url);
  let under = [];
  if (window.LaneAsks) {
    under = LaneAsks.fill(line, item);
  } else if (link) {
    const a = el("a", null, item.text || "");
    a.href = link.href; a.target = "_blank"; a.rel = "noopener noreferrer";
    line.append(a);
  } else {
    line.textContent = item.text || "";
  }
  t.append(top, line, ...under);
  // an item that names a lane which is not itself waiting on him carries that lane's links, so he can act from this card
  const links = lane ? linkRow(aboutFor(lane)) : null;
  if (links) t.append(links);
  setTip(t, item.tip || item.text);
  return t;
}

function chipLane(row, why, state) {
  const c = el("span", "chip-lane", row.name);
  if (isFar(row)) c.classList.add("far");
  if (row.machine) c.prepend(el("span", "mach", row.machine), document.createTextNode(" "));
  c.dataset.key = row.name;
  c.tabIndex = 0;
  info.set(c, {row, state: state || "idle", why});
  return c;
}

// Can this lane be picked up again? Only a lane with a live window (a Claude lane that is not stopped or gone).
// A finished or dead headless run is a past run: counted and listed, never a tile.
function reusable(row) {
  if (HEADLESS_ENGINES.includes(row.engine)) return false;
  return row.state !== "stopped" && row.state !== "no window";
}

// ---- the tooltip: one floating box, filled with text only ----
const tip = document.getElementById("tip");
// An item that carries its own words (data-tip, written by the board builder: a plain first line, the detail under it) shows those.
function fillTipText(target) {
  const text = target.getAttribute ? target.getAttribute("data-tip") : null;
  if (!text) return false;
  const lines = text.split("\n").filter(Boolean);
  tip.replaceChildren();
  tip.append(el("b", null, lines[0]));
  for (const line of lines.slice(1)) tip.append(el("p", null, line));
  return true;
}
function showTip(target, x, y) {
  const d = info.get(target);
  if (d) fillLaneTip(target, d); else if (!fillTipText(target)) return;
  placeTip(target, x, y);
}
function fillLaneTip(target, d) {
  const row = d.row;
  tip.replaceChildren();
  tip.append(el("b", null, row.name + " · " + LABELS[d.state]));
  const add = (k, v) => { const p = el("p"); p.append(el("span", "k", k + ": "), document.createTextNode(v)); tip.append(p); };
  add("Report", cut(row.report_line1, 600));
  add("Repo", row.repo || "unknown");
  add("Model", [row.model, row.engine].filter(v => v && v !== "unknown").join(" · ") || "unknown");
  add("Reported", row.report_time ? ageText(row.report_time) : "never");
  if (row.route) add("Billing", row.route.replace(/^billing: /, ""));
  if (d.state === "blocked") {
    const n = nextFor(row);
    add("What blocks it", (n.blocker || BLOCKER_UNKNOWN) + (n.cause ? " (" + n.cause + ")" : ""));
    add("Moves it forward", n.next);
    add("Takes it", n.who);
    add("Re-check", n.recheck || "none named");
    add("Link", n.link || "none in the report");
  } else if (d.why) {
    add(d.state === "past" ? "What happened" : "Why idle", d.why);
  }
}
function placeTip(target, x, y) {
  tip.hidden = false;
  const r = target.getBoundingClientRect();
  const px = typeof x === "number" ? x + 14 : r.left;
  const py = typeof y === "number" ? y + 18 : r.bottom + 6;
  const w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = Math.max(8, Math.min(px, window.innerWidth - w - 8)) + "px";
  tip.style.top = Math.max(8, py + h > window.innerHeight - 8 ? (typeof y === "number" ? y - h - 14 : r.top - h - 6) : py) + "px";
}
function hideTip() { tip.hidden = true; }
function tipTarget(e) { return e.target.closest ? e.target.closest(".tile, .chip-lane, [data-tip]") : null; }
function setTip(node, text) { if (text) { node.setAttribute("data-tip", text); if (node.tabIndex < 0) node.tabIndex = 0; } }
document.addEventListener("mouseover", e => { const t = tipTarget(e); if (t) showTip(t, e.clientX, e.clientY); else hideTip(); });
document.addEventListener("mousemove", e => { const t = tipTarget(e); if (t && !tip.hidden) showTip(t, e.clientX, e.clientY); });
document.addEventListener("mouseout", e => { if (!e.relatedTarget) hideTip(); });
document.addEventListener("focusin", e => { const t = tipTarget(e); if (t) showTip(t); });
document.addEventListener("focusout", hideTip);
document.addEventListener("keydown", e => { if (e.key === "Escape") hideTip(); });
if (window.LaneAsks && document.getElementById("needs")) document.getElementById("needs").addEventListener("keydown", e => LaneAsks.onKey(e, document.getElementById("needs")));
window.addEventListener("scroll", hideTip, {passive: true});

const SPEND_PALETTE = ["#3b82f6", "#a78bfa", "#22d3ee", "#f472b6", "#fbbf24", "#9ca3af"];
// ---- gauges ----
// Every dial here is the brass gauge of https://tortoisewolfe.github.io/AI_Workflow/gauges.html (its dialSvg, needleMarkup and
// masterMarkup, copied across): the same bezel, face, red zone, ticks, needle, hub, vignette and glass, with the same colours.
// They are drawn with DOM calls instead of an HTML string, and the gradients they use sit in index.html, so the page fetches no
// image, font or script from anywhere. A dial is lit when its reading is fresh and dark (face unlit, needle parked at rest) when
// it has none or it is stale: the reference's own "dark" style.
//
// Layout (Jonathan, 10 Dec: "one big percentage in the middle", "no visual difference from above the needle to below", "sorted by
// the ones I want to keep low and the ones I want to push high"): each dial shows its value ONCE, large, in the middle of the face.
// The arc from 0 to the needle is filled and the arc beyond it is muted, and the good side is always green: for a "keep low"
// gauge the good side is the room left above the needle (a pale green track, with the used part amber, red past 85), for a
// "push high" gauge it is the filled part below the needle (green). The gauges stand in two labelled groups, keep low first.
const SVG_NS = "http://www.w3.org/2000/svg";
const ARC_ZONE = arcAt(118);
const ARC_TICKS = arcAt(118);
const ARC_BAND = arcAt(106);   // the fill and its track, just inside the ticks
const NEEDLE_REST = -138;     // the reference's parked needle
const NEEDLE_LENGTH = 112;
const SCALE_STEPS = [50, 100, 200, 500, 1000, 2000, 5000];   // a count or a dollar total reads on the smallest of these that holds it
const GOOD = "#2a7d4f", WARN = "#c26a00", BAD = "#b3261e";   // the fill colours, each 3:1 or better on the lit face
// Which way each gauge is good. One table: change a line to move a gauge between the groups.
const KEEP_LOW = {"week-used": 1, "spent-today": 1, "console-key": 1, "Needs you": 1};
const GROUPS = [
  {key: "low", title: "Keep low", note: "less is better · green is room left"},
  {key: "high", title: "Push high", note: "more is better · green is work done"},
];
let gaugesSwept = false;      // the first drawing sweeps the needles out from rest, as the reference does; later ones just stand

function arcAt(r) {   // the 270-degree scale arc at radius r, from bottom left round the top to bottom right
  const d = r * Math.SQRT1_2;
  return "M " + (150 - d).toFixed(2) + " " + (150 + d).toFixed(2) + " A " + r + " " + r + " 0 1 1 " + (150 + d).toFixed(2) + " " + (150 + d).toFixed(2);
}
function svgNode(tag, attrs, ...kids) {
  const n = document.createElementNS(SVG_NS, tag);
  for (const k of Object.keys(attrs || {})) n.setAttribute(k, String(attrs[k]));
  for (const k of kids) if (k !== null && k !== undefined) n.append(k);
  return n;
}
function svgText(attrs, text) {
  const n = svgNode("text", attrs);
  n.textContent = text;
  return n;
}
function angleFor(percent) { return Math.round((-135 + Math.max(0, Math.min(percent, 100)) * 2.7) * 10) / 10; }
function whole(n) { return String(Math.round(n)); }
function dollars(n) { return "$" + Math.round(n); }
function niceMax(v) { for (const s of SCALE_STEPS) if (v <= s) return s; return Math.ceil(v / 1000) * 1000; }
const SPEND_SCALE = 1000;   // "Spent today" keeps this full scale however little is spent, so the needle means the same from day to day
function fillColor(polarity, zoned, pct) {
  if (polarity === "high") return GOOD;
  return zoned && pct >= 85 ? BAD : WARN;   // keep low: the part used is amber, red from 85, and the room left is the green side
}

// One needle: a tapered blade from the hub, tagged with a letter chip when it shares a dial with others.
function needle(angle, color, letter, state) {
  const tip = 150 - NEEDLE_LENGTH;
  const resting = state === "rest" || state === "stale";
  const g = svgNode("g", {class: "needle" + (letter ? " tagged" : "") + (state === "stale" ? " stale" : resting ? " rest" : ""),
                          "data-angle": resting ? NEEDLE_REST : angle},
                   svgNode("path", {d: "M 147 170 L 149 " + tip + " L 151 " + tip + " L 153 170 Z"}));
  // the page's security policy bars style attributes, so the colour and the angle go through the style object
  g.style.color = color || "#5c160f";
  g.style.transform = "rotate(" + (gaugesSwept && !resting ? angle : NEEDLE_REST) + "deg)";
  if (letter) {
    g.append(svgNode("circle", {cx: 150, cy: tip - 5, r: 8.5, fill: resting ? "#4d443a" : color, stroke: "#000", "stroke-opacity": ".6", "stroke-width": 1.5}),
             svgText({x: 150, y: tip - 1, "text-anchor": "middle", "font-family": "Georgia, serif", "font-weight": 800, "font-size": 11, fill: "#f6ead0",
                      transform: "rotate(" + (-angle) + " 150 " + (tip - 5) + ")"}, letter));
  }
  return g;
}

// The dial. spec: label (the words a screen reader says), value (the one big reading, in the middle), small (set the value in
// smaller type, for words), lit, polarity ("low" or "high": which side of the needle is good), zoned (a red zone from 85 on a
// percent scale), percent (where the needle stands, 0 to 100 of the scale; null parks it), color (overrides the fill colour),
// scale [low, middle, high] labels or null, mark (a percent: a second marker on the scale, e.g. the projection).
function dial(spec) {
  const lit = !!spec.lit;
  const low = spec.polarity !== "high";
  const has = lit && typeof spec.percent === "number";
  const pct = has ? Math.max(0, Math.min(spec.percent, 100)) : 0;
  const root = svgNode("svg", {class: "g" + (lit ? " lit" : ""), viewBox: "0 0 300 300", role: "img", "aria-label": spec.label},
    svgNode("circle", {cx: 150, cy: 152, r: 149, fill: "#000", opacity: ".55"}),
    svgNode("circle", {cx: 150, cy: 150, r: 147, fill: "url(#brass)"}),
    svgNode("circle", {cx: 150, cy: 150, r: 144.5, fill: "none", stroke: "#2a1a0c", "stroke-opacity": ".45", "stroke-width": 4, "stroke-dasharray": "1.4 2.2"}),
    svgNode("circle", {cx: 150, cy: 150, r: 138, fill: "#0e0904"}),
    svgNode("circle", {class: "leak", cx: 150, cy: 150, r: 135.5, fill: "none", "stroke-width": 4}),
    svgNode("circle", {cx: 150, cy: 150, r: 133, class: "face"}));
  if (spec.zoned && low) {
    root.append(svgNode("path", {d: ARC_ZONE, fill: "none", stroke: "#a3261b", "stroke-width": 3, pathLength: 100, "stroke-dasharray": "0 85 15 100", opacity: lit ? 1 : 0.45}));
  }
  // the band: the whole scale muted (pale green when green is room left), then the part up to the needle filled
  root.append(svgNode("path", {class: "track" + (lit && low ? " room" : ""), d: ARC_BAND, fill: "none", "stroke-width": 9, pathLength: 100}));
  if (has && pct > 0) {
    root.append(svgNode("path", {class: "fill", d: ARC_BAND, fill: "none", stroke: spec.color || fillColor(spec.polarity, spec.zoned, pct), "stroke-width": 9,
                                 pathLength: 100, "stroke-dasharray": pct.toFixed(2) + " 100"}));
  }
  root.append(
    svgNode("path", {class: "tick", d: ARC_TICKS, fill: "none", "stroke-width": 12, pathLength: 101, "stroke-dasharray": "0.45 9.55"}),
    svgNode("path", {class: "tick", d: ARC_TICKS, fill: "none", "stroke-width": 6, pathLength: 101, "stroke-dasharray": "0.25 1.75"}));
  if (spec.scale) {
    const at = 86, d = at * Math.SQRT1_2;
    root.append(svgNode("g", {class: "ink", "font-family": "system-ui, 'Segoe UI', sans-serif", "font-size": 20, "font-weight": 800, "text-anchor": "middle"},
      svgText({x: (150 - d).toFixed(1), y: (150 + d).toFixed(1)}, spec.scale[0]),
      svgText({x: 150, y: 150 - at + 8}, spec.scale[1]),
      svgText({x: (150 + d).toFixed(1), y: (150 + d).toFixed(1)}, spec.scale[2])));
  }
  if (typeof spec.mark === "number") {
    root.append(svgNode("line", {class: "mark", x1: 150, y1: 24, x2: 150, y2: 50, stroke: "#1f5fa8", "stroke-width": 6, "stroke-linecap": "round",
                                 transform: "rotate(" + angleFor(spec.mark) + " 150 150)"}));
  }
  root.append(needle(has ? angleFor(pct) : NEEDLE_REST, "#5c160f", null, has ? "on" : spec.stale ? "stale" : "rest"));
  root.append(
    svgNode("circle", {cx: 150, cy: 150, r: 14, fill: "url(#brass)", stroke: "#2a1a0c", "stroke-width": 1.5}),
    svgNode("circle", {cx: 150, cy: 150, r: 4, fill: "#2a1a0c"}),
    svgText({class: "readout", x: 150, y: 254, "text-anchor": "middle", "font-family": "system-ui, 'Segoe UI', sans-serif", "font-weight": 800,
             "font-size": spec.small ? 38 : spec.value.length > 5 ? 36 : spec.value.length > 3 ? 46 : 58}, spec.value),
    svgNode("circle", {cx: 150, cy: 150, r: 133, fill: "url(#vignette)"}),
    svgNode("path", {d: "M 40 128 A 110 110 0 0 1 225 52 A 134 134 0 0 0 40 128 Z", fill: "url(#glass)"}));
  return root;
}

// After the first drawing, swing every needle from rest to its reading (the reference does the same once, after two frames).
function sweepNeedles() {
  if (gaugesSwept) return;
  gaugesSwept = true;
  if (typeof requestAnimationFrame !== "function") return;
  requestAnimationFrame(() => requestAnimationFrame(() => {
    for (const n of document.querySelectorAll("#gauges .needle")) {
      n.style.transform = "rotate(" + n.getAttribute("data-angle") + "deg)";
    }
  }));
}

// A gauge card: the dial (or a bar), the plate (label), a line under it and, when asked, the key of what makes the dial up.
// o: label, key, dial | bar, big (bar cards only: a dial's value is on the dial), sub, warn, items [[color, text, value]], wide.
function gauge(o) {
  const g = el("div", "gauge" + (o.wide ? " wide" : ""));
  g.dataset.key = o.key || o.label;
  const txt = el("div", "txt");
  txt.append(el("div", "label", o.label));
  if (o.big) txt.append(el("div", "big", o.big));
  if (o.bar) txt.append(o.bar);
  if (o.sub) txt.append(el("div", "sub" + (o.warn ? " warn" : ""), o.sub));
  if (o.items && o.items.length) {
    const ul = el("ul", "key");
    for (const [color, text, value] of o.items) {
      const li = el("li");
      const chip = el("span", "chip");
      chip.style.background = color;
      li.append(chip, text);
      li.append(el("b", null, value));
      ul.append(li);
    }
    txt.append(ul);
  }
  if (o.dial) { g.classList.add("dial"); g.append(o.dial); }
  g.append(txt);
  // the words a hover shows: the builder's own when it wrote some, else what the card already says
  setTip(g, o.tip || [o.label, o.big, o.sub].concat((o.items || []).map(i => i[1] + ": " + i[2])).filter(Boolean).join("\n"));
  return g;
}

// Every gauge is an entry {low, act, card}: which group it stands in, whether it needs a look now (those go first in
// their group), and the card. entries() puts the two labelled groups together.
function entry(card, act) {
  return {low: !!KEEP_LOW[card.dataset.key] || card.dataset.low === "1", act: !!act, card};
}
function arranged(list) {
  // one section per group, so a wide window puts Keep low and Push high side by side and a narrow one stacks them
  return GROUPS.map(group => {
    const mine = list.filter(e => e.low === (group.key === "low"));
    const sec = el("section", "ggroup");
    sec.dataset.key = "group-" + group.key;
    const head = el("h2", "ghead");
    head.dataset.key = "head-" + group.key;
    head.append(el("b", null, group.title), el("span", null, group.note));
    sec.append(head, ...mine.filter(e => e.act).concat(mine.filter(e => !e.act)).map(e => e.card));
    return sec;
  });
}

function gauges(model, working, needs, apart) {
  const G = model.gauges || {};
  const list = [];

  // Week used: needle at the used percent, a blue mark at the projected percent, the red zone from 85. A reading that is older than
  // its source's normal refresh (head.age_limit_s) is stale: the dial goes dark and says how old it is instead of showing an old percent.
  const week = G.week || {};
  const head = week.headline || {};
  const used = typeof head.percent === "number" ? head.percent : null;
  const tooEarly = !!week.too_early_to_project;
  const projected = tooEarly ? null : (typeof week.projected === "number" ? week.projected : null);
  const nowS = Date.now() / 1000;
  const aged = typeof head.as_of === "number" && (nowS < head.as_of || (typeof head.age_limit_s === "number" && nowS - head.as_of > head.age_limit_s));
  const stale = used !== null && (head.stale === true || aged);
  const lit = used !== null && !stale;
  const readAge = typeof head.as_of === "number" ? "read " + ageText(head.as_of) : "read time unknown";
  const newer = (week.crosschecks || []).filter(r => r && typeof r.percent === "number" && typeof r.as_of === "number" && !r.stale)
    .sort((a, b) => b.as_of - a.as_of)[0];
  const pace = projected !== null && projected >= 100;
  const weekSubParts = [];
  if (projected !== null && !stale) weekSubParts.push("heading for " + whole(projected) + "%");
  else if (tooEarly) weekSubParts.push("too early to project");
  if (week.days_left != null) weekSubParts.push(week.days_left + " days left");
  weekSubParts.push(stale ? "STALE: " + whole(used) + "% " + readAge : readAge);
  const weekSub = weekSubParts.join(" · ");
  const weekLabelParts = [];
  if (used === null) {
    weekLabelParts.push("Week used: no reading");
  } else {
    weekLabelParts.push("Week used: " + whole(used) + " percent" + (stale ? ", stale, the reading is old" : "") + ", " + readAge);
    if (projected !== null && !stale) weekLabelParts.push("heading for " + whole(projected) + " percent");
    else if (tooEarly) weekLabelParts.push("too early to project");
    if (week.days_left != null) weekLabelParts.push(week.days_left + " days left");
  }
  const weekLabel = weekLabelParts.join(" · ");
  const weekKey = [];
  if (stale && newer) weekKey.push(["#f5a524", "newer " + newer.source, whole(newer.percent) + "% · " + ageText(newer.as_of)]);
  // The reset moment comes from the reading itself (week.reset_at), never a typed-in hour: it is 11 AM Eastern in winter and noon in summer.
  const weekReset = typeof week.reset_at === "number" ? "Resets " + clockText(week.reset_at) + " Eastern." : "Reset time unknown.";
  const weekSubWithInfo = (used === null ? "no reading" : weekSub) + " · Measures % of Anthropic weekly token budget used. " + weekReset;
  list.push(entry(gauge({label: "Week used", key: "week-used", wide: true, sub: weekSubWithInfo, warn: pace && !stale, items: weekKey,
    dial: dial({label: weekLabel, value: lit ? whole(used) + "%" : "—", lit, stale, polarity: "low", zoned: true, percent: lit ? used : null,
                scale: ["0", "50", "100"], mark: lit && projected !== null ? projected : null})}),
    !lit || used >= 85 || pace));

  // Spent today: dollars, the needle at the day's total on the smallest scale that holds it. The total is the model's own when it is
  // larger than hub plus the five lanes shown: the rest is "other lanes".
  const spend = G.spend || {};
  const lanes = (spend.lanes || []).filter(l => l.usd > 0).sort((a, b) => b.usd - a.usd);
  const top = lanes.slice(0, 5).map((l, i) => [l.name, l.usd, SPEND_PALETTE[i]]);
  const hub = typeof spend.hub_usd === "number" ? spend.hub_usd : 0;
  const shown = hub + lanes.reduce((s, l) => s + l.usd, 0);
  const all = typeof spend.total_usd === "number" && spend.total_usd > shown ? spend.total_usd : shown;
  const rest = all - hub - lanes.slice(0, 5).reduce((s, l) => s + l.usd, 0);
  if (rest > 0.5) top.push(["other lanes", rest, SPEND_PALETTE[5]]);
  const none = !!spend.no_spend || !(all > 0);
  const spendMax = niceMax(Math.max(all, SPEND_SCALE));
  const spendLabel = none ? "Spent today: none yet"
    : "Spent today: " + dollars(all) + " in all, hub " + dollars(hub) + ", lanes " + dollars(all - hub)
      + (top.length ? ", top: " + top.slice(0, 3).map(t => t[0] + " " + dollars(t[1])).join(", ") : "");
  const spendSubWithInfo = (none ? "none yet today" : "of " + dollars(spendMax) + " on this dial") + " · Measures $ spent today across all lanes. Resets at midnight daily.";
  list.push(entry(gauge({label: "Spent today", key: "spent-today", wide: true, sub: spendSubWithInfo,
    dial: dial({label: spendLabel, value: none ? "—" : dollars(all), lit: !none, polarity: "low", percent: none ? null : 100 * all / spendMax,
                scale: ["$0", dollars(spendMax / 2), dollars(spendMax)]}),
    items: [["#e5e7eb", "hub", dollars(hub)]].concat(top.map(t => [t[2], t[0], dollars(t[1])])).filter(r => r[2] !== "$0")}), false));

  // Console key: lit and at zero when the last check passed, filled red to the end when it failed, dark when old or missing.
  const cons = G.console || null;
  const ok = !!(cons && cons.ok && !cons.stale);
  const word = cons ? (cons.status_word || "check") : "";
  // Two ages, two checks: the worker key's daily probe, and the spend check on the Admin key (its own checked_at).
  const consAge = cons && cons.as_of ? "worker key checked " + ageText(cons.as_of) : "";
  const spendAge = cons && cons.spend_checked_at ? "spend checked " + ageText(cons.spend_checked_at) : "";
  const consState = !cons ? "no reading" : cons.stale ? "stale, " + word : ok ? "ok" : "failed, " + word;
  const consLit = !!(cons && !cons.stale);
  const consSub = !cons ? "no reading" : (cons.text ? cons.text + " · " : "") + consAge + (cons.stale ? " · STALE" : "") + (spendAge ? " · " + spendAge : "");
  const consSubWithInfo = consSub + " · Measures console API key health. Checked periodically.";
  list.push(entry(gauge({label: "Console key", key: "console-key", sub: consSubWithInfo, warn: !ok, tip: cons && cons.tip,
    dial: dial({label: "Console key: " + consState + (consAge ? ", " + consAge : ""),
                value: !consLit ? "—" : ok ? "OK" : word.toUpperCase().slice(0, 6), small: consLit && !ok, lit: consLit, stale: !!cons, polarity: "low",
                percent: !consLit ? null : ok ? 0 : 100, color: BAD})}), !ok));

  for (const e of engineGauges(G.engines)) list.push(e);
  const nextJobs = model.intake && Array.isArray(model.intake.next_jobs) ? model.intake.next_jobs : [];
  for (const e of loadGauges(working, needs, nextJobs, apart)) list.push(e);
  return arranged(list);
}

// Who gets the work: one brass dial per engine or Claude model, the needle at its share of the lanes delegated in the last
// 7 days. A free engine with no lane in the window reads "engine up, no lanes in N days"; one the engine-blocks file says is out
// reads "out until"; neither is shown as a percent of an invented limit. Counts come from lane rows, so the dial says "lanes".
// The free engines are "push high" (use the free allowance), the Claude models "keep low" (they draw on the weekly budget).
function clockText(t) {
  return new Date(t * 1000).toLocaleString("en-US", {weekday: "short", hour: "numeric", minute: "2-digit", timeZone: "America/New_York"});
}
function engineGauges(engines) {
  if (!engines || !Array.isArray(engines.rows)) return [];
  const days = engines.window_days || 7;
  const out = [];
  for (const row of engines.rows) {
    const out_ = row.state === "out", up = row.state === "up" || row.state === "ignored";
    const lit = row.state === "used";
    const pct = typeof row.share === "number" ? row.share : 0;
    const resets = typeof row.resets_at === "number" ? "resets " + clockText(row.resets_at) : "";
    const sub = out_ ? "out until " + clockText(row.out_until)
      : up ? "engine up, no lanes in " + days + " days" + (resets ? " · " + resets : "")
      : row.lanes + (row.lanes === 1 ? " lane" : " lanes") + " in " + days + " days" + (row.working ? " · " + row.working + " busy on the last reading" : "")
        + (row.free && resets ? " · " + resets : "");
    const words = row.label + ": " + (out_ ? "out of allowance until " + clockText(row.out_until)
      : up ? "engine up, no lanes in " + days + " days"
      : whole(pct) + " percent of delegated lanes, " + row.lanes + " in " + days + " days");
    // A rolling window (the lanes of the last N days), so the Claude share never resets; a free engine's own allowance has its own clock.
    const resetInfo = " · Measures share of lanes delegated in the last " + days + " days. "
      + (row.free ? "Resets on the vendor's own clock." : "A rolling " + days + "-day window, it does not reset.");
    const subWithInfo = sub + resetInfo;
    const card = gauge({label: row.label, key: "engine-" + row.key, sub: subWithInfo, warn: out_,
      dial: dial({label: words, value: out_ ? "OUT" : up ? "UP" : whole(pct) + "%", small: out_ || up, lit, polarity: row.free ? "high" : "low",
                  percent: lit ? pct : null, scale: ["0", "50", "100"]})});
    card.dataset.low = row.free ? "0" : "1";
    out.push(entry(card, row.free && (out_ || up)));
  }
  return out;
}

// Working now against a target of WORKING_TARGET (under it is room to start more: push high), needs-you against NEEDS_TARGET
// (over it is too much on Jonathan: keep low).
function loadGauges(working, needs, nextJobs, apart) {
  const target = (label, n, goal, color, big, sub) => {
    const bar = el("div", "bar target");
    const fill = el("i");
    fill.style.width = Math.min(100, 100 * n / Math.max(goal, n, 1)) + "%";
    fill.style.background = color;
    const mark = el("b", "mark");
    mark.style.left = Math.min(100, 100 * goal / Math.max(goal, n, 1)) + "%";
    bar.append(fill, mark);
    return gauge({label, bar, big, sub});
  };
  const wColor = working >= WORKING_TARGET ? COLORS.done : COLORS.working;
  const nColor = needs > NEEDS_TARGET ? COLORS.blocked : needs === NEEDS_TARGET ? COLORS.ready : COLORS.done;
  const jobs = (Array.isArray(nextJobs) ? nextJobs : []).filter(x => typeof x === "string" && x.trim());
  const workSub = (working >= WORKING_TARGET ? "at the target"
    : (WORKING_TARGET - working) + " more could run" + (jobs.length ? ": " + jobs.join("; ") : ""))
    + " · Measures lanes currently working. Target is " + WORKING_TARGET + ". Not a quota.";
  const needsSub = (needs > NEEDS_TARGET ? (needs - NEEDS_TARGET) + " over the limit" : "each with its question") + (apart ? " · apart from it: " + apart : "")
    + " · Measures questions for Jonathan that have no answer yet. Target is " + NEEDS_TARGET + ". Not a quota.";
  const w = target("Working now", working, WORKING_TARGET, wColor, working + " of " + WORKING_TARGET,
    workSub);
  w.dataset.low = "0";
  const n = target("Needs you", needs, NEEDS_TARGET, nColor, needs + " of " + NEEDS_TARGET,
    needsSub);
  return [entry(w, working < WORKING_TARGET), entry(n, needs >= NEEDS_TARGET)];
}

// ---- intake: the factory's input (waiting work as job tickets, apart from the dials) ----
// lane_board_intake.py sorts the tickets (flag, then date, then age) and counts the openings; this only draws them.
const FLAG_ORDER = ["P0", "P1", "P2", "P3", "P4"];
const FLAG_SHOWN = 5;             // tickets drawn per flag column until its "show all" is pressed
const expandedFlags = new Set();

function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }

function ticketNode(t) {
  const a = el("article", "ticket f-" + t.flag + (t.ready ? "" : " waits"));
  a.dataset.key = "t:" + t.id;
  const top = el("div", "t-top");
  top.append(el("b", "flag", t.flag), el("span", "t-ref", t.ref || ""));
  const link = t.url ? safeLink(t.url) : null;
  const title = link ? el("a", "t-title") : el("span", "t-title");
  title.textContent = cut(t.title, 90);
  if (link) { title.href = link.href; title.target = "_blank"; title.rel = "noopener noreferrer"; }
  // dated work says its full due time and who has it; anything else keeps the day count
  const dueBit = t.due_text ? t.due_text + (t.due_rel ? " · " + t.due_rel : "")
    : typeof t.due_in === "number" ? (t.due_in < 0 ? (-t.due_in) + " d late" : t.due_in === 0 ? "due today" : "due in " + t.due_in + " d") : null;
  const bits = [t.held ? "held: " + (t.held_why || "waiting on " + (t.waiting_on || "someone")) : t.ready ? "ready to start" : "waiting on " + (t.waiting_on || "someone"), dueBit,
                t.owner ? "owner " + t.owner : null,
                typeof t.age_days === "number" ? "waiting " + t.age_days + " d" : null].filter(Boolean);
  const meta = el("div", "t-meta", bits.join(" · "));
  a.append(top, title, meta);
  setTip(a, t.tip || [t.title, bits.join(" · ")].join("\n"));
  return a;
}

function sourceNode(s, model) {
  const nowS = Date.now() / 1000;
  const aged = typeof s.as_of === "number" && (nowS < s.as_of || nowS - s.as_of > (s.age_limit_s || 3 * 3600));
  const read = typeof s.as_of === "number" ? "read " + ageText(s.as_of) : "no reading";
  const link = s.url ? safeLink(s.url) : null;
  const box = el(link ? "a" : "div", "source" + (aged || typeof s.count !== "number" ? " stale" : ""));
  box.dataset.key = "s:" + s.key;
  if (link) { box.href = link.href; box.target = "_blank"; box.rel = "noopener noreferrer"; } else box.setAttribute("role", "img");
  let words = s.name + ": " + (typeof s.count === "number" ? s.count + " " + s.what : "no reading") + (aged ? ", stale" : "") + ", " + read;
  let detail = s.what + " · " + read + (aged ? " · STALE" : "");
  if (s.key === "deck") {
    // the Deck's own states, as the old Deck dial's key said them
    const bucket = c => /progress|active|process/i.test(c.stack || "") ? 0 : /next|pending/i.test(c.stack || "") ? 1 : /complet/i.test(c.stack || "") ? 3 : 2;
    const counts = [0, 0, 0, 0];
    for (const c of model.cards || []) counts[bucket(c)]++;
    const names = ["in progress", "next", "backlog", "in the Completed column now"];
    const states = names.map((n, i) => counts[i] ? counts[i] + " " + n : null).filter(Boolean).join(", ");
    if (states) { words += ", " + states; detail += " · " + states; }
  }
  // the pool's own movement: closed, opened and net over the week (the Done tile counts lanes, a different pool)
  const f = s.flow && typeof s.flow.closed === "number" && typeof s.flow.opened === "number" ? s.flow : null;
  const net = f ? f.opened - f.closed : 0;
  const flowText = f ? (f.exact ? "week" : "last " + f.days + " d") + ": " + f.closed + " closed, " + f.opened + " opened, net " + (net > 0 ? "+" + net : net < 0 ? "−" + (-net) : "0")
    : typeof s.closed_week === "number" ? "week: " + s.closed_week + " closed" : "";
  if (flowText) words += ", " + flowText;
  // the tile counts every open item at the source; the In list leaves some out, and the tile says which and why
  if (typeof s.in_list === "number" && typeof s.count === "number" && s.in_list !== s.count) {
    const out = s.count - s.in_list;
    const why = s.in_list + " of these are in the In list; " + out + " left out: " + (s.left_out_why || "not lane work");
    words += ", " + why; detail += " · " + why;
  }
  box.setAttribute("aria-label", words);
  const fl = el("span", "fl" + (net > 0 ? " grows" : ""), flowText || "week: no reading");
  box.append(el("b", "n", typeof s.count === "number" ? String(s.count) : "—"), el("span", "nm", s.name), el("span", "dt", detail), fl);
  setTip(box, s.tip || [s.name, words].join("\n"));
  return box;
}

function intakeNodes(intake, model) {
  const counts = intake.counts || {};
  const readyNon = (counts.P4 || {}).ready || 0;
  const slots = intake.slots, working = intake.working, readyClient = intake.ready_client || 0;
  const open = intake.opening || 0;
  const readyJobs = readyClient + readyNon;
  const lead = open > 0
    ? plural(open, "opening", "openings") + (readyJobs ? ": " + plural(readyJobs, "ready job is", "ready jobs are") + " waiting to fill " + (open === 1 ? "it" : "them") : "")
    : working > slots
      ? "No opening: " + working + " windows were busy on the last reading, " + (working - slots) + " more than the " + slots + " slots"
      : "No opening: all " + slots + " lane slots are in use";
  // ready jobs wait for a slot; they never use one up, so they are not part of the subtraction
  const sub = slots + " slots − " + working + " busy windows = " + open + " open" + (working > slots ? " (" + (working - slots) + " over)" : "") + "; " + plural(readyJobs, "ready job", "ready jobs") + " waiting (" + readyClient + " client, " + readyNon + " non-client)";
  const sources = (intake.sources || []).map(s => sourceNode(s, model));
  const columns = FLAG_ORDER.map(flag => {
    const mine = (intake.tickets || []).filter(t => t.flag === flag);
    const c = counts[flag] || {all: 0, ready: 0};
    const col = el("section", "fcol f-" + flag);
    col.dataset.key = "f:" + flag;
    col.setAttribute("aria-label", flag + ": " + plural(c.all, "ticket", "tickets") + ", " + c.ready + " ready");
    const head = el("h3");
    head.append(el("b", "flag", flag), el("span", "n", String(c.all)), el("span", "w", (intake.flags || {})[flag] || ""));
    const sums = el("p", "fsum", c.all ? c.ready + " ready" + (c.held ? " · " + c.held + " held by a lane or a window" : "") + " · " + (c.all - c.ready - (c.held || 0)) + " waiting on a person" : "none waiting");
    const open_ = expandedFlags.has(flag);
    const shown = open_ ? mine : mine.slice(0, FLAG_SHOWN);
    col.append(head, sums, ...shown.map(ticketNode));
    const hidden = Math.max(0, c.all - shown.length);
    if (hidden > 0 || (open_ && mine.length > FLAG_SHOWN)) {
      const more = el("button", "more", open_ ? "show fewer" : "show " + (mine.length > shown.length ? "all " + mine.length : "the rest") + (c.all > mine.length ? " (" + (c.all - mine.length) + " more not listed)" : ""));
      more.type = "button";
      more.dataset.key = "m:" + flag;
      more.addEventListener("click", () => { if (expandedFlags.has(flag)) expandedFlags.delete(flag); else expandedFlags.add(flag); if (lastModel) renderIntake(lastModel); });
      col.append(more);
    }
    return col;
  });
  return {lead, sub, open, sources, columns};
}

// The In total, tallied: the flags added up, where the tickets come from, what finished and how the total moved (lane_board_intake.build_movement).
function partsText(group) {
  const bits = (group.parts || []).map(p => typeof p.n === "number" ? p.name + " " + p.n + " " + p.what : p.name + ": no reading");
  return group.total + (bits.length ? " (" + bits.join(", ") + ")" : "") + (group.partial ? " · some parts still learning or unread" : "");
}
function changeText(c) {
  if (!c || typeof c.delta !== "number") return "Total since midnight: no reading yet";
  const move = c.delta < 0 ? "down " + (-c.delta) : c.delta > 0 ? "up " + c.delta : "unchanged";
  // a board that has only just started counting has no midnight to compare with: say so, and say what it has seen since
  if (!c.midnight) return "Change since midnight: not known yet. The board began counting " + ageText(c.since) + " at " + c.from + (c.delta ? "; it is now " + c.to + " (" + move + ")" : "; no change so far");
  return "Total since midnight: " + c.from + " → " + c.to + ", " + move;
}
function renderTotal(intake) {
  const box = document.getElementById("total");
  const m = intake && intake.movement;
  if (!m || typeof m.total !== "number") { box.hidden = true; return; }
  box.hidden = false;
  const part = cls => box.querySelector("." + cls) || box.appendChild(el("span", cls));
  const flags = FLAG_ORDER.map(f => ((m.by_flag || {})[f] || 0) + " " + f).join(" + ");
  const srcs = (m.by_source || []).map(s => s.n + " " + s.name + " " + s.what).join(" + ");
  const closed = m.closed || {};
  const today = "Finished today: " + partsText(closed.today || {total: 0, parts: []});
  const week = "Finished in the last " + (closed.week_days || 7) + " days: " + partsText(closed.week || {total: 0, parts: []});
  const change = changeText(m.change);
  const n = box.querySelector(".tot-n") || box.appendChild(el("b", "tot-n"));
  setText(n, String(m.total));
  setText(part("tot-what"), "items waiting in In, every flag added up");
  setText(part("tot-sum"), flags + " = " + m.total);
  setText(part("tot-src"), srcs + " = " + m.total);
  setText(part("tot-today"), today);
  setText(part("tot-week"), week);
  const ch = part("tot-change");
  setText(ch, change);
  ch.className = "tot-change" + (m.change && m.change.delta < 0 ? " down" : m.change && m.change.delta > 0 ? " up" : "");
  box.setAttribute("aria-label", [m.total + " items waiting in In", flags, today, week, change].join(". "));
}

function renderIntake(model) {
  const intake = model.intake;
  const wrap = document.getElementById("intake");
  if (!intake || typeof intake !== "object") { wrap.hidden = true; return; }
  wrap.hidden = false;
  renderTotal(intake);
  const n = intakeNodes(intake, model);
  const box = document.getElementById("opening");
  box.className = "opening" + (n.open > 0 ? " free" : "");
  box.dataset.open = String(n.open);
  const lead = box.querySelector(".lead") || box.appendChild(el("b", "lead"));
  const sub = box.querySelector(".sub") || box.appendChild(el("span", "sub"));
  setText(lead, n.lead);
  setText(sub, n.sub);
  reconcile(document.getElementById("sources"), n.sources);
  reconcile(document.getElementById("flags"), n.columns);
}

// ---- the overview strip and the detail sections ----
// ---- Out: finished jobs, not finished lanes ----
// Jonathan, 12 Dec 2026: "how do I know what we're getting done? ... the output stacking up finished jobs?"
function countWords(n) { return n === null || n === undefined ? "no reading" : String(n); }

function outItem(kind, item) {
  const li = keyed(el("li", item.today ? "out-item is-today" : "out-item"), kind.key + ":" + item.ref);
  const link = item.url ? safeLink(item.url) : null;
  const words = (item.ref ? item.ref + " " : "") + (item.title || "");
  if (link) {
    const a = el("a", null, words);
    a.href = link.href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    li.append(a);
  } else {
    li.append(el("span", null, words));
  }
  li.append(el("span", "out-age", " " + ageText(item.at)));
  return li;
}

function outKind(kind) {
  const sec = keyed(el("section", "out-kind k-" + kind.key), kind.key);
  const read = kind.week !== null && kind.week !== undefined;
  sec.setAttribute("aria-label", kind.label + ": " + countWords(kind.today) + " today, " + countWords(kind.week) + " in " + 7 + " days");
  const head = el("h4", null, kind.label);
  head.append(el("span", "out-counts", read ? " " + kind.today + " today · " + kind.week + " in 7 days" : " no reading"));
  sec.append(head);
  if (read && kind.exact === false) sec.append(el("p", "note out-learning", "Counted from when the board began watching; the full 7 days fills in as it runs."));
  const ul = el("ul", "out-list");
  for (const item of kind.items || []) ul.append(outItem(kind, item));
  if (!read) ul.append(keyed(el("li", "out-item none", "The board could not read this source on its last try, so it shows no number rather than a zero."), "none"));
  else if (!(kind.items || []).length) ul.append(keyed(el("li", "out-item none", "none in the last 7 days"), "none"));
  sec.append(ul);
  if (kind.more > 0) sec.append(el("p", "note out-more", "+" + kind.more + " more in the count, older than the newest " + (kind.items || []).length + " listed"));
  return sec;
}

function outPile(pile) {
  const box = keyed(el("div", "out-pile"), "pile");
  const days = pile.days || 7;
  if (pile.opened === null || pile.opened === undefined || pile.closed === null || pile.closed === undefined) {
    box.append(el("b", null, "Opened against closed"), el("span", null, " no reading for the last " + days + " days"));
    box.setAttribute("aria-label", "Opened against closed, last " + days + " days: no reading");
    return box;
  }
  const net = pile.net;
  const verdict = net > 0 ? "the pile grew by " + net : net < 0 ? "the pile shrank by " + (-net) : "the pile held level";
  box.classList.add(net > 0 ? "grew" : net < 0 ? "shrank" : "level");
  box.append(el("b", null, "Last " + days + " days, issues"),
    el("span", "pile-line", pile.opened + " opened, " + pile.closed + " closed: " + verdict));
  if (pile.merged !== null && pile.merged !== undefined) box.append(el("span", "pile-line", pile.merged + " pull requests merged"));
  box.setAttribute("aria-label", "Opened against closed, last " + days + " days: " + pile.opened + " opened, " + pile.closed + " closed, " + verdict +
    (pile.merged !== null && pile.merged !== undefined ? ", " + pile.merged + " pull requests merged" : ""));
  return box;
}

function outBlock(out) {
  const wrap = keyed(el("div", "out"), "out");
  const head = el("h3", "out-head", "Finished jobs");
  head.append(el("span", "out-counts", " " + out.today_total + " today · " + out.week_total + " in 7 days" + (out.partial ? " (some kinds still learning or unread)" : "")));
  wrap.setAttribute("aria-label", "Finished jobs: " + out.today_total + " today, " + out.week_total + " in 7 days");
  wrap.append(head, outPile(out.pile || {}));
  const kinds = el("div", "out-kinds");
  for (const kind of out.kinds || []) kinds.append(outKind(kind));
  wrap.append(kinds);
  return wrap;
}

// The headline counts over time (lane_board.py trend_block, from history.tsv): "Blocked 7, yesterday 9, down 2", plus the older ones the count leaves out
// and the last HISTORY days as a line. `shown` is the number this page draws, so the change is against what the page itself says now.
function trendWords(label, shown, t, older) {
  if (!t || typeof t.yesterday !== "number") return "";
  const d = shown - t.yesterday;
  const move = d < 0 ? "down " + (-d) : d > 0 ? "up " + d : "unchanged";
  const when = t.exact ? "yesterday" : "first reading " + ageText(t.since);
  return label + " " + shown + ", " + when + " " + t.yesterday + ", " + move + (older ? " · plus " + older + " older" : "");
}
function trendFor(model, key, label, shown, older) {
  const t = model.trend && model.trend[key];
  if (!t) return null;
  return {text: trendWords(label, shown, t, older), delta: shown - t.yesterday, line: t.line};
}
function sparkline(values) {
  const W = 84, H = 22;
  const lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1;
  const pts = values.map((v, i) => (i * W / (values.length - 1)).toFixed(1) + "," + (H - 2 - (v - lo) * (H - 4) / span).toFixed(1)).join(" ");
  const svg = svgNode("svg", {class: "spark", viewBox: "0 0 " + W + " " + H, width: W, height: H, role: "img",
    "aria-label": "last " + values.length + " days, from " + values[0] + " to " + values[values.length - 1]},
    svgNode("polyline", {points: pts, fill: "none", stroke: "currentColor", "stroke-width": 1.6, "stroke-linejoin": "round"}));
  return svg;
}
function countCard(key, n, sub, alarm, trend) {
  const b = el("button", "count s-" + key);
  b.dataset.key = "c:" + key;
  b.type = "button";
  if (alarm) b.classList.add("alarm");
  b.append(el("b", null, String(n)), el("span", null, sub));
  if (trend && trend.text) {
    const row = el("span", "trend" + (trend.delta < 0 ? " down" : trend.delta > 0 ? " up" : ""), trend.text);
    if (Array.isArray(trend.line) && trend.line.length > 1 && trend.line.every(v => typeof v === "number")) row.append(sparkline(trend.line));
    b.append(row);
  }
  b.addEventListener("click", () => {
    const d = document.getElementById("d-" + (key === "ready" ? "blocked" : key));
    if (key === "ready" || key === "needs") { document.getElementById("needs-wrap").scrollIntoView({behavior: "smooth", block: "nearest"}); return; }
    d.open = true;
    d.scrollIntoView({behavior: "smooth", block: "nearest"});
  });
  return b;
}

document.getElementById("engine").addEventListener("click", () => openSection("blocked"));

function openSection(key) {
  const d = document.getElementById("d-" + key);
  if (!d) return;
  d.open = true;
  d.scrollIntoView({behavior: "smooth", block: "nearest"});
}

function section(key, n, hint) {
  setText(document.getElementById("n-" + key), String(n));
  setText(document.getElementById("h-" + key), hint);
  return document.getElementById("b-" + key);   // not cleared: the caller reconciles its keyed children into it
}

function keyed(node, key) { node.dataset.key = key; return node; }

// The three data files, as last read. A refresh whose three files are byte-identical draws nothing.
let lastRaw = null;
let lastModel = null;

function tickUpdated() {
  if (!lastModel) return;
  const checked = lastModel.checked_at || lastModel.built_at || 0;
  setText(document.getElementById("updated"), "updated " + ageText(checked));
  const stale = Date.now() / 1000 - checked > STALE_SECONDS;
  const banner = document.getElementById("stopped");
  if (stale) setText(banner, "The board data is more than " + STALE_SECONDS / 60 + " minutes old. The task that rebuilds it (\\AFA\\LaneBoard, every 5 minutes on " + (lastModel.machine || "the board's machine") + ") may have stopped.");
  banner.hidden = !stale;
}

function render(model) {
  lastModel = model;
  const scrollY = window.scrollY;
  setText(document.getElementById("machine"), model.machine || "");
  const by = {blocked: [], ready: [], working: [], done: [], parked: [], idle: []};
  const past = [];   // finished or dead headless runs: not reusable, so counted and listed, not drawn as tiles
  for (const row of model.lanes || []) {
    const [s, why] = classify(row);
    if (s === "past") {
      past.push([row, why]);
    } else if (s === "idle" && !reusable(row)) {
      past.push([row, why]);
    } else {
      by[s].push([row, why]);
    }
  }
  const newest = (a, b) => (b[0].report_time || 0) - (a[0].report_time || 0);
  for (const k of ["ready", "working", "done", "parked", "idle"]) by[k].sort(newest);
  past.sort(newest);
  by.blocked.sort((a, b) => newest(b, a));   // blocked: oldest first, the longest-waiting at the top

  const strip = document.getElementById("machines");
  const here = model.machine || ((model.machines || []).find(m => m && m.this) || {}).name;
  const ms = (model.machines || []).filter(m => m && typeof m.name === "string")
    .map(m => ({...m, pile: Object.fromEntries(["working", "blocked", "ready"].map(k => [k, by[k].filter(([r]) => (r.machine || here) === m.name).length]))}));
  strip.hidden = ms.length < 2;
  reconcile(strip, ms.map(machineChip));
  renderEngine(by.blocked.map(([r]) => r));
  const out = model.intake && model.intake.out && Array.isArray(model.intake.out.kinds) ? model.intake.out : null;
  const olderBlocked = by.idle.filter(([r, why]) => /blocked or failed more than/.test(why) && firstWord(r.report_line1) === "BLOCKED").length;
  const redRows = by.blocked.filter(([r]) => ageDays(r) > RED_DAYS);
  const oldest = redRows.length ? Math.floor(ageDays(redRows[0][0])) : 0;
  // who works at this moment by their own sessions, when the office says so: named beside the count, which stays as it is
  const placed = [].concat(...["blocked", "ready", "working", "done", "parked", "idle"].map(k => by[k].map(([r]) => ({name: r.name, state: k, line: r.report_line1}))), past.map(([r]) => ({name: r.name, state: "past", line: r.report_line1})));
  const readAt = model.checked_at || model.built_at;
  const desks = window.LaneAsks ? LaneAsks.desks(placed, readAt ? new Date(readAt * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"}) : "") : null;
  // needs him: a lane ready for him (it asked for him by name), or a blocked lane that is still alive and whose next action is his.
  // A blocked lane that has ended (a finished headless run, no window) cannot be picked up again, so it is a record for the hub:
  // it stays in the Blocked list, where the hub starts, and never sits here.
  const hisBlocked = by.blocked.filter(([r]) => reusable(r) && nextFor(r).who === "Jonathan").sort(newest);
  const wanted = [...by.ready.map(([row]) => [row, "ready"]), ...hisBlocked.map(([row]) => [row, "blocked"])];
  const handoffNeeds = Array.isArray(model.needs) ? model.needs : [];
  // One ask is one card: a hand-off item that names a lane already waiting on him rides on that lane's card (two items on one lane
  // share it); an item for any other lane keeps its own card with that lane's links; an item that names no lane stands alone.
  const wantedNames = new Set(wanted.map(([row]) => row.name));
  const laneByName = new Map((model.lanes || []).map(r => [r.name, r]));
  const onLane = new Map();
  const alone = [];
  for (const item of handoffNeeds) {
    if (item.lane && wantedNames.has(item.lane)) {
      if (!onLane.has(item.lane)) onLane.set(item.lane, []);
      onLane.get(item.lane).push(item);
    } else {
      alone.push(item);
    }
  }
  // what each of them asks, and the one number for what needs him: questions without an answer, by the rule the office counts by too
  const atWindows = window.LaneAsks ? LaneAsks.atWindows() : [];   // who waits for his OK in a window of their own needs him too
  const extras = window.LaneAsks ? LaneAsks.extras() : [];
  const questions = window.LaneAsks ? wanted.map(([row, state]) => onLane.has(row.name) ? onLane.get(row.name).flatMap(LaneAsks.ofItem) : LaneAsks.ofLane(row.name, nextData[row.name], row.report_line1, state === "blocked"))
    .concat(alone.map(LaneAsks.ofItem)).concat(atWindows.map(w => w.list)).concat(extras.map(x => x.list)) : null;
  const standing = questions ? LaneAsks.count(questions) : {needs: wanted.length + alone.length, said: 0, noask: 0};
  const apart = [standing.said ? standing.said + " answered" : "", standing.noask ? standing.noask + " without a question" : ""].filter(Boolean).join(", ");
  reconcile(document.getElementById("counts"), [
    countCard("needs", standing.needs, (standing.needs === 1 ? "needs you: a question without an answer" : "need you: questions without an answer") + (apart ? " · apart from that: " + apart : "")),
    countCard("blocked", by.blocked.length,
      redRows.length ? redRows.length + " blocked over " + RED_DAYS + " days, oldest " + oldest + " d" : "blocked, none over " + RED_DAYS + " days", redRows.length > 0,
      trendFor(model, "blocked", "Blocked", by.blocked.length, olderBlocked)),
    countCard("working", by.working.length, desks ? "working on this reading · " + desks.now + " at work now" : "working"),
    out ? countCard("done", out.week_total, "jobs finished in 7 days (" + out.today_total + " today) · " + by.done.length + " lanes done" + (out.partial ? " · some kinds still learning" : ""))
        : countCard("done", by.done.length, "lanes done, not tickets"),
    countCard("parked", by.parked.length, "parked, waiting for a date"),
    countCard("idle", by.idle.length, "idle, reusable"),
    countCard("past", past.length, "past runs, finished and gone"),
  ]);
  // Needs you now combines live lane hand-offs with the hub's ordered list.
  const needs = document.getElementById("needs");
  const needCards = wanted.map(([row, state]) => tile(row, state, onLane.get(row.name) || []))
    .concat(alone.map(item => handoffNeedNode(item, item.lane ? laneByName.get(item.lane) : null)))
    .concat(atWindows.map(w => { const row = laneByName.get(w.name), a = row && aboutFor(row); return windowNode(row ? {...w, what: LaneAsk.whatIs(w.name, a && a.for) || w.what || ""} : w.what ? w : {...w, what: undefined}); }))
    .concat(extras.map(extraNode));
  renderIntake(model);
  reconcile(document.getElementById("gauges"), gauges(model, by.working.length, standing.needs, apart));
  sweepNeedles();
  // one kind at a time, with the same kinds and counts as the office
  const kinds = questions ? LaneAsks.sort(needCards.map((card, i) => ({card, list: questions[i]}))) : null;
  const kindBox = document.getElementById("need-kinds");
  let everyOne = null;
  if (kindBox) {
    const wholeBtn = questions && LaneAsks.wholeButton(questions);
    everyOne = questions && LaneAsks.everything(questions);
    kindBox.hidden = !kinds || needCards.length < 2 && !everyOne;
    const said = questions && LaneAsks.justSaid(questions);
    reconcile(kindBox, kinds ? [...(wholeBtn ? [keyed(wholeBtn, "whole")] : []), ...(everyOne ? [keyed(el("p", "ask-note", "Keys: down and up go through the list, Y and N answer, W opens the box for your own words. Nothing goes out before you press Send."), "keys")] : [keyed(kinds.row, "kinds")]), ...(said && !everyOne ? [keyed(said, "said")] : [])] : []);
  }
  reconcile(needs, everyOne || (kinds ? kinds.cards : needCards));
  const sendBox = document.getElementById("need-send");
  if (sendBox) {
    const bar = questions && LaneAsks.sendBar(questions);
    sendBox.hidden = !bar;
    reconcile(sendBox, bar ? [keyed(bar, "send")] : []);
  }
  needs.classList.toggle("whole", !!everyOne);
  if (everyOne) LaneAsks.keepSpot(needs);
  const prompt = window.LaneAsks ? LaneAsks.next() : null, finished = window.LaneAsks ? LaneAsks.done() : null;
  const promptBox = document.getElementById("next-prompt");
  if (promptBox) {
    promptBox.hidden = !prompt && !finished;
    reconcile(promptBox, [...(finished ? [keyed(finished, "done")] : []), ...(prompt ? [keyed(prompt, "next")] : [])]);
  }
  const wrap = document.getElementById("needs-wrap");
  wrap.hidden = needCards.length === 0;

  // Blocked: a dependency list. Lanes are grouped by what blocks them; the group that would free the most lanes is first
  // (then the one with the oldest lane), so the first row is where to start. Oldest lane first inside a group.
  const bb = section("blocked", by.blocked.length, (questions ? "by what each waits on, yours first" : "start with the first group · each group says how many lanes it frees") + " · older than " + BLOCKED_DAYS + " days moves to Idle");
  const groups = new Map();
  for (const [row] of by.blocked) {
    const why = nextFor(row).blocker || BLOCKER_UNKNOWN;
    if (!groups.has(why)) groups.set(why, []);
    groups.get(why).push(row);
  }
  const oldestOf = rows => Math.max(...rows.map(ageDays));
  // client and co-op lanes first (Jonathan, 11 Dec 2026): a group that holds one goes to the top, and inside a group they lead
  const hasClient = rows => rows.some(isClient) ? 1 : 0;
  const ordered = [...groups.entries()].sort((a, b) => hasClient(b[1]) - hasClient(a[1]) || b[1].length - a[1].length || oldestOf(b[1]) - oldestOf(a[1]));
  const blockedGroups = [];
  if (questions) {
    // each lane in one group, by the rule the office uses too; the groups add up to the count
    const names = (model.lanes || []).map(r => r.name);
    const askOf = new Map();
    wanted.forEach(([row], i) => askOf.set(row.name, [questions[i], row.name]));
    alone.forEach((item, i) => { if (item.lane && !askOf.has(item.lane)) askOf.set(item.lane, [questions[wanted.length + i], "handoff:" + String(item.n)]); });
    const rows = by.blocked.map(([row]) => row).sort((a, b) => (isClient(b) ? 1 : 0) - (isClient(a) ? 1 : 0) || ageDays(b) - ageDays(a)).map(row => {
      const n = nextFor(row), q = askOf.get(row.name);
      return {row, on: LaneAsks.waitsOn({name: row.name, who: n.who, waits: n.next, blocker: n.blocker}, names, q && q[0])};
    });
    const purpose = row => { const a = aboutFor(row); return a ? a.for : ""; };
    const whats = new Map((model.lanes || []).map(r => [r.name, LaneAsk.whatIs(r.name, purpose(r))]));
    for (const g of LaneAsk.grouped(rows)) {
      const box = keyed(el("div", "group"), "g:" + g.key), h = el("h3"), grid = el("div", "grid");
      const head = {him: "Waits on you", person: "Waits on " + g.name, date: "Waits for a date", lane: "Waits on another lane", hub: "Waits on " + LaneAsks.HUB, unsaid: "Its report doesn't say what it waits on"}[g.key.split(" ")[0]];
      h.append(el("b", null, head), document.createTextNode(" · " + g.rows.length + (g.rows.length === 1 ? " lane" : " lanes") + " · oldest " + Math.floor(oldestOf(g.rows.map(x => x.row))) + " d"));
      for (const x of g.rows) {
        const card = tile(x.row, "blocked"), q = askOf.get(x.row.name), moves = el("div", "stuck");
        // in plain words first: what it is, why it is stuck, what it needs and from whom; its name and the rest stand below
        const s = LaneAsk.stuck({name: x.row.name, for: purpose(x.row), line: x.row.report_line1, blocker: nextFor(x.row).blocker}, x.on, whats, LaneAsks.HUB);
        const needs = el("div", "moves");
        moves.append(el("div", "what", s.what), el("div", "why", "Why it's stuck: " + s.why), needs);
        needs.append(el("span", null, "What it needs: "));
        if (g.key === "him" && q) {
          const to = el("button", "ask-in", s.needs);
          to.type = "button";
          to.addEventListener("click", () => {
            LaneAsks.show(q[0]);
            const at = Array.from(document.getElementById("needs").children).find(c => c.dataset.key === q[1]);
            if (at) at.scrollIntoView({behavior: "smooth", block: "nearest"});
          });
          needs.append(to);
        } else needs.append(document.createTextNode(s.needs));
        card.insertBefore(moves, card.firstChild);
        grid.append(card);
      }
      box.append(h, grid);
      blockedGroups.push(box);
    }
  } else
  ordered.forEach(([why, rows], i) => {
    rows.sort((a, b) => (isClient(b) ? 1 : 0) - (isClient(a) ? 1 : 0) || ageDays(b) - ageDays(a));
    const g = keyed(el("div", "group"), "g:" + why);
    const h = el("h3");
    if (i === 0) h.append(el("span", "start", "Start here"));
    h.append(el("b", null, why), document.createTextNode(" · fixing it frees " + rows.length + (rows.length === 1 ? " lane" : " lanes") + " · oldest " + Math.floor(oldestOf(rows)) + " d"));
    const grid = el("div", "grid");
    for (const row of rows) grid.append(tile(row, "blocked"));
    g.append(h, grid);
    blockedGroups.push(g);
  });
  // blocked or failed longer than the limit with no next action anywhere in the report: only Jonathan's word closes a lane
  const closeOut = by.idle.filter(([r, why]) => /blocked or failed more than/.test(why) && /^unknown/.test(nextFor(r).next));
  if (closeOut.length) {
    const g = keyed(el("div", "group"), "g:close-out candidates");
    const h = el("h3");
    h.append(el("b", null, "Close-out candidates"), document.createTextNode(" · " + closeOut.length + " blocked over " + BLOCKED_DAYS + " days, no next action in the report · each stays open until Jonathan says close it"));
    const chips = el("div", "chips");
    for (const [row, why] of closeOut) {
      const c = chipLane(row, why);
      const about = aboutFor(row);
      if (about && about.report) {
        const link = safeLink(about.report);
        if (link) { const a = el("a", null, " report"); a.href = link.href; a.target = "_blank"; a.rel = "noopener noreferrer"; c.append(a); }
      }
      chips.append(c);
    }
    g.append(h, chips);
    blockedGroups.push(g);
  }
  reconcile(bb, blockedGroups);

  const wb = section("working", by.working.length, "lanes with a live window or process");
  const wg = keyed(el("div", "grid"), "grid");
  for (const [row] of by.working) wg.append(tile(row, "working"));
  const atNow = [];
  if (desks) {
    const list = keyed(el("ul", "desks"), "desks-list");
    for (const m of desks.more) { const li = el("li"); li.append(el("b", null, m.name), document.createTextNode(": " + (m.doing ? m.doing.replace(/[.]$/, "") + ". " : "") + m.why)); list.append(li); }
    atNow.push(keyed(el("p", "note", desks.now + " lanes are at work now, " + desks.counted + " of them in this count. At work, and not in it:"), "desks"), list);
  }
  const slotCount = model.intake && model.intake.working;
  if (typeof slotCount === "number" && slotCount !== by.working.length) {
    atNow.push(keyed(el("p", "note", "The open slots count windows that were busy at the reading: " + slotCount + ". Working counts " + by.working.length + ": " + (by.working.length > slotCount
      ? "also a lane between two steps, when its report says WORKING." : "not a busy lane whose report puts it under Blocked or Ready.")), "slots-note"));
  }
  reconcile(wb, [...atNow, wg]);

  const parkB = section("parked", by.parked.length, "lanes whose report line 1 says PARKED · each shows the date it wakes");
  const pg = keyed(el("div", "grid"), "grid");
  for (const [row] of by.parked) pg.append(tile(row, "parked"));
  reconcile(parkB, [pg]);

  const recent = by.done.filter(([r]) => ageDays(r) <= DONE_SHOW_DAYS);
  const folded = by.done.length - recent.length;
  const laneHint = "lanes whose report line 1 says DONE or SUPERSEDED · finished in the last " + DONE_SHOW_DAYS * 24 + " hours shown · " + folded + " older folded into the count";
  const db = out
    ? section("done", out.week_total, "finished jobs in the last 7 days (" + out.today_total + " today): issues closed, pull requests merged, Deck cards completed, client mail sent, dated items done · the " + by.done.length + " done lanes are below")
    : section("done", by.done.length, laneHint);
  const dg = keyed(el("div", "grid"), "grid");
  for (const [row] of recent) dg.append(tile(row, "done"));
  const note = keyed(el("p", "note", folded + " done lanes older than " + DONE_SHOW_DAYS * 24 + " hours are counted, not shown. A done lane stays on the list until its folder leaves the lane index. Failed one-shot runs are in "), "note");
  const pastLink = el("a", null, "Past runs (" + past.length + ")");
  pastLink.href = "#past";
  pastLink.addEventListener("click", ev => { ev.preventDefault(); openSection("past"); });
  note.append(pastLink, document.createTextNode("."));
  if (out) {
    const lanesHead = keyed(el("h3", "out-head lanes-head", by.done.length + " lanes done (the lanes, not the jobs)"), "lanes-head");
    reconcile(db, [outBlock(out), lanesHead, dg, note]);
  } else {
    reconcile(db, [dg, note]);
  }

  const ib = section("idle", by.idle.length, "lanes with a live window that are not working, or ended or closed · one-shot runs are in Past runs");
  const chips = keyed(el("div", "chips"), "chips");
  for (const [row, why] of by.idle) chips.append(chipLane(row, why));
  reconcile(ib, [chips]);

  const pb = section("past", past.length, "one-shot runs (Copilot, OpenCode, Codex, Gemini, local) that exited, and runs that never wrote a report · they cannot be reused · hover a name for what happened");
  const pchips = keyed(el("div", "chips"), "chips");
  for (const [row, why] of past) pchips.append(chipLane(row, why, "past"));
  reconcile(pb, [pchips]);

  tickUpdated();
  if (window.scrollY !== scrollY) window.scrollTo(window.scrollX, scrollY);
}

// A read that gets no answer in FETCH_TIMEOUT_MS is given up, so one stuck connection can never freeze the page on old data.
async function getText(path) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(path + "?" + Date.now(), {cache: "no-store", signal: ctl.signal});
    if (!res.ok) throw new Error(path + " HTTP " + res.status);
    return await res.text();
  } catch (e) {
    throw ctl.signal.aborted ? new Error(path + " no answer in " + FETCH_TIMEOUT_MS / 1000 + " s") : e;
  } finally { clearTimeout(timer); }
}

// The page's own code: when board.js on the server is not the one this tab loaded (a new install), the tab reloads itself,
// so a tab left open for days never keeps drawing with old code.
window.boardReload = () => location.reload();   // a window property so the test can stand in for it
function reloadPage() { window.boardReload(); }
let codeStamp = null;
async function codeChanged() {
  try {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), FETCH_TIMEOUT_MS);
    const res = await fetch("board.js?v=" + Date.now(), {method: "HEAD", cache: "no-store", signal: ctl.signal});
    clearTimeout(timer);
    const stamp = res.ok ? (res.headers.get("etag") || "") + "|" + (res.headers.get("last-modified") || "") + "|" + (res.headers.get("content-length") || "") : null;
    if (!stamp || stamp === "||") return false;
    if (codeStamp === null) { codeStamp = stamp; return false; }
    return stamp !== codeStamp;
  } catch (e) { return false; }
}

let refreshing = false;
async function refresh() {
  if (refreshing) return;   // a slow read is never stacked under the next one
  refreshing = true;
  try { await refreshOnce(); } finally { refreshing = false; }
}

// Search: data/search.json holds every open item (a plain array, or {items: [...]}). Matching ignores case, spaces and dashes,
// so "raised paws", "RaisedPaws" and "raised-paws" find the same things. Results are links grouped by where the work comes from.
let searchItems = [];
const SEARCH_GROUP_MAX = 40;
const squash = (s) => String(s || "").toLowerCase().replace(/[\s-]+/g, "");
function parseSearch(text) {
  try {
    const data = JSON.parse(text);
    const list = Array.isArray(data) ? data : (data && Array.isArray(data.items) ? data.items : []);
    return list.filter(i => i && typeof i === "object").map(i => ({
      source: String(i.source || "Other"), title: String(i.title || ""), detail: String(i.detail || ""), url: String(i.url || ""), tip: String(i.tip || ""),
      hay: squash([i.source, i.title, i.detail].join(" ")),
    }));
  } catch (e) { return []; }
}
function renderSearch() {
  const box = document.getElementById("search");
  const out = document.getElementById("search-results");
  if (!box || !out) return;
  const q = squash(box.value);
  if (!q) { out.replaceChildren(); return; }
  const groups = new Map();
  for (const item of searchItems) {
    if (!item.hay.includes(q)) continue;
    if (!groups.has(item.source)) groups.set(item.source, []);
    groups.get(item.source).push(item);
  }
  if (!groups.size) { out.replaceChildren(el("p", "search-none", "Nothing waiting matches “" + box.value.trim() + "”. " + searchItems.length + " open items searched.")); return; }
  const nodes = [];
  for (const [source, list] of groups) {
    const g = el("div", "search-group");
    g.append(el("h3", null, source + " · " + list.length));
    for (const item of list.slice(0, SEARCH_GROUP_MAX)) {
      const link = item.url ? safeLink(item.url) : null;
      const row = el(link ? "a" : "div", "search-hit");
      if (link) { row.href = link.href; row.target = "_blank"; row.rel = "noopener noreferrer"; }
      row.append(el("span", "st", item.title));
      if (item.detail) row.append(el("span", "sd", item.detail));
      setTip(row, item.tip || [item.title, item.detail].filter(Boolean).join("\n"));
      g.append(row);
    }
    if (list.length > SEARCH_GROUP_MAX) g.append(el("p", "search-more", (list.length - SEARCH_GROUP_MAX) + " more here; type more of the name to narrow it."));
    nodes.push(g);
  }
  out.replaceChildren(...nodes);
}
{
  const box = document.getElementById("search");
  if (box) box.addEventListener("input", renderSearch);
}

async function refreshOnce() {
  if (window.LaneAsks && lastModel) LaneAsks.load();   // answers pressed on the other board
  try {
    if (await codeChanged()) { reloadPage(); return; }
    let nextRaw = "", aboutRaw = "", searchRaw = "";
    try { nextRaw = await getText("data/next.json"); } catch (e) { nextRaw = ""; }
    try { aboutRaw = await getText("data/about.json"); } catch (e) { aboutRaw = ""; }
    try { searchRaw = await getText("data/search.json"); } catch (e) { searchRaw = ""; }
    const modelRaw = await getText("data/model.json");
    const raw = [modelRaw, nextRaw, aboutRaw, searchRaw].join("\u0000");
    // byte-identical to the last read: draw nothing, only let the "updated N min ago" line tick
    if (raw === lastRaw && lastModel) { tickUpdated(); return; }
    const parse = (text) => { try { return (JSON.parse(text).lanes) || {}; } catch (e) { return {}; } };
    nextData = parse(nextRaw);
    aboutData = parse(aboutRaw);
    searchItems = parseSearch(searchRaw);
    renderSearch();
    render(JSON.parse(modelRaw));
    lastRaw = raw;
  } catch (err) {
    document.getElementById("updated").textContent = "cannot read the board data (" + err.message + ")";
    const banner = document.getElementById("stopped");
    setText(banner, "This page could not read the board data (" + err.message + "). The board's web server may be down or the address may have moved; the page tries again every minute.");
    banner.hidden = false;
  }
}

// one section open at a time, also where the browser does not do it for details[name]
for (const d of document.querySelectorAll("#details details")) {
  d.addEventListener("toggle", () => {
    if (d.open) for (const o of document.querySelectorAll("#details details")) if (o !== d) o.open = false;
  });
}
// an address ending in #blocked, #working, #done, #idle or #past opens that section once the first read is drawn
if (window.LaneAsks) {
  LaneAsks.onChange(() => { if (lastModel) render(lastModel); });
  LaneAsks.load();
}
refresh().then(() => {
  const d = document.getElementById("d-" + location.hash.slice(1));
  if (d && d.tagName === "DETAILS") d.open = true;
});
setInterval(refresh, REFRESH_MS);
if (window.LaneAsks) setInterval(() => { if (!document.hidden) { if (LaneAsks.moving()) LaneAsks.load(); else LaneAsks.peek(); } }, 5000);
// A tab that was hidden, asleep or on a laptop that slept has throttled or frozen timers: read again the moment it is looked at.
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") refresh(); });
window.addEventListener("focus", refresh);
window.addEventListener("pageshow", refresh);
window.addEventListener("online", refresh);
