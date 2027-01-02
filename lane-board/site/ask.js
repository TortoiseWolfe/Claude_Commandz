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
    // "[its name](address)" is one link with that name, and "[its name](plan.md)" one file
    const named = /\[([^\[\]]{1,200})\]\(\s*<?([^\s()<>]+(?:\([^\s()]*\)[^\s()<>]*)*)>?(?:\s+"[^"]*")?\s*\)/g;
    while ((m = named.exec(text))) {
      const label = m[1].replace(/[*_`]+/g, '').trim();
      const url = /^https?:/i.test(m[2]) ? webUrl(m[2]) : '';
      if (url) put(m.index, m.index + m[0].length, { t: 'link', text: m[0], url, label });
      else if (new RegExp('^(?:' + FILE_AT.source + ')$').test(m[2])) put(m.index, m.index + m[0].length, { t: 'file', text: m[0], path: m[2], label });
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
  const LABEL = /(?:^|\s)(?:[-*]\s+)?[*_]{0,2}(Ask|About|Changes|Checked|Not checked|Council|Undo|Item|Yes does|No does|Pick|Why|Risk|Link|File|Copy|Choice|Group|Yours):[*_]{0,2}\s+/g;
  /** "Group: old builds | 12 GB | nothing, they are made again | Delete them": its name, its size or a fact, what he would lose, the pick. */
  function groupOf(v) {
    const [name, fact, lose, ...pick] = String(v).split(/\s+\|\s+/).map((x) => x.trim());
    return { name, fact: fact || '', lose: lose || '', pick: pick.join(' | ') };
  }
  /** "Ask: ... Yes does: ... Risk: pay": the same fields, written in plain lines. Only when "Ask:" is there with one more. */
  function labelled(text) {
    const at = [...text.matchAll(LABEL)];
    if (!at.some((m) => m[1] === 'Ask') || at.length < 2) return null;
    const c = { links: [], files: [], copy: [], choices: [], changes: [], groups: [] };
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
      else if (m[1] === 'Group') c.groups.push(groupOf(v));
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

  /** "Which of these may go?": he may pick more than one. */
  const WHICH = /\bwhich (?:ones\b|of (?:these|those|them)\b)/i;
  /** An instruction to him that is whole in itself and that nobody can do for him. To look, to read or to pick is none: that needs a question. */
  const DO = /^(?:(?:jonathan|you|please)\s+)?(?:(?:still\s+)?(?:needs? to|has to|have to|must|should)\s+)?(?:press(?:es)? send|sends?|repl(?:y|ies)|calls?|pays?|puts?|posts?|pastes?|runs?|types?|picks? up|gets?|brings?|go(?:es)?|buys?|adds?|sets?|plugs?|turns?|moves?|takes?|charges?|restarts?|installs?|fix(?:es)?|locks?|closes?|drives?|visits?|meets?|orders?|renews?|scans?|prints?|hands?|records?|uploads?|downloads?|fills? in)\s/i;
  const OPENS = /^(?:(?:so|and|then|also),?\s+)?(?:which|what|when|where|who|whose|how|why)\b/i;
  /** The same words on every board for an item that asks nothing. */
  const unsaid = (hub) => `${hub || 'The hub'} hasn't said what it needs from you`;
  /** The line an item has in every list and on its own page: its question whole, or that it has none. */
  const headline = (a, hub) => (a.asked ? a.short : unsaid(hub));

  /** The one thing to do, in a few words, and whether the item says it at all. */
  function verbOf(a) {
    const t = a.text;
    if (a.kind === 'yesno') return ['Answer yes or no', true];
    if (a.kind === 'choice') return ['Pick one', true];
    if (a.kind === 'several') return ['Pick which ones', true];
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
    for (const p of parts) if (p.t === 'link') addLink(p.url, p.label);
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
    const groups = list(c.groups).map((g) => ({ name: str(g && g.name, 160), fact: str(g && g.fact, 300), lose: str(g && g.lose, 600), pick: str(g && g.pick, 300) })).filter((g) => g.name);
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
    } else if (groups.length) {
      kind = 'several';
      choices = [];
    } else if (choices.length) kind = 'choice';
    else if (before.yes || before.no) kind = 'yesno';
    else {
      const found = asks.length < 2 ? plainChoices(bare) : [];
      if (found.length) {
        kind = 'choice';
        choices = found.map((label) => ({ label, does: '' }));
      } else if (asks.length === 1 && WHICH.test(one)) kind = 'several';
      else if (asks.length > 1) note = `It asks ${asks.length} things at once, so one button could not answer it.`;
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
    const read1 = effectOf(kind === 'choice' ? question + ' ' + choices.map((x) => x.does + ' ' + x.label).join(' ') : kind === 'several' ? question + ' ' + groups.map((g) => g.lose + ' ' + g.pick).join(' ') : kind === 'yesno' ? (before.yes ? before.yes + ' ' + str(c.question) : question + ' ' + yes) : question);
    // the heavier of the two stands: a field can raise what the words say, not lower it
    const effect = ORDER.indexOf(risk) > ORDER.indexOf(read1) ? risk : read1;
    for (const x of choices) x.effect = effect === 'none' ? 'none' : effectOf(x.label + ' ' + x.does) === 'none' && x.does ? 'none' : effect;
    const silent = kind === 'yesno' && effect !== 'none' && !yes;
    const mute = kind === 'choice' ? choices.filter((x) => x.effect !== 'none' && !x.does).length > 0 && effect !== 'none' : false;

    const thin = !str(c.question) && !before.yes && kind === 'open' && meat(text).length < 3;
    // the question alone, for the top of its page, and what else the item says
    let line = str(c.question) ? '' : asks.length === 1 ? asks[0] : his ? said.find((s) => HISYES.test(s)) : '';
    // "Ready to send?" makes no sense without the sentence before it
    const at = said.indexOf(line);
    if (line && at > 0 && meat(line).length < 3 && text.includes(said[at - 1] + ' ' + line) && said[at - 1].length < 200) line = said[at - 1] + ' ' + line;
    const his1 = line && his && !NOUN.test(his[1]) && /^(?:(?:also|and|then|plus|it|still|needs?|waits? (?:on|for))\s*)*$/i.test(line.slice(0, his.index));
    // whole, however long it is: a question that is cut off cannot be answered
    const short = str(c.question) || (his1 ? cap(his[1].trim()) + '?' : line) || (asks.length > 1 ? asks.join(' ') : text.length <= 240 ? text : said.find((s) => DO.test(s) || SAYYES.test(s) || BOTH.test(s) || YOURS.test(s)) || text);
    const rest = asks.length > 1 && !str(c.question) ? said.filter((s) => !asks.includes(s)).join(' ') : line ? text.replace(line, ' ').replace(/\s+/g, ' ').trim() : short === text || str(c.question) === text ? '' : text;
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
      groups,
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
    // what a lane's report says he does next is no question, and it is not made into one
    const report = !!(item && item.report);
    out.asked = report ? asks.length > 0 : asks.length > 0 || ['yesno', 'choice', 'several', 'yours'].includes(kind) || (!!str(c.question) && OPENS.test(question)) || said.some((s) => DO.test(s));
    out.steps = out.asked || !text ? [] : [{ text, from: report ? "the board's reading of the lane's report" : 'the item' }];
    // what is asked can always be answered, in words when nothing else fits; what the item leaves out is said beside it
    if (!out.asked) [out.verb, out.clear] = ['', false];
    else if (!out.clear) [out.verb, out.clear] = ['Answer in your own words', true];
    const pass = (v) => (str(v) ? [{ text: str(v, 2000), from: 'the item' }] : []);
    // each change on a line of its own, so that they make one table
    const lines = (v) => (v.length ? [{ text: v.join('\n'), from: 'the item' }] : []);
    out.item = str(c.item, 400);
    out.brief = {
      about: pass(c.about), changes: lines(list(c.changes).map((v) => str(v, 400)).filter(Boolean)), checked: pass(c.checked), unchecked: pass(c.unchecked), council: pass(c.council), undo: pass(c.undo),
      pick: pass(before.pick && before.why ? `${before.pick.replace(/\.$/, '')}. ${cap(before.why)}` : before.pick || before.why), yes: pass(before.yes), no: pass(before.no),
    };
    out.missing = [];
    out.risky = ORDER.includes(c.risk);
    return out;
  }

  /** The buttons an item gets. Every question has its yes and no or its choices; only what asks nothing has none of them. */
  function buttons(a, hub) {
    if (a.kind === 'window' || a.kind === 'prompt') return [];
    // a session's own question: what sends, deletes, pays, changes access or goes live is no button here
    if (a.card) return answers(a).filter((b) => b.effect === 'none');
    return [...answers(a), { key: 'back', label: `Send it back to ${hub || 'the hub'}` + (a.asked ? '' : ': say what you need from me'), answer: 'Send it back: say what you need from me.', covers: 'This is no yes and no no. The item does not say what it needs from me, or it is not mine to settle.', effect: 'none' }];
  }
  function answers(a) {
    if (!a.asked) return [];
    if (a.kind === 'yesno') return [{ key: 'yes', label: 'Yes', answer: 'Yes', covers: a.yes || 'The item does not say what a yes does.', effect: a.effect }, { key: 'no', label: 'No', answer: 'No', covers: a.no || 'The item does not say what a no does.', effect: a.no ? effectOf(a.no) : 'none' }];
    if (a.kind === 'choice') return a.choices.map((c, i) => ({ key: `choice-${i + 1}`, label: c.label, answer: c.label, covers: c.does || 'The item does not say more than the choice itself.', effect: c.does || a.card ? c.effect : a.effect }));
    return [];
  }
  const WORDS_ACT = 'words, not your typed yes';
  const TOLD_ACT = 'you said you answered in the terminal';
  /** His own words as the answer, letter for letter. They are saved like a press and are never the typed yes. */
  const inWords = (a, words) => (String(words || '').trim() && a.kind !== 'window' ? { key: 'words', label: 'Save my words', answer: words, covers: 'My own words, written on the board.', effect: a.effect, act: a.effect === 'none' ? 'pick' : WORDS_ACT } : null);
  /** He typed his answer to the hub itself. That is for the hub to find; this approves nothing. */
  const toldIt = (a) => {
    if (!a.asked || a.kind === 'window' || a.card) return null;
    if (a.kind === 'prompt') return { key: 'told', label: 'I already pasted it', answer: 'I already pasted this prompt in the terminal.', covers: 'You said you pasted this prompt. This approves nothing: the hub looks for it in its own window.', effect: 'none', act: TOLD_ACT };
    const did = a.kind === 'yours' || (a.kind === 'open' && !a.question.includes('?'));
    return { key: 'told', label: did ? 'I did this' : 'I already answered this', answer: did ? 'I did this.' : 'I answered this in the terminal.', covers: did ? 'You said you did this step. This approves nothing.' : 'You said you answered in the terminal. This approves nothing: the hub looks for the typed words.', effect: 'none', act: TOLD_ACT };
  };
  const LATE = 5 * 60_000;
  /** Where his answer is now, in plain words. `clock`: how a time is written. `late`: nothing has happened for too long, or something is still his to do. */
  function whereIs(saved, hub, clock, now) {
    const nx = hub || 'The hub';
    if (saved.to && !(saved.held && saved.state === 'saved')) {
      const then = saved.markAt ? `, ${clock(saved.markAt)}` : '';
      if (saved.state === 'done') return { words: `${saved.to} has your answer${then}, and goes on.`, late: false };
      if (saved.state === "couldn't") return { words: `It didn't reach ${saved.to}${then}${saved.why ? `: ${str(saved.why, 600).replace(/[.]$/, '')}` : ''}.`, late: true };
      const stuck = (now || Date.now()) - Date.parse(saved.sent || saved.at) > 30_000;
      return { words: `Sent ${clock(saved.sent || saved.at)}. ${stuck ? `${saved.to} hasn't taken it yet. When it asks more than one question, it gets all your answers together.` : `${saved.to} gets it within seconds.`}`, late: stuck };
    }
    const typed = saved.act === TYPED;
    const told = saved.key === 'told';
    const at = clock(saved.at);
    const mark = saved.markAt ? `, ${clock(saved.markAt)}` : '';
    const why = str(saved.why, 600).replace(/[.]$/, '');
    const slow = (now || Date.now()) - Date.parse(saved.sent || saved.at) > LATE;
    if (saved.held && saved.state === 'saved') return { words: `Not sent yet. It waits here, kept since ${at}, until you send your answers.`, late: true };
    if (saved.state === 'done') return { words: `Done${mark}${why ? `: ${why}` : ''}.`, late: false };
    if (saved.state === "couldn't") return { words: `${told ? `${nx} couldn't confirm it` : `${nx} couldn't do it`}${mark}${why ? `: ${why}` : ''}. So it asks you again.`, late: true };
    if (saved.state === 'picked up') return { words: told ? `${nx} is looking at it${mark}.` : typed ? `${nx} has your typed yes${mark}.` : `${nx} has it${mark}.`, late: false };
    if (typed) return { words: `${saved.sent ? 'Sent' : 'Saved'} ${clock(saved.sent || saved.at)}, still needs your typed yes. ${nx} asks for it in its own window: type something short there, like "yes to 1".${slow ? ' Nothing has happened yet.' : ''}`, late: true };
    const not = slow ? ` ${nx} hasn't picked this up yet.` : '';
    if (told) return { words: `Saved ${at}: you said you ${saved.answer === 'I did this.' ? 'did it' : 'answered in the terminal'}; ${nx} hasn't confirmed it.${not}`, late: slow };
    return { words: `${saved.sent ? 'Sent' : 'Saved'} ${clock(saved.sent || saved.at)}.${not}`, late: slow };
  }
  /** "The hub didn't say what changes or what it recommends." Empty when nothing is missing. */
  function gap(a, hub) {
    const m = a.missing || [];
    return m.length ? `${hub || 'The hub'} didn't say ${m.length > 1 ? m.slice(0, -1).join(', ') + ' or ' + m[m.length - 1] : m[0]}.` : '';
  }

  /** What "Save" keeps of an item that asks which ones: `ticked` are their places in its list. Null when that is no list of its own groups. */
  function ticks(a, ticked) {
    if (a.kind !== 'several' || !a.asked || !a.groups.length || !Array.isArray(ticked)) return null;
    const on = [...new Set(ticked)].sort((x, y) => x - y);
    if (on.length !== ticked.length || on.some((i) => !Number.isInteger(i) || !a.groups[i])) return null;
    if (a.card) {
      if (!on.length || on.some((i) => a.groups[i].effect !== 'none')) return null;
      const mine = on.map((i) => a.groups[i].name);
      return { key: ['ticks', ...on.map((i) => i + 1)].join(' '), label: `Save: ${mine.join(', ')}`, answer: mine.join('; '), covers: `Ticked, ${on.length} of ${a.groups.length}.`, effect: 'none', ticked: mine };
    }
    const off = a.groups.filter((_, i) => !on.includes(i));
    const names = on.map((i) => a.groups[i].name);
    const part = (g) => `${g.name}${g.fact ? ` (${g.fact})` : ''}. What you'd lose: ${(g.lose || 'the item does not say').replace(/[.]$/, '')}.`;
    return {
      key: ['ticks', ...on.map((i) => i + 1)].join(' '),
      label: `Save: ${names.join(', ') || 'none of them'}`,
      answer: names.join('; ') || 'None of them',
      covers: (on.length ? `Ticked, ${on.length} of ${a.groups.length}: ${on.map((i) => part(a.groups[i])).join(' ')}` : `None of the ${a.groups.length} is ticked.`) + (off.length ? ` Not ticked: ${off.map((g) => g.name).join('; ')}.` : ''),
      effect: a.effect,
      ticked: names,
    };
  }

  /* ---------------- who is at work now, beside who was on the last reading ---------------- */
  const PILE = { blocked: 'Blocked', ready: 'Handed over', parked: 'Parked', done: 'Done', idle: 'Idle', past: 'Past runs' };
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
    const line = (a, i) => `${i + 1}. ${a.from}${a.item && a.item !== a.from ? ` (${a.item})` : ''}\n   Question: ${a.question}\n   Answer: ${a.answer}${a.words && a.words !== a.answer ? `\n   In my own words: ${a.words}` : ''}\n   What it covers: ${a.covers}${a.act === TYPED ? '\n   This one still needs my typed yes, above this block.' : ''}`;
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
  const ASKFILE = /(?:^|\/)(?:ask|question)-[\w.-]+\.(?:md|markdown)$/i;
  /** The files that hold a question of their own, by their names: "ask-..." and "question-...". */
  const askFiles = (text) => [...new Set(cut(String(text || '')).flatMap((p) => (p.t === 'file' ? [p.path] : String(p.t === 'code' ? p.code : '').match(FILE_AT) || [])).filter((f) => ASKFILE.test(f)))];
  /** The question at the top of such a file, as it stands there: its "Ask:" or "Question:" line, else its title, else nothing. */
  function askIn(text) {
    const lines = String(text || '').split('\n').map((l) => l.replace(/[*_]{2}/g, '').trim());
    const line = lines.map((l) => (/^(?:[-*]\s+)?(?:ask|question):\s*(.+\?)\s*$/i.exec(l) || [])[1]).find(Boolean);
    const title = (/^#+\s+(?:question:\s*)?(.+\?)\s*#*$/i.exec(lines.find((l) => /^#/.test(l)) || '') || [])[1];
    return str(line || title || '');
  }

  /** What a lane without a hand-off item asks: a question in its next step, or one in its report's first line. Else its next step as it stands, which asks nothing. */
  function ofLane(waits, line) {
    const next = str(waits);
    const said = str(line).replace(/^[A-Z][A-Z -]*\s*[|:]\s*/, '');
    const asks = (t) => read({ text: t, report: true }).asked;
    if (asks(next) || !asks(said)) return [next];
    const all = split(said);
    return all.every(asks) ? all : [said];
  }
  const STEP = '(?:next(?: step| action)?|what moves it(?: forward)?|moves it|(?:to )?unblock(?:ing)?|needs? (?:jonathan|from [a-z]+))';
  const STEPLINE = new RegExp('^[\\s>*_`#-]*' + STEP + '\\b[*_`]*\\s*[:\u2014-]', 'i');
  const STEPS = new RegExp('(?:^|[.;|]\\s+)[\\s>*_`#-]*(' + STEP + '\\b[*_`]*\\s*[:\u2014-][*_`]*\\s*(\\S.*?))(?=[.;]?\\s+(?:takes? it|moves it|link|re-?check)\\s*:|\\s\\|\\s|$)', 'gim');
  /** The line of a report that says what he does next, letter for letter with its label: the one the board read, else one that names him. */
  function stepIn(report, waits) {
    const plain = (t) => t.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
    const all = [...String(report || '').matchAll(STEPS)].map((m) => ({ whole: m[1].replace(/[*_`]{2}/g, '').trim(), step: m[2].replace(/[*_`]{2}/g, '').trim() }));
    const want = plain(str(waits)).slice(0, 120);
    return (want && all.find((x) => plain(x.step).startsWith(want) || (plain(x.step).length > 12 && want.startsWith(plain(x.step))))) || (waits ? null : all.find((x) => /\b(?:jonathan|you|your)\b/i.test(x.whole))) || null;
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
      const point = /^(?:[-*\u2022]|(\d{1,2})[.)])\s+(.*)$/.exec(s);
      const line = point ? point[2] : s;
      const turn = /^(.{2,90}?):\s+(.{1,160}?)\s*(?:->|\u2192|=>)\s*(.+)$/.exec(line);
      if (turn) out.push({ t: 'change', name: turn[1], before: turn[2], after: turn[3], more: '' });
      else if (point) out.push({ t: 'li', text: line, ...(point[1] ? { n: point[1] } : {}) });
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
    if (!a.asked || !['yesno', 'choice', 'several'].includes(a.kind)) return [];
    const out = [];
    if (!brief.about.length) out.push('what it is about');
    if (a.kind === 'several') {
      if (!a.groups.length) return [...out, 'the groups to pick from, each with its size, what you would lose and what is recommended'];
      for (const [k, words] of [['fact', 'the size or a fact of'], ['lose', 'what you would lose with'], ['pick', 'what is recommended for']]) {
        const none = a.groups.filter((g) => !g[k]).map((g) => g.name);
        if (none.length) out.push(`${words} ${none.join(', ')}`);
      }
      if (!a.risky) out.push('whether what you tick gets deleted, sent or paid for');
      return out;
    }
    const changes = brief.changes.flatMap((p) => blocks(p.text));
    if (!changes.length && !(a.kind === 'choice' && a.choices.every((c) => c.does))) out.push('what changes');
    else {
      // "four settings" are four, each by its name
      const m = /(?<!(?:request|pr|issue|page|step|lane|card|version|part|#) ?)\b(two|three|four|five|six|seven|eight|nine|ten|[2-9]|1\d)\s+(?:\w+\s+)?(settings|files|pages|options|values|modules|packages|rules|fields|accounts|things|changes)\b/i.exec(a.question);
      const want = m ? COUNT[m[1].toLowerCase()] || Number(m[1]) : 0;
      const named = changes.filter((b) => b.t !== 'p').length;
      if (want && named < want) out.push(`${named ? `all ${m[1].toLowerCase()} ${m[2]} by name (${named} ${named === 1 ? 'is' : 'are'} named)` : `the ${m[1].toLowerCase()} ${m[2]} by name`}`);
    }
    if (!brief.pick.length) out.push('what it recommends');
    else if (!a.why && !/\b(?:because|since|as it|so that)\b|[.,:;]\s+(?:\S+\s+){2}\S+/i.test(flat(brief.pick))) out.push('why it recommends that');
    return out;
  }
  const PATHS = /(?:[A-Za-z]:[\\/]|~|\.{1,2}(?=\/))?[\w@.~+-]*(?:[\\/]+[\w@.~+*-]*)+|[\w@-][\w@.-]*\.[A-Za-z][A-Za-z0-9]{0,5}\b/g;
  const ABOUT_PATHS = /^(?:files?|folders?|paths?|see|also|read|logs?|reports?|lines?|both|links?|plans?|questions?|briefs?|lists?|notes?|pages?|source|sources|here|details|full|whole|text|\d+|it|at|under)$/;
  /** A passage without the lines that are only an address or a file's place: where something lies does not say what it showed. Those files are handed back. */
  function told(text) {
    const files = [...new Set(cut(String(text || '')).flatMap((p) => (p.t === 'file' ? [p.path] : [])))];
    const kept = String(text || '').split('\n').filter((l) => {
      // what he does next has a place of its own
      if (STEPLINE.test(l)) return false;
      // a link with a name of its own says more than where it lies
      if (cut(l).some((p) => p.t === 'link' && p.label && meat(p.label).length)) return true;
      const bare = l.replace(URL_AT, ' ').replace(PATHS, ' ');
      if (bare === l || meat(bare).some((w) => !ABOUT_PATHS.test(w))) return true;
      return false;
    });
    return { text: kept.join('\n').trim(), files };
  }
  /** The question with everything that was found on it, and what nothing says: that is named beside the buttons, and locks none of them. */
  function judge(a, brief) {
    const b = { ...a.brief, ...brief };
    const files = [...a.files];
    for (const k of Object.keys(b)) {
      b[k] = b[k].map((p) => {
        const t = told(p.text);
        for (const f of t.files) if (!files.includes(f)) files.push(f);
        return { ...p, text: t.text };
      }).filter((p) => p.text);
    }
    b.council = b.council.filter((p) => !/^\W*(?:none\b|no council|no one|not run|not asked|n\/a)/i.test(p.text));
    const out = { ...a, brief: b, files };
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
    if (out.asked) {
      [out.verb, out.clear] = verbOf(out);
      if (!out.clear) [out.verb, out.clear] = ['Answer in your own words', true];
    }
    return out;
  }

  /* ---------------- the kinds a list of waiting items can be cut down to, the same on both boards ---------------- */
  const KINDS = [
    { key: 'session', name: 'A session waits for your answer' },
    { key: 'window', name: 'Waiting for your OK in its window' },
    { key: 'prompt', name: 'Prompts for NX-01' },
    { key: 'yesno', name: 'Yes or no' },
    { key: 'pick', name: 'Pick one' },
    { key: 'several', name: 'Pick which ones' },
    { key: 'copy', name: 'Something to copy' },
    { key: 'read', name: 'Read or look at' },
    { key: 'self', name: 'Sign in or do yourself' },
    { key: 'words', name: 'Answer in words' },
    { key: 'unclear', name: 'Needs more detail' },
    { key: 'noask', name: 'Without a question' },
    { key: 'said', name: 'Answered' },
  ];
  function kindOf(a) {
    if (!a.asked) return 'noask';
    if (a.card) return 'session';
    if (a.kind === 'window' || a.kind === 'prompt') return a.kind;
    if (a.kind === 'yesno') return 'yesno';
    if (a.kind === 'choice') return 'pick';
    if (a.kind === 'several') return 'several';
    if (/^(?:Read it|Look at it)$/.test(a.verb)) return 'read';
    return /in your own words|^Reply$/.test(a.verb) ? 'words' : 'self';
  }
  /** Whether an item asks him anything. Only those count as waiting on him; the others have a list and a number of their own. */
  const needsHim = (asks) => asks.some((a) => a.asked);
  /** Every kind an item fits. `answered[i]`: its question i has an answer that still stands; only the open ones count, until all have one. Answered items and items without a question are in no other kind. */
  function kindsOf(asks, answered) {
    const open = asks.filter((_, i) => !(answered && answered[i]));
    const stand = standOf(asks, answered);
    if (stand !== 'needs') return [stand];
    const mine = open.filter((a) => a.asked);
    const fits = new Set(mine.map(kindOf));
    if (mine.some((a) => a.copies.length)) fits.add('copy');
    if (mine.some((a) => a.missing.length)) fits.add('unclear');
    return KINDS.map((k) => k.key).filter((k) => fits.has(k));
  }

  /* ---------------- a session that waits for his OK in its own window ---------------- */
  /** It counts from here on: what is settled by itself in a moment never asked him. */
  const OK_AFTER = 10_000;
  /** One command that opens a session's window in the terminal, from outside it or from another of its windows. `at`: "lanes:kite-lane", with "-L name " in front for a server of its own. Empty when it has none. */
  function windowCommand(at) {
    const m = /^(-L [\w.-]{1,40} )?([\w.-]{1,40}:[\w.@-]{1,64})$/.exec(String(at || ''));
    return m ? `tmux ${m[1] || ''}attach -t '${m[2]}' || tmux ${m[1] || ''}switch-client -t '${m[2]}'` : '';
  }
  /** Where its window is, in words. */
  function windowWords(name, at, project) {
    const m = /([\w.-]+):([\w.@-]+)$/.exec(windowCommand(at) ? at : '');
    if (m) return `Its window is the tab "${m[2]}" in your "${m[1]}" terminal. The command below opens it.`;
    return `Which window it is in isn't known here, so there is no command for it. Look for the terminal or the editor where ${name} runs${project ? `, in ${project}` : ''}.`;
  }
  const WHY_NOT = {
    permission: "It's about running something, so it can't be answered from here. Say yes or no in its window.",
    held: 'A command of its was stopped before it ran, because it could do harm. Its window shows the command and what it would touch, and only your answer there counts.',
    unread: "It asks you a question of its own, and that question didn't reach this board, so it can't be shown or answered here. Its window has it.",
  };
  /**
   * That wait as one more thing that needs him. It has no buttons: he answers it in the window. `w`: its name, or {name, wants, type, at, project}:
   * what it wants in words, never a command; whether that is a permission, a command that was held, or a question that could not be read; and its window.
   */
  function atWindow(w) {
    const { name, wants, type, at, project } = typeof w === 'string' ? { name: w } : w;
    const words = type === 'unread' ? `${name} asks you something in its window` : `${name} is waiting for your OK in its window`;
    const a = judge(read({ text: words }));
    const open = windowCommand(at);
    const what = type === 'unread' ? '' : type === 'held' ? `Run a command that was stopped${str(wants) ? `: ${str(wants).replace(/[.]$/, '')}` : ''}.` : str(wants) ? `${cap(str(wants)).replace(/[.]$/, '')}.` : "It didn't say. Its window shows it.";
    return { ...a, wants: what, where: windowWords(name, at, project), open, kind: 'window', asked: true, clear: true, asksOpen: false, missing: [], steps: [], choices: [], groups: [], copies: [], links: [], files: [], question: words, short: words, rest: '', restParts: [], effect: 'none', effectWords: '', verb: 'Answer it in its window', note: WHY_NOT[type] || WHY_NOT.permission };
  }
  /** Who waits for it now, longest first. `list`: [{name, since}] in milliseconds. */
  const windowsNow = (list, now) => list.filter((w) => now - w.since >= OK_AFTER).sort((a, b) => a.since - b.since);

  /* ---------------- what a lane is for, in plain words ---------------- */
  const A_PATH = /(?:^|[\s(`"'\u201c])(?:~|\.{1,2}|[A-Za-z]:)?[\\/][\w@.~+-]+[\\/]\S*|(?:^|[\s(`"'\u201c])[\w@.~+-]+(?:\/[\w@.~+*-]+)*\/[\w@.~+-]*(?:\.[A-Za-z][A-Za-z0-9]{0,5}\b|\/(?=\s|$))/;
  const openQuote = (s) => (s.match(/"/g) || []).length % 2 === 1 || (s.match(/\u201c/g) || []).length > (s.match(/\u201d/g) || []).length;
  /** A job as it can stand under a name: as written, or its first plain sentence when it holds a file's path or a quote that was cut off. Empty when it has none. */
  function plainJob(text) {
    const s = str(text).replace(/\s+/g, ' ').trim();
    const bad = (x) => A_PATH.test(x) || openQuote(x);
    if (!bad(s)) return s;
    return s.split(/(?<=[.!?])\s+(?=["'(\u201c]?[A-Z0-9/~])/).find((x) => !bad(x) && !/[:,;\u2026]$/.test(x) && meat(x).length > 1) || '';
  }

  /* ---------------- one counting rule for every board ---------------- */
  /**
   * Where an item stands. 'needs': it asks him something that has no answer yet; only these are the number "needs you".
   * 'said': everything it asks has an answer that stands. 'noask': nothing in it asks him anything.
   */
  function standOf(asks, answered) {
    const open = asks.filter((a, i) => !(answered && answered[i]));
    if (!asks.length) return 'noask';
    if (!open.length) return 'said';
    return open.some((a) => a.asked) ? 'needs' : asks.some((a) => a.asked) ? 'said' : 'noask';
  }
  const HIM = 'Jonathan';
  const HUB_NAME = /^(?:the )?hub$|^nx-?01$/i;
  const NOT_SAID = /^(?:unknown|does not say|none named|the report does not say)/i;
  const A_DATE = new RegExp('^try again at\\b|\\b(?:until|not before|wakes?|resumes?|opens?|window|from)\\b[^.;|]{0,40}?\\b' + DAY, 'i');
  const WAITS_ON = (name) => new RegExp('\\b(?:waits? (?:for|on)|waiting (?:for|on)|after|until|once|blocked (?:by|on)|behind|needs)\\s+(?:the\\s+)?(?:lane\\s+)?' + name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\w-])', 'i');
  /**
   * What one blocked lane waits on, in one group only. `lane`: {name, who, waits, blocker} as the board read them, `lanes`: every lane's name,
   * `need`: what it asks him, {stand, words, typed}, when it does. `hub`: what the hub is called.
   * -> { key, group, moves }: `moves` is what gets it moving again, or that nobody says.
   */
  function waitsOn(lane, lanes, need, hub) {
    const said = (v) => (NOT_SAID.test(str(v)) ? '' : str(v));
    const waits = said(lane.waits);
    const why = said(lane.blocker);
    const who = said(lane.who);
    const nx = hub || 'The hub';
    const him = (moves) => ({ key: 'him', group: 'You', moves });
    if (need && need.stand === 'needs') return him(need.words);
    if (need && need.stand === 'said') return need.typed ? him('Your answer is saved and still needs your typed yes.') : { key: 'hub', group: nx, moves: `You answered. ${nx} has it next.` };
    if (who === HIM || (need && need.stand === 'noask')) return him(`${unsaid(nx)}${waits ? `. ${waits}` : '.'}`);
    const other = lanes.find((n) => n !== lane.name && n.length > 2 && WAITS_ON(n).test(`${waits} ${why}`));
    if (other) return { key: 'lane', group: 'Another lane', moves: waits || `It waits for ${other}.` };
    if (/^waiting on a window$/i.test(why) || A_DATE.test(waits)) return { key: 'date', group: 'A date', moves: waits || why };
    if (who && !HUB_NAME.test(who)) return { key: `person ${who.toLowerCase()}`, group: cap(who), moves: waits || `It waits for ${who}.` };
    if (who) return { key: 'hub', group: nx, moves: waits || why || `${nx} has the next step.` };
    if (waits && /^waiting on another lane/i.test(why)) return { key: 'lane', group: 'Another lane', moves: waits };
    return { key: 'unsaid', group: 'Not said', moves: waits || `Its report doesn't say what gets it moving.${why ? ` ${why}.` : ''}` };
  }
  const WAIT_ORDER = ['him', 'person', 'date', 'lane', 'hub', 'unsaid'];
  const placeIn = (key) => WAIT_ORDER.indexOf(key.split(' ')[0]);
  /** Every blocked lane in its one group: him first, then each person by name, a date, another lane, the hub, and what nobody says. `rows`: [{row, on}] with `on` from waitsOn. The groups hold exactly the rows. */
  function grouped(rows) {
    const by = new Map();
    for (const x of rows) {
      if (!by.has(x.on.key)) by.set(x.on.key, { key: x.on.key, name: x.on.group, rows: [] });
      by.get(x.on.key).rows.push(x);
    }
    return [...by.values()].sort((a, b) => placeIn(a.key) - placeIn(b.key) || a.name.localeCompare(b.name));
  }
  /** "14 lanes blocked: 3 with an open window, 11 without": one number, and what it is made of. */
  const TOLD_IT = /^read\s+(?:the\s+)?[`"']?(?:~|\/|L\/|[A-Z]:\\)\S+/i;
  /** What a lane is, in plain words, or '' when nobody said it. `text`: what the board gives as its purpose. Its own name said again tells nothing. */
  function whatIs(name, text) {
    const s = str(text).trim();
    if (!s || NOT_SAID.test(s) || TOLD_IT.test(s)) return '';
    const plain = plainJob(s);
    const own = new Set([...meat(str(name).replace(/[-_.]+/g, ' ')), 'lane', 'lanes', 'hub', 'session']);
    return meat(plain.toLowerCase().replace(/[-_.]+/g, ' ').replace(/\([^)]*\)/g, ' ')).some((w) => !own.has(w) && /[a-z]{3}/.test(w)) ? plain : '';
  }
  const ended = (s) => s.replace(/[\s.]+$/, '') + (/[?!]$/.test(s.trim()) ? '' : '.');
  /**
   * One stuck lane in plain words: what it is, why it is stuck, and what it needs and from whom. Nothing is guessed: what nobody said is named so.
   * `lane`: {name, for, line, blocker}, `on`: its place from waitsOn, `whats`: a Map from a lane's name to what it is, `hub`: what the hub is called.
   */
  function stuck(lane, on, whats, hub) {
    const nx = hub || 'The hub';
    const what = whatIs(lane.name, lane.for);
    const line = plainJob(str(lane.line).replace(/^[A-Z][A-Z -]*\s*[|:]\s*/, ''));
    const blocker = NOT_SAID.test(str(lane.blocker)) ? '' : str(lane.blocker);
    const same = (a, b) => a.toLowerCase().replace(/\W+/g, '') === b.toLowerCase().replace(/\W+/g, '');
    const why = line && !same(line, what) ? line : blocker;
    // another lane is never only its name
    let moves = str(on.moves);
    for (const [name, is] of whats || []) {
      if (!is || name === lane.name || name.length < 3) continue;
      moves = moves.replace(new RegExp('(?:\\b(?:the )?lane )?(?<![\\w-])' + name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\w-])', 'i'), `"${is.replace(/[.]$/, '')}" (${name})`);
    }
    const key = on.key.split(' ')[0];
    const not = ' Nothing is needed from you.';
    const needs = key === 'him' ? (/\?\W*$/.test(moves) ? `You: ${moves}` : ended(moves))
      : key === 'person' ? `${moves.toLowerCase().startsWith(on.group.toLowerCase()) ? '' : `${on.group}: `}${ended(moves)}${not}`
      : key === 'date' ? `Its time has to come: ${ended(moves)}${not}`
      : key === 'lane' ? `Other work first: ${ended(moves)}${not}`
      : key === 'hub' ? `${nx} has the next step: ${ended(moves)}${not}`
      : `${nx} hasn't said what it needs, or from whom.`;
    return { what: what || `${nx} hasn't said what this is`, said: !!what, why: why ? ended(why) : `${nx} hasn't said why.`, needs };
  }
  const OWN_NO = /^(\s*|[\s\S]*?\bAsk:\s*)(?:\*\*)?(?:(?:No\.?|Number|Question|Q)\s*#?|#)(\d{1,4})(?:\*\*)?\s*:\s*(?:\*\*)?\s*/i;
  /** The number that an item brings with it, "No 7: Should ..." or "Ask: No 7: Should ...", and its words without it. */
  function numbered(text) {
    const all = String(text || ''), m = OWN_NO.exec(all);
    return m && Number(m[2]) > 0 && m[0].length < all.length ? { no: Number(m[2]), text: m[1].replace(/^\s+$/, '') + all.slice(m[0].length) } : { text: all };
  }
  const blockedWords = (n, lit) => (!n ? 'nothing blocked' : `${n === 1 ? 'lane' : 'lanes'} blocked${lit === n ? '' : lit ? `: ${lit} with an open window, ${n - lit} without` : ', none with an open window'}`);
  /** The buttons whose answer needs his typed yes too. */
  const needsTyped = (list) => list.filter((b) => b.effect !== 'none' && b.key !== 'back');
  const TYPED_STATE = 'Saved, still needs your typed yes';

  globalThis.LaneAsk = { numbered, whatIs, stuck, atWindow, windowCommand, windowWords, windowsNow, OK_AFTER, plainJob, whereIs, inWords, toldIt, gap, askFiles, askIn, WORDS_ACT, TOLD_ACT, standOf, waitsOn, grouped, blockedWords, needsTyped, TYPED_STATE, headline, unsaid, needsHim, ticks, stepIn, told, read, split, judge, blocks, flat, gist, meat, toDo, ofLane, KINDS, kindOf, kindsOf, desks, labelled, cut, buttons, prompt, labelOf, effectOf, TYPED, EFFECT_WORDS, version: 1 };
})();
