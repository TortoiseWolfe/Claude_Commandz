"use strict";
// What can be done with an item that waits: open its links and files, copy what is there to copy, and answer it.
// ask.js reads the item's words; the office adds what the item's own file and its lane's papers say, so both boards show the same; the 3D office's local service keeps the answers (one file on this computer) and opens the files.
// When that service does not run, links and copy boxes still work, and the card says why it has no buttons.
// Words from the data go in as text, never as markup. Nothing here acts on an answer.
const LaneAsks = (() => {
  const OFFICE = "http://" + (location.hostname === "127.0.0.1" ? "127.0.0.1" : "localhost") + ":4327";
  let view = null, token = "", redraw = () => {};
  let sure = null;      // {key, button, print}: an answer that needs the second press
  let trouble = null;   // {key, words}
  let copied = "";
  let sent = null;      // {n, at, hub, to}: what he sent last from this page, and who gets it
  let whole = false;    // every open question on one page
  let spot = null;      // the key of the question he is at there
  const opened = new Set();   // the ones he opened there
  let last = null;      // the key of the question answered last, to name it above the list that it has left
  const HUB = "NX-01";
  const drafts = new Map();   // key -> his words, not saved yet
  const openWhole = new Set(); // the prompts whose full text he opened
  const ticked = new Map();   // key -> the places of the boxes he ticked
  const files = new Map();   // "item n" -> the file's answer

  const node = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const button = (cls, text, press) => { const b = node("button", cls, text); b.type = "button"; b.addEventListener("click", press); return b; };
  function link(url, text) {
    let u;
    try { u = new URL(url); } catch (e) { return null; }
    if (u.protocol !== "https:" && u.protocol !== "http:") return null;
    const a = node("a", null, text);
    a.href = u.href; a.target = "_blank"; a.rel = "noopener noreferrer"; a.title = u.href;
    return a;
  }

  let doing = {};       // what each of them is on, in the office's words
  let working = null;   // the lanes whose own sessions work at this moment, or null when the office does not say
  let asking = "";      // the sessions' own questions that stand open now, by the office's word
  let windows = [];     // [{name, since}]: who waits for his OK in a window of their own, by the office's word
  async function ask(path) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 15000);
    try {
      const res = await fetch(OFFICE + path, {cache: "no-store", signal: ctl.signal});
      return await res.json();
    } finally { clearTimeout(timer); }
  }
  async function load() {
    const was = JSON.stringify([view, working, windows, doing]);
    const [w, v] = await Promise.all([ask("/api/atwork").catch(() => null), ask("/api/answers").catch(() => null)]);
    readWork(w);
    if (v) {
      token = v.token || "";
      delete v.token;
      view = v.on ? v : {on: false, why: v.why || "The office keeps no answers now."};
    } else view = {on: false, why: "The 3D office at " + OFFICE + " does not answer, and it keeps the answers."};
    if (JSON.stringify([view, working, windows, doing]) !== was) redraw();
  }
  function readWork(w) {
    working = w && Array.isArray(w.lanes) ? w.lanes.filter(n => typeof n === "string") : null;
    asking = w && Array.isArray(w.asks) ? w.asks.join(" ") : "";
    doing = w && w.doing && typeof w.doing === "object" ? w.doing : {};
    // what is settled by itself within seconds never asked him
    windows = w && Array.isArray(w.windows) ? LaneAsk.windowsNow(w.windows.filter(x => x && typeof x.name === "string" && typeof x.since === "number"), Date.now()) : [];
  }
  /** Only who works and who waits, read often: a window that waits for him shows within seconds. Not asked while the office is not running. */
  async function peek() {
    if (!working) return;
    const was = JSON.stringify([working, windows]), had = asking;
    readWork(await ask("/api/atwork").catch(() => null));
    if (asking !== had) { await load(); redraw(); return; }   // a session stopped to ask, or goes on
    if (JSON.stringify([working, windows]) !== was) redraw();
  }
  const clock = iso => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? "" : d.toLocaleString([], {...(d.toDateString() === new Date().toDateString() ? {} : {month: "short", day: "numeric"}), hour: "numeric", minute: "2-digit"}); };
  const savedOf = key => view && view.on && view.items[key] && view.items[key].saved || null;
  const typedOpen = s => !!s && s.state === "saved" && !s.held && s.act === LaneAsk.TYPED;

  const WORDS = {
    changed: "The question just changed, so nothing was saved. Read it again.", no_item: "This no longer waits, so nothing was saved.",
    too_long: "That is longer than 4,000 letters, so nothing was saved. Your words are still in the box.",
    picked_up: "NX-01 already picked this answer up, so it can no longer be changed here.", rate_limited: "Too many presses in one minute. Nothing was saved.",
    unreadable: "The answers file cannot be read, so nothing was saved.",
  };
  async function post(body) {
    const send = () => fetch(OFFICE + "/api/answers", {method: "POST", cache: "no-store", headers: {"Content-Type": "application/json", "X-Office-Token": token}, body: JSON.stringify(body)});
    let res = await send();
    if (res.status === 403) { await load(); res = await send(); }   // the office was started again and has another token
    const v = await res.json();
    if (v.token) token = v.token;
    if (v.on) { const {token: _t, error: _e, ...rest} = v; view = rest; }
    return {res, v};
  }
  /** Everything he kept goes to the hub together. */
  async function sendAll() {
    const n = view && view.on && view.held || 0;
    if (!n) return;
    trouble = null;
    last = null;
    const mine = Object.values(view.items).map(i => i.saved).filter(s => s && s.held && s.state === "saved");
    try {
      const {res} = await post({send: true});
      if (res.ok) sent = {n, at: new Date().toISOString(), hub: mine.some(s => !s.to), to: [...new Set(mine.filter(s => s.to).map(s => s.to))]};
      else trouble = {key: "send", words: "Nothing was sent: the office did not take it. Your answers are still kept."};
    } catch (e) {
      trouble = {key: "send", words: "Nothing was sent: the office does not answer. Your answers are still kept."};
    }
    redraw();
  }
  async function press(key, choice, twice, more) {
    const item = view && view.on && view.items[key];
    if (!item) return;
    trouble = null;
    sure = null;
    try {
      // kept until he sends all of them; an office that does not know that takes it as sent
      const {res, v} = await post({id: key, print: item.print, key: choice, sure: !!twice, hold: true, ...(more || {})});
      if (res.ok) { drafts.delete(key); ticked.delete(key); last = choice === null ? null : key; }
      if (!res.ok) trouble = {key, words: WORDS[v.error] || "Nothing was saved: the office did not take the press."};
    } catch (e) {
      trouble = {key, words: "Nothing was saved: the office does not answer."};
    }
    redraw();
  }

  async function copy(text, pre) {
    try {
      await navigator.clipboard.writeText(text);
      copied = text;
      redraw();
      setTimeout(() => { copied = ""; redraw(); }, 2500);
    } catch (e) {
      const s = window.getSelection();
      if (s) s.selectAllChildren(pre);
    }
  }
  function copyBox(label, text) {
    const box = node("div", "ask-copy"), bar = node("div", "bar"), pre = node("pre", null, text);
    const b = button("ask-btn", copied === text ? "Copied" : "Copy", () => copy(text, pre));
    b.setAttribute("aria-label", "Copy: " + label);
    bar.append(node("span", null, label), b);
    box.append(bar, pre);
    return box;
  }

  async function openFile(key, n) {
    const id = key + " " + n;
    if (files.has(id)) { files.delete(id); redraw(); return; }
    files.set(id, {problem: "Opening it."});
    redraw();
    try {
      const res = await fetch(OFFICE + "/api/file?item=" + encodeURIComponent(key) + "&n=" + n, {cache: "no-store"});
      files.set(id, await res.json());
    } catch (e) {
      files.set(id, {problem: "The 3D office at " + OFFICE + " does not answer, and it opens the files."});
    }
    redraw();
  }

  // the item's own words, with its addresses as short links
  function words(box, pieces, links, open) {
    const names = new Map(links.map(l => [l.url, l.label]));
    for (const p of pieces) {
      const a = p.t === "link" ? link(p.url, p.label || names.get(p.url) || LaneAsk.labelOf(p.url)) : null;
      if (a) box.append(a);
      else if (p.t === "code" && !p.words) box.append(node("code", null, p.code));
      else if (p.t === "file" && open) { const b = button("ask-in", p.label || p.path.replace(/^.*\//, ""), () => open(p.path)); b.title = p.path; box.append(b); }
      else if (p.t === "file") box.append(node("code", null, p.label || p.path));
      else box.append(document.createTextNode(p.text));
    }
  }

  function saidNode(key, ask, from, saved) {
    const where = LaneAsk.whereIs(saved, HUB, clock);
    const box = node("div", "ask-said " + (saved.state === "couldn't" ? "bad" : where.late ? "typed" : saved.state === "saved" ? "" : "ok"));
    box.append(node("b", null, "Your answer: " + saved.answer));
    if (saved.words && saved.words !== saved.answer) box.append(node("span", "own", "With your words: " + saved.words));
    const line = node("span", null, (whole && saved.held ? "Not sent yet." : where.words) + " "), record = saved.link ? link(saved.link, "The record on the message board") : null;
    if (record) line.append(record);
    box.append(line);
    if (saved.state === "saved") box.append(button("ask-btn", "Take it back", () => press(key, null)));
    return box;
  }

  // what an item's passage says: words, points, and a before beside an after
  function passage(box, p, open) {
    const blocks = LaneAsk.blocks(p.text), turns = blocks.filter(b => b.t === "change");
    for (const b of blocks) {
      if (b.t === "change") {
        if (b !== turns[0]) continue;
        const t = node("table", "ask-turn"), head = node("tr");
        head.append(node("th", null, "What"), node("th", null, "Before"), node("th", null, "After"));
        t.append(head);
        for (const c of turns) {
          const r = node("tr");
          r.append(node("th", null, c.name + (c.more ? " (" + c.more + ")" : "")), node("td", null, c.before), node("td", null, c.after));
          t.append(r);
        }
        box.append(t);
      } else if (b.t === "row") box.append(node("p", null, b.cells.join(" · ")));
      else {
        const line = node("p", b.t === "li" ? "li" : null);
        if (b.n) line.setAttribute("data-n", b.n);
        words(line, LaneAsk.cut(b.text), [], open);
        box.append(line);
      }
    }
    if (p.from) box.append(node("cite", null, "From " + p.from + (p.cut ? ". It goes on there." : "")));
  }
  const OWN = {"report.md": "the lane's whole report", "prompt.md": "the lane's whole brief", "council.md": "the council's whole verdict"};
  /** Everything one question needs, in the office's order: what it is about, what changes, what was checked, what is recommended, what an answer does, where to look, and then the buttons. */
  function parts(key, ask, named, from, bare) {
    const out = [], note = text => out.push(node("p", "ask-note", text));
    const theWindow = box => { box.append(node("p", null, ask.where || "")); if (ask.open) box.append(copyBox("Opens its window. Paste it in a terminal", ask.open)); return box; };
    if (ask.kind === "window") {
      if (ask.wants) { const p = node("p", "ask-rest"); p.append(node("b", null, "What it wants to do: "), document.createTextNode(ask.wants)); out.push(p); }
      note(ask.note);
      out.push(theWindow(node("div", "ask-part")));
      return out;
    }
    if (ask.card) {
      // a session's own question: its choices as it wrote them, and what may not be pressed from here
      const all = ask.kind === "several" ? ask.groups.map(g => ({label: g.name, does: g.fact, effect: g.effect || "none"})) : ask.choices, heavy = all.filter(c => c.effect !== "none");
      note(ask.card.to + " stopped to ask you this. Your answer goes back to it.");
      if (ask.card.hidden) note("A command in this question is not shown here, because it can hold a password. Its window shows it.");
      if (ask.kind !== "several" && all.some(c => c.does)) {
        const dl = node("dl", "ask-facts");
        for (const c of all) if (c.does) dl.append(node("dt", null, c.label), node("dd", null, c.does));
        out.push(dl);
      }
      if (heavy.length) {
        const box = node("div", "ask-part");
        box.append(node("p", "ask-typed", "Only in its window: " + heavy.map(c => c.label).join(", ") + ". " + (heavy.length === 1 ? "That one sends, deletes, pays, changes access or goes live" : "Those send, delete, pay, change access or go live") + ", so a button here can't say it for you."));
        out.push(theWindow(box));
      }
      return bare ? out : out.concat(answering(key, ask, from));
    }
    if (ask.kind === "prompt") {
      for (const s of ask.shown || []) {
        const box = node("div", "ask-part");
        box.append(node("h4", null, s.title));
        if (s.list.length) for (const p of s.list) passage(box, p, () => {});
        else box.append(node("p", /^None/.test(s.gap || "") ? null : "ask-gap", s.gap || ""));
        out.push(box);
      }
      const whole = node("details", "ask-whole");
      if (openWhole.has(key)) whole.setAttribute("open", "");
      whole.addEventListener("toggle", () => { if (whole.open) openWhole.add(key); else openWhole.delete(key); });
      whole.append(node("summary", null, "The full text, exactly as " + HUB + " gets it"), node("pre", "ask-text", ask.whole || ""));
      out.push(whole);
      for (const l of ask.links) { const a = link(l.url, l.label); if (a) { const p = node("p", "ask-see"); p.append(a, document.createTextNode(": the same text, where it stands")); out.push(p); } }
      note(ask.note);
      return ask.asked && !bare ? out.concat(answering(key, ask, from)) : out;
    }
    const asks = ask.asked && (ask.kind === "yesno" || ask.kind === "choice"), which = ask.asked && ask.kind === "several";
    const open = path => { const n = named.indexOf(path); if (n >= 0) openFile(key, n); };
    const part = (title, list, gap) => {
      if (!list.length && !gap) return;
      const box = node("div", "ask-part");
      box.append(node("h4", null, title));
      if (list.length) for (const p of list) passage(box, p, open);
      else box.append(node("p", gap === "No council on this one." ? null : "ask-gap", gap));
      out.push(box);
    };
    const none = what => asks || which || !ask.asked ? "Nothing says " + what + "." : "";
    const b = ask.brief;
    if (ask.restParts.length && !ask.full && !ask.item) {
      const p = node("p", "ask-rest");
      p.append(node("b", null, "The item adds: "));
      words(p, ask.restParts, ask.links);
      out.push(p);
    }
    if (!ask.asked) part(ask.steps.length ? "What is written about it" : "What you would do", ask.steps, "Neither the item nor its lane's report says what you would do.");
    part("What it's about", b.about, none("what this is about"));
    part("What changes", b.changes, which || !ask.asked || ask.kind === "choice" && ask.choices.every(c => c.does) ? "" : none("what changes"));
    part("What was checked", b.checked, none("what was checked"));
    part("Not checked", b.unchecked, "");
    part("What " + HUB + " recommends", b.pick, which && ask.groups.length ? "" : none("what " + HUB + " recommends"));
    part("What the council recommended", b.council, asks || which ? "No council on this one." : "");
    if (which) part("To undo it", b.undo, "Nothing says how to undo it.");
    if (asks) {
      const box = node("div", "ask-part"), dl = node("dl", "ask-facts");
      const rows = ask.kind === "choice" ? ask.choices.map(c => [c.label, c.does || "Nothing says what this one does."])
        : [["Yes", ask.yes && !ask.yes.startsWith("Yes to: ") ? ask.yes : "Nothing says what a yes does."], ["No", ask.no || "Nothing says what a no does."]];
      for (const [k, v] of [...rows, ["To undo it", LaneAsk.flat(b.undo) || "Nothing says how to undo it."]]) dl.append(node("dt", null, k), node("dd", null, v));
      box.append(node("h4", null, "What your answer does"), dl);
      out.push(box);
    }
    for (const c of ask.copies) out.push(copyBox(c.label, c.text));
    for (const l of ask.links) {
      // a pull request or an issue is never the step: the hub settles those
      const m = /\/(pull|issues)\/(\d+)/.exec(l.url), a = link(l.url, m ? (m[1] === "pull" ? "The change, pull request " : "The issue ") + m[2] : l.label);
      const what = l.note || (m ? "nothing to do there" : "");
      if (a) { const p = node("p", "ask-see"); p.append(a); if (what) p.append(document.createTextNode(": " + what)); out.push(p); }
    }
    named.forEach((f, n) => {
      const id = key + " " + n, got = files.get(id);
      out.push(button("ask-btn ask-file", (got ? "Close " : "Open ") + (n >= ask.files.length && OWN[f] || f), () => openFile(key, n)));
      if (got) out.push(typeof got.text === "string" ? node("pre", "ask-text", got.text + (got.cut ? "\n\n(the rest is too long to show here)" : "")) : node("p", "ask-note", got.problem || "The office could not open it."));
    });
    return bare ? out : out.concat(answering(key, ask, from));
  }
  /** What is missing, the answer that stands, the box for his own words and the buttons. */
  function answering(key, ask, from, short) {
    const out = [], note = text => out.push(node("p", "ask-note", text));
    const item = view && view.on ? view.items[key] : null, saved = item && item.saved;
    const closed = saved && (saved.state === "picked up" || saved.state === "done"), again = !!saved && saved.state === "saved";
    if (closed || ask.kind === "prompt") { /* nothing is left to answer, or said already */ }
    else if (!ask.asked) note("Nothing here asks you anything, so it is not counted with what needs you. " + HUB + " has to say what it needs.");
    else if (ask.missing.length) note(LaneAsk.gap(ask, HUB));
    else if (ask.kind === "yours") note("Only you can do this step: signing in, signing, accepting terms or typing a password.");
    else if (ask.note) note(ask.note);
    if (item && item.dropped) note("You answered \"" + item.dropped.answer + "\" before the question changed. That answer no longer counts, so it asks again.");
    const on = ticked.get(key) || [], ticks = LaneAsk.ticks(ask, on);
    const buttons = (ticks ? [ticks] : []).concat(buttonsOf(ask)).filter(x => !again || x.key !== saved.key);
    if (!item) { if (view && !view.on) note("No buttons now. " + view.why); return out; }
    const second = sure && sure.key === key && sure.print === item.print ? sure.button : null;
    if (ticks && !closed && !second) {
      const list = node("ul", "ask-ticks");
      ask.groups.forEach((g, n) => {
        const li = node("li"), label = node("label"), box = node("input"), text = node("span");
        box.type = "checkbox";
        if (ask.card && g.effect !== "none") box.setAttribute("disabled", "");
        if (on.includes(n)) box.setAttribute("checked", "");
        box.addEventListener("change", () => { ticked.set(key, on.includes(n) ? on.filter(x => x !== n) : on.concat(n)); redraw(); });
        text.append(node("b", null, g.name), node("span", null, g.fact));
        if (!ask.card) text.append(node("span", null, "What you'd lose: " + (g.lose || "nothing says it")), node("span", null, HUB + " recommends: " + (g.pick || "nothing says it")));
        label.append(box, text);
        li.append(label);
        list.append(li);
      });
      out.push(list);
    }
    if (!saved && short && LaneAsk.needsTyped(buttons).length) out.push(node("p", "ask-typed", "A yes here also needs your typed yes, after you send."));
    else if (!saved && LaneAsk.needsTyped(buttons).length) out.push(node("p", "ask-typed", "A yes here also needs your typed yes. The press saves your answer and does nothing else. " + HUB + " then asks for it in its own window, where you type something short, like \"yes to 1\". What you write in the box is saved like a press and is not that yes."));
    if (saved) out.push(saidNode(key, ask, from, saved));
    const send = (x, twice) => press(key, x.key.startsWith("ticks") ? "ticks" : x.key, twice, {...(x.key.startsWith("ticks") ? {ticks: on} : {}), ...((drafts.get(key) || "").trim() ? {words: drafts.get(key)} : {})});
    const choose = x => { if (x.effect === "none" || x.act) send(x, false); else { sure = {key, button: x, print: item.print}; redraw(); } };
    if (second) {
      const box = node("div", "ask-sure"), row = node("div", "ask-press");
      row.append(button("ask-btn yes", second.key.startsWith("ticks") ? second.label : "Save: " + second.label, () => send(second, true)), button("ask-btn", "Leave it", () => { sure = null; redraw(); }));
      box.append(node("b", null, second.answer + ": " + second.covers), node("p", null, LaneAsk.EFFECT_WORDS[second.effect].replace(/^A yes/, "This") + ". It is saved, and nothing happens until you type your yes to " + HUB + "."), row);
      out.push(box);
    } else if (again) {
      const row = node("div", "ask-press");
      for (const x of buttons) row.append(button("ask-btn back", "Change to: " + x.label, () => choose(x)));
      out.push(row);
    } else if (!closed) {
      const own = node("label", "ask-own"), area = node("textarea"), row = node("div", "ask-press"), told = LaneAsk.toldIt(ask);
      area.rows = 2; area.maxLength = 4000; area.value = drafts.get(key) || "";
      area.setAttribute("placeholder", "By itself, or as a note to a button. No passwords here.");
      own.append(node("span", null, "Answer in your own words"), area);
      const fill = () => {
        const mine = LaneAsk.inWords(ask, drafts.get(key) || ""), list = [];
        for (const x of buttons) if (x.key !== "back") list.push(button("ask-btn" + (!mine && (x.key.startsWith("ticks") || x.key === "yes" && !ask.bare) ? " yes" : ""), x.label + (mine ? ", with my words" : ""), () => choose(x)));
        if (mine) list.push(button("ask-btn yes", mine.label, () => choose(mine)));
        for (const x of buttons) if (x.key === "back") list.push(button("ask-btn back", x.label, () => choose(x)));
        if (told) list.push(button("ask-btn back", told.label, () => choose(told)));
        row.replaceChildren(...list);
      };
      // only the row of buttons is drawn again, so that he can go on writing
      area.addEventListener("input", () => { if (area.value) drafts.set(key, area.value); else drafts.delete(key); fill(); });
      fill();
      out.push(own, row);
    }
    if (trouble && trouble.key === key) note(trouble.words);
    return out;
  }

  const line = s => typeof s === "string" ? s.replace(/\s+/g, " ").trim() : "";
  /** The questions of one hand-off item, or of a lane that has none, as {key, ask, files}: the office's reading when it has one. */
  const known = (key, read) => {
    const o = view && view.on && view.asks && view.asks[key];
    if (o) return {key, ask: o.ask, files: o.files};
    const ask = LaneAsk.judge(read());
    return {key, ask, files: view && view.on ? ask.files : []};
  };
  function ofItem(item) {
    const all = item.card === undefined ? LaneAsk.split(line(item.text)) : [item.text || ""];
    return all.map((text, n) => known("hand-off " + String(item.n) + (n ? " part " + (n + 1) : ""), () => LaneAsk.read({text: typeof text === "string" ? LaneAsk.numbered(text).text : text, url: n ? undefined : item.url, card: item.card}))).map(q => ({...q, from: "Hub hand-off #" + String(item.n)}));
  }
  const said = s => /^(unknown|does not say|none named|the report does not say)/i.test(line(s)) ? "" : line(s);
  /** `next`: what data/next.json says about the lane. The same order as the office: the next step, what blocks it, its report's line. */
  function ofLane(name, next, report, blocked) {
    const own = line(report).replace(/^[A-Z][A-Z -]*\s*[|:]\s*/, "");
    const waits = said(next && next.next) || (blocked ? said(next && next.blocker) || "the report does not say" : own || "your look at it");
    return LaneAsk.ofLane(waits, line(report)).map((text, n) => ({...known(name + (n ? " part " + (n + 1) : ""), () => LaneAsk.read({text, report: true})), from: name}));
  }
  /** The question's number: the same in the office and for the hub, until it is closed. */
  const numberOf = key => view && view.on && view.items[key] && view.items[key].no || 0;
  /** Draws questions: the first one goes into `first` as the card's headline, whole; the rest is returned. */
  function draw(first, list) {
    const out = [];
    list.forEach(({key, ask, files: named, from}, n) => {
      const at = n ? node("div", first.className + " ask-more") : first;
      const q = node("span", "ask-q" + (ask.asked ? "" : " unclear"));
      if (ask.asked && numberOf(key)) q.append(node("span", "ask-no", "No " + numberOf(key)), document.createTextNode(" "));
      if (list.length > 1) q.append(document.createTextNode((n + 1) + ". "));
      if (ask.asked || ask.kind === "prompt") words(q, LaneAsk.cut(ask.short), ask.links);
      else q.append(document.createTextNode(LaneAsk.unsaid(HUB)));
      at.append(q);
      if (n) out.push(at);
      out.push(...parts(key, ask, named, from));
    });
    return out;
  }
  const fill = (first, item) => draw(first, ofItem(item));
  const PROMPT = [{key: "yes", label: "Yes, give it to " + HUB, answer: "Yes", covers: "", effect: "none"}, {key: "no", label: "No", answer: "No", covers: "", effect: "none"}];
  const buttonsOf = ask => ask.kind === "prompt" ? (ask.asked ? PROMPT : []) : LaneAsk.buttons(ask, HUB);
  /** What the office has beside the lane board's own list: the prompts for the hub, which wait for his yes, and what sessions ask by themselves. */
  const extras = () => (view && view.on && view.extra || []).filter(x => view.asks && view.asks[x.key]).map(x => ({key: x.key, from: x.from, list: [{key: x.key, ask: view.asks[x.key].ask, files: [], from: x.from}]}));
  /** Whoever waits for his OK in a window of their own: one question each, without buttons. */
  const atWindows = () => windows.map(w => ({...w, list: [{key: "window " + w.name, ask: LaneAsk.atWindow(w), files: [], from: w.name}]}));

  // the kinds, as in the office: each with the number of cards it shows
  let kind = "";
  const stands = key => { const i = view && view.on && view.items[key]; return !!(i && i.saved && i.saved.state !== "couldn't"); };
  const standOf = list => LaneAsk.standOf(list.map(q => q.ask), list.map(q => stands(q.key)));
  /** How many of these ask him something that has no answer, are answered, and ask nothing: the office's own three numbers. */
  function count(lists) {
    const n = {needs: 0, said: 0, noask: 0};
    for (const list of lists) n[standOf(list)]++;
    return n;
  }
  /** `cards`: [{card, list}], a card and its questions. Gives the row of kinds and the cards of the chosen one: first what needs him, and there what has a date or a person who waits. */
  function sort(cards) {
    const all = cards.map(c => ({...c, stand: standOf(c.list), kinds: LaneAsk.kindsOf(c.list.map(q => q.ask), c.list.map(q => stands(q.key))), soon: c.list.some(q => q.ask.urgent && !stands(q.key)), typed: c.list.some(q => typedOpen(savedOf(q.key)))}));
    const of = k => all.filter(c => c.kinds.includes(k));
    if (kind && !LaneAsk.KINDS.some(k => k.key === kind)) kind = "";
    const row = node("div", "ask-kinds");
    const pill = (k, name, n) => {
      const b = button("ask-btn ask-kind" + (k === kind ? " on" : ""), name + " " + n, () => { kind = k; redraw(); });
      b.setAttribute("aria-pressed", String(k === kind));
      row.append(b);
    };
    const his = all.filter(c => c.stand === "needs");
    pill("", "Needs you", his.length);
    for (const k of LaneAsk.KINDS) if (k.key === kind || of(k.key).length) pill(k.key, k.name, of(k.key).length);
    const first = kind === "said" ? (a, b) => b.typed - a.typed : (a, b) => b.kinds.includes("session") - a.kinds.includes("session") || b.kinds.includes("window") - a.kinds.includes("window") || b.kinds.includes("prompt") - a.kinds.includes("prompt") || b.soon - a.soon;
    return {row, cards: (kind ? of(kind) : his).sort(first).map(c => c.card)};
  }
  /** What he just answered, above the list it has left, and how many are still open. */
  function justSaid(lists) {
    const q = last && lists.flat().find(x => x.key === last), saved = q && savedOf(q.key);
    if (!saved || saved.state !== "saved") return null;
    const left = count(lists).needs, box = node("div", "ask-said" + (typedOpen(saved) ? " typed" : ""));
    box.append(node("b", null, (saved.held ? "Kept: " : "Saved: ") + saved.answer), node("span", null, q.ask.short + " " + (saved.held ? "Not sent yet. " : typedOpen(saved) ? LaneAsk.TYPED_STATE + ": " + HUB + " asks for it in its own window. " : "") + "It is under Answered now. " + (left ? "Still open: " + left + "." : "That was the last one.")),
      button("ask-btn", "Take it back", () => press(q.key, null)));
    return box;
  }
  /** What one blocked lane waits on, by the rule the office uses too. `list`: its questions when it has any. */
  function waitsOn(lane, names, list) {
    const open = list && list.find(q => q.ask.asked && !stands(q.key));
    const need = list && list.length ? {stand: standOf(list), words: (open || list[0]).ask.short, typed: list.some(q => typedOpen(savedOf(q.key)))} : undefined;
    return LaneAsk.waitsOn(lane, names, need, HUB);
  }
  /** Shows the kind a card stands in, so that it can be scrolled to. */
  function show(list) {
    const stand = standOf(list);
    kind = stand === "needs" ? "" : stand;
    whole = false;
    redraw();
  }
  /** What he can answer here and did not send yet, by number, so that nothing moves while he goes down the list. */
  function toAnswer(lists) {
    const all = [...new Map(lists.flat().map(q => [q.key, q])).values()];
    return all.filter(q => { const s = savedOf(q.key); return q.ask.asked && q.ask.kind !== "window" && (!s || s.held || s.state === "couldn't"); })
      .sort((a, b) => !!b.ask.card - !!a.ask.card || (numberOf(a.key) || 9999) - (numberOf(b.key) || 9999));   // a session that stopped comes first
  }
  /** The one button under his answers, and after it the one line for what needs his typed yes. */
  function sendBar(lists) {
    if (!view || !view.on || !(view.held || view.typed || sent)) return null;
    const box = node("div", "ask-send"), open = toAnswer(lists).filter(q => !savedOf(q.key)).length;
    if (view.held) {
      const row = node("div", "ask-press");
      row.append(button("ask-btn yes", "Send all my answers (" + view.held + ")", sendAll), node("span", null, view.held + " kept, not sent yet. " + (open ? open + " still open: you can send without " + (open === 1 ? "it." : "them.") : "That is all of them.")));
      box.append(row);
    } else if (sent) box.append(node("span", null, sent.n + " sent, " + clock(sent.at) + "." + (sent.hub ? " " + HUB + " gets " + (sent.to.length ? "its own" : "them") + " in one go." : "") + (sent.to.length ? " " + sent.to.join(" and ") + (sent.to.length === 1 ? " gets its" : " get their") + " answer within seconds." : "")));
    if (trouble && trouble.key === "send") box.append(node("p", "ask-note", trouble.words));
    if (view.typed) box.append(copyBox("These still need your typed yes. Type this in " + HUB + "'s window", view.typed));
    return box;
  }
  /** The button that puts every open question on one page, or the one that goes back. Without the office there is nothing to answer. */
  function wholeButton(lists) {
    const n = view && view.on ? toAnswer(lists).length : 0;
    if (!n) whole = false;
    const turn = () => { whole = !whole; spot = null; redraw(); };
    return whole ? button("ask-btn", "Back to the cards", turn) : n > 1 ? button("ask-btn yes", "Answer them all: " + n + " questions on one page", turn) : null;
  }
  /** Every open question on one page: its headline, what it is about, what the hub recommends, and its buttons. Null while that page is closed. */
  function everything(lists) {
    if (!whole) return null;
    return toAnswer(lists).map(({key, ask, files: named, from}) => {
      const t = node("article", "tile s-need need-handoff ask-one"), head = node("div", "line"), q = node("span", "ask-q"), saved = savedOf(key), open = opened.has(key);
      t.dataset.key = "one:" + key;
      t.tabIndex = -1;
      if (saved) t.classList.add("held");
      if (numberOf(key)) q.append(node("span", "ask-no", "No " + numberOf(key)), document.createTextNode(" "));
      words(q, LaneAsk.cut(ask.short), ask.links);
      head.append(q);
      t.append(head);
      const about = ask.kind === "prompt" ? ask.shown && ask.shown[0] ? ask.shown[0].list : [] : ask.brief.about;
      if (about.length) t.append(node("p", "ask-two", LaneAsk.gist(about)));
      if (ask.brief && ask.brief.pick.length) { const p = node("p", "ask-rest"); p.append(node("b", null, HUB + " recommends: "), document.createTextNode(LaneAsk.flat(ask.brief.pick))); t.append(p); }
      if (ask.card) { t.append(...parts(key, ask, named, from, true), ...answering(key, ask, from, true)); t.addEventListener("focusin", () => { spot = key; }); return t; }
      if (!open) for (const c of ask.copies) t.append(copyBox(c.label, c.text));
      const more = button("ask-btn back", open ? "Less" : "Everything about it", () => { if (open) opened.delete(key); else opened.add(key); redraw(); });
      more.setAttribute("aria-expanded", String(open));
      t.append(more);
      if (open) { const box = node("div", "ask-inside"); box.append(...parts(key, ask, named, from, true)); t.append(box); }
      t.append(...answering(key, ask, from, true));
      t.addEventListener("focusin", () => { spot = key; });
      return t;
    });
  }
  /** Down and up go through that page, Y and N answer, W opens the box. `box` holds its cards. */
  function onKey(e, box) {
    if (!whole || e.ctrlKey || e.metaKey || e.altKey || /^(?:TEXTAREA|INPUT|SELECT)$/.test(e.target.tagName)) return;
    const all = [...box.children], at = all.findIndex(c => c.dataset.key === "one:" + spot), card = all[at], k = e.key.toLowerCase();
    const go = n => { const c = all[Math.max(0, Math.min(all.length - 1, n))]; if (!c) return; spot = c.dataset.key.slice(4); c.focus(); if (c.scrollIntoView) c.scrollIntoView({block: "nearest"}); };
    const hit = re => { const b = card && [...card.querySelectorAll(".ask-press button")].find(x => re.test(x.textContent)); if (b) b.dispatchEvent(new Event("click", {bubbles: true})); };
    if (k === "arrowdown" || k === "j") go(at + 1);
    else if (k === "arrowup" || k === "k") go(at - 1);
    else if (card && k === "y") hit(/^(?:Change to: )?Yes/);
    else if (card && k === "n") hit(/^(?:Change to: )?No(?:$|,)/);
    else if (card && k === "w") { const a = card.querySelector("textarea"); if (a) a.focus(); }
    else return;
    e.preventDefault();
  }
  /** A card that was drawn again gives the keys back to the question he was at. */
  function keepSpot(box) {
    if (!whole || !spot || document.activeElement && document.activeElement !== document.body) return;
    const c = [...box.children].find(x => x.dataset.key === "one:" + spot);
    if (c) c.focus({preventScroll: true});
  }
  /** What was done in the last day and is no longer asked. */
  function done() {
    if (!view || !view.on || !(view.closed || []).length) return null;
    const box = node("details", "ask-whole"), list = node("ul");
    for (const a of view.closed) {
      const li = node("li", null, a.question + " You said " + a.answer.replace(/[.]$/, "") + ". " + (a.missed ? "It didn't reach the session " : "Done ") + clock(a.at) + (a.why ? ": " + a.why : "") + " "), record = a.link ? link(a.link, "The record") : null;
      if (record) li.append(record);
      list.append(li);
    }
    box.append(node("summary", null, "Done in the last day: " + view.closed.length), list);
    return box;
  }
  // what the hub did with an answer shows within seconds; while nothing is on its way the minute is enough
  const moving = () => !!view && view.on && Object.values(view.items).some(i => i.saved && (i.saved.state === "saved" || i.saved.state === "picked up"));
  /** Every answer that was not picked up yet, as one block. */
  function next() {
    if (!view || !view.on || !view.next || !view.next.length) return null;
    const box = node("details", "ask-whole");
    box.append(node("summary", null, "If " + HUB + " isn't picking answers up: copy " + (view.next.length === 1 ? "the one" : "all " + view.next.length) + " by hand"), copyBox("My next prompt, for " + HUB, view.prompt));
    return box;
  }
  /** Lanes that work now and are not in the board's Working count, each with the reason; null when there are none or nobody says. */
  function desks(lanes, when) {
    const d = working && LaneAsk.desks(working, lanes, when);
    // what it is on, in the office's words
    if (d) d.more = d.more.map(m => typeof doing[m.name] === "string" && doing[m.name] ? {...m, doing: doing[m.name]} : m);
    return d && d.more.length ? d : null;
  }
  return {HUB, desks, extras, atWindows, peek, fill, draw, ofItem, ofLane, sort, count, justSaid, wholeButton, sendBar, everything, onKey, keepSpot, waitsOn, show, done, moving, next, load, onChange: fn => { redraw = fn; }};
})();
window.LaneAsks = LaneAsks;
