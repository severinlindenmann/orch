'use strict';
// What a message written in a ticket's chat means (ORCH-7040, draft H of ORCH-7008): one small rule set, English and
// German, no AI call. It only reads; pages/chatsaid.js acts on it. tests/chat_words.test.js measures it.
//   {do:'pick', id}   the words clearly name one answer of the open card (more: a wish that came with it)
//   {do:'ok'}         they clearly accept what is shown
//   {do:'start'}      a question or something to change: the helper has work
//   {do:'talk'}       everything else, and whenever it is not sure: nothing is answered, nothing is started
// Words never press a real act (put it live, run, merge, send): the cards that hold one are read as {do:'talk', press}.
const chatWordsLow = t => String(t || '').toLowerCase().replace(/[’‘`´]/g, "'").replace(/[“”„«»]/g, '"').replace(/ß/g, 'ss').replace(/\s+/g, ' ').trim()
  // the sign people leave out on a phone: "thats it", "ill look", "dont"
  .replace(/(?<![\p{L}'])(that|what|it|let|there)s(?![\p{L}'])/gu, "$1's").replace(/(?<![\p{L}'])ill(?![\p{L}'])/gu, "i'll").replace(/(?<![\p{L}'])im(?![\p{L}'])/gu, "i'm")
  .replace(/(?<![\p{L}'])(do|does|did|wo|ca|is|are|was|would|should|could)nt(?![\p{L}'])/gu, "$1n't");
// one pattern per meaning; \b knows no umlauts, so a word ends where no letter follows
const chatWordsAny = (...list) => new RegExp('(?<![\\p{L}\\p{N}])(?:' + list.join('|') + ')(?![\\p{L}\\p{N}])', 'u');
const chatWordsAll = (...list) => new RegExp('^(?:' + list.join('|') + ')$', 'u');
const CW_NOT = chatWordsAny("not", "no", "never", "neither", "nor", "don'?t", "doesn'?t", "didn'?t", "won'?t", "can'?t", "cannot", "isn'?t", "aren'?t", "wasn'?t", "wouldn'?t", "shouldn'?t", 'without',
  'nicht', 'nichts', 'nix', 'nie', 'niemals', 'kein(?:e|en|er|em|es)?', 'ohne', 'weder', 'nein', 'nee');
const CW_WAIT = chatWordsAny('wait', '(?<!(?:days?|weeks?|hours?|months?|minutes?) )later', 'yet', 'hold on', 'tomorrow', 'maybe', 'perhaps', 'not sure', 'unsure', 'dunno', 'no idea', 'let me (?:think|check|see|ask|show|talk|read|try)', 'think about it', 'i(?: wi|\')ll (?:think|check|ask|look|see|decide|tell)', 'i need to (?:think|check|ask)', 'next week', 'not now', 'in a (?:moment|minute|sec|second)', '(?:one|a|just a) (?:moment|minute|sec|second)', 'hmm*', 'probably', 'i guess', 'might',
  'warte?', 'wart mal', '(?<!(?:tage?|wochen?|stunden?|monate?|minuten?) )(?:später|spaeter)', 'morgen', 'vielleicht', 'evtl', 'eventuell', 'moment', 'unsicher', 'keine ahnung', 'weiss (?:noch )?nicht', 'muss (?:ich )?(?:noch |erst |mal |kurz )*(?:überlegen|schauen|fragen|nachdenken|prüfen|abklären)', 'ich (?:schau|überleg|frag|melde|prüf)\\p{L}*', 'noch nicht', 'nächste woche', 'gleich', "don'?t know",
  '(?:need to|have to|must|want to|let me|muss|müssen|möchte|will) (?:\\p{L}+ ){0,4}(?:check|talk|speak|ask|discuss|reden|sprechen|fragen|besprechen|abklären|nachfragen)', 'wahrscheinlich', 'glaub(?:e|s)?', 'bei gelegenheit',
  // what the person does with it, not what the helper should do
  "i(?:'ll| will|'m going to| am going to)(?! need| want)", '(?:want|need|have|going|like) to (?:show|use|print|read|send|share|see)', 'should (?:be|do)(?: \\p{L}+)? (?:fine|ok|okay|good|great|enough|it)', 'should (?:work|do)', 'ich (?:werde|nutze|benutze|verwende|nehme|druck|les|schick|zeig)\\p{L}*', 'wir (?:werden|nutzen|nehmen|verwenden)', 'sollte (?:so )?(?:passen|gehen|reichen|klappen)', '(?:schau|überleg|frag|melde|prüf|zeig|teste?)e? ich', 'i(?: wi|\')ll (?:show|test|try|read|get back|come back|let you know)');
const CW_THANKS = chatWordsAny('thanks', 'thank you', 'thx', 'ty', 'cheers', 'danke', 'dankeschön', 'merci', 'besten dank', 'vielen dank');
const CW_ASK = chatWordsAny('why', 'what', 'how', 'which', 'when', 'who', 'where', 'warum', 'wieso', 'weshalb', 'was', 'wie', 'welche[rsnm]?', 'wann', 'wer', 'wo', 'wohin', 'woher', 'wieviel');
const CW_ASK_START = chatWordsAll('(?:and |but |so |ok |und |aber |also )?(?:why|what|how|which|when|who|where|is|are|can|could|does|did|would|will|should|warum|wieso|weshalb|was|wie|welche[rsnm]?|wann|wer|wo|kann|kannst|könnte|könntest|könnten|gibt|gibts|hast|habt|soll|sollte|sollten|wird|machst|könnt) .+');
const CW_CHANGE = chatWordsAny('add', 'move', 'make', 'remove', 'take (?:out|off|away)', 'put', 'change', 'swap', 'replace', 'delete', 'shorten', 'shorter', 'longer', 'cut', 'rename', 'bigger', 'smaller', 'larger', 'brighter', 'darker', 'cheaper', 'earlier', 'sort', 'translate', 'fix', 'repair', 'correct', 'update', 'redo', 'use', 'try', 'check', 'show', 'need(?:s|ed)?', 'missing', 'wrong', 'broken', 'typo', 'instead', 'again', 'should', 'must', 'want', 'include', 'forgot', 'find', 'look (?:for|up|into)', 'send', 'book', 'write', 'set', 'bring', 'doesn\'?t (?:work|open|load|show|match)', 'not working',
  'füg(?:e|en)?', 'hinzufügen', 'ergänz\\p{L}*', 'mach(?:e|en|st)?', 'änder\\p{L}*', 'aender\\p{L}*', 'entfern\\p{L}*', 'lösch\\p{L}*', 'nimm', 'nehmen', 'ersetz\\p{L}*', 'tausch\\p{L}*', 'kürz\\p{L}*', 'länger', 'grösser', 'kleiner', 'heller', 'dunkler', 'billiger', 'günstiger', 'früher', 'sortier\\p{L}*', 'übersetz\\p{L}*', 'korrigier\\p{L}*', 'reparier\\p{L}*', 'prüf(?:e|en)?', 'zeig\\p{L}*', 'such\\p{L}*', 'schreib\\p{L}*', 'setz\\p{L}*', 'stell\\p{L}*', 'schick\\p{L}*', 'buch(?:e|en)?', 'fehl(?:t|en|er)?', 'falsch\\p{L}*', 'kaputt', 'stattdessen', 'statt', 'nochmal', 'noch ?mal', 'sollte\\p{L}*', 'soll', 'muss', 'müssen', 'brauch\\p{L}*', 'bitte noch', 'funktioniert nicht', 'geht nicht', 'vergessen', 'anpassen', 'stimmt nicht', 'passt nicht', 'schau\\p{L}*', 'guck\\p{L}*', 'pass\\p{L}* .+ an');
// "nothing to change" holds a change word and asks for none
const CW_NO_CHANGE = chatWordsAny('no need', 'nothing', "don'?t (?:change|touch|add) (?:anything|it|a thing)", 'do not (?:change|touch|add) (?:anything|it)', 'no (?:more |further |other )?(?:changes?|edits?|wishes)', 'nichts', 'nix', 'keine? (?:weiteren? |mehr )?(?:änderung(?:en)?|anpassung(?:en)?|wünsche)', 'nicht (?:mehr )?(?:ändern|anfassen)', 'thanks again', 'danke nochmal\\p{L}*');
// these words turn an answer into another one: "yes, but only in summer"
const CW_IF = chatWordsAny('only', 'if', 'unless', 'except', 'when', 'first', 'until', 'nur', 'wenn', 'falls', 'ausser', 'zuerst', 'erst', 'bis', 'sofern', 'solange');
const CW_PLEASE = chatWordsAny('please', 'pls', 'plz', 'bitte'), CW_LEAVE = chatWordsAny('leave', 'keep', 'close', 'stay', 'lass(?:en|t)?', 'behalte[nt]?', 'bleib\\p{L}*', 'schliess\\p{L}*', 'abschliess\\p{L}*');
const CW_YES = ['yes', 'yep', 'yeah', 'yup', 'y', 'ok', 'okay', 'k', 'sure', 'of course', 'absolutely', 'definitely', 'exactly', 'agreed', 'do it', 'do that', "let'?s do it", "let'?s do that", 'go ahead', 'go for it', 'sounds good', 'sounds great', 'fine', 'fine by me', 'fine with me', 'works for me', 'as you suggest(?:ed)?', 'as suggested', 'the suggested one', 'your suggestion', 'your pick',
  'ja', 'jep', 'jo', 'jup', 'klar', 'gerne', 'gern', 'sicher', 'natürlich', 'einverstanden', 'genau', 'passt', 'passt so', 'passt für mich', 'mach das', 'machen wir(?: so)?', 'so machen', 'mach so', 'in ordnung', 'wie vorgeschlagen', 'dein vorschlag', 'auf jeden fall'];
const CW_FINE = ['done', 'all done', 'looks (?:good|great|fine|perfect|right)(?: to me)?', 'look(?:s)? good', 'lgtm', 'all good', 'good', 'great', 'perfect', 'ok', 'okay', 'nice', 'excellent', 'awesome', 'love it', 'i love it', 'i like it', "that'?s it", "(?:it|that|this)(?:'?s| is) (?:good|great|perfect|fine|right|exactly (?:right|what i (?:wanted|needed)))", 'exactly what i (?:wanted|needed)', 'good like this', 'good as it is', 'ship it', 'approved', 'accepted', 'we can close (?:it|this)', 'you can close (?:it|this)', 'close (?:it|this)', 'nothing (?:else|more|to add)', 'no changes(?: needed)?', 'fine', 'great job', 'good job', 'great work', 'well done', '(?:i\'?m |am )?happy with (?:it|this|that)', 'that\'?s all', 'that is all', 'works for me', 'all set',
  'fertig', 'erledigt', 'passt', 'passt so', 'passt alles', 'alles (?:gut|super|perfekt|ok|okay|bestens|richtig)', 'sieht (?:gut|super|toll|perfekt) aus', 'perfekt', 'super', 'sehr gut', 'gut so', 'gut', 'so gut', 'genau so', 'genau richtig', 'gefällt mir', 'toll', 'top', 'prima', 'wunderbar', 'einwandfrei', 'kann (?:man |so )?(?:zu|geschlossen werden|weg)', 'kannst (?:du )?(?:so )?(?:abschliessen|schliessen|zumachen)', '(?:ich )?bin (?:sehr )?zufrieden(?: damit)?', 'das w(?:ä|a)rs?', 'das wär\'?s', 'das war\'?s', 'ist gut so', 'so lassen', 'kann so bleiben', 'abgenommen', 'nichts mehr(?: zu (?:tun|ändern))?', 'gute arbeit'];
const CW_FILL = chatWordsAll('(?:very |really |so |sehr |echt |wirklich |ganz |total |alles |das |it |this |that |from me|for me|von mir|für mich|now|jetzt|then|dann|really|bitte|please|pls|plz|thanks|thank you(?: so much| very much)?|thx|cheers|danke(?: dir| euch| schön| vielmals)?|merci(?: vielmal)?|vielen dank|besten dank|a lot|so much|guys|hey|hi|hallo|hoi|oh|ah|well|ok|okay|super|and|und|yes|ja|👍|🙏|🎉|😊|🙂|❤️|:\\)|;\\))+');
const CW_YES_ALL = chatWordsAll(...CW_YES), CW_FINE_ALL = chatWordsAll(...CW_FINE);
const CW_TAKE = "(?:(?:ok|okay|yes|ja|well|then|dann|also|actually|eigentlich|hm+|i(?:'ll| will|'d| would)?|we(?:'ll)?|ich|wir|let'?s|please|bitte|das|the|die|den|der|option|variante|version|layout|antwort|answer|nummer|number|take|use|choose|pick|go(?: with| for)?|prefer|like|want|rather|lieber|nehme|nehmen|nimm|nehm|wähle|will|möchte|würde|finde|find|best|am besten|gefällt mir|mit|for|für|with|vote|stimme|is|ist|it|its|it's|bin|i'm|pls|plz) )*";
const CW_TAIL = "(?: (?:one|please|pls|plz|bitte|thanks|danke|then|dann|for me|für mich|is (?:good|best|better|fine|nicer|great)|ist (?:gut|besser|am besten|super|schöner|ok)|nehmen|looks (?:good|best|better|great)|gefällt mir(?: besser| am besten)?|wins|sounds good|it is|and go|so))*";
const CW_NTH = [['first', '1st', 'erste[nrs]?'], ['second', '2nd', 'zweite[nrs]?'], ['third', '3rd', 'dritte[nrs]?'], ['fourth', '4th', 'vierte[nrs]?']];

const chatWordsEsc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
// the same words without small signs at the end, for a whole match
const chatWordsCore = low => low.replace(/[.!,;:…\s]+$/u, '').replace(/^[\s.,!-]+/u, '');
// "ok, but move the flight" -> ['ok', 'move the flight']: every place where the words can be cut in two
function chatWordsSplits(core) {
  const out = [];
  for (const m of core.matchAll(/(?:[,;.:!]*\s+(?:but|aber|jedoch|allerdings)\s+|\s*[,;.:!–]+\s+|\s+-\s+|\s+(?:and|und|with|mit|only|nur|just)\s+)/gu)) {
    const head = chatWordsCore(core.slice(0, m.index)), tail = chatWordsCore(core.slice(m.index + m[0].length));
    if (head && tail) out.push([head, tail, core.slice(m.index)]);
  }
  return out;
}
// nothing but politeness around it ("perfect, thanks a lot")
const chatWordsPolite = s => !s || CW_FILL.test(s + ' ') || CW_FILL.test(s);
const CW_LEAD = /^(?:ok|okay|yes|yep|yeah|ja|oh|wow|super|great|so|well|na|hey|hi|thanks|danke|merci|das|it|this) (?=\S)/u;
const CW_END = / (?:thanks|thank you|thx|danke|merci|so much|a lot|vielmals|dir|euch|please|pls|plz|bitte|from me|von mir|for me|für mich|now|jetzt|then|dann|👍|🙏|🎉|😊|🙂|❤️|:\))$/u;
function chatWordsIs(all, core) {
  const said = clause => {
    for (let a = clause; ; a = a.replace(CW_LEAD, '')) {
      for (let b = a; ; b = b.replace(CW_END, '')) { if (all.test(b)) return true; if (!CW_END.test(b)) break; }
      if (!CW_LEAD.test(a)) return false;
    }
  };
  const clauses = core.split(/\s*[,;.!–]+\s*|\s+-\s+/u).filter(Boolean);
  return said(core) || (clauses.some(said) && clauses.every(c => said(c) || chatWordsPolite(c)));
}
// Which answer do the words name? One clear, whole name; two named is not clear. opts: [{id, name, suggested}]
function chatWordsPick(core, opts) {
  const list = opts.map(o => ({id:o.id, name:chatWordsCore(chatWordsLow(o.name || o.id)), suggested:!!o.suggested}));
  const hit = re => new RegExp('^' + CW_TAKE + '(?:' + re + ')' + CW_TAIL + '$', 'u').test(core);
  const named = list.filter(o => o.name.length > 1 && hit(chatWordsEsc(o.name)));
  if (named.length === 1) return named[0];
  const letters = list.filter((o, i) => hit('\\(?' + (o.id.length === 1 ? chatWordsEsc(String(o.id).toLowerCase()) : 'abcdefghijkl'[i]) + '\\)?'));
  if (letters.length === 1 && !(core === 'a' && list.length === 1)) return letters[0];
  const nth = list.filter((o, i) => CW_NTH[i] && hit(CW_NTH[i].join('|')) || (i === list.length - 1 && list.length > 1 && hit('last|letzte[nrs]?')));
  if (nth.length === 1) return nth[0];
  // the name said in part ("list on top", "pictures"): every word is one of exactly one answer's name
  const words = core.replace(new RegExp('^' + CW_TAKE, 'u'), '').split(/[^\p{L}\p{N}]+/u).filter(Boolean), small = new Set(['the', 'one', 'on', 'only', 'yes', 'no', 'a', 'every', 'top', 'please']);
  if (words.some(w => w.length > 2 && !small.has(w))) {
    const part = list.filter(o => { const own = o.name.split(/[^\p{L}\p{N}]+/u); return words.every(w => own.includes(w) || ['the', 'one', 'please'].includes(w)); });
    if (part.length === 1) return part[0];
  }
  return null;
}
// the words only this answer's name has
function chatWordsUnique(id, opts) {
  const of = o => chatWordsLow(o.name || o.id).split(/[^\p{L}\p{N}]+/u).filter(w => w.length > 2), rest = new Set(opts.filter(o => o.id !== id).flatMap(of));
  return of(opts.find(o => o.id === id)).filter(w => !rest.has(w) && !['yes', 'the', 'only', 'nur', 'und', 'and'].includes(w)).map(chatWordsEsc);
}
const chatWordsYesNo = (opts, word) => opts.filter(o => new RegExp('^(?:' + word + ')(?![\\p{L}\\p{N}])', 'u').test(chatWordsLow(o.name || o.id)));

/* read(text, ctx): ctx.on = what stands open in this chat:
     'decide' (opts: its answers), 'look' (something to look at), 'result' (finished, waits for you), 'closed', 'act' (only
     its button does it), 'needs' (your hands, or a helper that is stuck) or '' (nothing waits) */
function chatWordsRead(text, ctx = {}) {
  const low = chatWordsLow(text), core = chatWordsCore(low), on = ctx.on || '';
  if (!core) return {do:'talk'};
  if (!on) return {do:'start'};  // nothing waits and nothing is finished: the words go to the helper as always
  if (on === 'act' || on === 'needs') return {do:'talk', press:on === 'act'};
  const asks = /\?/.test(low) || CW_ASK_START.test(core), not = CW_NOT.test(core), wait = CW_WAIT.test(core), none = CW_NO_CHANGE.test(core), change = !none && CW_CHANGE.test(core);
  if (on === 'decide') {
    const opts = ctx.opts || [], one = s => {
      const named = chatWordsPick(s, opts);
      if (named) return named;
      if (chatWordsIs(CW_YES_ALL, s)) { const yes = chatWordsYesNo(opts, 'yes|ja'); return yes.length === 1 ? yes[0] : yes.length ? null : opts.find(o => o.suggested) || null; }
      if (/^(?:no|nope|nein|nee|nö)(?: (?:thanks|thank you|danke|please|bitte))?$/u.test(s)) { const no = chatWordsYesNo(opts, 'no|nein'); return no.length === 1 ? no[0] : null; }
      return null;
    };
    if (asks || wait) return {do:'talk'};
    const whole = one(core);
    if (whole) return {do:'pick', id:whole.id};
    // "not the map, the list": the one clause that says no to nothing, when no other clause names the same answer
    const clauses = core.split(/\s*[,;.]+\s*/u).filter(Boolean), yes = clauses.filter(c => !CW_NOT.test(c));
    if (clauses.length > 1 && yes.length === 1) {
      const only = one(yes[0]), no = clauses.filter(c => c !== yes[0]);
      const own = only ? chatWordsUnique(only.id, opts) : [];
      if (only && !chatWordsIs(CW_YES_ALL, yes[0]) && !no.some(c => own.some(w => chatWordsAny(w).test(c)))) return {do:'pick', id:only.id};
    }
    for (const [h, t, rest] of chatWordsSplits(core)) {
      const head = one(h), tail = one(t), yes = chatWordsIs(CW_YES_ALL, h);
      if (head && (chatWordsPolite(t) || tail?.id === head.id)) return {do:'pick', id:head.id};
      // "yes, B": a plain yes before a named answer
      if (tail && (yes || chatWordsPolite(h)) && !chatWordsIs(CW_YES_ALL, t)) return {do:'pick', id:tail.id};
      // "B, but with the list on top": an answer that was named, and a wish. Not when the rest names another one, says no or
      // sets a condition ("yes, but only in summer"); a plain yes with more behind it is not clear
      const other = head && opts.some(o => o.id !== head.id && chatWordsUnique(o.id, opts).some(w => chatWordsAny(w).test(t)));
      if (head && !yes && !tail && !other && !CW_NOT.test(t) && !CW_IF.test(rest)) return {do:'pick', id:head.id, more:t};
    }
    return {do:'talk'};
  }
  // something to look at, a finished result, a closed ticket
  const fine = !asks && !wait && !change && (chatWordsIs(CW_FINE_ALL, core) || (none && core.split(/\s*[,;.!]+\s*/u).some(p => CW_FINE_ALL.test(p))));
  if (fine) return on === 'closed' ? {do:'talk'} : {do:'ok'};
  if (wait && !asks) return {do:'talk'};
  if (chatWordsPolite(core)) return {do:'talk'};
  // "also for June, please": please with something to do; not "please leave it like this"
  if (!asks && !change && !none && CW_PLEASE.test(core) && !CW_LEAVE.test(core) && !CW_NOT.test(core)) return {do:'start'};
  if (asks) return {do:'start'};
  if (change) return {do:'start'};
  return {do:'talk'};
}
if (typeof module === 'object' && module.exports) module.exports = {chatWordsRead, chatWordsPick, chatWordsLow};
