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

  let working = null;   // the lanes whose own sessions work at this moment, or null when the office does not say
  async function ask(path) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 15000);
    try {
      const res = await fetch(OFFICE + path, {cache: "no-store", signal: ctl.signal});
      return await res.json();
    } finally { clearTimeout(timer); }
  }
  async function load() {
    const was = JSON.stringify([view, working]);
    const [w, v] = await Promise.all([ask("/api/atwork").catch(() => null), ask("/api/answers").catch(() => null)]);
    working = w && Array.isArray(w.lanes) ? w.lanes.filter(n => typeof n === "string") : null;
    if (v) {
      token = v.token || "";
      delete v.token;
      view = v.on ? v : {on: false, why: v.why || "The office keeps no answers now."};
    } else view = {on: false, why: "The 3D office at " + OFFICE + " does not answer, and it keeps the answers."};
    if (JSON.stringify([view, working]) !== was) redraw();
  }

  const WORDS = {
    changed: "The question just changed, so nothing was saved. Read it again.", no_item: "This no longer waits, so nothing was saved.",
    picked_up: "The hub already picked this answer up, so it can no longer be changed here.", rate_limited: "Too many presses in one minute. Nothing was saved.",
    unreadable: "The answers file cannot be read, so nothing was saved.",
  };
  async function press(key, choice, twice) {
    const item = view && view.on && view.items[key];
    if (!item) return;
    trouble = null;
    sure = null;
    const send = () => fetch(OFFICE + "/api/answers", {method: "POST", cache: "no-store", headers: {"Content-Type": "application/json", "X-Office-Token": token},
      body: JSON.stringify({id: key, print: item.print, key: choice, sure: !!twice})});
    try {
      let res = await send();
      if (res.status === 403) { await load(); res = await send(); }   // the office was started again and has another token
      const v = await res.json();
      if (v.token) token = v.token;
      if (v.on) { const {token: _t, error: _e, ...rest} = v; view = rest; }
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
  function words(box, pieces, links) {
    const names = new Map(links.map(l => [l.url, l.label]));
    for (const p of pieces) {
      const a = p.t === "link" ? link(p.url, names.get(p.url) || LaneAsk.labelOf(p.url)) : null;
      if (a) box.append(a);
      else if (p.t === "code" && !p.words) box.append(node("code", null, p.code));
      else if (p.t === "file") box.append(node("code", null, p.path));
      else box.append(document.createTextNode(p.text));
    }
  }

  const STATE = {saved: "Saved. The hub has not picked it up yet.", "picked up": "The hub picked it up.", done: "Done.", "couldn't": "The hub couldn't do it."};
  function saidNode(key, saved) {
    const box = node("div", "ask-said " + (saved.state === "couldn't" ? "bad" : saved.state === "saved" ? "" : "ok"));
    const typed = saved.state === "saved" && saved.act === LaneAsk.TYPED;
    box.append(node("b", null, "Your answer: " + saved.answer),
      node("span", null, (typed ? "Saved, and it needs your typed yes." : STATE[saved.state]) + (saved.why ? " " + saved.why : "") + " Pressed " + new Date(saved.at).toLocaleString() + " on the " + (saved.board === "Lane board" ? "lane board" : "3D office") + "."));
    if (saved.state === "saved") box.append(button("ask-btn", "Take it back", () => press(key, null)));
    return box;
  }

  // what an item's passage says: words, points, and a before beside an after
  function passage(box, p) {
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
        words(line, LaneAsk.cut(b.text), []);
        box.append(line);
      }
    }
    box.append(node("cite", null, "From " + p.from + (p.cut ? ". It goes on there." : "")));
  }
  const OWN = {"report.md": "the lane's whole report", "prompt.md": "the lane's whole brief", "council.md": "the council's whole verdict"};
  /** Everything one question needs, in the office's order: what it is about, what changes, what was checked, what is recommended, what an answer does, where to look, and then the buttons. */
  function parts(key, ask, named) {
    const out = [], note = text => out.push(node("p", "ask-note", text));
    const asks = ask.kind === "yesno" || ask.kind === "choice";
    const part = (title, list, gap) => {
      if (!list.length && !gap) return;
      const box = node("div", "ask-part");
      box.append(node("h4", null, title));
      if (list.length) for (const p of list) passage(box, p);
      else box.append(node("p", gap === "No council on this one." ? null : "ask-gap", gap));
      out.push(box);
    };
    const none = what => asks ? "Nothing says " + what + "." : "";
    const b = ask.brief;
    if (ask.restParts.length && !ask.full && !ask.item) {
      const p = node("p", "ask-rest");
      p.append(node("b", null, "The item adds: "));
      words(p, ask.restParts, ask.links);
      out.push(p);
    }
    part("What it's about", b.about, none("what this is about"));
    part("What changes", b.changes, ask.kind === "choice" && ask.choices.every(c => c.does) ? "" : none("what changes"));
    part("What was checked", b.checked, none("what was checked"));
    part("Not checked", b.unchecked, "");
    part("What the hub recommends", b.pick, none("what the hub recommends"));
    part("What the council recommended", b.council, asks ? "No council on this one." : "");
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
    if (ask.missing.length) note("Missing: " + ask.missing.join("; ") + ". Without that there is nothing to say yes or no to.");
    else if (ask.kind === "yours") note("Only you can do this one: signing in, signing, accepting terms or typing a password. So it has no Yes button.");
    else if (ask.kind === "thin") note("These few words are all there is on it.");
    else if (ask.silent) note(ask.effectWords + ", and the item does not say exactly what. So there is no Yes button for it.");
    else if (ask.note) note(ask.note);
    else if (!ask.clear) note("It asks you nothing that can be found in its words, and it may not be yours to do at all.");
    const item = view && view.on ? view.items[key] : null, saved = item && item.saved, buttons = LaneAsk.buttons(ask);
    if (item && item.dropped) note("You answered \"" + item.dropped.answer + "\" before the question changed. That answer no longer counts, so it asks again.");
    if (saved) out.push(saidNode(key, saved));
    const closed = saved && (saved.state === "picked up" || saved.state === "done");
    const second = sure && item && sure.key === key && sure.print === item.print ? sure.button : null;
    if (second) {
      const box = node("div", "ask-sure"), row = node("div", "ask-press");
      row.append(button("ask-btn yes", "Save: " + second.label, () => press(key, second.key, true)), button("ask-btn", "Leave it", () => { sure = null; redraw(); }));
      box.append(node("b", null, second.answer + ": " + second.covers), node("p", null, LaneAsk.EFFECT_WORDS[second.effect].replace(/^A yes/, "This") + ". It is saved as \"" + LaneAsk.TYPED + "\": the hub still needs you to type it."), row);
      out.push(box);
    } else if (buttons.length && item && !closed) {
      if (buttons.some(x => x.effect !== "none")) out.push(node("p", "ask-typed", ask.effectWords + ": needs your typed yes"));
      const row = node("div", "ask-press");
      for (const x of buttons) {
        if (saved && saved.state === "saved" && saved.key === x.key) continue;
        const look = (x.key === "yes" && !ask.bare) || (x.key === "back" && (!ask.clear || ask.bare)) ? " yes" : x.key === "back" ? " back" : "";
        row.append(button("ask-btn" + look, (saved && saved.state === "saved" ? "Change to: " : "") + x.label, () => {
          if (x.effect === "none") { press(key, x.key); return; }
          sure = {key, button: x, print: view.items[key] && view.items[key].print};
          redraw();
        }));
      }
      out.push(row);
    } else if (buttons.length && view && !view.on) note("No buttons now. " + view.why);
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
    return all.map((text, n) => known("hand-off " + String(item.n) + (n ? " part " + (n + 1) : ""), () => LaneAsk.read({text, url: n ? undefined : item.url, card: item.card})));
  }
  const said = s => /^(unknown|does not say|none named|the report does not say)/i.test(line(s)) ? "" : line(s);
  /** `next`: what data/next.json says about the lane. The same order as the office: the next step, what blocks it, its report's line. */
  function ofLane(name, next, report, blocked) {
    const own = line(report).replace(/^[A-Z][A-Z -]*\s*[|:]\s*/, "");
    const waits = said(next && next.next) || (blocked ? said(next && next.blocker) || "the report does not say" : own || "your look at it");
    return LaneAsk.ofLane(waits, line(report)).map((text, n) => known(name + (n ? " part " + (n + 1) : ""), () => LaneAsk.read({text})));
  }
  /** Draws questions: the first one's step and words go into `first`, the rest is returned. */
  function draw(first, list) {
    const out = [];
    list.forEach(({key, ask, files: named}, n) => {
      const at = n ? node("div", first.className + " ask-more") : first;
      at.append(node("b", "ask-verb" + (ask.clear ? "" : " unclear"), (list.length > 1 ? (n + 1) + ". " : "") + ask.verb), document.createTextNode(" "));
      const q = node("span", "ask-q");
      words(q, LaneAsk.cut(ask.short), ask.links);
      at.append(q);
      if (n) out.push(at);
      out.push(...parts(key, ask, named));
    });
    return out;
  }
  const fill = (first, item) => draw(first, ofItem(item));

  // the kinds, as in the office: each with the number of cards it shows
  let kind = "";
  const stands = key => { const i = view && view.on && view.items[key]; return !!(i && i.saved && i.saved.state !== "couldn't"); };
  /** `cards`: [{card, list}], a card and its questions. Gives the row of kinds and the cards of the chosen one, what has a date or a person who waits first. */
  function sort(cards) {
    const all = cards.map(c => ({...c, kinds: LaneAsk.kindsOf(c.list.map(q => q.ask), c.list.map(q => stands(q.key))), soon: c.list.some(q => q.ask.urgent && !stands(q.key))}));
    const of = k => all.filter(c => c.kinds.includes(k));
    if (kind && !LaneAsk.KINDS.some(k => k.key === kind)) kind = "";
    const row = node("div", "ask-kinds");
    const pill = (k, name, n) => {
      const b = button("ask-btn ask-kind" + (k === kind ? " on" : ""), name + " " + n, () => { kind = k; redraw(); });
      b.setAttribute("aria-pressed", String(k === kind));
      row.append(b);
    };
    pill("", "All", all.length);
    for (const k of LaneAsk.KINDS) if (k.key === kind || of(k.key).length) pill(k.key, k.name, of(k.key).length);
    return {row, cards: (kind ? of(kind).sort((a, b) => b.soon - a.soon) : all).map(c => c.card)};
  }
  /** Every answer that was not picked up yet, as one block. */
  function next() {
    if (!view || !view.on || !view.next || !view.next.length) return null;
    const box = node("div", "ask-next");
    box.append(node("h3", null, "My next prompt: " + view.next.length + (view.next.length === 1 ? " answer" : " answers") + " not picked up yet"), copyBox("Paste this to the hub", view.prompt),
      node("p", "ask-note", "The hub counts only what you type. Where it needs your yes, type it yourself above the pasted block, in the same message."));
    return box;
  }
  /** Lanes that work now and are not in the board's Working count, each with the reason; null when there are none or nobody says. */
  function desks(lanes, when) {
    const d = working && LaneAsk.desks(working, lanes, when);
    return d && d.more.length ? d : null;
  }
  return {desks, fill, draw, ofItem, ofLane, sort, next, load, onChange: fn => { redraw = fn; }};
})();
window.LaneAsks = LaneAsks;
