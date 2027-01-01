/*
 * LaneAsk: what one "waiting on you" item holds, found in its plain words.
 *
 * One copy of this file is used by every board that shows these items, so that they read an item the same way.
 * It has no dependencies, touches no page and sends nothing. As a script it sets window.LaneAsk.
 *
 *   LaneAsk.read({ text, url, card }) -> { question, parts, links, files, copies, kind, choices, effect, ... }
 *
 * `card` holds the optional fields a hub may write (see the format page). What is there is used; for the rest the plain
 * words are read, carefully: when something is not clear the item says so, and nothing is made up.
 */
(function () {
  'use strict';
  const str = (v, most) => (typeof v === 'string' ? v.replace(/\s+/g, ' ').trim().slice(0, most || 4000) : '');
  const list = (v) => (Array.isArray(v) ? v.slice(0, 20) : []);
  const cap = (s) => s.replace(/^./, (c) => c.toUpperCase());

  /* ---------------- links, files and code inside a line ---------------- */
  const URL_AT = /https?:\/\/[^\s<>"'`\u201c\u201d]+/gi;
  const FILE_AT = /(?:~\/|\.{0,2}\/)?(?:[A-Za-z0-9_@.-]+\/)*[A-Za-z0-9_@-][A-Za-z0-9_@.-]*\.(?:md|markdown|txt|csv|tsv|json|log|ya?ml)\b(?!\.?[A-Za-z0-9_/-])/g;
  const CLI = 'claude|git|gh|docker|npm|pnpm|npx|yarn|node|python3?|pip3?|uv|bash|sh|zsh|make|curl|ssh|scp|rsync|sudo|systemctl|journalctl|tmux|cd|ls|cat|open|wsl|powershell|ollama|supabase|wrangler|vercel|terraform|kubectl';
  const STOP = /^(?:to|and|then|in|on|for|from|so|when|or|first|again|there|here|it|its|which|if|after|before|once|at|the|a|an|as|with|by|is|was|will|that|this|yourself|yourselves|please|now|only|because|but|i|you|he|she|they|we)$/i;
  const AFTER = /(?:\b(?:run|runs|running|type|types|typing|paste|pastes|execute|enter|command|do|with|via|through|using|try|use)\b|[:>$])\s*$/i;

  /** Cuts what belongs to the sentence, not to the address. */
  function trimUrl(u) {
    for (;;) {
      const was = u;
      u = u.replace(/[.,;:!?*_]+$/, '');
      for (const [o, c] of [['(', ')'], ['[', ']'], ['{', '}']]) if (u.endsWith(c) && u.split(c).length > u.split(o).length) u = u.slice(0, -1);
      if (u === was) return u;
    }
  }
  function webUrl(u) {
    try {
      const p = new URL(u);
      return (p.protocol === 'https:' || p.protocol === 'http:') && !p.username && !p.password && p.hostname ? p.href : '';
    } catch (e) {
      return '';
    }
  }
  const short = (s, most) => (s.length > most ? s.slice(0, most - 1).replace(/[\s/._-]+$/, '') + '\u2026' : s);
  /** A name for an address that fits in a line. */
  function labelOf(url) {
    const p = new URL(url);
    const host = p.hostname.replace(/^www\./, '');
    const seg = p.pathname.split('/').filter(Boolean).map((s) => {
      try {
        return decodeURIComponent(s);
      } catch (e) {
        return s;
      }
    });
    if (host === 'github.com' && seg[1]) {
      const kind = { pull: 'pull request', issues: 'issue', discussions: 'discussion' }[seg[2]];
      if (kind && /^\d+$/.test(seg[3] || '')) return short(seg[1], 30) + ' ' + kind + ' ' + seg[3];
      if (seg[2] === 'blob' && seg[4]) return short(seg[seg.length - 1], 44);
      return short(seg[1], 40) + ' on GitHub';
    }
    if (host === 'mail.google.com') return /#drafts/.test(url) ? 'Gmail draft' : 'Gmail message';
    const at = host + (p.port ? ':' + p.port : '');
    let last = seg.length ? seg[seg.length - 1] : '';
    // "index.html" and "233" say nothing by themselves
    if (/^index\b/i.test(last)) last = seg[seg.length - 2] || '';
    else if (/^\d+$/.test(last) && seg.length > 1) last = seg[seg.length - 2] + ' ' + last;
    return last && last.length < 80 ? short(at, 32) + ', ' + short(last.replace(/[-_]+/g, ' ').replace(/\.html?$/, ''), 34) : short(at, 44);
  }
  const isCommand = (s) => /^[!/$]\s?[a-z]/i.test(s) || new RegExp('^(?:' + CLI + ')(?:\\s|$)', 'i').test(s);

  /** The line cut into pieces: words, links, files and things to copy. Joined again they are the line, letter for letter. */
  function cut(text) {
    const marks = [];
    const put = (from, to, piece) => {
      if (to > from && !marks.some((m) => from < m.to && to > m.from)) marks.push({ from, to, piece });
    };
    let m;
    const ticks = /(`{1,3})([^`]{1,2000})\1/g;
    while ((m = ticks.exec(text))) {
      const inner = m[2].trim();
      const url = /^https?:\/\/\S+$/i.test(inner) ? webUrl(inner) : '';
      const file = !url && new RegExp('^(?:' + FILE_AT.source + ')$').test(inner);
      put(m.index, m.index + m[0].length, url ? { t: 'link', text: m[0], url } : file ? { t: 'file', text: m[0], path: inner } : { t: 'code', text: m[0], code: inner, copy: isCommand(inner) || /\s/.test(inner) || m[1].length === 3 });
    }
    URL_AT.lastIndex = 0;
    while ((m = URL_AT.exec(text))) {
      const raw = trimUrl(m[0]);
      const url = webUrl(raw);
      if (url) put(m.index, m.index + raw.length, { t: 'link', text: raw, url });
      else put(m.index, m.index + raw.length, { t: 'text', text: raw });
    }
    // wording to send or paste, in quotes, when the words before it say so
    const said = /\b(?:paste|pasting|type|typing|say|saying|reply|replying|answer|send|write|copy|post|with|words?|wording|text|line|message|prompt)\b[^.?!"\u201c\u201d]{0,60}[:,]?\s*(["\u201c])([^"\u201c\u201d]{12,1500})["\u201d]/gi;
    while ((m = said.exec(text))) {
      const from = m.index + m[0].indexOf(m[1]);
      put(from, m.index + m[0].length, { t: 'code', text: text.slice(from, m.index + m[0].length), code: m[2].trim(), copy: true, words: true });
    }
    // "! word" is a command typed in a Claude Code window
    const bang = /(^|[\s(:])(!\s?[a-z][\w-]*(?:\s+(?:-{1,2}[\w-]+(?:=\S+)?|[~./]\S*|\d+))*)/g;
    while ((m = bang.exec(text))) {
      const code = m[2].replace(/[.,;:)]+$/, '');
      put(m.index + m[1].length, m.index + m[1].length + code.length, { t: 'code', text: code, code, copy: true });
    }
    // a bare command: only right after "run", "type" and the like, and only up to the sentence's next ordinary word
    const cli = new RegExp('\\b(?:' + CLI + ')\\b', 'g');
    while ((m = cli.exec(text))) {
      if (!AFTER.test(text.slice(Math.max(0, m.index - 24), m.index))) continue;
      const rest = text.slice(m.index).split(/(\s+)/);
      let code = rest[0];
      for (let i = 2; i < rest.length && code.length < 300; i += 2) {
        if (/[,;:]$|[.!?]$/.test(code) || STOP.test(rest[i].replace(/[.,;:!?)]+$/, ''))) break;
        code += rest[i - 1] + rest[i];
      }
      code = code.replace(/[.,;:!?)]+$/, '').trim();
      if (/\s/.test(code)) put(m.index, m.index + code.length, { t: 'code', text: code, code, copy: true });
    }
    FILE_AT.lastIndex = 0;
    while ((m = FILE_AT.exec(text))) if (!/[\w/~]/.test(text[m.index - 1] || '')) put(m.index, m.index + m[0].length, { t: 'file', text: m[0], path: m[0] });
    marks.sort((a, b) => a.from - b.from);
    const out = [];
    let at = 0;
    for (const k of marks) {
      if (k.from > at) out.push({ t: 'text', text: text.slice(at, k.from) });
      out.push(k.piece);
      at = k.to;
    }
    if (at < text.length) out.push({ t: 'text', text: text.slice(at) });
    return out;
  }

  /* ---------------- what a yes would do ---------------- */
  const EFFECTS = [
    ['pay', 'pay|pays|paying|paid|payment|buy|buys|buying|bought|purchase|purchases|order|orders|subscribe|renew|renews|renewal|upgrade the plan|top up|refund|spend|spends|invoice'],
    ['delete', 'delete|deletes|deleting|deleted|deletion|remove|removes|removing|erase|erases|wipe|wipes|purge|purges|drop the|overwrite|overwrites|force-push|force push|discard|discards|cancel|cancels|cancelling|close the account'],
    ['access', 'access|permission|permissions|invite|invites|inviting|grant|grants|revoke|revokes|password|passwords|passphrase|credential|credentials|api key|api keys|token|tokens|secret|secrets|sso|two-factor|2fa|admin rights|make it public|public repo|share|shares|sharing'],
    ['live', 'live|production|publish|publishes|publishing|published|deploy|deploys|deploying|deployment|release|releases|launch|launches|cutover|cut over|dns|unlist|make public'],
    ['send', 'send|sends|sending|email|emails|emailing|e-mail|mail|mails|reply|replies|replying|post|posts|posting|message|messages|text them|tweet|submit|submits|submitting|file it|forward|forwards|notify|notifies|announce|announces|contact|contacts|comment on'],
  ].map(([k, w]) => [k, new RegExp('\\b(?:' + w + ')\\b', 'i'), w]);
  const ALL = EFFECTS.map((e) => e[2]).join('|');
  const NOTHING = new RegExp("\\b(?:nothing|never|without|not|no|don't|doesn't|isn't|wasn't|won't|cannot|can't)\\s+(?:(?:is|was|gets|be|been|being|yet|any|goes|has been)\\s+){0,2}(?:" + ALL + ')\\b', 'gi');
  const ORDER = ['none', 'send', 'live', 'access', 'delete', 'pay'];
  /** The heaviest thing the words speak of. In doubt the heavier one. */
  function effectOf(words) {
    const s = str(words).replace(URL_AT, ' ').replace(NOTHING, ' ');
    for (const [k, re] of EFFECTS) if (re.test(s)) return k;
    return 'none';
  }
  const EFFECT_WORDS = { none: '', send: 'A yes sends or posts something', live: 'A yes puts something live', access: 'A yes changes access', delete: 'A yes deletes, replaces or cancels something', pay: 'A yes spends money' };

  /* ---------------- the question ---------------- */
  const sentences = (s) => s.match(/(?:[^.?!]|[.?!](?![\s"'\u201d)]|$))+[.?!]*["'\u201d)]*\s*/g) || (s ? [s] : []);
  const YESNO = /^(?:(?:[\w' -]{1,40}[:,]|so|and|then|ok|okay)\s+)?(should|shall|may|can|could|do|does|did|is|are|was|will|would|have|has|ok(?:ay)? (?:to|if|with)|want|approve|ready to|good to|keep|merge|go ahead)\b/i;
  const DOING = /^(?:(?:[\w' -]{1,40}[:,]|so|and|then|ok|okay)\s+)?(?:(?:should|shall|may|can|could) (?:i|we|nx-?\d*|the hub|it|they|he|she)|do you want (?:me|us|it|the \w+) to|want (?:me|us) to|would you like (?:me|us) to|ok(?:ay)? to|(?:is it|are you) ok(?:ay)? (?:to|if (?:i|we))|ready to|good to)\s+(.+?)\?*$/i;
  const SAYYES = /\b(?:say|type|give|needs?|wants?|waits? (?:for|on)|pick|answer)\s+(?:a |your |his |the |my )?["'\u201c]?(?:typed )?yes["'\u201d]?(?:\s+(?:to|for|on)\s+([^.?!;]+))?/i;
  const BOTH = /\byes\s*(?:\/|or)\s*no\b/i;
  /** "Also his yes to remove the folder", "waits on a yes or no to the new settings": a question that is not put as one. */
  const HISYES = /\b(?:his|your|jonathan's|a|one|the owner's)\s+(?:typed\s+)?(?:yes(?:\s*(?:\/|or)\s*no)?|ok(?:ay)?|approval)\s+(?:to|for|on)\s+([^?!;]+?)[.?!;]*$/i;
  const NOUN = /^(?:the|a|an|its|this|that|these|those|his|her|their)\b/i;
  const AUX = /^(?:(?:so|and|then|also|ok|okay),?\s+)?(should|shall|may|can|could|will|would)\s+(.+?)\?*$/i;
  /** "Pull request 12 (the map): may its tiles change?" without what stands before the colon. */
  const clause = (s) => {
    const m = /^(.{2,120}?):\s+((?:so |and |then |also )?(?:should|shall|may|can|could|do|does|did|is|are|was|will|would|have|has|ok|okay|want|approve|ready|good|keep|merge|go ahead)\b.*)$/i.exec(s);
    return m ? { topic: m[1].trim(), ask: m[2].trim() } : { topic: '', ask: s.trim() };
  };
  const YESDOES = /(?:^|[.?!;,(]\s*|\band\s+)((?:(?:a|your|his|on|if|after|with|saying|typing)\s+)*["'\u201c]?yes["'\u201d]?[:,]?\s+(?:(?:it|this|that|i|we|he|then|nx-?\d*|the hub|the \w+)\s+)?(?:means|does|sends|merges|deletes|removes|publishes|posts|puts|moves|starts|lets|deploys|pays|buys|closes|opens|keeps|turns|makes|installs|runs|sets|goes|will|would|replaces|cancels|invites|renews|switches|adds|archives)\b[^.?!;]*)/i;
  const NODOES = /(?:^|[.?!;,(]\s*|\band\s+)((?:(?:a|your|his|on|if|after|with)\s+)*["'\u201c]?no["'\u201d]?[:,]?\s+(?:(?:it|this|that|i|we|then|the \w+)\s+)?(?:means|does|leaves|keeps|holds|stops|drops|closes|parks|will|would|puts|skips)\b[^.?!;]*)/i;
  /** Steps nobody can do for somebody else. */
  const YOURS = /(?:^|[.:;!?,(]\s*|\b(?:you|he|jonathan|please|to|and|then|needs?|must)\s+)(?:(?:re-?)?sign(?:s|ing)?[ -]?(?:back )?(?:in|on)\b(?!\s*page|-page)|(?:re-?)?log(?:s|ging)?[ -]?(?:back )?in\b(?!\s*page)|sign(?:s)? (?:the|this|your|his|it|up)\b|initial the|(?:enter|type|set|reset|choose|change|give|put in|renew)s? (?:the|your|his|a|a new|in the|in your)?\s*(?:new )?(?:password|passphrase|passcode|pin|code|2fa|card|one-time code)|(?:accept|agree to|approve)s? (?:the|their|its|new)?\s*(?:\w+ )?(?:terms|agreement|contract|licen[sc]e)|approve it on your phone|scan (?:the|your) )|\b(?:auth login|gh auth|docker login|npm login|claude login|your signature|his signature|captcha|face id|passkey|fingerprint)\b/i;
  const FIRSTYES = /\b(?:only on (?:his|your|the) typed (?:word|yes)|typed yes)\b/i;
  const EMPTY = new Set('a an the this that these those it its is are was be been to of on in at for from with by and or but so then if when as i you he she they we me him her them us my your his their our jonathan only just typed type word words pick yes no say ok okay please answer question wait waits waiting needs need want wants should shall can could may will would do does not now today still again first next up rest here there one all any what which who how go ahead see look your'.split(' '));
  const meat = (s) => str(s).replace(URL_AT, ' ').toLowerCase().replace(/[^a-z0-9#' -]+/g, ' ').split(/\s+/).filter((w) => w.length > 1 && !/^\d+$/.test(w) && !EMPTY.has(w));
  const VAGUE = /^(?:\w+\s+)?(?:it|that|this|them|those|these|so|ahead)\b\s*(?:now|today|all|too|again|live|out)?[.?!]*$/i;

  function plainChoices(text) {
    // (a) one (b) two · A) one B) two
    const lettered = [...text.matchAll(/(?:^|[\s(])\(?([a-e])[).:]\s+(.+?)(?=(?:[\s,;]+(?:or\s+)?\(?[a-e][).:]\s)|[?.;]?\s*$|[?.;]\s)/gi)].map((m) => [m[1].toLowerCase(), m[2].replace(/[,;]?\s*(?:or|and)?$/i, '').trim()]);
    if (lettered.length > 1 && lettered.every((l, i) => l[0] === 'abcde'[i]) && lettered.every((l) => l[1] && l[1].length < 160)) return lettered.map((l) => cap(l[1]));
    const many = /\b(?:(?:options?|choices?|choose|pick|pick one|choose one)\s*(?:are\s*)?:|(?:pick|choose)\s+(?:one of|one from|between|from|either)|one of:?)\s+([^.?!]{3,300})/i.exec(text);
    const split = (s) => s.split(/\s*(?:,\s*(?:or|and)\s+|,|;|\s\/\s|\s+or\s+)\s*/i).map((x) => x.trim()).filter(Boolean);
    if (many && / or | \/ |,|;/.test(many[1])) {
      const out = split(many[1]);
      if (out.length > 1 && out.length < 7 && out.every((x) => x.split(' ').length < 7 && !/^(?:yes|no)$/i.test(x) && meat(x).length)) return out.map(cap);
    }
    // "Red or blue?" and "Which sign: the red one or the blue one?"
    for (const s of sentences(text)) {
      const t = s.trim();
      if (!t.endsWith('?')) continue;
      const tail = t.replace(/^.*?:\s+/, '').replace(/\?+$/, '');
      if (YESNO.test(tail) || /^(?:which|what|who|when|where|how|why)\b/i.test(tail)) continue;
      const out = split(tail);
      if (out.length > 1 && out.length < 7 && out.every((x) => x.split(' ').length < 7 && !/^(?:yes|no|not)$/i.test(x) && meat(x).length)) return out.map(cap);
    }
    return [];
  }

  /* ---------------- labels a hub may write in the item itself ---------------- */
  const LABEL = /(?:^|\s)(?:[-*]\s+)?[*_]{0,2}(Ask|About|Changes|Checked|Not checked|Council|Undo|Item|Yes does|No does|Pick|Why|Risk|Link|File|Copy|Choice|Yours):[*_]{0,2}\s+/g;
  /** "Ask: ... Yes does: ... Risk: pay": the same fields, written in plain lines. Only when "Ask:" is there with one more. */
  function labelled(text) {
    const at = [...text.matchAll(LABEL)];
    if (!at.some((m) => m[1] === 'Ask') || at.length < 2) return null;
    const c = { links: [], files: [], copy: [], choices: [], changes: [] };
    at.forEach((m, i) => {
      const v = text.slice(m.index + m[0].length, i + 1 < at.length ? at[i + 1].index : undefined).trim();
      const bar = v.indexOf(' | ');
      const [a, b] = bar < 0 ? ['', v] : [v.slice(0, bar).trim(), v.slice(bar + 3).trim()];
      if (!v) return;
      if (m[1] === 'Link') {
        const [url, note] = b.split(' | ');
        c.links.push({ label: a, url, ...(note ? { note } : {}) });
      } else if (m[1] === 'Changes') c.changes.push(v);
      else if (m[1] === 'Item') c.item = v.replace(/^`|`$/g, '');
      else if (m[1] === 'File') c.files.push(v.replace(/^`|`$/g, ''));
      else if (m[1] === 'Copy') c.copy.push({ label: a, text: b.replace(/^`([^`]*)`$/, '$1') });
      else if (m[1] === 'Choice') c.choices.push(a ? { label: a, does: b } : { label: b });
      else if (m[1] === 'Risk') c.risk = v.toLowerCase().replace(/[^a-z].*$/, '');
      else if (m[1] === 'Yours') c.yours = /^(?:yes|true)\b/i.test(v);
      else c[{ Ask: 'question', 'Yes does': 'yes', 'No does': 'no', Pick: 'pick', Why: 'why', About: 'about', Checked: 'checked', 'Not checked': 'unchecked', Council: 'council', Undo: 'undo' }[m[1]]] = v;
    });
    return { lead: text.slice(0, at[0].index).trim(), card: c };
  }

  const DAY = '(?:today|tonight|tomorrow|noon|(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\\b|(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\\.? \\d|\\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|\\d{1,2}(?::\\d\\d)? ?[ap]\\.?m\\b|the (?:end of|\\d{1,2}(?:st|nd|rd|th)))';
  const DATED = new RegExp('\\b(?:by|before|due|until|no later than)\\s+(?:(?:this|next|on|end of)\\s+)?' + DAY + '|\\b(?:deadline|overdue|expires?|runs out|last day|due date)\\b', 'i');
  const WAITED = /\b(?!(?:It|This|That|Lane|Hub|The|Jonathan|Nothing|Nobody|He|She|They|CI|PR|And|But)\b)[A-Z][a-z]+(?: [A-Z][a-z]+)? (?:still )?(?:is waiting|waits|has waited|asked|is asking|needs an answer|wants an answer)\b/;
  /** Its words name a day it is needed by, or somebody who waits for it. */
  const urgent = (text) => DATED.test(str(text)) || WAITED.test(str(text));

  /** The one thing to do, in a few words, and whether the item says it at all. */
  function verbOf(a) {
    const t = a.text;
    if (a.kind === 'yesno') return a.silent ? ['Nothing yet: it does not say what a yes would do', false] : ['Answer yes or no', true];
    if (a.kind === 'choice') return ['Pick one', true];
    if (a.kind === 'yours') {
      if (/\b(?:sign|log)(?:s|ging|ing)?[ -]?(?:back )?in\b|\b(?:auth )?login\b/i.test(t)) return ['Sign in', true];
      if (/\bterms|agreement|contract|licen[sc]e\b/i.test(t)) return ['Read the terms, and accept them or not', true];
      if (/\b(?:password|passphrase|passcode|pin|code)\b/i.test(t)) return ['Type your password or code', true];
      return [/\bsign|initial\b/i.test(t) ? 'Sign it' : 'Do this one yourself', true];
    }
    if (a.kind === 'thin') return ['It does not say what it needs from you', false];
    if (a.asksOpen || a.note) return ['Answer in your own words', true];
    const step = /(?:^|[.;:!]\s+|\b(?:jonathan|you|please|he|to|and|then)\s+(?:needs? to |has to |must |should )?)(press(?:es)? send|sends?|repl(?:y|ies)|answers?|reads?|looks? (?:at|over)|look|opens?|checks?|watch(?:es)?|calls?|pays?|picks?(?! up)|chooses?|decides?|confirms?|posts?|puts?|pastes?|runs?|types?|tests?|tr(?:y|ies)|approves?|tells?|writes?|records?|fills? in|uploads?|downloads?|prints?)\b/i.exec(t);
    if (!step && /^(?:jonathan |you |please )?(?:needs? to |has to |must )?(?:picks? up|get|bring|go|buy|add|set|plug|turn|move|take|charge|restart|install|fix|lock|close|drive|visit|meet|ask|order|renew|scan|print|hand)s?\s/i.test(t)) return ['Do this one yourself', true];
    if (!step) return ['It does not say what it needs from you', false];
    const w = step[1].toLowerCase();
    const say = [[/^press|^send/, 'Press Send'], [/^repl/, 'Reply'], [/^answer|^decide|^confirm/, 'Answer in your own words'], [/^read/, 'Read it'], [/^look|^open|^check|^watch/, 'Look at it'], [/^call/, 'Call'], [/^pay/, 'Pay it yourself'], [/^pick|^choose/, 'Pick one, in your own words'], [/^post|^put|^paste/, 'Put it there yourself'], [/^run|^type/, 'Run the command'], [/^test|^tr/, 'Try it']].find(([re]) => re.test(w));
    return [say ? say[1] : cap(w.replace(/([^s])s$/, '$1')) + ' it', true];
  }

  /** Everything one item holds. */
  function read(item) {
    const given = item && typeof item.card === 'object' && item.card ? item.card : null;
    const own = given ? null : labelled(str(item && item.text));
    const c = given || (own && own.card) || {};
    const text = own ? own.lead || str(own.card.question) : str(item && item.text);
    const parts = cut(text);
    const shown = (item && item.links) || [];

    const links = [];
    const addLink = (u, label, note) => {
      const url = typeof u === 'string' ? webUrl(u.trim()) : '';
      if (url && !links.some((l) => l.url === url)) links.push({ url, label: str(label, 90) || labelOf(url), ...(str(note) ? { note: str(note, 200) } : {}) });
    };
    for (const l of list(c.links)) addLink(l && l.url, l && l.label, l && l.note);
    if (item && item.url) addLink(item.url);
    for (const p of parts) if (p.t === 'link') addLink(p.url);
    for (const l of list(shown)) addLink(l && l.url, l && l.label);

    const files = [];
    const addFile = (p) => {
      const path = str(p, 400);
      if (path && !files.includes(path) && new RegExp('^(?:' + FILE_AT.source + ')$').test(path)) files.push(path);
    };
    if (c.item) addFile(c.item);
    for (const f of list(c.files)) addFile(f);
    for (const p of parts) if (p.t === 'file') addFile(p.path);

    const copies = [];
    const addCopy = (t, label) => {
      const s = typeof t === 'string' ? t.replace(/\r/g, '').trim().slice(0, 8000) : '';
      if (s && !copies.some((k) => k.text === s)) copies.push({ text: s, label: str(label, 90) || (isCommand(s) ? 'A command' : 'Wording to copy') });
    };
    for (const k of list(c.copy)) addCopy(k && k.text, k && k.label);
    for (const p of parts) if (p.t === 'code' && p.copy) addCopy(p.code, p.words ? 'Wording to copy' : '');

    const question = str(c.question) || text;
    const said = sentences(question).map((s) => s.trim());
    const asks = said.filter((s) => s.endsWith('?'));
    const before = { yes: str(c.yes, 600), no: str(c.no, 600), pick: str(c.pick, 300), why: str(c.why, 600) };
    let yes = before.yes;
    let no = before.no;
    if (!yes) yes = cap(((YESDOES.exec(text) || [])[1] || '').trim());
    if (!no) no = cap(((NODOES.exec(text) || [])[1] || '').trim());

    // what it is: theirs alone, a choice, a yes or no, or something to answer in words
    let choices = list(c.choices).map((x) => (typeof x === 'string' ? { label: str(x, 160), does: '' } : { label: str(x && x.label, 160), does: str(x && x.does, 600) })).filter((x) => x.label);
    let kind = 'open';
    let note = '';
    const yours = c.yours === true || (c.yours !== false && !choices.length && !before.yes && YOURS.test(text));
    const bare = question.replace(/`[^`]*`/g, ' ');
    const sayYes = SAYYES.exec(bare);
    const his = !asks.length && HISYES.exec(said.find((s) => HISYES.test(s)) || '');
    const { topic, ask: one } = clause(asks.length === 1 ? asks[0] : '');
    const ynWords = BOTH.test(bare) || (one && YESNO.test(one)) || (!asks.length && (!!sayYes || !!his || /^(?:approve|ok(?:ay)? to)\b/i.test(bare)));
    if (yours) {
      kind = 'yours';
      choices = [];
    } else if (choices.length) kind = 'choice';
    else if (before.yes || before.no) kind = 'yesno';
    else {
      const found = asks.length < 2 ? plainChoices(bare) : [];
      if (found.length) {
        kind = 'choice';
        choices = found.map((label) => ({ label, does: '' }));
      } else if (asks.length > 1) note = `It asks ${asks.length} things at once, so one button could not answer it.`;
      else if (ynWords && one && /\bor\b(?!\s+not\b)/i.test(one.replace(BOTH, '').replace(/[("][^)"]*[)"]/g, '')) && !BOTH.test(bare)) note = 'It offers a choice, but not as separate options, so there is no button for each.';
      else if (ynWords) kind = 'yesno';
      else note = one ? 'It wants an answer in words.' : '';
    }

    // what a yes does, in the item's own words
    if (kind === 'yesno' && !yes) {
      const act = one && (DOING.exec(one) || (BOTH.test(bare) && !YESNO.test(one) ? /^(.+?)\?+$/.exec(one) : null));
      // "may its updates change four settings?": a yes is a yes to just that
      const aux = one && !act && !/\b(?:it|this|that|these|those|them)\W*$/i.test(one) ? AUX.exec(one) : null;
      const phrase = act ? act[1] : aux ? aux[2] : his ? his[1] : (sayYes && sayYes[1]) || (/^(?:approve|ok(?:ay)? to)\s+(.+?)[.?!]*$/i.exec(bare) || [])[1] || '';
      const words = str(phrase).replace(/\s*\((?:yes|y)\s*\/\s*(?:no|n)\)\s*$/i, '').trim();
      if (words && meat(words).length > 1 && !VAGUE.test(words)) yes = aux ? `Yes to: ${topic ? topic + ': ' : ''}${one}` : cap(act || (his && !NOUN.test(words)) ? words : `Yes to ${words}`);
    }
    const risk = ORDER.includes(c.risk) ? c.risk : 'none';
    const read1 = effectOf(kind === 'choice' ? question + ' ' + choices.map((x) => x.does + ' ' + x.label).join(' ') : kind === 'yesno' ? (before.yes ? before.yes + ' ' + str(c.question) : question + ' ' + yes) : question);
    // the heavier of the two stands: a field can raise what the words say, not lower it
    const effect = ORDER.indexOf(risk) > ORDER.indexOf(read1) ? risk : read1;
    for (const x of choices) x.effect = effect === 'none' ? 'none' : effectOf(x.label + ' ' + x.does) === 'none' && x.does ? 'none' : effect;
    const silent = kind === 'yesno' && effect !== 'none' && !yes;
    const mute = kind === 'choice' ? choices.filter((x) => x.effect !== 'none' && !x.does).length > 0 && effect !== 'none' : false;

    const thin = !str(c.question) && !before.yes && kind !== 'choice' && meat(text).length < 3 && !(kind === 'yesno' && yes && effect === 'none');
    // the question alone, for the top of its page, and what else the item says
    let line = str(c.question) ? '' : asks.length === 1 ? asks[0] : his ? said.find((s) => HISYES.test(s)) : '';
    // "Ready to send?" makes no sense without the sentence before it
    const at = said.indexOf(line);
    if (line && at > 0 && meat(line).length < 3 && text.includes(said[at - 1] + ' ' + line) && said[at - 1].length < 200) line = said[at - 1] + ' ' + line;
    const short = str(c.question) || (line && his && !NOUN.test(his[1]) && /^(?:(?:also|and|then|plus|it|still|needs?|waits? (?:on|for))\s*)*$/i.test(line.slice(0, his.index)) ? cap(his[1].trim()) + '?' : line) || (text.length <= 240 ? text : said[0] && said[0].length <= 240 ? said[0] : text.slice(0, 237).replace(/\s+\S*$/, '') + '\u2026');
    const rest = line ? text.replace(line, ' ').replace(/\s+/g, ' ').trim() : short === text || str(c.question) === text ? '' : text;
    const out = {
      question,
      short,
      rest,
      restParts: cut(rest),
      asksOpen: !!one && !YESNO.test(one),
      text,
      parts,
      links,
      files,
      copies,
      kind: thin && kind !== 'yours' ? 'thin' : kind,
      choices,
      yes,
      no,
      pick: before.pick,
      why: before.why,
      effect,
      effectWords: EFFECT_WORDS[effect],
      /** A yes that matters, and the item does not say what it does: no Yes button. */
      silent: silent || mute,
      typed: FIRSTYES.test(text),
      note,
      thin,
      /** Neither answer is explained anywhere in the item. */
      bare: kind === 'yesno' && !no && (!yes || yes.startsWith('Yes to: ')),
      urgent: urgent(text + ' ' + question + ' ' + before.why),
      full: !!(str(c.question) && before.yes),
    };
    [out.verb, out.clear] = verbOf(out);
    const pass = (v) => (str(v) ? [{ text: str(v, 2000), from: 'the item' }] : []);
    // each change on a line of its own, so that they make one table
    const lines = (v) => (v.length ? [{ text: v.join('\n'), from: 'the item' }] : []);
    out.item = str(c.item, 400);
    out.brief = {
      about: pass(c.about), changes: lines(list(c.changes).map((v) => str(v, 400)).filter(Boolean)), checked: pass(c.checked), unchecked: pass(c.unchecked), council: pass(c.council), undo: pass(c.undo),
      pick: pass(before.pick && before.why ? `${before.pick.replace(/\.$/, '')}. ${cap(before.why)}` : before.pick || before.why), yes: pass(before.yes), no: pass(before.no),
    };
    out.missing = [];
    return out;
  }

  /** The buttons an item gets: none when it is not clear what a press would mean. */
  function buttons(a, hub) {
    return [...answers(a), { key: 'back', label: `Send it back to ${hub || 'the hub'}` + (a.clear ? '' : ': say what you need from me'), answer: 'Send it back: say what you need from me.', covers: 'This is no yes and no no. The item does not say what it needs from me, or it is not mine to settle.', effect: 'none' }];
  }
  function answers(a) {
    if (a.missing && a.missing.length) return [];
    if (a.kind === 'yesno') return [...(a.silent ? [] : [{ key: 'yes', label: 'Yes', answer: 'Yes', covers: a.yes || 'The item does not say more than its question.', effect: a.effect }]), { key: 'no', label: 'No', answer: 'No', covers: a.no || 'The item does not say what a no does.', effect: a.no ? effectOf(a.no) : 'none' }];
    if (a.kind === 'choice') return a.choices.map((c, i) => ({ key: `choice-${i + 1}`, label: c.label, answer: c.label, covers: c.does || 'The item does not say more than the choice itself.', effect: c.effect })).filter((b) => b.effect === 'none' || a.choices[Number(b.key.slice(7)) - 1].does);
    return [];
  }

  /* ---------------- who is at work now, beside who was on the last reading ---------------- */
  const PILE = { blocked: 'Blocked', ready: 'Ready for you', parked: 'Parked', done: 'Done', idle: 'Idle', past: 'Past runs' };
  /**
   * `live`: the lanes whose own sessions say that they work at this moment. `lanes`: the board's lanes, {name, state, line}.
   * `when`: the time of the board's reading, in words. Nothing is hidden and no count is changed: the two are named side by side.
   * -> { now, counted, more: [{name, why}] }: `more` are the lanes at work that the reading does not count, each with the reason.
   */
  function desks(live, lanes, when) {
    const by = new Map(lanes.map((l) => [l.name, l]));
    const counted = lanes.filter((l) => l.state === 'working').map((l) => l.name);
    const at = when ? `At ${when}` : 'On the last reading';
    const more = [...new Set(live)].filter((n) => !counted.includes(n)).map((name) => {
      const l = by.get(name);
      const word = (/^\s*([A-Z][A-Z-]*)/.exec((l && l.line) || '') || [])[1] || '';
      const pile = l && PILE[l.state];
      const why = !l
        ? `${at} the board did not have this lane. It started after that, or the board does not list it.`
        : (l.state === 'blocked' && word === 'BLOCKED') || (l.state === 'ready' && /^(?:STEP-FOR|QUESTION)/.test(word))
          ? `The board has it under ${pile}, because its report says ${word}. It goes by the report there, also while the lane works.`
          : `${at} it was under ${pile || 'another pile'}: the board did not see its window busy then. Its session works now.`;
      return { name, why };
    });
    return { now: counted.length + more.length, counted: counted.length, more };
  }

  const TYPED = 'needs your typed yes';
  /** "My next prompt": every saved answer that was not picked up yet, in full words. It never claims that anybody typed it. */
  function prompt(answers) {
    if (!answers.length) return '';
    const line = (a, i) => `${i + 1}. ${a.from}${a.item && a.item !== a.from ? ` (${a.item})` : ''}\n   Question: ${a.question}\n   Answer: ${a.answer}\n   What it covers: ${a.covers}${a.act === TYPED ? '\n   This one still needs my typed yes, above this block.' : ''}`;
    return `My answers from the board, saved by pressing a button. This block is pasted, so it is not a typed yes by itself.\n\n${answers.map(line).join('\n\n')}`;
  }

  /** One item that asks for two things, cut into one text for each. Only on plain signs; everything else stays with the ask before it. */
  function split(text) {
    const t = typeof text === 'string' ? text.trim() : '';
    if (labelled(t)) return [t];
    const out = [];
    let head = '';
    for (const s of sentences(t)) {
      const plain = s.trim();
      const asks = (plain.endsWith('?') && YESNO.test(clause(plain).ask)) || HISYES.test(plain);
      if (asks) {
        out.push(head + s);
        head = '';
      } else if (out.length) out[out.length - 1] += s;
      else head += s;
    }
    const each = out.map((x) => x.trim());
    return each.length > 1 && each.length < 6 && each.every((x) => read({ text: x }).clear) ? each : [t];
  }

  /** "Jonathan looks at the page" is said to him: "Look at the page". */
  function toDo(s) {
    const t = str(s)
      .replace(/^jonathan\s+(?:needs to|has to|must|should|can)\s+/i, '')
      .replace(/^jonathan\s+([a-z]+)/i, (_, w) => (/ies$/.test(w) ? w.replace(/ies$/, 'y') : /(?:ss|sh|ch|x|o)es$/.test(w) ? w.slice(0, -2) : /[^s]s$/.test(w) ? w.slice(0, -1) : w));
    return cap(t);
  }
  /** What a lane without a hand-off item asks: its next step, or its report's first line when only that says it. One text for each question. */
  function ofLane(waits, line) {
    const next = toDo(waits);
    const said = str(line).replace(/^[A-Z][A-Z -]*\s*[|:]\s*/, '');
    if (!said || read({ text: next }).clear) return [next];
    const all = split(said);
    return all.every((t) => read({ text: t }).clear) ? all : [next];
  }

  /* ---------------- enough to answer? ---------------- */
  /** The lines of a passage: words, list points, a table's rows, and "name: before -> after". */
  function blocks(text) {
    const out = [];
    let head = null;
    for (const raw of String(text || '').split('\n')) {
      const s = raw.trim().replace(/\*\*|__/g, '');
      if (!s) { out.push(null); head = null; continue; }
      if (/^\|?[\s:|-]+\|?$/.test(s) && s.includes('-')) { const last = out.pop(); head = (last && last.cells) || null; continue; }
      if (/^\|.*\|$/.test(s)) {
        const cells = s.slice(1, -1).split('|').map((x) => x.trim());
        out.push(head && cells.length > 2 && /before|now|old|from/i.test(head[1] || '') ? { t: 'change', name: cells[0], before: cells[1], after: cells[2], more: cells.slice(3).filter(Boolean).join('. ') } : { t: 'row', cells });
        continue;
      }
      head = null;
      const point = /^(?:[-*\u2022]|\d{1,2}[.)])\s+(.*)$/.exec(s);
      const line = point ? point[1] : s;
      const turn = /^(.{2,90}?):\s+(.{1,160}?)\s*(?:->|\u2192|=>)\s*(.+)$/.exec(line);
      if (turn) out.push({ t: 'change', name: turn[1], before: turn[2], after: turn[3], more: '' });
      else if (point) out.push({ t: 'li', text: line });
      else {
        const last = out[out.length - 1];
        if (last && (last.t === 'p' || (last.t === 'li' && /^\s/.test(raw)))) last.text += ' ' + line;
        else out.push({ t: 'p', text: line.replace(/^#+\s*/, '').replace(/^>\s*/, '') });
      }
    }
    return out.filter(Boolean);
  }
  const flat = (list) => list.flatMap((p) => blocks(p.text)).map((b) => (b.t === 'change' ? `${b.name}: ${b.before} \u2192 ${b.after}` : b.t === 'row' ? b.cells.join(', ') : b.text)).join(' ');
  /** Its first sentence or two, for one line in a list. */
  function gist(list) {
    const t = flat(list);
    if (t.length <= 220) return t;
    const end = Math.max(...['. ', '? ', '! '].map((x) => t.slice(0, 220).lastIndexOf(x)));
    return end > 40 ? t.slice(0, end + 1) : t.slice(0, 217).replace(/\s+\S*$/, '') + '\u2026';
  }
  const COUNT = { two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10 };
  /** What a yes, a no or a pick cannot be given without, and is nowhere in the item or its lane's papers. */
  function missingOf(a, brief) {
    if (a.kind !== 'yesno' && a.kind !== 'choice') return [];
    const out = [];
    if (!brief.about.length) out.push('what it is about');
    const changes = brief.changes.flatMap((p) => blocks(p.text));
    if (!changes.length && !(a.kind === 'choice' && a.choices.every((c) => c.does))) out.push('what changes');
    else {
      // "four settings" are four, each by its name
      const m = /(?<!(?:request|pr|issue|page|step|lane|card|version|part|#) ?)\b(two|three|four|five|six|seven|eight|nine|ten|[2-9]|1\d)\s+(?:\w+\s+)?(settings|files|pages|options|values|modules|packages|rules|fields|accounts|things|changes)\b/i.exec(a.question);
      const want = m ? COUNT[m[1].toLowerCase()] || Number(m[1]) : 0;
      const named = changes.filter((b) => b.t !== 'p').length;
      if (want && named < want) out.push(`${named ? `all ${m[1].toLowerCase()} ${m[2]} by name (${named} ${named === 1 ? 'is' : 'are'} named)` : `the ${m[1].toLowerCase()} ${m[2]} by name`}`);
    }
    if (!brief.pick.length) out.push('a recommendation');
    else if (!a.why && !/\b(?:because|since|as it|so that)\b|[.,:;]\s+(?:\S+\s+){2}\S+/i.test(flat(brief.pick))) out.push('the reason for the recommendation');
    return out;
  }
  /** The question with everything that was found on it. Nobody can answer what is not explained: then there is no Yes, no No and no choice. */
  function judge(a, brief) {
    const b = { ...a.brief, ...brief };
    b.council = b.council.filter((p) => !/^\W*(?:none\b|no council|no one|not run|not asked|n\/a)/i.test(p.text));
    const out = { ...a, brief: b };
    if (a.kind === 'yesno') {
      if (!a.yes || a.yes.startsWith('Yes to: ')) {
        const yes = flat(b.yes).slice(0, 600);
        if (yes) {
          const e = effectOf(yes);
          out.yes = yes;
          if (ORDER.indexOf(e) > ORDER.indexOf(a.effect)) out.effect = e;
          out.effectWords = EFFECT_WORDS[out.effect];
          out.silent = false;
        }
      } else if (!b.yes.length) b.yes = [{ text: a.yes, from: 'the item' }];
      if (!a.no) out.no = flat(b.no).slice(0, 600);
      else if (!b.no.length) b.no = [{ text: a.no, from: 'the item' }];
      out.bare = !out.no && (!out.yes || out.yes.startsWith('Yes to: '));
    }
    out.missing = missingOf(out, b);
    [out.verb, out.clear] = out.missing.length ? ['Not enough here to answer', false] : verbOf(out);
    return out;
  }

  /* ---------------- the kinds a list of waiting items can be cut down to, the same on both boards ---------------- */
  const KINDS = [
    { key: 'yesno', name: 'Yes or no' },
    { key: 'pick', name: 'Pick one' },
    { key: 'copy', name: 'Something to copy' },
    { key: 'read', name: 'Read or look at' },
    { key: 'self', name: 'Sign in or do yourself' },
    { key: 'words', name: 'Answer in words' },
    { key: 'unclear', name: 'Needs more detail' },
    { key: 'said', name: 'Answered' },
  ];
  function kindOf(a) {
    if (!a.clear) return 'unclear';
    if (a.kind === 'yesno') return 'yesno';
    if (a.kind === 'choice') return 'pick';
    if (/^(?:Read it|Look at it)$/.test(a.verb)) return 'read';
    return /in your own words|^Reply$/.test(a.verb) ? 'words' : 'self';
  }
  /** Every kind an item fits. `answered[i]`: its question i has an answer that still stands; only the open ones count, until all have one. */
  function kindsOf(asks, answered) {
    const open = asks.filter((_, i) => !(answered && answered[i]));
    if (!open.length) return ['said'];
    const fits = new Set(open.map(kindOf));
    if (open.some((a) => a.copies.length)) fits.add('copy');
    return KINDS.map((k) => k.key).filter((k) => fits.has(k));
  }

  globalThis.LaneAsk = { read, split, judge, blocks, flat, gist, meat, toDo, ofLane, KINDS, kindOf, kindsOf, desks, labelled, cut, buttons, prompt, labelOf, effectOf, TYPED, EFFECT_WORDS, version: 1 };
})();
