/* ORCH-7008, round 3, draft H: one chat that holds every kind of review card, in three sizes (in the chat, Beside,
   Whole screen). One data block, one pretend helper (its word rules are in words.js), one card frame; h.html and cards.html draw
   with the same parts.
   Everything here is invented demo data and a simulation: no helper runs, nothing is saved. */
(function () {
  'use strict';
  const WORDS = window.d7008hWords; // what words mean: one rule set, in words.js
  const PAGE = document.body.dataset.page || 'h';
  const root = document.getElementById('d7008h');
  const ic = (n, s) => window.icon(n, s || 16);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const Q = new URLSearchParams(location.search);
  const S = Q.get('s') || '';
  const NOW = '18:06';
  const phone = () => window.matchMedia('(max-width:720px)').matches;
  const narrow = () => window.matchMedia('(max-width:960px)').matches; // one thing at a time: the list or the chat
  const calm = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const act = (a, id, arg) => ' data-act="' + a + '"' + (id != null ? ' data-id="' + esc(id) + '"' : '') + (arg != null ? ' data-arg="' + esc(arg) + '"' : '');
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
  const listWords = (a) => a.length < 2 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1];
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  let frozen = false; // a state by address is built at once, without waiting
  const later = (fn, ms) => { if (frozen) fn(); else setTimeout(fn, ms); };

  /* ================= the four families and the fourteen kinds ================= */
  const FAM = { decide: 'Decide', look: 'Look', only: 'Only you', needs: 'Needs you' };
  const KIND = { // kind -> [family, the name on the card]
    question: ['decide', 'Question'], choice: ['decide', 'Choice'], ideas: ['decide', 'Ideas'], beforeafter: ['decide', 'Before and after'], words: ['decide', 'Changed words'],
    result: ['look', 'Result'], tests: ['look', 'Result'], pictures: ['look', 'Pictures'], document: ['look', 'Document'], numbers: ['look', 'Numbers'],
    live: ['only', 'Put it live'], run: ['only', 'Run it'], try: ['needs', 'Try it yourself'], blocked: ['needs', 'Blocked'],
    same: ['decide', 'Question'], set: ['look', 'Pictures'], // only in Your helper
  };
  const KINDS = ['question', 'choice', 'ideas', 'beforeafter', 'pictures', 'document', 'result', 'words', 'numbers', 'tests', 'live', 'run', 'try', 'blocked'];
  const SEVEN = ['question', 'choice', 'blocked', 'live', 'result']; // with the two batches in Your helper: the 7 that wait
  const fam = (c) => KIND[c.kind][0];
  const MANY = Q.get('v') === '41' || S === 'volume' || (KINDS.includes(S.split('-')[0]) && !SEVEN.includes(S.split('-')[0])) || ['two', 'timed'].includes(S) || PAGE === 'cards';


  /* ================= drawings (svg; token colours through classes, photos are their own svg files) ================= */
  const svg = (w, h, inner, cls, label) => '<svg class="d-pic ' + (cls || '') + '" viewBox="0 0 ' + w + ' ' + h + '" ' + (label ? 'role="img" aria-label="' + esc(label) + '"' : 'aria-hidden="true"') + '>' + inner + '</svg>';
  const r = (x, y, w, h, c, rx) => '<rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" rx="' + (rx == null ? 2 : rx) + '" class="' + c + '"/>';
  const tx = (x, y, s, t, c, o) => '<text x="' + x + '" y="' + y + '" font-size="' + s + '" class="' + (c || 'p-t') + '"' + (o || '') + '>' + esc(t) + '</text>';
  const im = (n, x, y, w, h) => '<svg x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" viewBox="0 0 320 200" preserveAspectRatio="xMidYMid slice"><image href="pics/p' + n + '.svg" width="320" height="200"/></svg>';
  const TRIP3 = [['Sicily week', 'from CHF 888', 1], ['Lisbon weekend', 'from CHF 420', 5], ['Madeira on foot', 'from CHF 760', 8], ['Porto and the Douro', 'from CHF 540', 4]];
  /* a page layout with real words and small photos; it also says which areas you can point at */
  function layoutDraw(v, variant) {
    const z = []; let y = 26;
    let s = r(0, 0, 320, 200, 'p-bg', 0) + r(0, 0, 320, 20, 'p-1', 0) + tx(12, 13.5, 8, 'Pilatus Travel') + tx(222, 13.5, 7, 'Trips', 'p-tm') + tx(250, 13.5, 7, 'About us', 'p-tm') + tx(288, 13.5, 7, 'Visit', 'p-tm');
    const hero = (h) => { s += im(1, 12, y, 296, h) + r(12, y + h - 24, 296, 24, 'p-shade', 0) + tx(20, y + h - 8, 11, 'A week in Sicily', 'p-on') + tx(300, y + h - 8, 8, 'from CHF 888', 'p-on', ' text-anchor="end"'); z.push({ n: 'the picture on top', x: 12, y, w: 296, h }); y += h + 6; };
    const head = () => { s += tx(12, y + 11, 10, 'Trips this spring'); y += 18; };
    const cols = (n, photo, one) => { const w = (296 - (n - 1) * 8) / n; const h = 194 - y;
      TRIP3.slice(0, n).forEach((t, i) => { const x = 12 + i * (w + 8); const ph = photo ? Math.round(h * 0.55) : 0;
        s += r(x, y, w, h, 'p-1', 3) + (ph ? im(t[2], x, y, w, ph) : '') + tx(x + 7, y + ph + 15, 8.5, t[0]) + tx(x + 7, y + ph + 27, 7.5, t[1], 'p-tm') + (h - ph > 46 ? r(x + 7, y + h - 18, 40, 11, i === 0 ? 'p-acc' : 'p-2', 3) + tx(x + 27, y + h - 10, 6.5, 'See it', i === 0 ? 'p-onacc' : 'p-tm', ' text-anchor="middle"') : '');
        if (!one) z.push({ n: 'the ' + ['first', 'second', 'third'][i] + ' column', x, y, w, h }); });
      if (one) z.push({ n: one, x: 12, y, w: 296, h }); };
    const rows = (n) => { const h = (194 - y - (n - 1) * 4) / n;
      TRIP3.slice(0, n).forEach((t, i) => { const yy = y + i * (h + 4); s += r(12, yy, 296, h, 'p-1', 3) + im(t[2], 12, yy, Math.round(h * 1.5), h) + tx(22 + h * 1.5, yy + h / 2 - 1, 8.5, t[0]) + tx(22 + h * 1.5, yy + h / 2 + 10, 7.5, ['7 days, flight and ferry', '3 days, flight and hotel', '6 days, walking with a guide', '5 days, train and boat'][i], 'p-tm') + tx(300, yy + h / 2 + 3, 8, t[1], 'p-t', ' text-anchor="end"'); });
      z.push({ n: 'the first row', x: 12, y, w: 296, h }); z.push({ n: 'the list', x: 12, y: y + h + 4, w: 296, h: 194 - y - h - 4 }); };
    if (v === 'a') { if (variant === 'top') { hero(58); cols(3, false); } else { head(); cols(variant === 'two' ? 2 : 3, true); } }
    else if (v === 'b') { if (variant === 'top') { hero(58); rows(2); } else { head(); rows(3); } }
    else if (variant === 'none') { head(); cols(3, false, 'the three cards'); }
    else { hero(variant === 'big' ? 118 : 88); cols(3, false, 'the three cards'); }
    return { s, z };
  }
  const layoutPic = (o, label) => svg(320, 200, layoutDraw(o.id, o.v).s, 'd-layout', label);
  /* the way on a map: coast lines, and names that keep clear of the dots */
  function mapPic(label, ferry, extra) {
    return svg(320, 200, r(0, 0, 320, 200, 'p-sea', 0) +
      '<path class="p-land" d="M148 0L160 14 176 24 188 40 198 52 216 60 228 80 242 94 252 118 262 146 252 166 260 178 274 170 282 150 300 158 320 146V0z"/><path class="p-land" d="M88 150L104 144 124 147 150 151 186 156 216 158 208 178 190 200H120L100 178 84 164z"/>' +
      '<path class="p-coast" d="M148 0L160 14 176 24 188 40 198 52 216 60 228 80 242 94 252 118 262 146 252 166 260 178 274 170 282 150 300 158 320 146M88 150L104 144 124 147 150 151 186 156 216 158 208 178 190 200M120 200L100 178 84 164 88 150"/>' +
      tx(250, 40, 9, 'Italy', 'p-geo') + tx(150, 184, 9, 'Sicily', 'p-geo') + tx(48, 84, 8, 'Tyrrhenian Sea', 'p-geo p-geo--sea') +
      '<path class="p-route" d="M198 52C168 84 140 108 124 147"/><circle class="p-dot" cx="198" cy="52" r="4.5"/><circle class="p-dot" cx="124" cy="147" r="4.5"/>' +
      tx(210, 48, 10, 'Naples') + tx(70, 140, 10, 'Palermo') + r(96, 88, 78, 16, 'p-tag', 8) + tx(135, 99.5, 8, ferry || 'night ferry', 'p-t', ' text-anchor="middle"') + (extra || ''), 'd-map', label);
  }
  const MAPSPOT = [{ x: 182, y: 24, w: 84, h: 49 }, { x: 88, y: 73, w: 94, h: 48 }, { x: 58, y: 121, w: 86, h: 49 }];
  /* a price tag as it hangs in the window */
  function tagPic(after, label, extra, t) {
    t = t || {}; const name = t.name || 'A week in Sicily'; const big = t.big == null ? 1 : t.big;
    return svg(320, 200, r(0, 0, 320, 200, 'p-wall', 0) + '<path class="p-string" d="M160 0C158 10 162 16 160 26"/>' + '<path class="p-paper-sh" d="M76 34h176a6 6 0 0 1 6 6v140a6 6 0 0 1-6 6H76a6 6 0 0 1-6-6V40a6 6 0 0 1 6-6z"/>' +
      '<path class="p-paper" d="M74 30h172a6 6 0 0 1 6 6v140a6 6 0 0 1-6 6H74a6 6 0 0 1-6-6V36a6 6 0 0 1 6-6z"/><rect class="p-rule" x="76" y="38" width="168" height="136" rx="3"/><circle class="p-hole" cx="160" cy="46" r="4"/>' +
      tx(160, 78, 13, name, 'p-ink p-serif', ' text-anchor="middle"') + r(130, 88, 60, 1, 'p-ink-l', 0) +
      (after ? (t.noold ? '' : tx(160, 112, 12, 'CHF 980', 'p-ink-m', ' text-anchor="middle"') + r(134, 107.5, 52, 1.4, 'p-ink-m', 0)) + tx(160, t.noold ? 140 : 152, [26, 32, 40][big], 'CHF 888', 'p-ink p-price', ' text-anchor="middle"')
        : tx(160, 124, 16, 'CHF 888', 'p-ink', ' text-anchor="middle"')) + tx(160, 168, 7, 'per person · 7 days · flight, ferry and hotel', 'p-ink-m', ' text-anchor="middle"') + (extra || ''), 'd-tagpic', label);
  }
  const TAGSPOT = [{ n: 'the name', x: 82, y: 46, w: 156, h: 42 }, { n: 'the old price', x: 82, y: 88, w: 156, h: 42 }, { n: 'the price', x: 82, y: 130, w: 156, h: 44 }];
  /* photos: eight drawn ones, each at three times of day and six of them closer, for thirty */
  const PLACE = ['Harbour', 'Old town lane', 'Market stall', 'Ferry deck', 'Cathedral square', 'Beach', 'Hotel front', 'Lemon grove'];
  const PHOTOS = Array.from({ length: 30 }, (x, i) => PLACE[i % 8] + ', ' + (i < 24 ? ['morning', 'noon', 'evening'][Math.floor(i / 8)] : 'closer'));
  const photo = (i, look) => '<img class="d-pic d-ph" src="pics/p' + (i % 8 + 1) + '.svg" alt="" data-t="' + (i < 24 ? ['morning', 'noon', 'evening'][Math.floor(i / 8)] : 'closer') + '"' + (look ? ' data-look="' + look + '"' : '') + '>';
  /* a window poster: the picture, the name, the price in a round seal */
  const POSTER = [1, 5, 8, 4, 2];
  function posterPic(c, i, label, extra) {
    return svg(320, 200, r(0, 0, 320, 200, 'p-wall', 0) + r(101, 11, 124, 182, 'p-paper-sh', 2) + r(98, 8, 124, 182, 'p-paper', 2) + im(POSTER[i], 104, 14, 112, 112) +
      tx(160, 146, 12, c.names[i], 'p-ink p-serif', ' text-anchor="middle"') + tx(160, 160, 7, ['7 days by flight and ferry', '3 days in the old town', '6 days with a guide', '5 days by train and boat', '4 days among orange trees'][i], 'p-ink-m', ' text-anchor="middle"') +
      '<circle class="p-seal" cx="196" cy="112" r="19"/>' + tx(196, 108, 6.5, 'from CHF', 'p-on', ' text-anchor="middle"') + tx(196, 120, 11, String(480 + i * 102), 'p-on p-price', ' text-anchor="middle"') + tx(160, 180, 6.5, 'Pilatus Travel · Hirschengraben 12', 'p-ink-m', ' text-anchor="middle"') + (extra || ''), 'd-poster', label);
  }
  const POSTERSPOT = [{ n: 'the picture', x: 104, y: 14, w: 70, h: 112 }, { n: 'the name', x: 104, y: 132, w: 112, h: 32 }, { n: 'the price tag', x: 174, y: 90, w: 44, h: 44 }];
  const readerPic = (extra) => svg(320, 200, r(0, 0, 320, 200, 'p-wall', 0) + r(114, 24, 100, 164, 'p-paper-sh', 12) + r(110, 18, 100, 164, 'p-2', 12) + r(120, 30, 80, 48, 'p-sea', 4) + tx(160, 52, 12, 'Paid', 'p-t', ' text-anchor="middle"') + tx(160, 66, 8, 'CHF 1.00', 'p-tm', ' text-anchor="middle"') +
    [0, 1, 2, 3].map((y) => [0, 1, 2].map((x) => r(124 + x * 26, 90 + y * 20, 20, 14, 'p-bg', 3) + tx(134 + x * 26, 100 + y * 20, 7, y < 3 ? String(y * 3 + x + 1) : ['C', '0', 'OK'][x], 'p-tm', ' text-anchor="middle"')).join('')).join('') + r(144, 172, 32, 4, 'p-3', 2) + (extra || ''), '', 'The card reader');

  /* ================= the demo data ================= */
  const T = {}; const ORDER = []; const C = {};
  function chat(id, kind, key, title, o) { T[id] = Object.assign({ id, kind, key, title, lines: [], state: 'quiet', listed: true }, o || {}); ORDER.push(id); return T[id]; }
  function card(id, kind, chatId, o) { C[id] = Object.assign({ id, kind, chat: chatId, st: 'open', v: 1, notes: {}, chg: {}, flash: {} }, o || {}); if (chatId) T[chatId].lines.push({ k: 'card', id }); return C[id]; }
  const say = (id, text, o) => { T[id].lines.push(Object.assign({ k: 'h', text }, o || {})); };

  chat('main', 'helper', '', 'Your helper');
  chat('home', 'epic', 'PIL-40', 'New Home page', { state: 'work', lead: true, why: '3 tickets · 1 holds up the others' });
  chat('shop', 'space', '', 'Shop move', { lead: true, why: '4 tickets · the move is on 1 March' });
  chat('sale', 'space', '', 'Spring sale', { lead: true, why: '3 tickets' });

  chat('choice', 'ticket', 'PIL-44', 'Build the layout', { parent: 'home' });
  say('choice', 'The words and three layouts are ready. Two tickets wait for this one.');
  card('choice', 'choice', 'choice', {
    holds: 'holds up 2 tickets', say: 'Which layout do we build?',
    opts: [{ id: 'a', name: 'Layout A', say: 'Three columns', sug: true, v: '' }, { id: 'b', name: 'Layout B', say: 'One list', v: '' }, { id: 'c', name: 'Layout C', say: 'Picture on top', v: '' }],
    talk: 'I would take Layout A: on a wide screen all three groups stay in view, and on a phone they stack in the same order. B reads calmer but hides what waits below the fold.',
  });


  chat('result', 'ticket', 'PIL-21', 'Trip page: Naples to Palermo');
  T.result.lines.push({ k: 'me', text: 'Make a page for the Sicily week: flight, ferry, one hotel.', t: 'yesterday 16:40' });
  say('result', 'Done, have a look.');
  card('result', 'result', 'result', {
    say: 'The page for the Sicily week, with prices from today.', ferry: 'night ferry',
    parts: [{ id: 'flight', n: 'the flight', a: 'Flight Zurich to Naples', b: 'Sat 14 June, 08:40', chf: 186, why: 'It is the only direct flight that Saturday.' },
      { id: 'ferry', n: 'the night ferry', a: 'Night ferry Naples to Palermo', b: 'Sat 20:15, arrives Sun 06:30 · cabin for two', chf: 148, why: 'It saves one hotel night. The day ferry is CHF 96, but it costs a day of the week.' },
      { id: 'hotel', n: 'the hotel', a: 'Hotel Sole, Palermo', b: '3 nights · room only · 12 minutes from the port', chf: 390, why: 'It is the cheapest with good marks. Albergo Molo is at the port and has breakfast, for CHF 48 more.' },
      { id: 'home', n: 'the flight home', a: 'Flight Palermo to Zurich', b: 'Wed 18 June, 17:05', chf: 164, why: 'The 17:05 leaves the morning free for the market.' }],
    talk: 'The night ferry is CHF 148 for a cabin for two. The day ferry is CHF 96, but it costs a day of the week.',
  });
  chat('question', 'ticket', 'PIL-30', 'Phone bill: find a cheaper plan');
  say('question', 'I compared four plans. One thing the bills don’t tell me for sure.');
  card('question', 'question', 'question', {
    holds: 'stopped until you answer', say: 'How much data do you use in a month?', facts: ['Your plan renews on 15 January.', 'The last three bills show 7, 9 and 12 GB.'],
    opts: [{ id: 'low', name: 'Under 5 GB' }, { id: 'mid', name: '5 to 20 GB', sug: true }, { id: 'high', name: 'More than 20 GB' }],
    parts: [{ n: 'the renewal date', a: 'Your plan renews on 15 January', b: 'From the contract you signed last January' }, { n: 'the last three bills', a: '7, 9 and 12 GB used', b: 'From the bills of October, November and December' }, { n: 'the four plans', a: 'Four plans compared', b: 'CHF 19 to CHF 49 a month, prices from today' }],
    talk: 'The bills say 7 to 12 GB, so 5 to 20 GB fits. Under 5 GB would cost extra in two of three months.',
  });

  chat('ideas', 'ticket', 'PIL-62', 'Spring sale: ideas', { parent: 'sale' });
  say('ideas', 'Twelve ideas for the spring sale. I would keep these 3.');
  card('ideas', 'ideas', 'ideas', {
    holds: 'holds up the sale plan', say: 'Which ideas do we keep?', keep: [0, 3, 7], sort: {},
    ideas: ['Two for one on the Lisbon weekend', 'A free city tour with every booking in March', 'A window quiz with a voucher', 'Early booking: 10% off until 31 March', 'Bring a friend: both get CHF 50 off', 'A postcard to last year’s customers',
      'An evening of pictures in the shop', 'Family week: children travel free', 'A raffle for a ferry cabin upgrade', 'Late opening on Thursdays in March', 'A newsletter only about Sicily', 'Gift vouchers with a spring card'],
    talk: 'I would keep the early booking price, the city tour and the family week: they cost little to set up and were the three that sold last spring.',
  });

  chat('beforeafter', 'ticket', 'PIL-63', 'Price tags for the window', { parent: 'sale' });
  say('beforeafter', 'The new price tag is ready.');
  card('beforeafter', 'beforeafter', 'beforeafter', {
    holds: 'holds up the printing', say: 'Use the new price tag?', change: 'The price is larger, and the old price is crossed out above it.',
    opts: [{ id: 'new', name: 'Use it', sug: true }, { id: 'old', name: 'Keep the old one' }],
    spots: [{ n: 'the name', x: 232, y: 60 }, { n: 'the old price', x: 160, y: 102 }, { n: 'the price', x: 232, y: 140 }],
    talk: 'The larger price can be read from across the street. The crossed-out price shows the saving at once.',
  });

  chat('pictures', 'ticket', 'PIL-24', 'Photos for the Sicily page');
  say('pictures', 'Thirty photos to pick from, the best ones first.');
  card('pictures', 'pictures', 'pictures', { say: 'Thirty photos for the Sicily page.', at: 0, pins: {}, talk: 'The first six are the sharpest. The harbour ones were taken in the evening light.' });

  chat('document', 'ticket', 'PIL-53', 'Letter: we are moving', { parent: 'shop' });
  say('document', 'The letter to your customers is ready to read.');
  card('document', 'document', 'document', {
    say: 'The letter about the move, for all 412 customers.',
    doc: { title: 'We are moving on 1 March', count: true, paras: [
      { n: 'the greeting', t: 'Dear customers,' },
      { n: 'the first paragraph', t: 'After eleven years at Pilatusstrasse we are moving. From 1 March you find us two streets away, at Hirschengraben 12, in a brighter shop with more room to sit down and plan your trip together.' },
      { n: 'the opening hours', t: 'Our opening hours stay the same: Tuesday to Saturday, 9 to 18:30. The phone number and the mail address stay too.' },
      { n: 'the last week', t: 'In the last week of February the old shop is closed while we carry boxes. You reach us by phone and mail as always.' },
      { n: 'the invitation', t: 'Come and see the new shop on Saturday 7 March. There is coffee, and a small thank-you for everyone who booked with us last year.' },
      { n: 'the closing', t: 'Kind regards, Anna and the team' }] },
    talk: 'It is one page. The invitation is the part most people act on, so I kept it near the end where it is read last.',
  });

  chat('words', 'ticket', 'PIL-47', 'Home page: new words');
  say('words', 'I changed five places on the Home page for the new opening hours.');
  card('words', 'words', 'words', {
    holds: 'holds up the Home page', say: 'Use the new words on the Home page?',
    opts: [{ id: 'new', name: 'Use the new words', sug: true }, { id: 'old', name: 'Keep the old' }],
    changes: [{ n: 'the opening hours', w: 'At the top', o: 'Open Monday to Friday, 9 to 18', t: 'Open Tuesday to Saturday, 9 to 18:30' }, { n: 'the first line', w: 'Under the picture', o: 'Your travel shop in Lucerne', t: 'Your travel shop in Lucerne, now at Hirschengraben 12' },
      { n: 'the button', w: 'Under the first line', o: 'Contact', t: 'Plan a trip with us' }, { n: 'the phone line', w: 'At the bottom', o: 'Call us on weekdays', t: 'Call us Tuesday to Saturday' }, { n: 'the closing line', w: 'At the bottom', o: 'See you soon', t: 'See you at the new shop' }],
    talk: 'Four of the five follow from the new hours and the new address. Only the button is a matter of taste.',
  });

  chat('numbers', 'ticket', 'PIL-18', 'Bookings in 2026');
  say('numbers', 'The year is counted.');
  card('numbers', 'numbers', 'numbers', { say: 'All bookings of 2026, against 2025.', sort: { key: 'day', dir: 1 }, city: '', talk: 'The last quarter was the strongest: most people book their spring trip before the new year.' });

  chat('tests', 'ticket', 'PIL-36', 'Booking form: pay by card');
  say('tests', 'Done, have a look. One check did not pass.');
  card('tests', 'tests', 'tests', {
    say: 'The booking form takes payment by card now.', got: ['Pay by card, with a receipt by mail', 'The old bank transfer still works'],
    checks: ['A booking for one person', 'A booking for a family of five', 'A booking without a phone number', 'Paying with a card that is refused', 'Paying twice by mistake', 'The receipt by mail', 'A name with an umlaut', 'A date in the past', 'Two people booking the last place', 'The form on a phone',
      'The form with large text', 'The form by keyboard only', 'A voucher code', 'A voucher code used twice', 'Cancelling before paying', 'Cancelling after paying', 'The bank transfer', 'A booking at midnight', 'A very long street name', 'A child’s age of zero',
      'The price for a single room', 'The price with insurance', 'The thank-you page', 'The booking in the customer list'].map((a, i) => ({ n: 'check ' + (i + 1), a, fail: i === 2, b: i === 2 ? 'Failed: the form does not send, and does not say why' : 'Passed' })),
    talk: 'The one that failed: without a phone number the form does nothing. Say “fix the one that failed” and I do it.',
  });

  chat('live', 'ticket', 'PIL-22', 'Sicily week: put the page live');
  say('live', 'The page is checked and ready. Only you can put it live.');
  card('live', 'live', 'live', {
    say: 'The Sicily week goes on your website. Everyone can see it and book.', facts: [['Where', 'Your website, first under Trips'], ['Who sees it', 'Everyone']],
    act: { icon: 'globe', label: 'Put it live for everyone', step: 'This is the real step: the page is on your website right after.', now: 'Put it live now', off: 'Not yet', did: 'Live since ' + NOW + '. Take it back puts the page offline again; bookings made until then stay.', undo: 'Take it back', back: 'Taken back: the page is offline again', short: 'It is live' },
    parts: [{ n: 'the new page', a: 'New page: A week in Sicily', b: 'First under Trips' }, { n: 'the line on the Home page', a: 'Home page: one new line', b: '“New: a week in Sicily, from CHF 888”' }, { n: 'the booking form', a: 'Booking form: open for this trip', b: 'Payment by card or bank transfer' }],
    talk: 'It adds one page and one line on the Home page. Nothing else on the website changes.',
  });

  chat('run', 'ticket', 'PIL-72', 'Tidy the newsletter list');
  say('run', 'I found addresses that never open a newsletter. Removing them is yours to start.');
  card('run', 'run', 'run', {
    say: 'Removes 38 of 412 addresses from the newsletter list.', facts: [['What it changes', '38 addresses leave the list'], ['Undo', 'A copy of the list is kept for 30 days']],
    act: { icon: 'play', label: 'Run it now', step: 'This is the real step: 38 addresses leave the list.', now: 'Run it', off: 'Leave it off', did: 'Ran at ' + NOW + ': 38 addresses removed. Put them back brings the list from before.', undo: 'Put them back', back: 'Put back: the list is as before', short: 'It ran' },
    parts: [{ n: 'what it removes', a: '38 of 412 addresses', b: 'Those that opened none of the last 6 newsletters' }, { n: 'the command', a: 'newsletter list tidy --unopened 6', b: 'Runs once, takes a few seconds' }, { n: 'how to undo', a: 'Put them back', b: 'A copy of the list from before is kept for 30 days' }],
    talk: 'It only touches the newsletter list. The customer list and the bookings stay as they are.',
  });

  chat('try', 'ticket', 'PIL-65', 'Card reader at the counter');
  say('try', 'The new card reader is set up. I can’t press its buttons, so this one needs your hands.');
  card('try', 'try', 'try', {
    holds: 'needs you at the counter', say: 'Please try the card reader once.', steps: ['Switch the reader on', 'Type CHF 1.00 and hold a card to it', 'Look for “Paid” on its screen'], ticks: {},
    box: 'Say what went wrong', talk: 'CHF 1.00 is enough to see that it works. I pay it back to the card right after.',
  });

  chat('blocked', 'ticket', 'PIL-73', 'Newsletter: send list');
  card('blocked', 'blocked', 'blocked', {
    holds: 'holds up the sending on 10 March', say: 'I can’t get into the mail program since 14:10, so the send list is not ready.', tried: ['Signed in twice with the saved sign-in', 'Asked for a new sign-in link: none came'],
    opts: [{ id: 'again', name: 'Try again', sug: true }, { id: 'old', name: 'Use last week’s list' }, { id: 'stop', name: 'Stop it' }],
    parts: [{ n: 'the error', a: '“Sign-in refused”', b: 'Every try since 14:10 today' }, { n: 'the first try', a: 'Signed in twice with the saved sign-in', b: '14:10 and 14:25 · refused both times' }, { n: 'the second try', a: 'Asked for a new sign-in link', b: '14:40 · no mail came' }],
    box: 'Say what to try', talk: 'Last week’s list misses the 9 people who signed up since. Everything else on it is the same.',
  });

  /* the tickets a batch in Your helper is about */
  ['Lisbon weekend', 'Porto and the Douro', 'Madeira on foot', 'Seville in spring'].forEach((t, i) => { chat('t' + (i + 1), 'ticket', 'PIL-' + (81 + i), 'Trip page: ' + t, { state: 'work', step: 'stopped on a question', listed: false, why: 'Asks the same as 3 others · the answer is in Your helper' }); say('t' + (i + 1), 'I need pictures for this page. The paid picture service has good ones.'); });
  ['Fix the typo on the About page', 'New photo for the team page', 'Holiday hours on the door sign', 'Update the ferry prices', 'Add Anna’s phone number', 'Remove the old voucher'].forEach((t, i) => { chat('s' + (i + 1), 'ticket', 'PIL-' + (91 + i), t, { state: 'done', why: 'Finished' }); say('s' + (i + 1), 'Done. ' + ['“Welcom” is “Welcome” now.', 'The photo from the summer party is in.', 'The sign says 24 to 26 December closed.', 'All six ferry prices are from today.', 'It is under Contact.', 'The voucher from last spring is gone.'][i]); });
  chat('posters', 'ticket', 'PIL-64', 'Window posters', { parent: 'sale', why: 'A set of 5 waits in Your helper' });
  say('posters', 'Five posters in one design. You go through them with your helper.');
  chat('w1', 'ticket', 'PIL-52', 'Translate the Sicily page', { state: 'work', step: 'step 2 of 4' }); say('w1', 'I am on the second part: the ferry and the hotels.');
  chat('w2', 'ticket', 'PIL-74', 'Ferry times for summer', { state: 'work', step: 'step 1 of 3' }); say('w2', 'I am reading the three timetables.');
  chat('hwords', 'ticket', 'PIL-45', 'Write the words', { parent: 'home', why: 'Waits for the layout' }); say('hwords', 'The words are drafted. I fit them once the layout is chosen.');
  chat('hphone', 'ticket', 'PIL-46', 'Check it on a phone', { parent: 'home', why: 'Waits for the layout' });
  chat('sign', 'ticket', 'PIL-55', 'New sign for the door', { parent: 'shop', why: 'Starts after the move' });
  /* a chat of 200 lines: it opens at what is new since you were last here */
  chat('long', 'ticket', 'PIL-54', 'Movers: compare offers', { parent: 'shop', state: 'work', step: 'step 2 of 3', div: true });
  (function () {
    const me = ['Ask the third mover too.', 'Is the piano in the price?', 'We have 40 boxes, not 30.', 'Can they come on a Saturday?', 'What about the big map on the wall?', 'Who packs the glass shelves?', 'Is insurance in the price?', 'Ask for a fixed price.'];
    const he = ['The first mover offers CHF 1,840 for one day with three people.', 'The second is CHF 1,620, but without packing.', 'I asked; the answer comes tomorrow.', 'Yes, it is in the price.', 'Saturday costs CHF 180 more with all three.', 'They wrap the map in a crate for CHF 60.', 'I added it to the list of what to ask.', 'The third mover wants to see the shop first.'];
    for (let i = 0; i < 187; i++) { const d = 12 - Math.floor(i / 16); const t = d + ' Feb'; if (i % 3 === 0) T.long.lines.push({ k: 'me', text: me[(i / 3) % me.length | 0], t }); else if (i % 17 === 5) T.long.lines.push({ k: 'note', text: 'Offer ' + (1 + (i % 3)) + ' updated · ' + t }); else T.long.lines.push({ k: 'h', text: he[(i * 5 + 1) % he.length] }); }
    T.long.lines.push({ k: 'div', text: 'New since yesterday 18:10' });
    ['The third mover came by this morning. Their price: CHF 1,710 with packing, fixed.', 'The second mover now packs too, for CHF 1,790.', 'All three can do Saturday 28 February.', 'The first mover takes the piano for CHF 120 more.', 'I am putting the three offers side by side now.'].forEach((x) => say('long', x));
    T.long.lines.push({ k: 'me', text: 'Good. Fixed prices only.', t: '08:12' }); say('long', 'Then it is between the first and the third. I finish the comparison today.');
    for (let i = 0; i < 4; i++) say('long', ['The first mover confirmed a fixed price: CHF 1,960 with the piano.', 'Both include insurance up to CHF 50,000.', 'The third mover can start at 7, the first at 8.', 'One thing left: I am waiting for the third mover’s list of what they do not carry.'][i]);
  })();
  if (MANY) {
    chat('timed', 'ticket', 'PIL-58', 'Invoice reminders');
    say('timed', 'Twelve invoices are more than 30 days late. The reminders are written. Sending them is yours to start.');
    card('timed', 'run', 'timed', { time: { when: 'Friday 08:00 if you say yes', nothing: 'If you do nothing, nothing is sent.' }, say: 'Sends a payment reminder to 12 customers, on Friday at 08:00.', facts: [['What it sends', '12 reminders, together CHF 3,860'], ['Undo', 'Until Friday 08:00 you can take it back']],
      act: { icon: 'send', label: 'Send 12 reminders', step: 'This is the real step: 12 customers get a reminder on Friday at 08:00.', now: 'Send on Friday', off: 'Not yet', later: true, did: 'Set at ' + NOW + ': the 12 reminders go out on Friday at 08:00. Take it back stops them.', undo: 'Take it back', back: 'Taken back: no reminder is sent', short: 'They go out on Friday' },
      parts: [{ n: 'the invoices', a: '12 invoices, together CHF 3,860', b: 'All more than 30 days late; the oldest is from 4 November' }, { n: 'the reminder text', a: '“A friendly reminder…”', b: 'The same text as in autumn', why: 'Nine of eleven paid within a week then.' }, { n: 'the time', a: 'Friday 08:00', b: 'Only if you say yes before' }],
      talk: 'It is the same friendly text as in autumn; 9 of 11 paid within a week then. Nothing goes out unless you say yes.' });
    chat('two', 'ticket', 'PIL-71', 'Newsletter text', { parent: 'sale' });
    say('two', 'The first draft of the newsletter.');
    const old = card('two0', 'document', 'two', { st: 'out', outAt: 'yesterday 17:20', say: 'The newsletter, first draft.' }); old.doc = { title: '', len: '', paras: [] };
    T.two.lines.push({ k: 'me', text: 'Shorter, and start with the Sicily week.', t: 'yesterday 17:24' });
    card('twoq', 'question', 'two', { holds: 'holds up the sending on 10 March', say: 'Which subject line?', facts: ['Last spring “A week in…” was opened most.'], opts: [{ id: 'a', name: '“A week in Sicily”', sug: true }, { id: 'b', name: '“Spring in the south”' }], parts: [{ n: 'last spring', a: '“A week in Madeira” was opened by 61%', b: 'The other two subject lines: 44% and 39%' }], talk: 'I would take “A week in Sicily”: the same form was opened most last spring.' });
    say('two', 'The shorter text is ready. The Reviewer read it too.');
    card('twod', 'document', 'two', { checked: true, say: 'The newsletter, shorter: 180 words and one button.', doc: { title: 'A week in Sicily', len: '180 words · one button', paras: [{ n: 'the opening', t: 'Seven days, one ferry by night, and a hotel by the port of Palermo: our Sicily week is new this spring.' }, { n: 'the price', t: 'From CHF 888 a person, with flights from Zurich. Book until 31 March and pay 10% less.' }, { n: 'the move', t: 'And one more thing: from 1 March you find us at Hirschengraben 12.' }, { n: 'the button', t: 'See the Sicily week' }] }, talk: 'It starts with the Sicily week, as you asked, and the move is one line at the end.' });
    /* volume: more that waits, so the list has 41 */
    ['Voucher text', 'Easter opening hours', 'Bus to the airport', 'New price list', 'Insurance leaflet', 'Team photo', 'Supplier invoice'].forEach((t, i) => { const id = 'fq' + i; chat(id, 'ticket', 'PIL-' + (101 + i), t); say(id, 'Two ways to do it. Both are ready.');
      card(id, 'question', id, { holds: 'stopped until you answer', say: ['Which text goes on the voucher?', 'Open on Easter Saturday?', 'Which bus do we offer?', 'Round the prices to whole francs?', 'Print the leaflet again?', 'Which photo of the team?', 'Pay the invoice now or at the end of the month?'][i], facts: [], opts: [{ id: 'a', name: ['The short one', 'Yes, 9 to 16', 'The direct bus', 'Yes', 'Yes, 200 copies', 'The one at the harbour', 'Now'][i], sug: true }, { id: 'b', name: ['The long one', 'No, closed', 'The cheaper one', 'No', 'No', 'The one in the shop', 'End of the month'][i] }], parts: [{ n: 'the two ways', a: 'Both are ready', b: 'Nothing else depends on it' }] }); });
    ['Price list for May', 'Thank-you mail', 'Packing list for hikers', 'Lisbon: three hotels', 'Gift voucher design', 'Ferry prices, summer', 'Welcome text for the new shop', 'Route plan: Madeira', 'Mail to the landlord', 'Photo order for the window', 'Sicily: what to see', 'Terms for group trips', 'Seville: train or bus', 'Customer survey, results', 'Insurance: three offers', 'Opening party: the list'].forEach((t, i) => { const id = 'fl' + i; chat(id, 'ticket', 'PIL-' + (111 + i), t); say(id, 'Done, have a look.');
      card(id, 'document', id, { say: t + ', ready to read.', doc: { title: t, len: '1 page', paras: [{ n: 'the first part', t: 'Written as you asked, and checked against last year.' }, { n: 'the second part', t: 'Nothing is sent or printed until you say so.' }] } }); });
  }
  /* an epic and two spaces: the lead, the tickets with their state, and a ticket's question answered there once */
  say('home', 'Three tickets. The layout holds up the other two.'); ['choice', 'hwords', 'hphone'].forEach((id) => T.home.lines.push({ k: 'kid', id })); T.home.lines.push({ k: 'card', id: 'choice', guest: true });
  say('shop', 'The move is on 1 March. The letter is ready to read, and the movers are being compared.'); ['document', 'long', 'sign'].forEach((id) => T.shop.lines.push({ k: 'kid', id }));
  say('sale', 'The spring sale starts on 15 March.'); ['ideas', 'beforeafter', 'posters'].concat(MANY ? ['two'] : []).forEach((id) => T.sale.lines.push({ k: 'kid', id }));
  /* Your helper holds what is not one card: the same question from 4 tickets, 6 small finished things, a set of 5 */
  card('same', 'same', 'main', { holds: 'holds up 4 tickets', say: 'May these 4 tickets use the paid picture service? About CHF 4 a page.', rows: ['t1', 't2', 't3', 't4'], each: {}, opts: [{ id: 'yes', name: 'Yes for all 4', sug: true }, { id: 'no', name: 'No for all 4' }], talk: 'CHF 16 together. The free pictures of these four places are few and old.' });
  T.main.lines.push({ k: 'x', html: () => sixHtml() });
  card('set', 'set', 'main', { holds: 'a set of 5', say: 'Five window posters in one design. Go through them here.', at: 0, res: [], names: ['Sicily week', 'Lisbon weekend', 'Madeira on foot', 'Porto and the Douro', 'Seville in spring'], talk: 'They share one design: the picture on top, the name, then the price in the corner.' });
  /* what the pretend helper can really change: other words for a few passages, and why each layout */
  (function () {
    const p = C.document.doc.paras;
    p[0].warm = 'Dear customers and friends,';
    p[1].short = 'From 1 March you find us two streets away, at Hirschengraben 12.'; p[1].warm = 'After eleven good years at Pilatusstrasse we are moving, and we would love to take you with us. From 1 March you find us two streets away, at Hirschengraben 12, in a brighter shop with more room to sit down and plan your trip together.';
    p[2].short = 'Opening hours, phone and mail stay the same.';
    p[3].short = 'The old shop is closed from 23 to 28 February. Phone and mail work as always.';
    p[4].short = 'Come and see the new shop on Saturday 7 March. There is coffee.'; p[4].warm = 'Come and see the new shop on Saturday 7 March. There is coffee and cake, and a small thank-you for everyone who travelled with us last year. We look forward to seeing you.';
    p[5].warm = 'With warm regards, Anna and the team';
    p[1].why = 'It says where and when first, because that is what people look for.'; p[3].why = 'The closed week is in, so nobody stands at a locked door.'; p[4].why = 'The invitation is what most people act on, so it is read last.';
    ['Open Tue to Sat, 9 to 18:30', 'Your travel shop, now at Hirschengraben 12', 'Plan a trip', 'Call us Tue to Sat', 'See you there'].forEach((s, i) => { C.words.changes[i].short = s; });
    C.words.changes[2].why = 'It is the only change that is a matter of taste: “Contact” is shorter, “Plan a trip with us” says what happens.';
    const w = { a: 'All three trips stay in view on a wide screen.', b: 'It reads calmest, but two trips sit below the fold.', c: 'The Sicily week gets the whole first look.' }; C.choice.opts.forEach((o) => { o.why = w[o.id]; });
    C.ideas.opts = [{ id: 'keep3', name: 'Keep these 3', sug: true }];
    C.live.act.later = true;
  })();

  /* ================= the state of this visit ================= */
  const ui = { openCard: {}, six: 'open', sel: 'main', view: 'chat', big: null, side: 0, text: {}, about: {}, strip: null, bottom: {}, fold: {}, wholeChat: false, menu: false, shown: {}, handled: 0, inplace: {}, find: '', fresh: {}, flip: [], hist: 0 };
  const openCards = (it) => it.lines.filter((l) => l.k === 'card' && !l.guest && C[l.id].st === 'open').map((l) => C[l.id]);
  const waits = (it) => openCards(it).length > 0;
  const holds = (it) => openCards(it).some((c) => fam(c) !== 'look');
  const newest = (it) => { const o = openCards(it); return o.find((c) => c.id === ui.openCard[it.id]) || o.pop() || null; };
  const lastDone = (it) => it.lines.filter((l) => l.k === 'card' && !l.guest && C[l.id].st === 'done').map((l) => C[l.id]).pop() || null;
  const guestOf = (it) => it.lines.filter((l) => l.k === 'card' && l.guest && C[l.id].st === 'open').map((l) => C[l.id]).pop() || null;
  const queue = () => ORDER.filter((id) => T[id].listed && id !== 'main' && waits(T[id])).sort((a, b) => (holds(T[b]) - holds(T[a])) || ((T[a].later ? 1 : 0) - (T[b].later ? 1 : 0)));
  const batches = () => openCards(T.main).length;
  const count = () => queue().length + batches();
  const holding = () => queue().filter((id) => holds(T[id])).length + openCards(T.main).filter((c) => fam(c) !== 'look').length;
  const working = () => ORDER.filter((id) => T[id].listed && !waits(T[id]) && T[id].state === 'work');
  function nextOf(id) { const q = queue(); const at = q.indexOf(id); const n = q.filter((x) => x !== id); if (!n.length) return batches() && id !== 'main' ? 'main' : null; return at < 0 ? n[0] : q[(at + 1) % q.length]; }
  const endLine = () => 'Nothing waits for you. ' + (working().length ? plural(working().length, 'is', 'are') + ' working; I tell you when one is ready.' : '');
  /* the helper's greeting counts like the list, always */
  const greeting = () => { const n = count(); const h = holding(); if (!n) return 'Good morning, Anna. ' + endLine();
    return 'Good morning, Anna. ' + plural(n, 'waits', 'wait') + ' for you' + (!h ? '. ' + (n === 1 ? 'It is finished and needs only a look.' : 'They are finished and need only a look.') : h === n ? (n === 1 ? ', and it holds up work.' : ', and all of them hold up work.') : ', ' + h + ' of them ' + (h === 1 ? 'holds' : 'hold') + ' up work. The rest is finished and needs only a look.'); };

  /* ================= the card: one frame for every kind ================= */
  /* K[kind]: small(c) the thing in the chat, big(c) the thing when bigger, answers(c) the buttons,
     alter(c, part, low, text) really changes the thing and says what changed, tell(c, part) answers a question about a part */
  const K = {}; const ACT = {}; const UNDO = {}; // what the kinds add
  let afterRender = null;
  const SHORT = ['question', 'live', 'run', 'try', 'blocked']; // short things: Beside only; on a phone they open in place
  const money = (n) => 'CHF ' + String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const isAbout = (c, n) => (ui.about[c.chat] || []).includes(n);
  const touch = (c, n) => { c.chg[n] = true; c.flash[n] = true; };
  const mk = (c, n) => (c.chg[n] ? ' data-changed' : '') + (c.flash[n] ? ' data-flash' : '');
  const chgB = (c, n) => (c.chg[n] ? '<span class="badge d-chg-b">Changed</span>' : '');
  let seen = null; // which plain lines the big view has drawn by itself
  const plainOf = (c, n) => (c.notes[n] ? (seen && seen.add(n), '<span class="meta d-plain">You wrote: “' + esc(c.notes[n]) + '”. This draft does not draw that change.</span>') : '');
  /* a part you can point at when the card is bigger */
  const part = (c, n, inner, cls) => '<button type="button" class="d-part ' + (cls || '') + '"' + act('part', c.id, n) + ' aria-pressed="' + isAbout(c, n) + '"' + mk(c, n) + '>' + inner + plainOf(c, n) + '</button>';
  const prow = (c, p) => part(c, p.n, '<span class="d-prow"><strong>' + esc(p.a) + chgB(c, p.n) + '</strong>' + (p.chf ? '<span class="d-prow-p">' + money(p.chf) + '</span>' : '') + (p.b ? '<span class="meta d-prow-s">' + esc(p.b) + '</span>' : '') + '</span>');
  /* an area of a picture you can point at: no ring; an outline on hover and focus */
  const spot = (c, s) => '<g class="d-spot" tabindex="0" role="button" aria-label="' + esc(cap(s.n)) + '" aria-pressed="' + isAbout(c, s.n) + '"' + act('part', c.id, s.n) + mk(c, s.n) + '><rect class="d-spot-hit" x="' + s.x + '" y="' + s.y + '" width="' + s.w + '" height="' + s.h + '" rx="4"/></g>';
  const spotsOn = (pic, spots) => pic.replace(/<\/svg>$/, spots + '</svg>');
  const sug = (o) => (o.sug ? ' primary d-sug' : ' outline');
  const optBtn = (c, o, plain) => '<button type="button" class="btn sm' + (plain ? ' outline' : sug(o)) + '"' + act('ans', c.id, o.id) + '>' + esc(o.name) + (o.sug && !plain ? '<span class="d-sug-w">suggested</span>' : '') + '</button>';
  const lookAns = (c) => '<button type="button" class="btn outline sm"' + act('ans', c.id, 'done') + '>Done</button><button type="button" class="btn ghost sm"' + act('ans', c.id, 'later') + '>Later</button>';
  const rowsOf = (c) => '<div class="d-parts">' + c.parts.map((p) => prow(c, p)).join('') + '</div>';
  const factsOf = (c) => (c.facts && c.facts.length ? '<ul class="d-facts">' + c.facts.slice(0, 2).map((f) => '<li>' + esc(f) + '</li>').join('') + '</ul>' : '');
  const quoted = (text) => { const m = text.match(/[“"]([^”"]{2,80})[”"]/); return m ? m[1] : ''; };
  const OUT = /\b(?:take (?:it|this|that|them) out|take out|remove|delete|drop|without|leave (?:it|this|that) out)\b/;

  /* whole screen on a computer: one way really large, or all side by side; beside and on a phone they stand under each other */
  const oneOf = (c) => ui.big && ui.big.card === c.id && ui.big.size === 'whole' && !phone() ? c.one || (c.opts.find((o) => o.sug) || c.opts[0]).id : '';

  /* ----- Decide ----- */
  K.choice = {
    own: true, // the pictures are the answers
    small: (c) => '<div class="d-opts" role="group" aria-label="' + esc(c.say) + '">' + c.opts.map((o) => '<button type="button" class="d-opt"' + act('ans', c.id, o.id) + mk(c, o.name) + '>' + layoutPic(o) +
      '<span class="d-opt-t"><strong>' + esc(o.name) + '</strong><span class="meta">' + esc(o.say) + (o.sug ? ' · suggested' : '') + '</span></span></button>').join('') + '</div>',
    big: (c) => (oneOf(c) ? '<div class="segmented d-look" role="group" aria-label="Show">' + c.opts.map((o) => [o.id, o.name]).concat([['all', 'Side by side']]).map((t) => '<button type="button" class="btn sm"' + act('look', c.id, t[0]) + ' aria-pressed="' + (oneOf(c) === t[0]) + '">' + esc(t[1]) + '</button>').join('') + '</div>' : '') +
      '<div class="d-bigopts"' + (oneOf(c) && oneOf(c) !== 'all' ? ' data-one' : '') + '>' + c.opts.filter((o) => !oneOf(c) || oneOf(c) === 'all' || o.id === oneOf(c)).map((o) => { const d = layoutDraw(o.id, o.v);
      return '<figure class="d-bigopt"' + mk(c, o.name) + '><div class="d-spotwrap">' + svg(320, 200, d.s + d.z.map((z) => spot(c, Object.assign({}, z, { n: o.name + ', ' + z.n }))).join(''), 'd-layout', o.name + ': ' + o.say) + '</div>' +
        '<figcaption><strong>' + esc(o.name) + chgB(c, o.name) + '</strong><span class="meta">' + esc(o.say + '. ' + o.why) + '</span>' + (c.notes[o.name] ? plainOf(c, o.name) : '') + '</figcaption>' +
        (c.st === 'open' && !c.job ? '<button type="button" class="btn sm' + sug(o) + '"' + act('ans', c.id, o.id) + '>Choose ' + esc(o.name) + (o.sug ? '<span class="d-sug-w">suggested</span>' : '') + '</button>' : '') + '</figure>'; }).join('') + '</div>',
    did: (c, o) => 'You chose ' + o.name,
    alter: (c, n, low) => { const o = n ? c.opts.find((x) => n.indexOf(x.name) === 0) : c.opts.find((x) => new RegExp('\\blayout ' + x.id + '\\b|^' + x.id + '\\b(?! (?:bit|little|picture|photo))').test(low)); if (!o) return [];
      const set = (v, say, out) => { o.v = v; o.say = say; touch(c, o.name); return [out]; };
      if (/(?:picture|photo|image) (?:on|at the) top|with (?:a|the) (?:picture|photo)|add (?:a|the) (?:picture|photo)/.test(low)) return o.id === 'c' && o.v !== 'none' ? [] : set(o.id === 'c' ? '' : 'top', o.id === 'a' ? 'Three columns, picture on top' : o.id === 'b' ? 'One list, picture on top' : 'Picture on top', o.name + ' has the picture on top now');
      if (o.id === 'a' && /\b(?:two|2) columns\b/.test(low)) return set('two', 'Two columns', 'Layout A has two columns now');
      if (o.id === 'c' && /bigger|larger|taller/.test(low)) return set('big', 'A bigger picture on top', 'the picture of Layout C is bigger now');
      if (/\b(?:no|without(?: the| a)?|remove the|take out the|drop the) (?:picture|photo)/.test(low) && (o.id === 'c' || o.v === 'top')) return set(o.id === 'c' ? 'none' : '', o.id === 'a' ? 'Three columns' : o.id === 'b' ? 'One list' : 'Three cards, no picture', o.name + ' has no picture on top now');
      return []; },
    tell: (c, n) => { const o = c.opts.find((x) => n.indexOf(x.name) === 0); return o ? o.name + ', ' + n.slice(o.name.length + 2) + ': ' + o.why + (o.sug ? ' It is the one I would take.' : '') : ''; },
  };
  K.question = { small: factsOf, big: rowsOf };
  const ideaState = (c, i) => c.sort[i] || (c.keep.includes(i) ? 'keep' : 'later');
  const ideaN = (c, s) => c.ideas.filter((x, i) => ideaState(c, i) === s).length;
  const saveWords = (c) => 'Save: ' + ideaN(c, 'keep') + ' kept, ' + ideaN(c, 'later') + ' for later' + (ideaN(c, 'no') ? ', ' + ideaN(c, 'no') + ' out' : '');
  K.ideas = {
    small: (c) => { const ids = c.ideas.map((x, i) => i).filter((i) => ideaState(c, i) === 'keep'); const show = ids.slice(0, 3);
      return '<ul class="d-ideas">' + show.map((i) => '<li>' + esc(c.ideas[i]) + '</li>').join('') + '</ul><p class="meta">' + (c.sorted ? 'You keep ' + ids.length + ' of ' + c.ideas.length + '. Not saved yet.' : (c.ideas.length - show.length) + ' more ideas') + '</p>'; },
    answers: (c) => (c.sorted || (ui.big && ui.big.card === c.id) ? '<button type="button" class="btn sm primary d-sug"' + act('ans', c.id, 'save') + ' aria-live="polite">' + saveWords(c) + '</button>'
      : '<button type="button" class="btn sm primary d-sug"' + act('ans', c.id, 'keep3') + '>Keep these 3<span class="d-sug-w">suggested</span></button><button type="button" class="btn outline sm"' + act('big', c.id) + '>Sort all ' + c.ideas.length + '</button>'),
    big: (c) => '<ol class="d-sorter">' + c.ideas.map((t, i) => { const s = ideaState(c, i);
      return '<li>' + part(c, 'idea ' + (i + 1), '<span class="d-prow"><strong>' + esc(t) + '</strong></span>') + '<span class="d-seg" role="group" aria-label="' + esc(t) + '">' + [['keep', 'Keep'], ['later', 'Later'], ['no', 'No']].map((o) => '<button type="button" class="btn ghost xs"' + act('idea', c.id, i + ':' + o[0]) + ' aria-pressed="' + (s === o[0]) + '">' + o[1] + '</button>').join('') + '</span></li>'; }).join('') + '</ol>',
    answer: (c, arg) => { if (arg === 'keep3') c.sort = {}; return 'You keep ' + ideaN(c, 'keep') + ' of ' + c.ideas.length + ' ideas'; },
    reset: (c) => { c.sorted = true; },
    tell: (c, n) => { const i = parseInt(n.replace(/\D+/g, ''), 10) - 1; return c.ideas[i] ? '“' + c.ideas[i] + '”: ' + (c.keep.includes(i) ? 'one of the three I would keep. It sold well last spring and costs little to set up.' : 'possible, but it needs more work than the three I would keep.') : ''; },
    demoDone: (c) => answer(c, 'keep3'),
  };
  ACT.idea = (id, arg) => { const c = C[id]; const p = arg.split(':'); c.sorted = true; c.sort[+p[0]] = p[1]; render(); };
  K.beforeafter = {
    small: (c) => '<div class="d-pair"><figure>' + tagPic(false, 'The price tag before') + '<figcaption class="meta">Before</figcaption></figure><figure' + mk(c, 'the price tag') + '>' + tagPic(true, 'The price tag after', '', c.tag) + '<figcaption class="meta">After</figcaption></figure></div><p class="d-onechange">' + esc(c.change) + '</p>',
    big: (c) => '<div class="d-ba" data-ba><div class="d-ba-before">' + tagPic(false, 'Before') + '</div><div class="d-ba-after"' + mk(c, 'the price tag') + '>' + tagPic(true, 'After', TAGSPOT.filter((s) => !(c.tag && c.tag.noold && s.n === 'the old price')).map((s) => spot(c, s)).join(''), c.tag) + '</div>' +
      '<span class="d-ba-line" aria-hidden="true"></span><span class="d-ba-w d-ba-w--b" aria-hidden="true">Before</span><span class="d-ba-w d-ba-w--a" aria-hidden="true">After</span></div>' +
      '<input class="d-ba-l" type="range" min="0" max="100" value="50" data-slide aria-label="Pull to compare: left shows more of the new price tag"><p class="d-onechange">' + esc(c.change) + '</p>' + TAGSPOT.map((s) => plainOf(c, s.n)).join(''),
    did: (c, o) => (o.id === 'new' ? 'You use the new price tag' : 'You keep the old price tag'),
    alter: (c, n, low, text) => { const t = c.tag || (c.tag = {}); const on = (name, re) => (n ? n === name : re.test(low)); const done = (out) => { touch(c, 'the price tag'); c.change = (t.noold ? 'The price is ' + ['a little larger', 'larger', 'much larger'][t.big == null ? 1 : t.big] + '.' : 'The price is ' + ['a little larger', 'larger', 'much larger'][t.big == null ? 1 : t.big] + ', and the old price is crossed out above it.'); return [out]; };
      if (on('the old price', /old price|crossed/) && (OUT.test(low) || /\bno (?:old|crossed)/.test(low))) { t.noold = true; return done('the old price is gone from the new tag'); }
      if (on('the price', /\bprice\b/) && /bigger|larger|huge/.test(low) && t.big !== 2) { t.big = 2; return done('the price is bigger now'); }
      if (on('the price', /\bprice\b/) && /smaller|less big/.test(low) && t.big !== 0) { t.big = 0; return done('the price is smaller now'); }
      if (on('the name', /\bname\b|\btitle\b/) && (quoted(text) || /short/.test(low))) { t.name = quoted(text) || 'Sicily week'; return done('the name on the tag is “' + t.name + '” now'); }
      return []; },
    tell: (c, n) => ({ 'the name': 'The name: the same words as on the website, so people find the trip again.', 'the old price': 'The old price: CHF 980, crossed out, so the saving of CHF 92 shows at once.', 'the price': 'The price: CHF 888, larger than before so it can be read from across the street.' }[n] || ''),
  };
  K.words = {
    small: (c) => '<ul class="d-chg">' + c.changes.slice().sort((a, b) => (c.chg[b.n] ? 1 : 0) - (c.chg[a.n] ? 1 : 0)).slice(0, 2).map((x) => '<li' + mk(c, x.n) + '>' + (x.keep ? '<span>' + esc(x.o) + '</span><span class="meta">stays as it was</span>' : '<del>' + esc(x.o) + '</del><ins>' + esc(x.t) + '</ins>') + '</li>').join('') + '</ul>' + (c.changes.length > 2 ? '<p class="meta">' + (c.changes.length - 2) + ' more</p>' : ''),
    big: (c) => '<div class="d-parts">' + c.changes.map((x) => part(c, x.n, '<span class="d-chg1"><span class="meta">' + esc(x.w) + chgB(c, x.n) + '</span>' + (x.keep ? '<span>' + esc(x.o) + '</span><span class="meta">stays as it was</span>' : '<del>' + esc(x.o) + '</del><ins>' + esc(x.t) + '</ins>') + '</span>')).join('') + '</div>',
    did: (c, o) => (o.id === 'new' ? 'You use the new words' : 'You keep the old words'),
    alter: (c, n, low, text) => { const x = n ? c.changes.find((y) => y.n === n) : c.changes.find((y) => low.includes(y.n.replace(/^the /, ''))); if (!x) return []; const q = quoted(text);
      if (/keep the old|old (?:one|words)|as it was|leave (?:it|this|that)|(?:don't|do not) change/.test(low)) { x.keep = true; touch(c, x.n); return [x.n + ' stays as it was'] ; }
      if (q) { x.t = q; x.keep = false; touch(c, x.n); return [x.n + ' says “' + q + '” now']; }
      if (/short/.test(low) && x.short && x.t !== x.short) { x.t = x.short; x.keep = false; touch(c, x.n); return [x.n + ' is shorter: “' + x.short + '”']; }
      return []; },
    tell: (c, n) => { const x = c.changes.find((y) => y.n === n); return x ? cap(n) + ', ' + x.w.toLowerCase() + ': “' + x.o + '” becomes “' + x.t + '”. ' + (x.why || 'It follows from the new opening hours and the new address.') : ''; },
  };
  /* one question from several tickets: one answer for all, or one by one */
  K.same = {
    small: (c) => '<ul class="d-same">' + c.rows.map((id, i) => '<li><button type="button" class="btn ghost sm d-same-t"' + act('go', id) + '>' + esc(T[id].title) + '</button>' + (c.one ? '<span class="d-seg" role="group" aria-label="' + esc(T[id].title) + '">' + [['yes', 'Yes'], ['no', 'No']].map((o) => '<button type="button" class="btn ghost xs"' + act('each', c.id, i + ':' + o[0]) + ' aria-pressed="' + (c.each[i] === o[0]) + '">' + o[1] + '</button>').join('') + '</span>' : '') + '</li>').join('') + '</ul>',
    answers: (c) => (c.one ? '<button type="button" class="btn ghost sm"' + act('one', c.id) + '>One answer for all 4</button>' : c.opts.map((o) => optBtn(c, o)).join('') + '<button type="button" class="btn ghost sm"' + act('one', c.id) + '>Answer one by one</button>'),
    answer: (c, arg) => { c.rows.forEach((id, i) => { const a = arg === 'each' ? c.each[i] : arg; const it = T[id]; it.lines = it.lines.filter((l) => !l.batch); it.lines.push({ k: 'note', text: 'You said ' + a + ', from Your helper', batch: true }); it.listed = true; it.state = 'work'; it.step = a === 'yes' ? 'step 2 of 4' : 'step 2 of 4, with free pictures'; it.why = ''; });
      const y = c.rows.filter((id, i) => (arg === 'each' ? c.each[i] : arg) === 'yes').length; return arg === 'each' ? 'You said yes for ' + y + ', no for ' + (c.rows.length - y) : 'You said ' + arg + ' for all 4'; },
    /* taking it back is real in every ticket: the work stops, and no old answer is left there */
    reset: (c) => { if (c.st === 'done') c.rows.forEach((id) => { const it = T[id]; it.lines = it.lines.filter((l) => !l.batch); it.lines.push({ k: 'note', text: 'You took it back · ' + NOW, batch: true }); it.listed = false; it.state = 'work'; it.step = 'stopped on a question'; it.why = 'Asks the same as 3 others · the answer is in Your helper'; }); c.each = {}; c.one = false; },
  };
  ACT.one = (id) => { C[id].one = !C[id].one; render(); };
  ACT.each = (id, arg) => { const c = C[id]; const p = arg.split(':'); c.each[+p[0]] = p[1]; if (c.rows.every((x, i) => c.each[i])) answer(c, 'each'); else render(); };

  /* ----- Look ----- */
  const sumOf = (c) => c.parts.filter((p) => !p.alt).reduce((s, p) => s + p.chf, 0);
  const totalLine = (c) => 'Together ' + money(sumOf(c)) + (c.parts.some((p) => p.alt && p.chf) ? ' · ' + (1 + c.parts.filter((p) => p.alt && p.chf).length) + ' hotels to choose from' : '');
  const mapSpots = (c) => { const f = c.parts.find((p) => p.id === 'ferry'); return [{ n: 'Naples' }, { n: f ? f.n : 'the ferry' }, { n: 'Palermo' }].map((s, i) => Object.assign(s, MAPSPOT[i])); };
  K.result = {
    small: (c) => '<div class="d-res"><button type="button" class="d-res-pic"' + act('big', c.id) + ' aria-label="Bigger: ' + esc(T[c.chat].title) + '">' + mapPic('', c.ferry) + '</button><div class="d-res-t"><ul class="d-got">' + c.parts.map((p) => '<li' + mk(c, p.n) + '><span>' + esc(p.a) + '</span><span class="d-got-p">' + (p.chf ? money(p.chf) : '') + '</span></li>').join('') + '</ul>' +
      '<p class="meta">' + totalLine(c) + '</p></div></div>',
    big: (c) => '<div class="d-respage"><div class="d-spotwrap">' + mapPic('Map: Naples to Palermo by ' + c.ferry, c.ferry, mapSpots(c).map((s) => spot(c, s)).join('')) + '</div><div>' + rowsOf(c) + '<p class="d-total"><span>Together</span><strong>' + money(sumOf(c)) + '</strong></p></div></div>',
    alter: (c, n, low) => { const out = []; const P = (id) => c.parts.find((p) => p.id === id); const on = (id) => P(id) && (!n || P(id).n === n); const set = (id, o, say) => { const p = P(id); delete c.chg[p.n]; Object.assign(p, o); touch(c, p.n); out.push(say); };
      if (on('ferry') && c.ferry !== 'day ferry' && (n ? /\bday\b|cheap/ : /\bday ferry\b|ferry (?:by|in the) day/).test(low)) { c.ferry = 'day ferry'; set('ferry', { n: 'the day ferry', a: 'Day ferry Naples to Palermo', b: 'Sun 09:00, arrives 19:30 · seats for two', chf: 96, why: 'It is CHF 52 less than the night ferry, but the Sunday is spent on the boat.' }, 'the ferry is the day ferry now, Sunday 09:00, CHF 96'); }
      else if (on('ferry') && c.ferry === 'day ferry' && /\bnight\b/.test(low)) { c.ferry = 'night ferry'; set('ferry', { n: 'the night ferry', a: 'Night ferry Naples to Palermo', b: 'Sat 20:15, arrives Sun 06:30 · cabin for two', chf: 148 }, 'the ferry is the night ferry again, CHF 148'); }
      if (on('hotel') && (n ? /breakfast|port|closer|nearer/ : /breakfast/).test(low)) set('hotel', { a: 'Albergo Molo, Palermo', b: '3 nights with breakfast · 4 minutes from the port', chf: 438, why: 'It is at the port and has breakfast, for CHF 48 more than Hotel Sole.' }, 'the hotel is Albergo Molo with breakfast, CHF 438');
      else if (on('hotel') && (n ? /cheap/ : /cheaper hotel/).test(low)) set('hotel', { a: 'Pensione Cala, Palermo', b: '3 nights · room only · 15 minutes from the port', chf: 312 }, 'the hotel is Pensione Cala, CHF 312');
      if (on('flight') && (n ? /friday|day earlier|earlier/ : /flight\b.*\bfriday|friday\b.*\bflight/).test(low)) set('flight', { b: 'Fri 13 June, 08:40', chf: 204 }, 'the flight is on Friday 13 June, CHF 204');
      else if (on('flight') && n && /cheap/.test(low)) set('flight', { b: 'Sat 14 June, 06:10', chf: 142 }, 'the flight is the early one at 06:10, CHF 142');
      if (!n && /\b(?:add|another|second|one more)\b.*\bhotel\b/.test(low) && !P('hotel2')) { c.parts.splice(c.parts.indexOf(P('hotel')) + 1, 0, { id: 'hotel2', n: 'the second hotel', a: 'Hotel Porta Felice, Palermo', b: '3 nights · room only · 4 minutes from the port · to compare', chf: 412, alt: true }); touch(c, 'the second hotel'); out.push('a second hotel is on the page: Hotel Porta Felice, 4 minutes from the port, CHF 412'); }
      else if (!n && !out.length) { const m = low.match(/^(?:and |please |also )*add (?:a |an |the |one )?([a-z][a-z ]{2,28})$/); if (m) { const name = 'the ' + m[1].trim(); c.parts.push({ id: 'x' + c.parts.length, n: name, a: cap(m[1].trim()), b: 'On the page as you wrote. This draft has no time or price for it.', chf: 0, alt: true }); touch(c, name); out.push(name.replace(/^the /, 'a ') + ' is on the page, without a time or a price'); } }
      return out; },
    tell: (c, n) => ({ Naples: 'Naples: you land at 10:25 and the ferry leaves from the port, 25 minutes by bus.', Palermo: 'Palermo: the ferry lands at the old port; the hotel is ' + ((c.parts.find((p) => p.id === 'hotel') || {}).b || '').replace(/^.*· /, '') + '.' }[n] || ''),
  };
  const docWords = (c) => c.doc.paras.reduce((s, p) => s + p.t.split(/\s+/).length, 0);
  const docLen = (c) => (c.doc.len && !c.doc.count ? c.doc.len : '1 page · ' + docWords(c) + ' words');
  K.document = {
    small: (c) => '<button type="button" class="d-docsm"' + act('big', c.id) + ' aria-label="Bigger: ' + esc(c.doc.title) + '"><strong>' + esc(c.doc.title) + '</strong><span class="d-doc3">' + esc(c.doc.paras.map((p) => p.t).join(' ')) + '</span><span class="meta">' + esc(docLen(c)) + '</span></button>',
    big: (c) => '<div class="d-doc"><h3>' + esc(c.doc.title) + '</h3>' + c.doc.paras.map((p) => part(c, p.n, '<span>' + esc(p.t) + '</span>' + chgB(c, p.n), 'd-pass')).join('') + (c.doc.gone || []).map((n) => '<p class="meta d-gone"' + mk(c, n) + '>' + esc(cap(n)) + ' is taken out.</p>').join('') + '<p class="meta">' + esc(docLen(c)) + '</p></div>',
    alter: (c, n, low, text) => { const out = []; const ps = c.doc.paras; const named = ps.filter((p) => (n ? p.n === n : low.includes(p.n.replace(/^the /, '')))); const q = quoted(text); c.doc.count = true;
      const each = (list, fn) => list.forEach((p) => { if (fn(p)) touch(c, p.n); });
      if (OUT.test(low) && named.length) { named.forEach((p) => { ps.splice(ps.indexOf(p), 1); (c.doc.gone = c.doc.gone || []).push(p.n); touch(c, p.n); out.push(p.n + ' is taken out'); }); return out; }
      if (q && named.length === 1) { named[0].t = q; touch(c, named[0].n); return [named[0].n + ' says what you wrote']; }
      if (/short|brief|less words|tighter/.test(low)) { const list = (named.length ? named : ps).filter((p) => (p.short && p.t !== p.short) || (!p.short && p.t.split('. ').length > 1)); each(list, (p) => { p.t = p.short || p.t.split('. ')[0].replace(/\.?$/, '.'); return true; }); if (list.length) out.push((named.length ? listWords(list.map((p) => p.n)) + (list.length > 1 ? ' are' : ' is') : 'the letter is') + ' shorter: ' + docWords(c) + ' words now'); }
      if (/warm|friendl|personal|kinder/.test(low)) { const list = (named.length ? named : ps).filter((p) => p.warm && p.t !== p.warm); each(list, (p) => { p.t = p.warm; return true; }); if (list.length) out.push(listWords(list.map((p) => p.n)) + (list.length > 1 ? ' are' : ' is') + ' warmer now'); }
      return out; },
    tell: (c, n) => { const p = c.doc.paras.find((x) => x.n === n); return p ? cap(n) + ', ' + p.t.split(/\s+/).length + ' words: ' + (p.why || 'it says what the customers need to know, in the words you use in the shop.') : ''; },
  };
  K.tests = {
    small: (c) => { const bad = c.checks.filter((x) => x.fail); return '<ul class="d-got">' + c.got.map((g) => '<li><span>' + esc(g) + '</span></li>').join('') + '</ul><p class="d-checks"' + mk(c, 'the checks') + '>' + (bad.length ? (c.checks.length - bad.length) + ' of ' + c.checks.length + ' checks passed' : 'All ' + c.checks.length + ' checks passed') + '</p>' +
      bad.map((x) => '<p class="d-failed">' + ic('triangle-alert', 14) + '<span><strong>' + esc(x.a) + '</strong> ' + esc(x.b.replace(/^Failed: /, '· ')) + '</span></p>').join(''); },
    big: (c) => '<div class="d-parts">' + c.checks.slice().sort((a, b) => (b.fail ? 1 : 0) - (a.fail ? 1 : 0) || (b.fixed ? 1 : 0) - (a.fixed ? 1 : 0)).map((x) => part(c, x.n + ', ' + x.a.charAt(0).toLowerCase() + x.a.slice(1), '<span class="d-prow"><strong>' + (x.fail ? ic('triangle-alert', 14) : '') + esc(x.a) + (x.fixed ? '<span class="badge d-chg-b">Changed</span>' : '') + '</strong><span class="meta d-prow-s">' + esc(x.b) + '</span></span>', x.fail ? 'd-part--bad' : '')).join('') + '</div>',
    answers: (c) => (c.checks.some((x) => x.fail) ? '<button type="button" class="btn sm primary d-sug"' + act('ans', c.id, 'fix') + '>Fix it<span class="d-sug-w">suggested</span></button>' : '') + lookAns(c),
    answer: (c, arg) => { if (arg !== 'fix') return null; startWork(c, 'Fix the check that failed', []); return true; },
    alter: (c, n, low) => { if (!/\b(?:fix|repair|mend)\b/.test(low) || !c.checks.some((x) => x.fail)) return []; c.checks = c.checks.map((x) => (x.fail ? Object.assign({}, x, { fail: false, fixed: true, b: 'Passed, after the fix: the form now asks for a phone number' }) : x)); touch(c, 'the checks'); c.talk = 'All 24 pass now. Without a phone number the form asks for one.'; return ['the check that failed passes now: without a phone number the form asks for one']; },
    tell: (c, n) => { const x = c.checks.find((y) => n.indexOf(y.n + ',') === 0); return x ? x.a + ': ' + x.b.charAt(0).toLowerCase() + x.b.slice(1) + '.' + (x.fail ? ' Press Fix it, and I do it.' : '') : ''; },
  };
  const lookOf = (c, i) => (c.look && c.look[i]) || '';
  K.pictures = {
    small: (c) => '<div class="d-thumbs">' + [0, 1, 2].map((i) => '<button type="button" class="d-thumb"' + act('pic', c.id, 'open:' + i) + mk(c, 'photo ' + (i + 1)) + ' aria-label="Bigger: ' + esc(PHOTOS[i]) + '">' + photo(i, lookOf(c, i)) + '</button>').join('') +
      '<button type="button" class="d-thumb d-thumb--more"' + act('big', c.id) + ' aria-label="All ' + PHOTOS.length + ' photos">+' + (PHOTOS.length - 3) + '</button></div>',
    big: (c) => { const i = c.at; const pins = Object.keys(c.pins).filter((n) => c.pins[n].i === i && isAbout(c, n)).map((n) => '<circle class="d-pin" cx="' + c.pins[n].x + '" cy="' + c.pins[n].y + '" r="6"/>').join('');
      const notes = Object.keys(c.notes).filter((n) => n === 'photo ' + (i + 1) || n.indexOf('photo ' + (i + 1) + ',') === 0);
      return '<div class="d-gal"><div class="d-gal-top"><button type="button" class="btn ghost icon sm"' + act('pic', c.id, 'prev') + ' aria-label="The photo before">' + ic('chevron-left') + '</button><p class="d-gal-n" role="status"><strong>' + esc(PHOTOS[i]) + chgB(c, 'photo ' + (i + 1)) + '</strong><span class="meta">' + (i + 1) + ' of ' + PHOTOS.length + '</span></p>' +
        '<button type="button" class="btn ghost icon sm"' + act('pic', c.id, 'next') + ' aria-label="The next photo">' + ic('chevron-right') + '</button></div>' +
        '<button type="button" class="d-gal-pic"' + act('pin', c.id) + mk(c, 'photo ' + (i + 1)) + ' aria-label="Photo ' + (i + 1) + ', ' + esc(PHOTOS[i]) + ': click a spot to write about it">' + photo(i, lookOf(c, i)) + (pins ? svg(320, 200, pins, 'd-pins') : '') + '</button>' +
        notes.map((n) => '<p>' + plainOf(c, n) + '</p>').join('') +
        '<div class="d-gal-thumbs">' + PHOTOS.map((p, j) => '<button type="button" class="d-thumb"' + act('pic', c.id, 'at:' + j) + (j === i ? ' aria-current="true"' : '') + ' aria-label="Photo ' + (j + 1) + ': ' + esc(p) + '">' + photo(j, lookOf(c, j)) + '</button>').join('') + '</div></div>'; },
    alter: (c, n, low) => { const m = n && n.match(/^photo (\d+)/); const i = m ? +m[1] - 1 : c.at; const name = 'photo ' + (i + 1); c.look = c.look || {}; const set = (v, say) => { if (c.look[i] === v) return ['']; c.look[i] = v; touch(c, name); return [name + ' ' + say]; };
      if (/bright|lighter|more light|less dark/.test(low)) return set('bright', 'is brighter now');
      if (/black and white|black-and-white|\bgrey\b|\bgray\b|no colou?r/.test(low)) return set('bw', 'is black and white now');
      if (/closer|crop|zoom|tighter|nearer/.test(low)) return set('close', 'is cut closer now');
      if (/as it was|original|like before/.test(low) && c.look[i]) return set('', 'is as it was');
      return []; },
    tell: (c, n) => { const m = n.match(/^photo (\d+)(?:, (.+))?/); const i = +m[1] - 1; return 'Photo ' + (i + 1) + ', ' + PHOTOS[i] + (m[2] ? ', ' + m[2] : '') + ': taken ' + ['at 08:10', 'at 12:40', 'at 19:20', 'from nearer'][i < 24 ? Math.floor(i / 8) : 3] + ', sharp, and wide enough for the top of the page.'; },
  };
  ACT.look = (id, arg) => { C[id].one = arg; render('[data-act="look"][aria-pressed="true"]'); };
  ACT.pic = (id, arg) => { const c = C[id]; const n = PHOTOS.length; const p = arg.split(':');
    if (p[0] === 'open') { c.at = +p[1]; return openBig(id, '[data-act="pin"]'); }
    c.at = p[0] === 'at' ? +p[1] : (c.at + (arg === 'next' ? 1 : n - 1)) % n; render(); };
  root.addEventListener('click', (ev) => { // point at a spot in the photo: where you clicked is named in words
    const b = ev.target.closest('[data-act="pin"]'); if (!b) return; const c = C[b.dataset.id]; const q = b.getBoundingClientRect(); let name = 'photo ' + (c.at + 1);
    if (ev.detail > 0) { const x = (ev.clientX - q.left) / q.width; const y = (ev.clientY - q.top) / q.height; name += ', ' + (y < 0.34 ? 'upper ' : y > 0.66 ? 'lower ' : 'middle ') + (x < 0.34 ? 'left' : x > 0.66 ? 'right' : x < 0.5 && y >= 0.34 && y <= 0.66 ? 'left' : 'right'); c.pins[name] = { i: c.at, x: Math.round(x * 320), y: Math.round(y * 200) }; }
    togglePart(c, name);
  });
  /* numbers: one small chart and the one number that matters; bigger, the chart and the whole table, drawn in windows */
  const NAMES = ['Keller', 'Meier', 'Huber', 'Frei', 'Baumann', 'Graf', 'Wyss', 'Roth', 'Suter', 'Vogel', 'Moser', 'Kunz']; const CITIES = ['Zurich', 'Lucerne', 'Bern', 'Basel', 'Zug']; const TRIPS = ['Sicily week', 'Lisbon weekend', 'Madeira on foot', 'Porto and the Douro', 'Seville in spring'];
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']; const MONTH = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const BOOK = Array.from({ length: 400 }, (x, i) => ({ no: i + 1, m: Math.min(11, Math.floor(i / 400 * 12 + ((i * 7) % 5) / 5)), d: 1 + (i * 11) % 28, name: NAMES[(i * 5 + 3) % 12], city: CITIES[(i * 3 + (i >> 3)) % 5], trip: TRIPS[(i * 11 + (i >> 2)) % 5], chf: 380 + ((i * 137) % 61) * 20 }));
  const QUARTER = ['Jan to Mar', 'Apr to Jun', 'Jul to Sep', 'Oct to Dec']; const QUARTER_LONG = ['January to March', 'April to June', 'July to September', 'October to December'];
  BOOK.forEach((b) => { b.day = b.m * 100 + b.d; });
  const inOf = (c) => BOOK.filter((b) => (!c.city || b.city === c.city) && !(c.out && c.out[b.no]));
  const bookOf = (c) => { const k = c.sort.key; return inOf(c).sort((a, b) => (a[k] < b[k] ? -1 : a[k] > b[k] ? 1 : a.no - b.no) * c.sort.dir); };
  const totalOf = (c) => inOf(c).reduce((s, b) => s + b.chf, 0);
  const pctOf = (c) => (c.city ? [9, 14, 6, 17, 11][CITIES.indexOf(c.city)] : 12);
  /* the bars: by quarter, or the months of one quarter, or all twelve months */
  const barsOf = (c) => { const rows = inOf(c); const by = (f) => rows.filter(f).reduce((s, b) => s + b.chf, 0);
    if (c.by === 'month') return (c.q == null ? MON.map((m, i) => i) : [0, 1, 2].map((i) => c.q * 3 + i)).map((m) => ({ n: MONTH[m], w: c.q == null ? MON[m] : MONTH[m], v: by((b) => b.m === m) }));
    return [0, 1, 2, 3].map((q) => ({ n: QUARTER_LONG[q], w: QUARTER[q], v: by((b) => Math.floor(b.m / 3) === q) })); };
  function chartPic(c, bigOne) {
    const bars = barsOf(c); const max = Math.max.apply(null, bars.map((b) => b.v)) || 1; const W = bigOne ? 480 : 240; const H = bigOne ? 190 : 132; const base = H - 22; const top = 22; const slot = (W - 24) / bars.length; const bw = Math.min(slot * 0.68, 84); const many = bars.length > 6; const fs = bigOne ? 10 : 9;
    return svg(W, H, r(12, base, W - 24, 1, 'p-3', 0) + bars.map((b, i) => { const h = Math.max(2, Math.round(b.v / max * (base - top))); const x = 12 + i * slot + (slot - bw) / 2; const val = many || !bigOne ? Math.round(b.v / 1000) + 'k' : money(b.v);
      return r(x, base - h, bw, h, b.v === max ? 'p-acc' : 'p-bar') + tx(x + bw / 2, base - h - 5, many ? fs - 2 : fs, val, 'p-t', ' text-anchor="middle"') + tx(x + bw / 2, H - 7, many ? fs - 2 : fs, b.w, 'p-tm', ' text-anchor="middle"') + (bigOne ? spot(c, { n: b.n, x: 12 + i * slot + 1, y: top - 14, w: slot - 2, h: H - top + 12 }) : ''); }).join(''), 'd-chart', bigOne ? 'Bookings in francs, ' + (c.by === 'month' ? 'by month' : 'by quarter') : '');
  }
  const numT = (c) => '<strong class="d-num-n"' + mk(c, 'the total') + '>' + money(totalOf(c)) + '</strong><span>' + inOf(c).length + ' bookings' + (c.city ? ', only ' + c.city : '') + '</span><span class="d-num-up">+' + pctOf(c) + '% against 2025</span>';
  K.numbers = {
    small: (c) => '<div class="d-num"><button type="button" class="d-num-pic"' + act('big', c.id) + mk(c, 'the chart') + ' aria-label="Bigger: the chart and the table">' + chartPic(c) + '</button><p class="d-num-t">' + numT(c) + '</p></div>',
    big: (c) => { const th = (k, w, cls) => '<button type="button" role="columnheader" class="d-th ' + (cls || '') + '"' + act('sort', c.id, k) + ' aria-sort="' + (c.sort.key === k ? (c.sort.dir > 0 ? 'ascending' : 'descending') : 'none') + '">' + w + (c.sort.key === k ? ic(c.sort.dir > 0 ? 'chevron-up' : 'chevron-down', 12) : '') + '</button>';
      return '<div class="d-numtop"><p class="d-num-t d-num-t--big">' + numT(c) + '</p><div class="d-spotwrap"' + mk(c, 'the chart') + '>' + chartPic(c, true) + '</div></div>' +
        '<div class="d-tab" role="table" aria-label="Every booking in 2026" aria-rowcount="' + inOf(c).length + '"><div class="d-tr d-tr--h" role="row">' + th('day', 'Date') + th('name', 'Customer') + th('city', 'From', 'd-wide') + th('trip', 'Trip', 'd-wide') + th('chf', 'CHF', 'd-numc') + '</div>' +
        '<div class="d-win" data-win="' + c.id + '" tabindex="0" aria-label="The rows; scroll to see more"><div class="d-win-in"></div></div></div><p class="meta">' + inOf(c).length + ' rows' + (c.out ? ' · ' + plural(Object.keys(c.out).length, 'booking is', 'bookings are') + ' taken out' : '') + '</p>'; },
    alter: (c, n, low) => { const out = []; const m = low.match(/\bonly (?:in |for |from )?([a-z]+)/); const city = m && CITIES.find((x) => x.toLowerCase() === m[1]); const row = n && n.match(/^booking (\d+)/); const q = n ? QUARTER_LONG.indexOf(n) : -1;
      if (city && c.city !== city) { c.city = city; c.sort = { key: 'day', dir: 1 }; touch(c, 'the chart'); touch(c, 'the total'); out.push('only ' + city + ' now: ' + inOf(c).length + ' bookings, ' + money(totalOf(c))); }
      else if (/\ball (?:cities|of them|places)\b|every city|everything/.test(low) && c.city) { c.city = ''; touch(c, 'the chart'); touch(c, 'the total'); out.push('all cities again: ' + money(totalOf(c))); }
      if (row && (OUT.test(low) || /not count|cancel/.test(low))) { (c.out = c.out || {})[+row[1]] = true; touch(c, 'the total'); touch(c, 'the chart'); out.push('booking ' + row[1] + ' is taken out; the total is ' + money(totalOf(c)) + ' now'); }
      if (/\b(?:by|per|each|every) month\b|\bmonths\b|\bmonthly\b/.test(low) && !(c.by === 'month' && (c.q == null ? -1 : c.q) === q)) { c.by = 'month'; c.q = q < 0 ? null : q; touch(c, 'the chart'); out.push('the chart shows ' + (q < 0 ? 'every month' : 'the months of ' + QUARTER_LONG[q]) + ' now'); }
      else if (/\b(?:by|per) quarter\b|\bquarters\b/.test(low) && c.by === 'month') { c.by = ''; c.q = null; touch(c, 'the chart'); out.push('the chart shows the quarters again'); }
      return out; },
    tell: (c, n) => { const b = barsOf(Object.assign({}, c, n.indexOf(' to ') > 0 ? { by: '', q: null } : { by: 'month', q: null })).find((x) => x.n === n); const row = n.match(/^booking (\d+)/);
      if (row) { const k = BOOK[+row[1] - 1]; return 'Booking ' + k.no + ': ' + k.name + ' from ' + k.city + ', ' + k.trip + ', ' + k.d + ' ' + MONTH[k.m] + ', ' + money(k.chf) + '.'; }
      return b ? n + ': ' + money(b.v) + ', ' + Math.round(b.v / (totalOf(c) || 1) * 100) + '% of the year.' + (n === 'October to December' ? ' Most people book their spring trip before the new year.' : '') : ''; },
  };
  ACT.sort = (id, k) => { const c = C[id]; c.sort = { key: k, dir: c.sort.key === k ? -c.sort.dir : 1 }; winTop[id] = 0; render('[data-act="sort"][data-arg="' + k + '"]'); };
  const winTop = {};
  function drawWin(el) { // only the rows in sight are in the page
    const c = C[el.dataset.win]; const rows = bookOf(c); const H = phone() ? 44 : 36; const box = el.firstElementChild; box.style.height = rows.length * H + 'px';
    if (el.dataset.ready == null) { el.dataset.ready = ''; el.scrollTop = winTop[c.id] || 0; }
    const start = Math.max(0, Math.floor(el.scrollTop / H) - 4); const end = Math.min(rows.length, start + Math.ceil(el.clientHeight / H) + 8); winTop[c.id] = el.scrollTop;
    if (box.dataset.from === start + ':' + end) return; box.dataset.from = start + ':' + end;
    const had = document.activeElement && box.contains(document.activeElement) ? document.activeElement.dataset.arg : null;
    box.innerHTML = '<div class="d-win-rows">' + rows.slice(start, end).map((b, i) => { const n = 'booking ' + b.no + ', ' + b.name;
      return '<button type="button" role="row" aria-rowindex="' + (start + i + 2) + '" class="d-tr d-part"' + act('part', c.id, n) + ' aria-pressed="' + isAbout(c, n) + '"' + (c.notes[n] ? ' title="You wrote: ' + esc(c.notes[n]) + '. This draft does not draw that change."' : '') + '><span role="cell">' + b.d + ' ' + MON[b.m] + '</span><span role="cell" class="truncate">' + esc(b.name) + '</span><span role="cell" class="d-wide">' + b.city + '</span><span role="cell" class="d-wide truncate">' + b.trip + '</span><span role="cell" class="d-numc">' + String(b.chf).replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '</span></button>'; }).join('') + '</div>';
    box.firstElementChild.style.transform = 'translateY(' + start * H + 'px)';
    if (had) { const f = Array.from(box.querySelectorAll('[data-arg]')).find((x) => x.dataset.arg === had); if (f) f.focus({ preventScroll: true }); }
  }
  const slideTo = (v) => root.querySelectorAll('[data-ba]').forEach((el) => el.style.setProperty('--at', v + '%'));
  afterRender = () => { root.querySelectorAll('[data-win]').forEach(drawWin); slideTo(ui.slide == null ? 50 : ui.slide); root.querySelectorAll('[data-slide]').forEach((el) => { el.value = ui.slide == null ? 50 : ui.slide; }); };
  root.addEventListener('input', (ev) => { if (ev.target.dataset.slide == null) return; ui.slide = +ev.target.value; slideTo(ui.slide); });
  /* a set: you go through it in place, and the chat gets one line at the end */
  K.set = {
    small: (c) => '<div class="d-res"><button type="button" class="d-res-pic"' + act('big', c.id) + ' aria-label="Bigger: poster ' + (c.at + 1) + '">' + posterPic(c, c.at) + '</button><p class="d-res-t"><strong>' + esc(c.names[c.at]) + '</strong><span class="meta" role="status">' + (c.at + 1) + ' of ' + c.names.length + '</span></p></div>',
    big: (c) => '<div class="d-spotwrap">' + posterPic(c, c.at, 'Poster ' + (c.at + 1) + ': ' + c.names[c.at], POSTERSPOT.map((s) => spot(c, Object.assign({}, s, { n: 'poster ' + (c.at + 1) + ', ' + s.n }))).join('')) + '</div><p class="d-gal-n"><strong>' + esc(c.names[c.at]) + '</strong><span class="meta">' + (c.at + 1) + ' of ' + c.names.length + '</span></p>' + Object.keys(c.notes).filter((n) => n.indexOf('poster ' + (c.at + 1) + ',') === 0).map((n) => '<p>' + plainOf(c, n) + '</p>').join(''),
    answers: (c) => '<button type="button" class="btn outline sm"' + act('ans', c.id, 'use') + '>Use it</button><button type="button" class="btn ghost sm"' + act('ans', c.id, 'not') + '>Not this one</button>' + (c.at ? '<button type="button" class="btn ghost sm"' + act('ans', c.id, 'back') + '>One back</button>' : ''),
    answer: (c, arg) => { if (arg === 'back') { c.at -= 1; c.res.pop(); render(); return true; } c.res[c.at] = arg; if (c.at < c.names.length - 1) { c.at += 1; render(); return true; }
      const u = c.res.filter((x) => x === 'use').length; T.posters.lines.push({ k: 'note', text: 'You went through the 5 posters in Your helper: ' + u + ' used, ' + (5 - u) + ' not' }); T.posters.why = u + ' of 5 posters go to print'; return 'Set of 5: you use ' + u + ', ' + (5 - u) + ' not'; },
    reset: (c) => { c.at = 0; c.res = []; },
    demoDone: (c) => { ['use', 'use', 'not', 'use', 'use'].forEach((a) => answer(c, a)); },
  };
  /* six small finished things: one line, closed together or looked through */
  function sixHtml() {
    const ids = ['s1', 's2', 's3', 's4', 's5', 's6'];
    if (ui.six === 'closed') return '<p class="d-fold" data-st="done">' + ic('check', 14) + '<span>You closed 6 small finished things</span><button type="button" class="btn ghost xs d-inline"' + act('six', 'open') + '>Undo</button></p>';
    return '<div class="d-six"><p class="d-fold">' + ic('check', 14) + '<span>6 small things are finished.</span><button type="button" class="btn ghost xs d-inline"' + act('six', 'closed') + '>Close all 6</button><button type="button" class="btn ghost xs d-inline"' + act('six', ui.six === 'look' ? 'open' : 'look') + ' aria-expanded="' + (ui.six === 'look') + '">Look through</button></p>' +
      (ui.six === 'look' ? ids.map((id) => '<button type="button" class="d-kid"' + act('go', id) + '><span class="d-kid-t"><strong class="truncate">' + esc(T[id].title) + '</strong><span class="meta truncate">' + esc(T[id].lines[0].text) + '</span></span>' + ic('chevron-right', 14) + '</button>').join('') : '') + '</div>';
  }
  ACT.six = (id) => { const was = ui.six; ui.six = id; ['s1', 's2', 's3', 's4', 's5', 's6'].forEach((s) => { if (id === 'closed') T[s].lines.push({ k: 'note', text: 'Closed, from Your helper' }); else if (was === 'closed') T[s].lines.pop(); }); ui.bottom.main = false; render(id === 'closed' ? '[data-act="six"]' : undefined); };

  /* ----- Only you: the act and its reach in the button, then one plain step in another place. Words never press it. ----- */
  const ARM_MS = 600; // a double click never reaches the real step
  const onlyK = {
    small: (c) => '<dl class="d-kv">' + c.facts.map((f) => '<div' + mk(c, f[0]) + '><dt class="meta">' + esc(f[0]) + '</dt><dd>' + esc(f[1]) + '</dd></div>').join('') + c.parts.filter((p) => c.chg[p.n]).map((p) => '<div' + mk(c, p.n) + '><dt class="meta">Changed</dt><dd>' + esc(p.a + ' · ' + p.b) + '</dd></div>').join('') + '</dl>',
    big: rowsOf,
    /* the real step comes above the first button, and the first button keeps its place on the screen: a second click on the same spot meets nothing */
    answers: (c) => (c.arm ? '<div class="d-step2"><p class="d-step" role="status">' + esc(c.act.step) + '</p><span class="d-step2-b"><button type="button" class="btn outline sm"' + act('ans', c.id, 'no') + '>Not yet</button><button type="button" class="btn outline sm d-now"' + act('ans', c.id, 'now') + '>' + ic(c.act.icon, 14) + esc(c.act.now) + '</button></span></div>' : '') +
      '<button type="button" class="btn outline sm d-actbtn"' + act('ans', c.id, 'arm') + (c.arm ? ' disabled' : '') + '>' + ic(c.act.icon, 14) + esc(c.act.label) + '</button>' + (c.arm ? '' : '<button type="button" class="btn outline sm"' + act('ans', c.id, 'off') + '>' + esc(c.act.off) + '</button>'),
    answer: (c, arg) => {
      if (arg === 'arm') { c.arm = Date.now(); pinned('[data-card="' + c.id + '"] .d-actbtn', '[data-act="ans"][data-arg="no"]'); return true; }
      if (arg === 'now' && !frozen && Date.now() - c.arm < ARM_MS) return true; // too soon after the first press: not a decision
      if (arg === 'no') { c.arm = 0; pinned('[data-card="' + c.id + '"] .d-actbtn', '[data-act="ans"][data-arg="arm"]'); return true; }
      if (arg === 'off' && c.act.later) { T[c.chat].later = true; strip(ui.sel, 'Later: it waits at the end of the line', 'unlater:' + c.chat); render(); return true; }
      if (arg === 'off') return 'Left off';
      c.undo = c.act.undo; return c.act.did;
    },
    reset: (c) => { if (c.ans === 'now') T[c.chat].lines.push({ k: 'note', text: c.act.back + ' · ' + NOW }); c.arm = 0; c.undo = null; },
    demoDone: (c) => { answer(c, 'arm'); answer(c, 'now'); },
  };
  K.live = Object.assign({}, onlyK, { big: (c) => '<div class="d-spotwrap">' + layoutPic({ id: 'c' }, 'The Sicily week page') + '</div>' + rowsOf(c),
    alter: (c, n, low, text) => { const P = (name) => c.parts.find((p) => p.n === name); const on = (name, re) => (n ? n === name : re.test(low)); const q = quoted(text); const set = (name, o, say) => { Object.assign(P(name), o); touch(c, name); return [say]; };
      if (on('the line on the Home page', /home page|\bline\b/)) { if (OUT.test(low) || /\bno (?:new )?line\b/.test(low)) { c.talk = 'It adds one page. Nothing else on the website changes.'; return set('the line on the Home page', { a: 'Home page: no new line', b: 'The Home page stays as it is' }, 'the Home page gets no new line'); } if (q || /short/.test(low)) return set('the line on the Home page', { b: '“' + (q || 'New: Sicily week') + '”' }, 'the line on the Home page says “' + (q || 'New: Sicily week') + '” now'); }
      if (on('the new page', /under trips|\bsecond\b|\blower\b/) && /second|lower|further down|not first|below/.test(low)) { c.facts[0][1] = 'Your website, second under Trips'; touch(c, 'Where'); return set('the new page', { b: 'Second under Trips' }, 'the new page is second under Trips now'); }
      if (on('the booking form', /booking form|\bform\b/)) { if (/bank transfer only|only (?:by )?bank|without (?:the )?card|no card/.test(low)) return set('the booking form', { b: 'Payment by bank transfer only' }, 'the booking form takes bank transfer only'); if (/closed|not open|keep it shut|later/.test(low)) return set('the booking form', { a: 'Booking form: closed for now', b: 'It opens when you say so' }, 'the booking form stays closed for now'); }
      return []; } });
  K.run = onlyK;

  /* ----- Needs you: no review card. The helper talks, with ways on; or a short list you tick. ----- */
  K.blocked = {
    small: (c) => '<p class="meta">What I tried:</p><ul class="d-facts">' + c.tried.map((t) => '<li>' + esc(t) + '</li>').join('') + '</ul>',
    big: rowsOf,
    answer: (c, arg) => { const it = T[c.chat]; const o = c.opts.find((x) => x.id === arg); if (arg !== 'stop') { it.state = 'work'; it.step = arg === 'again' ? 'trying again' : 'using last week’s list'; } reply(c.chat, arg === 'again' ? 'Trying again now.' : arg === 'old' ? 'I use last week’s list. Nine new people are not on it.' : 'Stopped. Nothing was sent.'); return 'You chose ' + o.name; },
    reset: (c) => { T[c.chat].state = 'quiet'; },
  };
  K.try = {
    small: (c) => '<ol class="d-steps">' + c.steps.map((s, i) => '<li><button type="button" class="d-tick" role="checkbox" aria-checked="' + !!c.ticks[i] + '"' + act('tick', c.id, i) + '><span class="d-tickbox" aria-hidden="true">' + (c.ticks[i] ? ic('check', 12) : '') + '</span><span>' + esc(s) + '</span></button></li>').join('') + '</ol>',
    big: (c) => '<div class="d-spotwrap">' + readerPic([{ n: 'the screen', x: 120, y: 30, w: 80, h: 48 }, { n: 'the keys', x: 120, y: 86, w: 80, h: 80 }].map((s) => spot(c, s)).join('')) + '</div><div class="d-parts">' + c.steps.map((s, i) => part(c, 'step ' + (i + 1), '<span class="d-prow"><strong>' + (i + 1) + '. ' + esc(s) + '</strong></span>')).join('') + '</div>',
    answers: (c) => '<button type="button" class="btn outline sm"' + act('ans', c.id, 'works') + '>It works</button><button type="button" class="btn outline sm"' + act('ans', c.id, 'not') + '>It does not work</button>',
    answer: (c, arg) => { if (arg === 'works') { reply(c.chat, 'Good. I pay the CHF 1.00 back to the card.'); return 'It works'; } c.asked = true; say(c.chat, 'What went wrong? Write it here, or add a picture of the screen.'); ui.bottom[c.chat] = true; render('#box-' + c.chat); return true; },
    reset: (c) => { c.ticks = {}; c.asked = false; T[c.chat].state = 'quiet'; },
    tell: (c, n) => ({ 'the screen': 'The screen: after the card is held to it, it must say “Paid” and the amount.', 'the keys': 'The keys: type 1, 0, 0 and then OK. C clears a wrong number.' }[n] || (n.indexOf('step') === 0 ? cap(n) + ': ' + c.steps[+n.slice(5) - 1] + '. Tick it on the card when it is done.' : '')),
    demoDone: (c) => answer(c, 'works'),
  };
  ACT.tick = (id, arg) => { const c = C[id]; c.ticks[arg] = !c.ticks[arg]; render(); };

  const topLine = (c, short) => {
    const f = fam(c); const you = c.st === 'open';
    const bits = short ? [] : [c.holds || (c.v > 1 || c.time ? '' : f === 'look' ? 'finished' : f === 'only' ? 'only you can' : ''), c.time ? c.time.when : ''].filter(Boolean);
    return (f === 'only' ? '<span class="d-lock"' + (you ? ' data-on' : '') + '>' + ic('lock', 12) + '</span>' : '<span class="d-dot"' + (you ? ' data-on' : '') + '></span>') + '<strong>' + KIND[c.kind][1] + (c.v > 1 ? ' ' + c.v : '') + '</strong>' + bits.map((b) => '<span class="meta">' + esc(b) + '</span>').join('');
  };
  const answers = (c) => {
    if (c.job) return '<p class="meta d-busy" role="status"><span class="spinner"></span>It is changing. The answers come back with the result.</p>'; // no Done while it works
    const k = K[c.kind]; if (k.answers) return k.answers(c);
    if (fam(c) === 'look') return lookAns(c);
    return k.own ? '' : (c.opts || []).map((o) => optBtn(c, o)).join('');
  };
  const moreToSee = (c) => !!K[c.kind].big && !(c.kind === 'blocked' && !fits());
  const bigBtn = (c) => { if (!moreToSee(c)) return ''; const inp = ui.inplace[c.id];
    if (ui.big && ui.big.card === c.id) return '<span class="meta d-shown">Shown at the right</span>';
    return '<button type="button" class="btn ghost sm d-bigbtn"' + act('big', c.id) + (inp ? ' aria-expanded="true"' : '') + '>' + ic(inp ? 'chevron-up' : 'expand', 14) + (inp ? 'Smaller' : 'Bigger') + '</button>'; };
  const HINT = '<p class="meta d-hint">Click a part to write about it</p>';
  function bigThing(c) { seen = new Set(); const h = (K[c.kind].big || K[c.kind].small)(c); const had = seen; seen = null; // a change this draft does not draw is said in plain words, at the part or under the picture
    return '<div class="d-thing d-thing--big" data-thing="' + c.id + '">' + HINT + h + Object.keys(c.notes).filter((n) => !had.has(n) && !/^(?:photo|poster) \d/.test(n)).map((n) => '<p class="meta d-plain">' + esc(cap(n)) + ': you wrote “' + esc(c.notes[n]) + '”. This draft does not draw that change.</p>').join('') + '</div>'; }
  const newsOf = (c) => (c.news && c.news.length ? '<p class="d-part-new"><span class="badge">New</span><span>' + esc(c.news.map(cap).join('. ') + '.') + '</span></p>' : '') + (c.plain && c.plain.length ? '<p class="meta d-plain">You wrote: “' + esc(c.plain.join('”, “')) + '”. This draft does not draw that change.</p>' : '');
  /* o.guest: shown in the chat of the epic, asked by a ticket inside; o.sheet: on the sheet of all cards (no buttons that act) */
  function cardHtml(c, o) {
    o = o || {}; const f = fam(c); const k = K[c.kind];
    if (c.st === 'out') return '<p class="d-fold" data-card="' + c.id + '" data-st="out"><span class="meta">' + KIND[c.kind][1] + (c.v > 1 ? ' ' + c.v : '') + ' from ' + esc(c.outAt || 'before') + ' · a newer one is below</span></p>';
    if (c.st === 'done') return '<p class="d-fold" data-card="' + c.id + '" data-st="done">' + ic('check', 14) + '<span>' + (o.guest ? esc(T[c.chat].title) + ': ' : '') + esc(c.did) + '</span>' +
      (c.fixed ? '' : '<button type="button" class="btn ghost xs d-inline"' + act('reopen', c.id) + '>' + (c.undo || (f === 'look' ? 'Open again' : 'Change')) + '</button>') + '</p>';
    const beside = ui.big && ui.big.card === c.id && !o.sheet; const inp = ui.inplace[c.id] && !o.sheet && !beside;
    const a = answers(c);
    return '<article class="d-card" data-card="' + c.id + '" data-fam="' + f + '" data-kind="' + c.kind + '"' + (beside ? ' data-beside' : '') + ' aria-label="' + KIND[c.kind][1] + ': ' + esc(c.say) + '">' +
      '<header class="d-card-top"><p class="d-topline">' + topLine(c) + '</p>' + (o.sheet ? '' : bigBtn(c)) + '</header>' +
      (c.checked ? '<p class="meta d-checked">' + ic('check', 12) + 'Checked by the Reviewer: looks right</p>' : '') +
      '<p class="d-card-say">' + (o.guest ? '<span class="meta">' + esc(T[c.chat].title) + ' asks: </span>' : '') + esc(c.say) + '</p>' + newsOf(c) +
      (c.time ? '<p class="meta d-card-time">' + esc(c.time.nothing) + '</p>' : '') +
      (inp ? bigThing(c) : k.small ? '<div class="d-thing" data-thing="' + c.id + '">' + k.small(c) + '</div>' : '') +
      (a ? '<div class="d-ans">' + a + '</div>' : '') + '</article>';
  }

  /* ================= what an answer does ================= */
  const strip = (id, text, undo) => { ui.strip = { id, text, undo }; };
  const visible = (el) => el.getClientRects().length > 0;
  const rectOf = (sel) => { if (frozen) return null; const el = Array.from(root.querySelectorAll(sel)).filter(visible).pop(); return el ? el.getBoundingClientRect() : null; };
  function answer(c, arg) {
    if (c.job || c.st !== 'open') return;
    const f = fam(c); const k = K[c.kind]; const it = T[c.chat]; const sel = '[data-card="' + c.id + '"]'; const was = rectOf(sel);
    const r0 = k.answer ? k.answer(c, arg) : null; if (r0 === true) return;
    settle(it.id);
    if (f === 'look' && arg === 'later') { it.later = true; strip(ui.sel, 'Later: it waits at the end of the line', 'unlater:' + it.id); return render(); }
    const o = (c.opts || []).find((x) => x.id === arg);
    c.st = 'done'; c.did = typeof r0 === 'string' ? r0 : f === 'look' ? 'Done' : k.did ? k.did(c, o) : 'You chose ' + o.name; c.ans = arg; ui.handled += 1; delete ui.inplace[c.id];
    if (ui.big && ui.big.card === c.id) ui.big = null;
    const real = f === 'only' && arg === 'now'; strip(ui.sel, f === 'look' ? 'Done' : real ? c.act.short : 'Answered', real ? null : 'reopen:' + c.id);
    if (was) ui.flip.push({ sel, rect: was }); // it folds with the same short motion it grows with
    ui.bottom[ui.sel] = true; render('.d-strip .d-next || .d-strip [data-act=undo]');
  }
  function pinned(sel, focusSel) { // draw again, and keep this element exactly where it is on the screen
    const at = (() => { const el = Array.from(root.querySelectorAll(sel)).filter(visible).pop(); return el ? el.getBoundingClientRect().top : null; })(); render(focusSel);
    const el = Array.from(root.querySelectorAll(sel)).filter(visible).pop(); const sc = el && el.closest('[data-log],[data-scroll]'); if (at != null && sc) sc.scrollTop += el.getBoundingClientRect().top - at;
  }
  function reopen(c) { if (K[c.kind].reset) K[c.kind].reset(c); c.st = 'open'; c.ans = null; c.did = ''; ui.strip = null; render('[data-card="' + c.id + '"] .btn'); }

  /* ================= the pretend helper: what words do (the rules are in words.js) ================= */
  /* what happens to your message: one line right under the newest one you sent, one state at a time.
     Every word of it is in this one table (the final words of part D, from ORCH-7021; not picked by the person yet). */
  const MSG = {
    got: { line: 'On your computer. Starting the helper…' }, // received, starting
    line: { line: 'Waiting: 7 of 7 helpers are busy. You are next.', btn: 'Start one more now', act: 'again' },
    work: { since: 's since you sent', btn: 'Stop', act: 'stop' }, // the line is the step; the seconds count up and are not read aloud
    needs: { line: 'Your helper waits for your answer.', btn: 'Show the question', act: 'showq' },
    stuck: { line: 'No sign from your helper for 2 min. Your message and its work are kept.', btn: 'Restart helper', act: 'again' },
    unread: { line: 'Not read', btn: 'Send again', act: 'again' }, // after Stop
    wait: { line: 'Waits for the helper to read it' }, read: { line: 'Read', btn: 'Stop', act: 'stop' }, // written while it works
    steps: { result: ['Reads the ferry times', 'Changes the page'], document: ['Reads the letter', 'Writes it again'], numbers: ['Counts the bookings again', 'Draws the chart'], pictures: ['Looks at the photo', 'Changes it'], tests: ['Reads the check that failed', 'Runs all 24 again'], live: ['Reads the page', 'Changes what goes live'], any: ['Reads what you wrote', 'Changes it'] },
  };
  const jobOf = (it) => it.lines.filter((l) => l.k === 'card' && C[l.id].job).map((l) => C[l.id]).pop() || null;
  const KEPT = ['stuck', 'unread', 'line', 'needs'];
  const settle = (id) => { T[id].lines.forEach((l) => { if (l.k === 'me' && l.st && !KEPT.includes(l.st)) l.st = null; }); }; // the answer stands there: no line
  const secsOf = (l) => Math.max(0, Math.round((Date.now() - (l.sent || Date.now())) / 1000));
  function msgState(it, l) { // only under the newest message you sent
    if (!l.st || !MSG[l.st]) return ''; const m = MSG[l.st]; const c = jobOf(it); if (l.st === 'needs' && !newest(it)) return '';
    const words = l.st === 'work' ? (c ? (MSG.steps[c.kind] || MSG.steps.any)[c.job.at - 1] : MSG.steps.any[0]) : m.line;
    return '<p class="d-msg" data-st="' + l.st + '">' + (l.st === 'got' || l.st === 'work' ? '<span class="spinner"></span>' : '') + '<span role="status">' + words + '</span>' +
      (l.st === 'work' ? '<span aria-hidden="true">· <span data-secs="' + (l.sent || 0) + '">' + secsOf(l) + '</span> ' + m.since + '</span>' : '') +
      (m.btn && (m.act !== 'stop' || c) ? '<button type="button" class="btn ghost xs d-inline"' + act(m.act, it.id) + '>' + m.btn + '</button>' : '') + '</p>';
  }
  setInterval(() => { root.querySelectorAll('[data-secs]').forEach((el) => { el.textContent = Math.max(0, Math.round((Date.now() - +el.dataset.secs) / 1000)); }); }, 1000);
  ACT.again = (id) => { const it = T[id]; const l = it.lines.filter((x) => x.k === 'me').pop(); if (!l) return; it.lines.splice(it.lines.indexOf(l), 1); ui.about[id] = l.about || []; send(id, l.text); };
  ACT.stop = (id) => { const it = T[id]; const c = jobOf(it); if (!c) return; c.job = null; it.state = 'quiet'; const last = it.lines.filter((x) => x.k === 'me').pop(); it.lines.forEach((l) => { if (l.k === 'me' && l.st) l.st = l === last ? 'unread' : null; }); ui.bottom[id] = true; render('.d-msg [data-act="again"]'); };
  ACT.showq = (id) => { const c = newest(T[id]); if (!c) return; render('[data-card="' + c.id + '"] .btn, [data-card="' + c.id + '"] .d-opt'); const el = root.querySelector('.chat-log [data-card="' + c.id + '"]'); if (el) el.scrollIntoView({ block: 'nearest' }); };
  const OFFERS = []; const offer = (label, run) => ({ k: OFFERS.push({ run }) - 1, label });
  ACT.offer = (k) => { const o = OFFERS[+k]; if (!o || o.used) return; o.used = true; o.run(); };
  function reply(id, text, o) { replyTo(id, text, o); }
  function replyTo(id, text, o) { if (C[id] && !T[id]) id = C[id].chat; if (ui.sel !== id && T[ui.sel].lead && guestOf(T[ui.sel])) id = ui.sel; later(() => { settle(id); say(id, text, o); ui.bottom[id] = true; ui.fresh[id] = true; render(); }, 700); }
  function tell(c, n) { const k = K[c.kind]; const t = k.tell && k.tell(c, n); if (t) return t; const p = (c.parts || []).find((x) => x.n === n); if (p) return cap(n) + ': ' + p.a + (p.b ? ', ' + p.b.charAt(0).toLowerCase() + p.b.slice(1) : '') + '.' + (p.why ? ' ' + p.why : ''); return 'I have no more on ' + n + ' than the card shows.'; }
  /* one piece of work per card. A second change while it runs joins it: one result comes, with both. */
  function startWork(c, text, about, me) {
    const it = T[c.chat];
    if (c.job) { c.job.items.push({ text, about }); if (me) { me.st = 'wait'; const job = c.job; later(() => { if (c.job === job && me.st === 'wait') { me.st = 'read'; render(); } }, 500); } ui.bottom[it.id] = true; return false; }
    if (c.st === 'done') { c.st = 'open'; c.ans = null; } // a change to a finished thing opens it again
    const mode = about.length || (fam(c) !== 'look' && fam(c) !== 'only') ? 'place' : 'new'; // pointed at: it changes where it is; else a new card comes
    const job = c.job = { items: [{ text, about }], mode, at: 1, me }; it.state = 'work'; const quick = mode === 'place';
    later(() => { if (c.job === job && me && me.st) { me.st = 'work'; render(); } }, quick ? 350 : 500);
    later(() => { if (c.job === job) { job.at = 2; render(); } }, quick ? 800 : 1200);
    later(() => finishWork(c, job), quick ? 1300 : 2100);
    ui.bottom[it.id] = true; return true;
  }
  function finishWork(c, job) {
    const it = T[c.chat]; if (!job || c.job !== job) return; c.job = null; settle(it.id); let t = c; const sel = '[data-card="' + c.id + '"]'; const was = rectOf(sel);
    if (job.mode === 'new') { c.st = 'out'; c.outAt = NOW; t = card(c.id + '~', c.kind, c.chat, Object.assign(JSON.parse(JSON.stringify(Object.assign({}, c, { job: null }))), { id: c.id + '~', st: 'open', v: c.v + 1, notes: {}, chg: {}, flash: {}, outAt: null, news: [], plain: [] })); }
    const alter = K[t.kind].alter; const said = []; const plain = [];
    job.items.forEach((x) => { const low = WORDS.norm(x.text); let got = [];
      if (x.about.length) x.about.forEach((n) => { const g = alter ? alter(t, n, low, x.text) : []; if (g.length) got = got.concat(g); else t.notes[n] = x.text; });
      else if (alter) got = alter(t, null, low, x.text);
      if (got.length) said.push.apply(said, got.filter(Boolean)); else plain.push(x.text); });
    const words = (said.length ? said.map(cap).join('. ') + '.' : '') + (plain.length ? (said.length ? ' ' : '') + 'This draft does not draw “' + plain.join('”, “') + '”' + (job.items.some((x) => x.about.length) ? '; it is written where you pointed.' : '.') : '');
    if (job.mode === 'new') { t.news = said; t.plain = plain; it.lines.splice(it.lines.length - 1, 0, { k: 'h', text: said.length ? 'Done, have a look.' : 'Here it is again.' }); if (ui.big && ui.big.card === c.id) ui.big.card = t.id; if (ui.inplace[c.id]) { ui.inplace[t.id] = true; delete ui.inplace[c.id]; } if (was) ui.flip.push({ sel: '[data-card="' + t.id + '"]', rect: was }); }
    else say(it.id, words + (t.st === 'open' && fam(t) === 'decide' ? ' It is still open.' : ''));
    it.state = 'quiet'; it.later = false; ui.fresh[it.id] = true; ui.bottom[it.id] = true; render();
  }
  const ctxOf = (c, about) => ({ fam: fam(c), kind: c.kind, st: c.st === 'open' ? 'open' : 'done', opts: c.opts, about: about.length > 0, real: c.ans === 'now', undo: c.undo, canFix: c.kind === 'tests' && c.checks.some((x) => x.fail), asked: !!c.asked });
  function pick(c, optId, more) { // an answer in words; "B, but with the picture on top" is drawn that way
    const o = (c.opts || []).find((x) => x.id === optId); const tail = more ? more.replace(/^(?:but|and)\s+/, '') : ''; const got = tail && K[c.kind].alter ? K[c.kind].alter(c, o.name, WORDS.norm(tail), tail) : [];
    answer(c, optId); if (c.st !== 'done' || !tail) return;
    c.did += ', ' + tail; reply(c.chat, got.length ? got.map(cap).join('. ') + '. I build it that way.' : o.name + ', ' + tail + '. I build it that way.', got.length && c.kind === 'choice' ? { pic: () => layoutPic(o, o.name + ': ' + o.say) } : null);
  }
  function failTry(c, text) { const it = T[c.chat]; c.st = 'done'; c.did = 'It does not work: “' + text + '”'; c.ans = 'not'; it.state = 'work'; it.step = 'looking at the card reader'; ui.handled += 1; delete ui.inplace[c.id]; if (ui.big && ui.big.card === c.id) ui.big = null; reply(c.chat, 'Thanks. I look at it and come back here.'); ui.bottom[it.id] = true; render(); }
  const RUN = {
    narrow: (c, x) => (x.opt ? pick(c, x.opt, x.tail) : (startWork(c, x.tail, []), render())), 
    works: (c) => answer(c, 'works'), fails: (c, x) => failTry(c, x.text), undo: (c) => reopen(c), repick: (c, x) => { reopen(c); answer(c, x.opt); },
    idea: (c, x) => { const it = T[c.chat]; c.st = 'done'; c.did = 'Next try, as you wrote: “' + x.text + '”'; c.ans = 'idea'; it.state = 'work'; it.step = 'trying your idea'; ui.handled += 1; reply(c.chat, 'I try that now.'); render(); },
  };
  const ASK = { narrow: () => 'Then it is this, narrower:', works: () => 'So it works?', fails: (x) => 'So it does not work: “' + x.text + '”?', undo: () => 'Taking it back is yours to press:', repick: () => 'It is answered. Change it?', idea: (x) => 'Shall I try that: “' + x.text + '”?' };
  function cardSays(c, text, about, me) {
    const id = c.chat; const f = fam(c); const r = WORDS.read(text, ctxOf(c, about));
    if (c.job) { if (r.do === 'change' || r.do === 'fix') return startWork(c, r.text || text, about, me); if (r.do !== 'ask' && r.do !== 'small') return reply(id, 'It is still changing. One moment.'); }
    switch (r.do) {
      case 'ask': return reply(id, about.length ? about.map((n) => tell(c, n)).join(' ') + ' Nothing is changed.' : c.talk || (f === 'decide' ? 'Either works. It stays open until you choose.' : 'It is as the card shows. Say what to change, and I do it.'));
      case 'small': return reply(id, r.how === 'nothing' ? 'Nothing is done here yet, so there is nothing to take back.' : r.how === 'no' ? 'All right. Nothing is changed.' : 'You are welcome.' + (c.st === 'open' && f !== 'look' ? ' It stays open.' : ''));
      case 'back': later(() => { me.st = 'needs'; }, 700); return reply(id, 'I am not sure which one you mean, so it stays open. Which is it?', { btns: c.id });
      case 'pick': return pick(c, r.opt, r.more);
      case 'sort': c.ideas.forEach((x, i) => { c.sort[i] = r.nums.includes(i + 1) ? 'keep' : 'later'; }); c.sorted = true; return reply(id, 'Sorted: ' + ideaN(c, 'keep') + ' kept, the rest for later. Press Save when it is right.');
      case 'done': return answer(c, 'done');
      case 'change': case 'fix': return startWork(c, r.text || text, about, me);
      case 'leave': return reply(id, 'All right, I leave it as it is. Nothing is changed.');
      case 'offer': return reply(id, ASK[r.run.t](r.run), { offer: offer(cap(r.label), () => RUN[r.run.t](c, r.run)) });
      case 'nopress': return reply(id, 'I don’t press it by myself. The button is on the card.');
      case 'unsure': return reply(id, c.kind === 'try' ? 'Did it work? The two buttons are on the card.' : f === 'only' ? 'Tell me what to change. The button on the card stays yours.' : 'Tell me what to change, and I start.');
      case 'note': return c.kind === 'try' ? failTry(c, r.text) : reply(id, c.talk || 'I read it.');
      case 'closed': return reply(id, cap(c.did.replace(/^You /, 'you ').replace(/\.$/, '')) + '. Press ' + (c.undo || (f === 'look' ? 'Open again' : 'Change')) + ' on it to answer again.');
      default: return reply(id, c.talk || 'I read it.');
    }
  }
  function send(id, raw) {
    const it = T[id]; const text = (raw != null ? raw : ui.text[id] || '').trim(); if (!text) return;
    const about = (ui.about[id] || []).slice();
    const c = ui.big && C[ui.big.card].chat === id && id !== 'main' ? C[ui.big.card] : id === 'main' ? null : it.lead ? guestOf(it) : newest(it) || lastDone(it);
    settle(id); const me = { k: 'me', text, t: NOW, about, st: 'got', sent: Date.now() }; it.lines.push(me); ui.text[id] = ''; ui.about[id] = []; ui.strip = null; ui.bottom[id] = true;
    if (id === 'main' || (it.lead && !c)) mainSays(text, id);
    else if (!c) reply(id, WORDS.read(text, { fam: 'none' }).do === 'small' ? 'You are welcome.' : it.state === 'work' ? 'I read it and take it into the work.' : 'Tell me what to change, and I start.');
    else cardSays(c, text, about, me);
    render('#box-' + id);
  }
  const findItems = () => ORDER.filter((id) => id !== 'main' && T[id].kind !== 'chat').map((id) => ({ id, title: T[id].title, key: T[id].key, text: T[id].lines.map((l) => (l.k === 'card' ? C[l.id].say : typeof l.text === 'string' ? l.text : '')).join(' ') }));
  const whereIs = (id) => { const it = T[id]; return it.title + (it.key ? ' (' + it.key + ')' : '') + ': ' + (waits(it) ? 'it waits for you.' : it.state === 'work' ? 'a helper works on it' + (it.step ? ', ' + it.step : '') + '.' : it.state === 'done' ? 'it is finished.' : 'nothing waits there.'); };
  function mainSays(text, at) {
    const r = WORDS.readMain(text, { batch: at === 'main' && C.same.st === 'open', n: C.same.rows.length }); const q = queue(); const first = q[0]; const re = (t, o) => replyTo(at, t, o);
    const open = (id) => offer('Open ' + T[id].title, () => go(id));
    if (r.do === 'small') return re(r.how === 'nothing' ? 'Nothing here waits for a yes or a no.' : 'You are welcome.');
    if (r.do === 'all') return answer(C.same, r.opt);
    if (r.do === 'offer') return re('For all 4 tickets?', { offer: offer(r.label, () => answer(C.same, r.run.opt)) });
    if (r.do === 'first' && first) return re(T[first].title + ' first: ' + (newest(T[first]).holds || 'it is the oldest') + '.', { offer: open(first) });
    if (r.do === 'working') return re(working().length ? listWords(working().map((id) => T[id].title)) + '.' : 'Nothing is being worked on.');
    if (r.do === 'find') { const f = WORDS.find(text, findItems());
      if (!f.hits.length) return re('I find no ticket ' + (/^[A-Z]+-\d+$/.test(f.about) ? 'with the number ' + f.about : 'about “' + f.about + '”') + '.');
      if (f.hits.length === 1) return re(whereIs(f.hits[0]), { offer: open(f.hits[0]) });
      return re('I find ' + f.hits.length + ': ' + listWords(f.hits.slice(0, 3).map((id) => T[id].title + (T[id].key ? ' (' + T[id].key + ')' : ''))) + (f.hits.length > 3 ? ' and more' : '') + '.', { offers: f.hits.slice(0, 3).map(open) }); }
    re(count() ? plural(count(), 'thing waits', 'things wait') + ' for you. Ask me about one by its name or number, or press Next.' : endLine());
  }

  /* ================= the parts of the page ================= */
  const mark = (st) => '<span class="d-mark" data-st="' + st + '" aria-hidden="true"></span>';
  const stOf = (it) => (it.id === 'main' ? (batches() ? 'you' : 'quiet') : waits(it) ? 'you' : it.state === 'work' ? 'work' : 'quiet');
  function why(it) {
    if (it.id === 'main') return batches() ? plural(batches(), 'waits', 'wait') + ' here' : 'Nothing waits here';
    const c = newest(it);
    if (c) return c.say + (it.later ? ' · later' : '');
    const was = lastDone(it);
    if (was && it.state !== 'work') return was.did;
    return it.why || (it.state === 'work' ? 'Working' + (it.step ? ' · ' + it.step : '') : it.state === 'done' ? 'Done' : 'Quiet');
  }
  function stateLine(it) {
    const st = stOf(it); const c = it.id === 'main' ? null : newest(it); const n = openCards(it).length;
    const words = it.id === 'main' ? (count() ? '<strong>' + plural(count(), 'waits', 'wait') + ' for you</strong>' : 'Nothing waits for you') + (working().length ? ' · ' + working().length + ' working' : '')
      : c ? '<strong>Your turn</strong> · ' + esc(c.holds || (fam(c) === 'look' ? 'finished, have a look' : fam(c) === 'only' ? 'only you can' : 'needs you')) + (n > 1 ? ' · ' + n + ' wait here' : '')
        : it.state === 'work' ? 'Working' + (it.step ? ' · ' + esc(it.step) : '') : it.state === 'done' ? 'Done' : 'Nothing waits here';
    return '<p class="d-state" data-st="' + st + '">' + mark(st) + '<span>' + words + '</span></p>';
  }
  function row(id) {
    const it = T[id]; const st = stOf(it); const up = it.parent ? T[it.parent] : null;
    return '<button type="button" class="chat-list-row d-row"' + act('go', id) + (id === ui.sel ? ' aria-current="true"' : '') + '>' + mark(st) +
      '<span class="chat-row-text"><strong>' + esc(it.title) + '</strong><small>' + esc((up && !waits(it) ? up.title + ' · ' : '') + why(it)) + '</small></span></button>';
  }
  /* the Find field: by title, by number, by words in the chat */
  function found(q) {
    const ws = WORDS.norm(q).split(' ').filter(Boolean); const all = ORDER.filter((id) => id !== 'main' && T[id].kind !== 'chat');
    const hay = (id, deep) => WORDS.norm(T[id].title + ' ' + T[id].key + (deep ? ' ' + T[id].lines.map((l) => (l.k === 'card' ? C[l.id].say : typeof l.text === 'string' ? l.text : '')).join(' ') : ''));
    const a = all.filter((id) => ws.every((w) => hay(id).includes(w))); return a.length ? a : all.filter((id) => ws.every((w) => hay(id, true).includes(w))); // titles and numbers first; else the words in the chats
  }
  function listPart() {
    const q = queue(); const hold = q.filter((id) => holds(T[id])); const look = q.filter((id) => !holds(T[id]));
    const rest = ORDER.filter((id) => T[id].listed && id !== 'main' && !q.includes(id)); const work = rest.filter((id) => T[id].state === 'work'); const quiet = rest.filter((id) => T[id].state !== 'work');
    const sec = (key, name, ids, keep) => { // a long group folds after its first rows
      if (!ids.length) return ''; const open = keep > 100 ? ui.fold[key] === true : ui.fold[key] === true || ids.length <= keep; const shown = open ? ids : ids.slice(0, keep > 100 ? 0 : keep); const more = ids.length - shown.length;
      const head = keep > 100 ? '<button type="button" class="d-sec d-sec--fold"' + act('fold', key) + ' aria-expanded="' + open + '">' + ic(open ? 'chevron-down' : 'chevron-right', 14) + '<span>' + name + '</span><span class="d-sec-n">' + ids.length + '</span></button>'
        : '<h2 class="d-sec" data-grp="' + key + '"><span>' + name + '</span><span class="d-sec-n">' + ids.length + '</span></h2>';
      return head + (keep > 100 && !open ? '' : shown.map(row).join('')) + (more && keep <= 100 ? '<button type="button" class="d-more"' + act('fold', key) + '>' + more + ' more</button>' : '');
    };
    const n = count(); const hits = ui.find.trim() ? found(ui.find) : null;
    return '<div class="d-list-head"><h1 class="chat-list-title">Chat</h1><p class="d-sum"><span class="d-sum-you"' + (n ? ' data-on' : '') + '>' + mark(n ? 'you' : 'quiet') + '<span data-count>' + (n ? plural(n, 'waits', 'wait') + ' for you' : 'Nothing waits') + '</span></span>' +
      (working().length ? '<span class="meta">' + working().length + ' working</span>' : '') + '</p>' +
      (n > 10 || ui.find ? '<p class="d-find"><label class="sr-only" for="d-find">Find a ticket by its title, its number or its words</label><input class="input" id="d-find" type="search" placeholder="Find a ticket" autocomplete="off" value="' + esc(ui.find) + '"></p>' : '') + '</div>' +
      '<nav class="d-list-rows" aria-label="All chats" data-scroll="list">' + (hits ? '<h2 class="d-sec" role="status"><span>' + (hits.length ? 'Found' : 'No ticket with “' + esc(ui.find.trim()) + '”') + '</span><span class="d-sec-n">' + (hits.length || '') + '</span></h2>' + hits.map(row).join('')
        : row('main') + sec('hold', 'Holds up work', hold, MANY ? 8 : 99) + sec('look', 'Finished, have a look', look, MANY ? 4 : 99) + sec('work', 'Working', work, MANY ? 101 : 99) + sec('quiet', 'Quiet', quiet, 101)) + '</nav>';
  }
  function head(it) {
    const up = it.parent ? T[it.parent] : null; // on a phone there is one way back: to the list
    return '<header class="chat-thread-head d-head"><div class="chat-head-top">' +
      '<button type="button" class="btn ghost sm d-back"' + act('list') + '>' + ic('chevron-left', 14) + 'Chat</button>' +
      '<div class="chat-head-text"><p class="d-over">' + (up ? (narrow() ? '<span class="meta truncate">' + esc(up.title) + '</span>' : '<button type="button" class="d-up"' + act('go', up.id) + ' aria-label="Up to ' + esc(up.title) + '">' + ic('chevron-left', 12) + '<span class="truncate">' + esc(up.title) + '</span></button>') : '') +
      '<span class="meta d-key">' + esc(it.kind === 'space' ? 'Space' : it.kind === 'helper' ? 'Knows every ticket' : it.kind === 'chat' ? 'Chat' : (it.kind === 'epic' ? 'Epic · ' : '') + it.key) + '</span></p>' +
      '<h2 class="truncate" id="d-title" tabindex="-1">' + esc(it.title) + '</h2>' + stateLine(it) + '</div>' +
      (it.id === 'main' ? '' : '<span class="d-menuwrap"><button type="button" class="btn ghost icon sm"' + act('menu') + ' aria-expanded="' + ui.menu + '" aria-label="Tasks, files and history" title="Tasks, files and history">' + ic('more') + '</button>' +
        (ui.menu ? '<span class="d-menu" role="menu">' + ['Tasks', 'Files', 'History', 'Earlier results'].map((w) => '<button type="button" role="menuitem" class="btn ghost sm"' + act('menu') + '>' + w + '</button>').join('') + '</span>' : '') + '</span>') +
      '</div></header>';
  }
  function lineHtml(it, l, i) {
    if (l.k === 'me') return '<article class="thread-line msg-row mine chat-message chat-out"><div class="chat-mine"><div class="msg-bubble">' + (l.about && l.about.length ? '<span class="meta d-me-about">About ' + esc(listWords(l.about)) + '</span>' : '') +
      '<div class="thread-line-text chat-message-text">' + esc(l.text) + '</div><span class="msg-time">' + esc(l.t) + '</span></div></div></article>' + (it.lines.filter((x) => x.k === 'me').pop() === l ? msgState(it, l) : '');
    if (l.k === 'h') { const live = !it.lines.slice(i + 1).some((x) => x.k === 'me'); const offs = (l.offers || (l.offer ? [l.offer] : [])).filter((o) => !OFFERS[o.k].used);
      return '<article class="chat-answer chat-message d-says">' + (it.lead ? '<span class="meta d-who">Lead</span>' : '') + '<p>' + esc(l.text) + '</p>' + (l.pic ? '<div class="d-says-pic">' + l.pic() + '</div>' : '') +
        (live && offs.length ? '<div class="d-ans">' + offs.map((o) => '<button type="button" class="btn outline sm d-offer"' + act('offer', o.k) + '>' + esc(o.label) + '</button>').join('') + '</div>' : '') +
        (live && l.btns && C[l.btns].st === 'open' && !C[l.btns].job ? '<div class="d-ans">' + C[l.btns].opts.map((o) => optBtn(C[l.btns], o, true)).join('') + '</div>' : '') + '</article>'; }
    if (l.k === 'card') { const c = C[l.id]; if (c.st === 'open' && !l.guest && it.id !== 'main' && newest(it) !== c) return '<button type="button" class="d-waitline"' + act('opencard', c.id) + '><span class="d-dot" data-on></span><strong>' + KIND[c.kind][1] + '</strong><span class="truncate">' + esc(c.say) + '</span>' + ic('chevron-down', 14) + '</button>';
      return cardHtml(c, { guest: l.guest }); }
    if (l.k === 'note') return '<p class="meta d-note">' + esc(l.text) + '</p>';
    if (l.k === 'div') return '<p class="d-div" id="d-div" role="separator"><span>' + esc(l.text) + '</span></p>';
    if (l.k === 'kid') { const k = T[l.id]; return '<button type="button" class="d-kid"' + act('go', k.id) + '>' + mark(stOf(k)) + '<span class="d-kid-t"><strong class="truncate">' + esc(k.title) + '</strong><span class="meta truncate">' + esc(why(k)) + '</span></span>' + ic('chevron-right', 14) + '</button>'; }
    if (l.k === 'x') return l.html(it);
    return '';
  }
  function logHtml(it, skip) { // skip: the card that is shown large above is not drawn a second time
    const from = Math.max(0, it.lines.length - (ui.shown[it.id] || 60));
    return (from ? '<p class="meta d-note d-older" data-older>Older lines load as you go up</p>' : '') + it.lines.map((l, i) => (i < from || (skip && l.k === 'card' && l.id === skip) ? '' : lineHtml(it, l, i))).join('');
  }
  function stripHtml(it) {
    const s = ui.strip && ui.strip.id === it.id ? ui.strip : null; const n = count(); const nx = nextOf(it.id);
    if (!s && !(narrow() && n)) return '';
    const next = nx ? '<button type="button" class="btn outline sm d-next"' + act('go', nx) + ' aria-label="Next: ' + esc(T[nx].title) + '"><span>Next:&nbsp;</span><span class="truncate">' + esc(T[nx].title) + '</span>' + ic('chevron-right', 14) + '</button>' : '';
    return '<div class="d-strip">' + (s ? '<span class="d-strip-t" role="status">' + ic('check', 14) + esc(s.text) + '</span>' + (s.undo ? '<button type="button" class="btn ghost xs d-inline"' + act('undo', s.undo) + '>Undo</button>' : '') : '') +
      (n ? '<span class="meta d-left">' + n + ' left</span><span class="grow"></span>' + next : '<span class="d-end" role="status">' + esc(endLine()) + '</span>') + '</div>';
  }
  function boxWords(it) {
    const c = ui.big && C[ui.big.card].chat === it.id ? C[ui.big.card] : newest(it);
    if (it.id === 'main') return 'Ask your helper, or name a ticket';
    if (!c) return it.state === 'work' ? 'Write to the helper while it works' : 'Ask, or say what to change';
    return c.box || (fam(c) === 'decide' ? 'Answer, or ask about it' : fam(c) === 'needs' ? 'Say what to try' : 'Ask, or say what to change');
  }
  function composer(it, line) { // line: the one-line field of Whole screen; it grows when you click or type
    const id = 'box-' + it.id; const has = (ui.text[it.id] || '').trim(); const about = ui.about[it.id] || [];
    return '<div class="chat-box-host attachment-composer composer-box d-box' + (line ? ' d-box--line' : '') + '"><form data-form="' + it.id + '">' +
      (about.length ? '<p class="d-about" role="status">' + about.map((n) => '<span class="d-chip">About: ' + esc(n) + '<button type="button" class="d-chip-x"' + act('unabout', it.id, n) + ' aria-label="Remove ' + esc(n) + '">' + ic('x', 12) + '</button></span>').join('') + '</p>' : '') +
      '<label class="sr-only" for="' + id + '">Message about ' + esc(it.title) + '</label>' +
      '<textarea class="composer-field" id="' + id + '" rows="' + (line ? 1 : 2) + '" placeholder="' + esc(about.length ? 'Say what to change there, or ask' : boxWords(it)) + '" data-text="' + it.id + '">' + esc(ui.text[it.id] || '') + '</textarea>' +
      '<div class="composer-foot">' + (line ? '' : '<button class="btn ghost icon sm d-attach" type="button" aria-label="Add a file" title="Add a file">' + ic('clip') + '</button><span class="grow"></span>') +
      '<button class="btn ' + (has ? 'primary' : 'outline') + ' sm d-send" type="submit" data-send="' + it.id + '">Send</button></div></form></div>';
  }
  function chatPart(it) {
    return '<div class="chat-page d-chat" data-chat="' + it.id + '"><div class="chat-main">' + head(it) +
      '<div class="chat-log" role="log" aria-live="polite" aria-label="Messages" data-log="' + it.id + '" tabindex="0">' + logHtml(it) + '</div>' +
      '<div class="chat-composer-area d-dock">' + stripHtml(it) + composer(it) + '</div></div></div>';
  }
  /* bigger: Beside shows only the thing. Whole screen belongs to the thing: its head carries the question, and one row
     below carries the helper's last line, the answers and a one-line message field. */
  const SIDE_MIN = 360; // the head of Beside still fits
  const fits = () => !narrow() && root.clientWidth >= 232 + 480 + SIDE_MIN;
  function sideHead(c, whole) {
    const it = T[c.chat]; const ib = (size, icon, label) => '<button type="button" class="btn ghost icon sm"' + act('size', c.id, size) + ' aria-label="' + label + '" title="' + label + '">' + ic(icon) + '</button>';
    return '<header class="d-side-h"' + (whole ? ' data-whole' : '') + '><div class="d-side-t"><p class="d-topline">' + topLine(c, true) + (whole ? '<span class="meta">' + esc(it.title) + '</span>' : '') + '</p>' + (whole ? '<h2 id="d-big-title" tabindex="-1">' + esc(c.say) + '</h2>' : '') + '</div>' +
      (whole ? (fits() ? ib('beside', 'split-right', 'Beside the chat') : '') : SHORT.includes(c.kind) ? '' : ib('whole', 'full-screen', 'Whole screen')) + ib('', 'x', 'Close') + '</header>';
  }
  function sidePart(c) {
    return '<div class="d-pull" role="separator" tabindex="0" aria-orientation="vertical" aria-label="Pull to make it wider or narrower" aria-valuemin="33" aria-valuemax="75" aria-valuenow="50" data-pull></div>' +
      '<aside class="d-side" aria-label="' + esc(T[c.chat].title) + ', bigger">' + sideHead(c) + '<div class="d-side-b" data-scroll="side">' + bigThing(c) + '</div></aside>';
  }
  function wholePart(c) {
    const it = T[c.chat]; const last = it.lines.filter((l) => l.k === 'h').pop(); const words = last ? last.text : 'The chat'; const a = c.job || (c.st === 'open' && !K[c.kind].own) ? answers(c) : '';
    const showLine = !phone() || ui.fresh[it.id] || ui.wholeChat; // on a phone the helper's line shows only when it says something new
    return '<section class="d-whole" role="dialog" aria-modal="true" aria-label="' + esc(it.title) + ', whole screen">' + sideHead(c, true) +
      '<div class="d-side-b" data-scroll="whole">' + bigThing(c) + '</div>' +
      '<footer class="d-whole-f">' + (ui.wholeChat ? '<div class="chat-page d-whole-log"><div class="chat-log" role="log" aria-label="Messages" data-log="' + it.id + '" tabindex="0">' + logHtml(it, c.id) + '</div></div>' : '') +
      '<div class="d-row1">' + (showLine ? '<button type="button" class="d-lastline"' + act('wholechat') + ' aria-expanded="' + ui.wholeChat + '" title="' + (ui.wholeChat ? 'Fold the chat' : 'Show the chat') + '">' + ic(ui.wholeChat ? 'chevron-down' : 'chevron-up', 14) + '<span class="sr-only">' + (ui.wholeChat ? 'Fold the chat. ' : 'Show the chat. ') + '</span><span class="truncate">' + esc(words) + '</span></button>' : '') +
      (a ? '<div class="d-ans">' + a + '</div>' : '') + '<div class="chat-page d-whole-box">' + composer(it, true) + '</div></div></footer></section>';
  }
  const barPart = () => '<p class="d-bar"><span>Draft H</span><span class="d-bar-sw" role="group" aria-label="How much waits"><a href="h.html"' + (MANY ? '' : ' aria-current="true"') + '>7 wait</a><a href="h.html?v=41"' + (MANY ? ' aria-current="true"' : '') + '>41 wait</a></span>' +
    '<span class="grow"></span><a href="cards.html">All cards</a><a href="index.html">All drafts</a></p>';

  /* ================= drawing the page ================= */
  const keep = {};
  const ZONES = ['.d-list', '.d-strip', '.d-side', '.d-whole-f', '.d-whole', '.chat-log', '.d-head'];
  const selOf = (el) => (el.dataset.act ? (ZONES.find((z) => el.closest(z)) || '') + ' [data-act="' + el.dataset.act + '"]' + (el.dataset.id ? '[data-id="' + el.dataset.id + '"]' : '') + (el.dataset.arg ? '[data-arg="' + el.dataset.arg + '"]' : '') : null);
  function layout() {
    const app = root.querySelector('.d-app'); if (!app) return;
    if (narrow() || !app.querySelector('.d-side')) { app.style.gridTemplateColumns = ''; return; }
    const W = app.clientWidth; const LMAX = W >= 1500 ? 320 : 304; const LMIN = 232; const CH = 480; // the chat keeps 480; the list narrows first
    const want = ui.side || Math.max(SIDE_MIN, Math.min(Math.round(W * 0.42), W - LMAX - CH));
    const s = Math.max(SIDE_MIN, Math.min(want, W - LMIN - CH, Math.round((W - LMIN) * 0.75)));
    const list = Math.max(LMIN, Math.min(LMAX, W - s - CH));
    app.style.gridTemplateColumns = list + 'px minmax(0,1fr) ' + s + 'px';
    const p = app.querySelector('[data-pull]'); if (p) { p.style.right = s + 'px'; p.setAttribute('aria-valuenow', Math.round(s / (W - list) * 100)); }
  }
  function flip(el, a) { // one short motion for growing, folding and a new card
    if (!el || !a || calm() || !el.animate) return; const b = el.getBoundingClientRect(); if (!b.width || !a.width || !b.height) return;
    const ms = parseFloat(getComputedStyle(root).getPropertyValue('--dur-slow')) || 240; const ease = getComputedStyle(root).getPropertyValue('--ease-move').trim() || 'ease';
    el.animate([{ transformOrigin: '0 0', transform: 'translate(' + (a.left - b.left) + 'px,' + (a.top - b.top) + 'px) scale(' + (a.width / b.width) + ',' + Math.min(4, a.height / b.height) + ')', opacity: 0.4 }, { transformOrigin: '0 0', transform: 'none', opacity: 1 }], { duration: ms, easing: ease });
  }
  function render(focusSel) {
    const a = document.activeElement; const inRoot = a && root.contains(a);
    const fk = focusSel ? { sel: focusSel } : !inRoot ? null : a.id ? { id: a.id, s: a.selectionStart, e: a.selectionEnd } : selOf(a) ? { sel: selOf(a) } : { lost: true };
    root.querySelectorAll('[data-log],[data-scroll]').forEach((el) => { if (!el.getClientRects().length) return; const k = el.dataset.log ? 'l' + el.dataset.log : 's' + el.dataset.scroll; keep[k] = el.scrollTop; if (el.dataset.log && el.scrollHeight - el.scrollTop - el.clientHeight < 24) ui.bottom[el.dataset.log] = true; });
    const it = T[ui.sel]; const c = ui.big ? C[ui.big.card] : null; const whole = c && ui.big.size === 'whole';
    root.innerHTML = barPart() + (whole ? '<section class="d-app" data-size="whole">' + wholePart(c) + '</section>'
      : '<section class="d-app" data-view="' + ui.view + '"' + (c ? ' data-size="beside"' : '') + '><aside class="chat-page d-list" aria-label="Chat">' + listPart() + '</aside>' + chatPart(it) + (c ? sidePart(c) : '') + '</section>');
    Object.keys(C).forEach((k) => { C[k].flash = {}; }); // the highlight of a change plays once
    layout();
    root.querySelectorAll('[data-log]').forEach((el) => { const id = el.dataset.log; if (ui.toDiv === id && el.querySelector('#d-div')) { el.scrollTop = el.querySelector('#d-div').offsetTop - el.offsetTop - 8; ui.toDiv = null; } else if (ui.bottom[id] || keep['l' + id] == null) el.scrollTop = el.scrollHeight; else el.scrollTop = keep['l' + id];
      if (ui.land === id) { ui.land = null; const cd = el.querySelector('.d-card'); const t = cd && cd.previousElementSibling && cd.previousElementSibling.classList.contains('d-says') ? cd.previousElementSibling : cd; if (t && t.getBoundingClientRect().top < el.getBoundingClientRect().top) el.scrollTop = t.offsetTop - el.offsetTop - 16; } });
    root.querySelectorAll('[data-scroll]').forEach((el) => { const k = 's' + el.dataset.scroll; if (keep[k] != null) el.scrollTop = keep[k]; });
    ui.bottom = {};
    if (fk) {
      let el = fk.id ? document.getElementById(fk.id) : fk.sel ? fk.sel.split(' || ').map((q) => root.querySelector(q)).find(Boolean) || null : null;
      if (el && (el.disabled || !el.getClientRects().length)) el = null;
      if (!el) el = phone() ? document.getElementById('d-big-title') || document.getElementById('d-title') : ui.big && ui.big.size === 'whole' ? document.getElementById('d-big-title') : root.querySelector('.d-box textarea') || document.getElementById('d-title');
      if (el) { el.focus({ preventScroll: true }); if (fk.s != null && el.setSelectionRange) { try { el.setSelectionRange(fk.s, fk.e); } catch (err) { /* not a text field */ } } }
    }
    oneFilled(); frame(); if (afterRender) afterRender();
    if (!calm()) root.querySelectorAll('[data-flash]').forEach((el) => { if (el.animate) { const cs = getComputedStyle(root); el.animate([{ boxShadow: '0 0 0 2px ' + cs.getPropertyValue('--brand'), backgroundColor: cs.getPropertyValue('--brand-soft') }, { boxShadow: '0 0 0 2px transparent' }], { duration: 1400, easing: 'ease-out' }); } });
    const fl = ui.flip; ui.flip = []; fl.forEach((f) => flip(Array.from(root.querySelectorAll(f.sel)).filter(visible).pop(), f.rect));
  }
  /* one filled button: the suggested answer; while you write it is Send */
  function oneFilled() { const t = Array.from(root.querySelectorAll('.d-box textarea')).filter((x) => x.getClientRects().length).pop(); const has = !!(t && t.value.trim()); root.querySelectorAll('.d-sug').forEach((x) => { x.classList.toggle('primary', !has); x.classList.toggle('outline', has); }); }
  function frame() {
    const n = count();
    document.querySelectorAll('[data-d-count]').forEach((el) => { el.textContent = n; el.hidden = n === 0; el.title = plural(n, 'waits', 'wait') + ' for you'; el.setAttribute('aria-label', el.title); });
    document.body.toggleAttribute('data-d-inchat', ui.view === 'chat' || !!ui.big);
    const tb = document.querySelector('.topbar'); if (tb) document.body.style.setProperty('--d-top', Math.round(tb.getBoundingClientRect().bottom) + 'px');
  }
  /* a card grows into Beside, into Whole screen, and back into its place */
  function setBig(id, size, focusSel) {
    const cur = ui.big ? ui.big.card : id; const a = rectOf('[data-thing="' + cur + '"]');
    if (size === 'beside' && !fits()) size = 'whole';
    if (size && !ui.big) ui.fresh[C[id].chat] = false;
    ui.big = size ? { card: id, size } : null; ui.wholeChat = false; // what you pointed at stays in the box when you go back to the chat
    if (C[id].chat !== ui.sel && size) { ui.sel = C[id].chat; }
    render(focusSel);
    const to = Array.from(root.querySelectorAll('[data-thing="' + id + '"]')).filter(visible).pop(); if (!to) return;
    if (!size) to.scrollIntoView({ block: 'nearest' });
    flip(to, a);
  }
  /* sizes and the browser's Back: going bigger is a step you can go back from; Back closes one size and never leaves the ticket */
  function sizeTo(id, size, focusSel) {
    const cur = ui.big ? ui.big.size : ''; if (size === 'beside' && !fits()) size = 'whole'; if (ui.big && size === cur && ui.big.card === id) return;
    if (size && (!cur || (cur === 'beside' && size === 'whole'))) { try { history.pushState({ d: 'big' }, '', location.href); ui.hist += 1; } catch (err) { /* a file opened from disk */ } }
    setBig(id, size, focusSel);
  }
  function openBig(id, focusSel) { // short things stay beside; where that does not fit they open in place
    const c = C[id];
    if (SHORT.includes(c.kind) && !fits()) { ui.inplace[id] = !ui.inplace[id]; ui.openCard[c.chat] = id; return render('[data-act="big"][data-id="' + id + '"]'); }
    sizeTo(id, 'beside', focusSel || '#d-big-title || .d-side [data-act="size"]');
  }
  function stepDown(pop) { // Esc or Back: one size down, and the focus goes back to where it came from
    if (!ui.big) return false; const id = ui.big.card;
    if (ui.big.size === 'whole' && fits() && (!pop || ui.hist > 0)) setBig(id, 'beside', '.d-side [data-act="size"][data-arg="whole"]'); else setBig(id, '', '[data-act="big"][data-id="' + id + '"]');
    return true;
  }
  function go(id, still) {
    if (!T[id]) return;
    ui.sel = id; ui.view = 'chat'; ui.big = null; ui.strip = null; ui.menu = false; ui.bottom[id] = true; ui.land = id; if (T[id].div) ui.toDiv = id;
    if (!still) { try { const url = location.pathname + location.search + '#' + id; if (ui.hist > 0) { ui.hist -= 1; history.replaceState(null, '', url); } else history.pushState(null, '', url); } catch (err) { /* a file opened from disk */ } }
    render(phone() ? '#d-title' : '#box-' + id);
  }
  function togglePart(c, n) {
    const id = c.chat; const a = ui.about[id] || (ui.about[id] = []); const at = a.indexOf(n);
    if (at < 0) a.push(n); else a.splice(at, 1);
    render();
  }

  /* ================= what a click does ================= */
  root.addEventListener('click', (ev) => {
    const b = ev.target.closest('[data-act]'); if (!b || b.disabled) return;
    const id = b.dataset.id; const arg = b.dataset.arg;
    if (b.dataset.act !== 'menu' && ui.menu) ui.menu = false;
    switch (b.dataset.act) {
      case 'go': go(id); break;
      case 'list': ui.view = 'list'; ui.strip = null; render('.d-row[aria-current]'); break;
      case 'ans': answer(C[id], arg); break;
      case 'reopen': reopen(C[id]); break;
      case 'undo': { const p = id.split(':'); if (p[0] === 'reopen') { ui.handled -= 1; reopen(C[p[1]]); } else if (p[0] === 'unlater') { T[p[1]].later = false; ui.strip = null; render(); } else if (UNDO[p[0]]) UNDO[p[0]](p[1]); break; }
      case 'big': openBig(id); break;
      case 'size': if (arg) sizeTo(id, arg, arg === 'whole' ? '#d-big-title' : '.d-side [data-act="size"]'); else sizeTo(id, '', '[data-act="big"][data-id="' + id + '"]'); break;
      case 'part': togglePart(C[id], arg); break;
      case 'unabout': ui.about[id] = (ui.about[id] || []).filter((n) => n !== arg); render('#box-' + id); break;
      case 'wholechat': ui.wholeChat = !ui.wholeChat; ui.fresh[ui.sel] = false; ui.bottom[ui.sel] = true; render(); break;
      case 'fold': ui.fold[id] = !(ui.fold[id] === true); render(); break;
      case 'menu': ui.menu = !ui.menu; render(); break;
      case 'opencard': ui.openCard[C[id].chat] = id; render('[data-card="' + id + '"] .btn'); break;
      default: if (ACT[b.dataset.act]) ACT[b.dataset.act](id, arg, b);
    }
  });
  root.addEventListener('input', (ev) => {
    const t = ev.target; if (t.id === 'd-find') { ui.find = t.value; return render(); }
    if (!t.dataset.text) return; ui.text[t.dataset.text] = t.value;
    const has = !!t.value.trim(); const b = root.querySelector('[data-send="' + t.dataset.text + '"]');
    if (b) { b.classList.toggle('primary', has); b.classList.toggle('outline', !has); }
    oneFilled();
  });
  root.addEventListener('keydown', (ev) => {
    const t = ev.target;
    if (ev.key === 'Escape') { if (ui.menu) { ui.menu = false; ev.preventDefault(); return render('[data-act="menu"]'); } if (t.id === 'd-find' && ui.find) { ui.find = ''; ev.preventDefault(); return render(); } if (stepDown()) ev.preventDefault(); return; }
    if (t.dataset && t.dataset.pull != null && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(ev.key)) { ev.preventDefault(); const s = root.querySelector('.d-side').getBoundingClientRect().width; ui.side = ev.key === 'Home' ? 9999 : ev.key === 'End' ? SIDE_MIN : s + (ev.key === 'ArrowLeft' ? 32 : -32); return layout(); }
    if (t.closest && t.closest('.d-spot') && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); return t.closest('.d-spot').dispatchEvent(new MouseEvent('click', { bubbles: true })); }
    if (t.dataset && t.dataset.text && ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); send(t.dataset.text); }
  });
  root.addEventListener('submit', (ev) => { ev.preventDefault(); const f = ev.target.closest('[data-form]'); if (f) send(f.dataset.form); });
  /* the pull line between the chat and Beside */
  root.addEventListener('pointerdown', (ev) => {
    const p = ev.target.closest('[data-pull]'); if (!p) return; ev.preventDefault(); p.setPointerCapture(ev.pointerId); p.dataset.on = '';
    const app = root.querySelector('.d-app'); const right = app.getBoundingClientRect().right;
    const move = (e) => { ui.side = Math.max(SIDE_MIN, Math.round(right - e.clientX)); layout(); };
    const up = () => { p.removeEventListener('pointermove', move); p.removeEventListener('pointerup', up); p.removeEventListener('pointercancel', up); delete p.dataset.on; };
    p.addEventListener('pointermove', move); p.addEventListener('pointerup', up); p.addEventListener('pointercancel', up);
  });
  /* a long chat: older lines load above, and what you read stays where it is */
  root.addEventListener('scroll', (ev) => {
    const el = ev.target; if (el.dataset && el.dataset.win) return drawWin(el);
    if (!el.dataset || !el.dataset.log || el.scrollTop > 80) return; const it = T[el.dataset.log]; const n = ui.shown[it.id] || 60; if (n >= it.lines.length) return;
    const h = el.scrollHeight; const top = el.scrollTop; ui.shown[it.id] = n + 40; el.innerHTML = logHtml(it, ui.big && ui.big.size === 'whole' ? ui.big.card : null); el.scrollTop = top + (el.scrollHeight - h);
  }, true);
  document.addEventListener('click', (ev) => { const a = ev.target.closest('[data-d-go]'); if (a) { ev.preventDefault(); go(a.dataset.dGo); } const n = ev.target.closest('[data-d-new]'); if (n) newChat(); });
  function newChat() { const id = 'n' + ORDER.length; chat(id, 'chat', '', 'New chat'); go(id); }
  window.addEventListener('popstate', () => {
    if (ui.big) { ui.hist = Math.max(0, ui.hist - 1); return stepDown(true); } // Back closes one size; the ticket stays
    const id = decodeURIComponent(location.hash.slice(1)) || ui.home;
    if (T[id] && id !== ui.sel) return go(id, true);
    if (ui.hist > 0) { ui.hist -= 1; history.back(); } // a size step that was closed by hand: Back passes over it
  });
  let wasN = null;
  const fitSizes = () => { if (ui.big && !fits()) { if (SHORT.includes(C[ui.big.card].kind)) { ui.inplace[ui.big.card] = true; ui.big = null; } else ui.big.size = 'whole'; return true; } return false; };
  window.addEventListener('resize', () => { frame(); rail(); const k = narrow() + ':' + phone() + ':' + fits(); if (k !== wasN) { wasN = k; fitSizes(); render(); } else layout(); });
  const rail = () => { const sh = document.querySelector('.shell'); if (!sh) return; if (window.innerWidth < 1600 && !phone()) sh.dataset.side = 'rail'; else delete sh.dataset.side; };

  /* ================= a state by address, for pictures ================= */
  const demoAnswer = (c) => { const k = K[c.kind]; if (k.demoDone) k.demoDone(c); else answer(c, fam(c) === 'look' ? 'done' : (c.opts.find((o) => o.sug) || c.opts[0]).id); };
  function preset(s) {
    frozen = true; const m = s.match(/^([a-z]+)(?:-(beside|whole|done))?$/); const kind = m && KINDS.includes(m[1]) ? m[1] : null;
    if (kind) {
      ui.sel = kind; const c = newest(T[kind]);
      if (m[2] === 'beside' || m[2] === 'whole') ui.big = { card: c.id, size: m[2] === 'whole' && !SHORT.includes(kind) ? 'whole' : 'beside' };
      if (m[2] === 'done') demoAnswer(c);
    } else if (PRESET[s]) PRESET[s]();
    frozen = false;
  }
  const PRESET = {
    helper: () => { ui.sel = 'main'; }, batch: () => { ui.sel = 'main'; C.same.one = true; C.same.each = { 0: 'yes', 1: 'yes' }; }, set: () => { ui.sel = 'main'; answer(C.set, 'use'); ui.strip = null; },
    long: () => { ui.sel = 'long'; }, two: () => { ui.sel = 'two'; }, timed: () => { ui.sel = 'timed'; },
    end: () => { ui.sel = 'main'; answer(C.same, 'yes'); K.set.demoDone(C.set); ACT.six('closed'); queue().forEach((id) => { ui.sel = id; openCards(T[id]).forEach(demoAnswer); }); },
    epic: () => { ui.sel = 'home'; }, space: () => { ui.sel = 'shop'; }, volume: () => { ui.sel = 'main'; if (narrow()) ui.view = 'list'; },
    point: () => { ui.sel = 'result'; ui.big = { card: 'result', size: 'beside' }; ui.about.result = ['the night ferry', 'the hotel']; ui.text.result = 'Take the day ferry, and a hotel with breakfast'; },
    changed: () => { ui.sel = 'result'; ui.big = { card: 'result', size: 'beside' }; ui.about.result = ['the night ferry', 'the hotel']; send('result', 'Take the day ferry, and a hotel with breakfast'); },
    sent: () => msgDemo('got'), line: () => msgDemo('line'), working: () => msgDemo('work'), needsyou: () => msgDemo('needs'), stuck: () => msgDemo('stuck'), stopped: () => msgDemo('unread'),
    added: () => { ui.sel = 'result'; send('result', 'Add a hotel near the port'); },
  };

  function msgDemo(st) { ui.sel = 'result'; const me = { k: 'me', text: st === 'needs' ? 'The other one' : 'Take the day ferry', t: NOW, about: [], st, sent: Date.now() - 8000 }; if (st === 'needs') { ui.sel = 'choice'; T.choice.lines.push(me); say('choice', 'I am not sure which one you mean, so it stays open. Which is it?', { btns: 'choice' }); ui.bottom.choice = true; ui.land = null; return; } T.result.lines.push(me); ui.bottom.result = true; if (st === 'work') { C.result.job = { items: [{ text: me.text, about: [] }], mode: 'new', at: 1, me }; T.result.state = 'work'; } }

  /* ================= start ================= */
  const pre = (c) => { const f = fam(c); c.st = 'done'; c.ans = 'pre'; c.did = f === 'look' ? 'Done' : c.kind === 'ideas' ? 'You keep 3 of 12 ideas' : f === 'only' ? 'Left off' : c.kind === 'try' ? 'It works' : K[c.kind].did ? K[c.kind].did(c, c.opts[0]) : 'You chose ' + (c.opts.find((o) => o.sug) || c.opts[0]).name; };
  if (!MANY) KINDS.filter((k) => !SEVEN.includes(k)).forEach((k) => pre(C[k]));
  if (PAGE === 'cards') {
    const FAMLINE = { decide: 'The answers are the card. Answered, it folds to what you chose, with Change.', look: 'The thing itself. Done and Later are quiet on it; writing goes on.', only: 'A real act, on its own surface. Words never press it, and one plain step follows the button.', needs: 'No review card: the helper talks with ways on, or a short list you tick.' };
    const LINE = { question: 'Two to four answers; the suggested one is marked.', choice: 'Each picture is an answer. Bigger, you point at an area of a picture.', ideas: 'The helper suggests three. Bigger, you sort all twelve and save.', beforeafter: 'Two small pictures and the one change in words. Bigger, you pull one over the other.', words: 'Old and new words, two at first. Bigger, every change.',
      result: 'Finished work: a small picture, what is in it, what it costs.', tests: 'Checks are one line in a result. A failed one gets a line of its own, and Fix it.', pictures: 'Three at first. Bigger, one large, and you point at a spot.', document: 'The title and the first lines. Bigger, the page to read.', numbers: 'One small chart and the number that matters. Bigger, the whole table.',
      live: 'The act and its reach are in the button. Afterwards, Take it back says what it does.', run: 'What it changes in one line, and how to undo it.', try: 'Steps you tick, until you say it works or what went wrong.', blocked: 'What stopped the helper and what it tried, with ways on.' };
    const folded = (c) => { const keepC = Object.assign({}, c); if (fam(c) === 'only') { c.st = 'done'; c.did = c.act.did; c.undo = c.act.undo; } else pre(c); const h = cardHtml(c, { sheet: true }); Object.assign(c, keepC); return h; };
    const cell = (k, size, word, html) => '<div class="dC-cell" data-open="' + k + size + '"><a class="meta dC-cap" href="h.html?s=' + k + size + '">' + word + '</a><div class="chat-page dC-in' + (size === '-beside' ? ' dC-in--big' : '') + '">' + html + '</div></div>';
    root.innerHTML = barPart() + '<div class="dC"><header class="dC-h"><h1>All cards</h1><p>Four families, fourteen kinds, one frame: a top line, one sentence, the thing, its answers. Each kind as it is in the chat, bigger, and answered. Click one to open it in the chat.</p></header>' +
      ['decide', 'look', 'only', 'needs'].map((f) => '<section class="dC-fam" aria-label="' + FAM[f] + '"><header><h2>' + FAM[f] + '</h2><p class="meta">' + FAMLINE[f] + '</p></header>' +
        KINDS.filter((k) => KIND[k][0] === f).map((k) => '<article class="dC-kind"><header><h3>' + (k === 'tests' ? 'Test results, in a Result' : KIND[k][1]) + '</h3><p class="meta">' + LINE[k] + '</p></header><div class="dC-row">' +
          cell(k, '', 'In the chat', cardHtml(C[k], { sheet: true })) + cell(k, '-beside', 'Bigger', bigThing(C[k])) + cell(k, '-done', 'Answered', folded(C[k])) + '</div></article>').join('') + '</section>').join('') + '</div>';
    if (afterRender) afterRender();
    root.addEventListener('click', (ev) => { const c = ev.target.closest('[data-open]'); if (!c || ev.target.closest('a')) return; ev.preventDefault(); ev.stopImmediatePropagation(); location.href = 'h.html?s=' + c.dataset.open; }, true);
    return;
  }
  const hello = { k: 'h' }; Object.defineProperty(hello, 'text', { get: greeting, enumerable: true }); T.main.lines.unshift(hello); // it changes with the list
  if (phone()) ui.view = 'list';
  rail();
  if (S) { preset(S); if (S !== 'volume') ui.view = 'chat'; }
  const h0 = decodeURIComponent(location.hash.slice(1)); if (T[h0]) { ui.sel = h0; ui.view = 'chat'; }
  ui.home = ui.sel;
  if (T[ui.sel].div) ui.toDiv = ui.sel;
  if (new URLSearchParams(location.search).get('s') !== 'needsyou') ui.land = ui.sel;
  wasN = narrow() + ':' + phone() + ':' + fits();
  render();
  if (fitSizes()) render();
  window.d7008h = { T, C, K, ui, count, queue, send };
})();
