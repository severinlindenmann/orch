/* ORCH-7008, round 3, draft H: what words do. One small rule set for every kind of card, in one place.
   It only reads the words and says what they mean; draft.js acts on it. No page needed: the table of sentences in
   the ticket's scripts (words.test.cjs) runs it with node.

   The rules, in order:
   1. A question is a question: nothing is answered, nothing is started.
   2. Small talk (thanks, no, never mind, not yet, leave it) records nothing and starts nothing.
   3. Words answer a card only with a clear, whole-word match and without "not / don't / wait / later / maybe".
      Negated or unclear: the card stays open and the helper asks back with the buttons.
   4. "ok, but ..." is a change, not an answer. "do it, but only ..." is the narrower version, as one button.
   5. Words never press a real act. An outcome in words (it works, it is broken) comes back as one button to confirm. */
(function (g) {
  'use strict';
  const norm = (t) => String(t || '').toLowerCase().replace(/[’‘`]/g, "'").replace(/[“”]/g, '"').replace(/\s+/g, ' ').trim();
  const bareOf = (low) => low.replace(/[.!…]+$/, '').replace(/^(?:please|pls|hey|oh|well|so|and|hm+|ok so|actually),?\s+/, '').replace(/,?\s*please$/, '').trim();
  const isQ = (low) => /\?\s*$/.test(low) || /^(why|what|how|is|are|can|could|does|do i|do we|do you|which|when|who|where|would|should)\b/.test(low);
  const NEG = /\b(?:not|no|never|nothing|neither|nor|without|don't|dont|doesn't|doesnt|didn't|didnt|won't|wont|can't|cant|cannot|isn't|isnt|shouldn't)\b/;
  const WAIT = /\b(?:wait|later|not yet|yet|hold on|(?:just|give me|one|in) (?:a )?(?:moment|second|sec|minute)|more time|not now|tomorrow|let me think|think about it|not sure|unsure|maybe|perhaps|i don't know|i do not know|dunno|no idea)\b/;
  const THANKS = /^(?:thanks|thank you|thanks a lot|many thanks|thank you very much|thx|ty|great,? thank you|great,? thanks|ok,? thanks|ok,? thank you|okay,? thanks|good,? thanks|perfect,? thanks|super|cool|wow|lovely|hello|hi|good morning|good evening|bye|see you|go on|i see|aha|right|all right|alright|hm+|:\)|👍)$/;
  const NOPE = /^(?:no|nope|nah|no thanks|no,? thank you|never ?mind|not yet|no,? not yet|not now|no,? not now|leave it|leave it off|leave it as it is|leave it like that|forget it|nothing|skip it|let it be|stop)$/;
  const ACCEPT = /^(?:yes|yes please|yep|yeah|ok|okay|sure|do it|yes,? do it|go ahead|go for it|take it|use it|the suggested|the suggested one|as you suggest|as suggested|your pick|you choose|agreed|sounds good|good|fine)$/;
  const DONE = /^(?:done|looks good|look good|looks fine|looks great|good|all good|fine|ok|okay|perfect|great|nice|that's it|that is it|it is good|it's good|good like this|good as it is)$/;
  const CHG = /\b(?:add|move|make|remove|take out|take off|put|change|show|write|swap|replace|drop|delete|shorten|shorter|longer|cut|turn|rename|set|bigger|smaller|larger|brighter|darker|cheaper|warmer|closer|sort|order|translate|try|ask|call|sign)\b/;
  const PRESS = /\b(?:put|go|make|set|switch)\b.*\blive\b|^(?:run|do|press|start|send|launch|publish)\b/;
  const BACK = /\btake (?:it|that|this|them) back\b|\btake back\b|\bundo\b|\boffline\b|\bput (?:it|them) back\b|\brevert\b|\bbring (?:it|them) back\b/;
  const FIX = /\b(?:fix|repair|mend)\b/;
  const WORKS = /\b(?:works|worked|it work|is working|paid|it is fine|it's fine|all good|success)\b/;
  const FAILS = /\b(?:broken|dark|error|fails|failed|refused|declined|stuck|dead|blank|frozen|nothing happens)\b/;
  const words = (s) => s.split(/[^a-z0-9']+/).filter(Boolean);
  const reEsc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const has = (low, name) => new RegExp('(?:^|[^a-z0-9])' + reEsc(name) + '(?:$|[^a-z0-9])').test(low);
  const thanksOff = (bare) => (THANKS.test(bare) ? bare : bare.replace(/,?\s*(?:thanks|thank you)$/, '').trim());
  /* "ok, but move the flight" -> ["ok", "move the flight"]; "b with the picture on top" -> ["b", "with the picture on top"] */
  function split(bare) {
    let m = bare.match(/^(.*?)[,;]?\s+but\s+(.+)$/); if (m) return [m[1].trim(), m[2].trim()];
    m = bare.match(/^([^,;]+)[,;]\s*(.+)$/); if (m) return [m[1].trim(), m[2].replace(/^(?:and|but)\s+/, '').trim()];
    m = bare.match(/^(.+?)\s+((?:with|and then|only)\s+.+)$/); if (m) return [m[1].trim(), m[2].trim()];
    return null;
  }
  const LEAD = '(?:(?:actually|then|ok|okay|rather|i take|i'+"'"+'ll take|i will take|take|let'+"'"+'s take|lets take|use|choose|pick|go with|i want|i choose|make it)\\s+)*';
  /* which answer do the words name? Only a clear, whole match counts; two answers named is not clear. */
  function pickOpt(head, opts) {
    if (!opts || !opts.length) return null;
    const named = opts.filter((o) => has(head, norm(o.name).replace(/^"|"$/g, '')));
    if (named.length === 1) return named[0]; if (named.length > 1) return null;
    let m = head.match(new RegExp('^' + LEAD + '(?:the\\s+)?(?:layout|option|number|version|answer)?\\s*([a-d])$'));
    if (!m) { const all = head.match(/\b(?:layout|option|version|answer)\s+([a-d])\b/g); if (all && new Set(all).size === 1) m = all[0].match(/([a-d])$/); }
    if (m) { const o = opts.find((x) => x.id === m[1]) || opts['abcd'.indexOf(m[1])]; if (o) return o; }
    m = head.match(new RegExp('^' + LEAD + '(?:the\\s+)?(first|second|third|fourth|last)(?:\\s+(?:one|option|layout|plan|answer))?$'));
    if (m) return m[1] === 'last' ? opts[opts.length - 1] : opts[['first', 'second', 'third', 'fourth'].indexOf(m[1])] || null;
    if (ACCEPT.test(head)) return opts.find((o) => o.sug) || null;
    if (words(head).length >= 2) { const part = opts.filter((o) => has(norm(o.name), head)); if (part.length === 1) return part[0]; }
    return null;
  }

  /* read(text, ctx) -> { do, ... }
     ctx: fam (decide|look|only|needs|none), kind, st (open|done), opts [{id,name,sug}], about (parts are pointed at),
          real (a real act was done), canFix (a check failed), asked (the helper asked what went wrong) */
  function read(text, ctx) {
    const low = norm(text); if (!low) return { do: 'none' };
    const bare = bareOf(low); const core = thanksOff(bare); const q = isQ(low);
    const neg = NEG.test(low); const wait = WAIT.test(low); const chg = CHG.test(low); const sp = split(core);
    const fam = ctx.fam || 'none'; const open = ctx.st === 'open';
    const small = THANKS.test(bare) ? 'thanks' : NOPE.test(bare) ? 'no' : '';
    if (q) return { do: 'ask' };
    if (ctx.about) { if (small) return { do: 'small', how: small }; if ((neg || wait) && !chg) return { do: 'unsure' }; return { do: 'change', text: text.trim() }; }
    if (fam === 'none') return small ? { do: 'small', how: small } : { do: 'note' };
    if (open && !ctx.changed && BACK.test(low) && words(bare).length <= 3) return { do: 'small', how: 'nothing' }; // nothing is done here yet, so there is nothing to take back

    if (fam === 'decide' || ctx.kind === 'blocked') {
      if (!open) { if (small || ACCEPT.test(core) || DONE.test(core)) return { do: 'small', how: small || 'thanks' }; const o = neg || wait ? null : pickOpt(sp ? sp[0] : core, ctx.opts); return o ? { do: 'offer', run: { t: 'repick', opt: o.id }, label: 'Change to ' + o.name } : { do: 'closed' }; }
      if (small === 'thanks') return { do: 'small', how: small };
      if (ctx.kind === 'ideas') { const nums = (low.match(/\d+/g) || []).map(Number); if (/\b(?:keep|take|only)\b/.test(low) && nums.length && !neg && !wait) return { do: 'sort', nums }; }
      if (small === 'no' || neg || wait) return chg && !FIX.test(low) && !wait && !/\b(?:use|take|choose|pick)\b/.test(low) ? { do: 'change', text: text.trim() } : { do: 'back' };
      if (sp) { const o = pickOpt(sp[0], ctx.opts); if (o) return /^only\b/.test(sp[1]) && ACCEPT.test(sp[0]) ? { do: 'offer', run: { t: 'narrow', opt: o.id, tail: sp[1] }, label: o.name + ', ' + sp[1] } : { do: 'pick', opt: o.id, more: sp[1] }; }
      const o = pickOpt(core, ctx.opts); if (o) return { do: 'pick', opt: o.id };
      if (ctx.kind === 'blocked') return words(core).length >= 2 ? { do: 'offer', run: { t: 'idea', text: text.trim() }, label: 'Try that' } : { do: 'back' };
      return chg ? { do: 'change', text: text.trim() } : { do: 'back' };
    }
    if (fam === 'look') {
      if (small) return { do: 'small', how: small };
      if (ctx.canFix && FIX.test(low)) return neg || wait ? { do: 'leave' } : { do: 'fix' };
      if (sp && (ACCEPT.test(sp[0]) || DONE.test(sp[0]))) return /^only\b/.test(sp[1]) ? { do: 'offer', run: { t: 'narrow', tail: sp[1] }, label: sp[1].charAt(0).toUpperCase() + sp[1].slice(1) } : { do: 'change', text: sp[1] };
      if (DONE.test(core) || ACCEPT.test(core)) return open ? { do: 'done' } : { do: 'small', how: 'thanks' };
      if ((neg || wait) && !chg) return open ? { do: 'unsure' } : { do: 'small', how: 'no' };
      if (!chg && words(core).length < (open ? 2 : 3)) return open ? { do: 'unsure' } : { do: 'small', how: 'thanks' };
      return { do: 'change', text: text.trim() };
    }
    if (fam === 'only') {
      if (!open) { if (ctx.real && BACK.test(low) && !neg) return { do: 'offer', run: { t: 'undo' }, label: ctx.undo || 'Take it back' }; return small || DONE.test(core) || ACCEPT.test(core) ? { do: 'small', how: small || 'thanks' } : { do: 'closed' }; }
      if (small === 'thanks') return { do: 'small', how: small };
      if (small === 'no' || ((neg || wait) && !chg)) return { do: 'leave' };
      if (sp && (ACCEPT.test(sp[0]) || PRESS.test(sp[0])) && /^only\b/.test(sp[1])) return { do: 'offer', run: { t: 'narrow', tail: sp[1] }, label: sp[1].charAt(0).toUpperCase() + sp[1].slice(1) };
      if (!neg && (PRESS.test(core) || ACCEPT.test(core))) return { do: 'nopress' };
      if ((neg || wait) && PRESS.test(core)) return { do: 'leave' };
      return chg || words(core).length >= 3 ? { do: 'change', text: text.trim() } : { do: 'unsure' };
    }
    if (fam === 'needs') { // try it yourself
      if (small) return { do: 'small', how: small };
      if (!open) return { do: 'closed' };
      if (ctx.asked) return { do: 'note', text: text.trim() };
      if (WORKS.test(low) && !neg) return { do: 'offer', run: { t: 'works' }, label: 'It works' };
      if ((neg && /\bwork/.test(low)) || FAILS.test(low)) return { do: 'offer', run: { t: 'fails', text: text.trim() }, label: 'It does not work' };
      return { do: 'unsure' };
    }
    return { do: 'note' };
  }

  /* Your helper: one answer for a batch, or finding a ticket by its title, its number or its words */
  const STOP = new Set(['where', 'is', 'are', 'the', 'my', 'a', 'an', 'of', 'for', 'to', 'it', 'me', 'show', 'find', 'open', 'ticket', 'tickets', 'chat', 'please', 'about', 'with', 'and', 'that', 'this', 'one', 'on', 'in', 'what', 'happened', 'how', 'does', 'do', 'i', 'you', 'can', 'see', 'go', 'look', 'at', 'up', 'which', 'who', 'has', 'have', 'was', 'there', 'any', 'new', 's']);
  const stem = (w) => w.replace(/'s$/, '').replace(/(?:ies)$/, 'y').replace(/(?:ation|ating|ated|ate|ing|ed|es|s)$/, '');
  const same = (a, b) => a === b || (a.length > 3 && b.length > 3 && (stem(a) === stem(b) || (stem(a).length > 4 && stem(b).startsWith(stem(a).slice(0, 6))) || (stem(b).length > 4 && stem(a).startsWith(stem(b).slice(0, 6)))));
  /* items: [{ id, title, key, text }] -> { hits: [ids], about } ; every word asked for must be there, titles before lines */
  function find(text, items) {
    const low = norm(text).replace(/[?.!]+$/, ''); const key = low.match(/\b[a-z]{2,5}-\d+\b/);
    if (key) return { hits: items.filter((x) => norm(x.key) === key[0]).map((x) => x.id), about: key[0].toUpperCase() };
    const want = words(low).filter((w) => !STOP.has(w)); if (!want.length) return { hits: [], about: '' };
    const score = (s) => { const ws = words(norm(s)); return want.filter((w) => ws.some((x) => same(w, x))).length; };
    const byTitle = items.map((x) => [x.id, score(x.title)]).filter((x) => x[1] === want.length || (want.length > 2 && x[1] >= want.length - 1 && x[1] >= 2));
    if (byTitle.length) { const best = Math.max.apply(null, byTitle.map((x) => x[1])); return { hits: byTitle.filter((x) => x[1] === best).map((x) => x[0]), about: want.join(' ') }; }
    const phrase = want.join(' '); // in the lines of a chat only the words together count
    return { hits: items.filter((x) => norm(x.text || '').includes(phrase)).map((x) => x.id), about: phrase, inText: true };
  }
  /* ctx: batch (the question from 4 tickets is open), n (how many tickets it is from) */
  function readMain(text, ctx) {
    const low = norm(text); if (!low) return { do: 'none' }; const bare = bareOf(low); const n = ctx.n || 4;
    if (THANKS.test(bare) || /^(?:never ?mind|not yet|not now|leave it|forget it|nothing)$/.test(bare)) return { do: 'small', how: 'thanks' };
    if (ctx.batch) {
      const all = bare.match(/^(yes|no)\b.*\b(?:all|every|each|four|them|\d)\b/);
      if (all && !WAIT.test(low) && !/\b(?:don't|dont|do not|never)\b/.test(low)) return { do: 'all', opt: all[1] };
      if (/^(?:yes|ok|okay|sure|do it|go ahead|yes please)$/.test(bare)) return { do: 'offer', run: { t: 'all', opt: 'yes' }, label: 'Yes for all ' + n };
      if (/^(?:no|nope|no thanks)$/.test(bare)) return { do: 'offer', run: { t: 'all', opt: 'no' }, label: 'No for all ' + n };
    } else if (/^(?:yes|no|ok|okay|nope|sure)$/.test(bare)) return { do: 'small', how: 'thanks' };
    if (/\b[a-z]{2,5}-\d+\b/.test(low)) return { do: 'find' };
    if (/\b(?:first|start|most important|important|holds? up|what now|what next)\b/.test(low)) return { do: 'first' };
    if (/\bwork(?:ing|s)?\b/.test(low) && !/\bnetwork\b/.test(low)) return { do: 'working' };
    if (/\b(?:how many|what waits|what is open|anything (?:new|waiting)|what is left)\b/.test(low)) return { do: 'count' };
    return words(low).some((w) => !STOP.has(w)) ? { do: 'find' } : { do: 'count' };
  }
  const api = { norm, isQ, read, readMain, find, pickOpt };
  g.d7008hWords = api; if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
