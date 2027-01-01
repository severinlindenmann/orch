/* ORCH-7008, round 3, draft H: one chat that holds every kind of review card, in three sizes (in the chat, Beside,
   Whole screen). One data block, one pretend helper, one card frame; h.html and cards.html draw with the same parts.
   Everything here is invented demo data and a simulation: no helper runs, nothing is saved. */
(function () {
  'use strict';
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

  /* ================= small drawings (svg, token colours through classes) ================= */
  const svg = (w, h, inner, cls, label) => '<svg class="d-pic ' + (cls || '') + '" viewBox="0 0 ' + w + ' ' + h + '" ' + (label ? 'role="img" aria-label="' + esc(label) + '"' : 'aria-hidden="true"') + '>' + inner + '</svg>';
  const r = (x, y, w, h, c, rx) => '<rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" rx="' + (rx == null ? 2 : rx) + '" class="' + c + '"/>';
  function layoutPic(v, label) {
    const top = r(0, 0, 160, 100, 'p-bg', 0) + r(8, 8, 30, 5, 'p-3') + r(120, 8, 32, 5, 'p-2');
    const body = v === 'a' ? [0, 1, 2].map((i) => r(8 + i * 49, 22, 45, 70, 'p-1') + r(12 + i * 49, 27, 24, 4, 'p-3') + [0, 1, 2, 3].map((j) => r(12 + i * 49, 38 + j * 12, 37, 7, j === 0 && i === 0 ? 'p-acc' : 'p-2')).join('')).join('')
      : v === 'b' ? r(8, 22, 144, 70, 'p-1') + r(12, 27, 40, 4, 'p-3') + [0, 1, 2, 3, 4].map((j) => r(12, 37 + j * 11, 136, 7, j === 0 ? 'p-acc' : 'p-2')).join('')
        : r(8, 22, 144, 34, 'p-sea') + r(14, 44, 50, 6, 'p-3') + [0, 1, 2].map((i) => r(8 + i * 49, 62, 45, 30, 'p-1') + r(12 + i * 49, 67, 26, 4, 'p-3') + r(12 + i * 49, 77, 37, 7, i === 0 ? 'p-acc' : 'p-2')).join('');
    return svg(160, 100, top + body, '', label);
  }
  function mapPic(label) {
    return svg(320, 200, r(0, 0, 320, 200, 'p-sea', 0) +
      '<path class="p-land" d="M0 0h190l-14 30 22 26-10 34-34 12-20-22-40 6-30-20-64 8z"/><path class="p-land" d="M96 150l44-14 52 6 30 22-18 28-60 8-52-16z"/>' +
      '<path class="p-route" d="M150 70C170 100 170 120 138 152"/><circle class="p-dot" cx="150" cy="70" r="5"/><circle class="p-dot" cx="138" cy="152" r="5"/>' +
      '<text class="p-t" x="160" y="66">Naples</text><text class="p-t" x="150" y="168">Palermo</text><text class="p-tm" x="184" y="112">night ferry</text>', 'd-map', label);
  }

  /* ================= the demo data ================= */
  const T = {}; const ORDER = []; const C = {};
  function chat(id, kind, key, title, o) { T[id] = Object.assign({ id, kind, key, title, lines: [], state: 'quiet', listed: true }, o || {}); ORDER.push(id); return T[id]; }
  function card(id, kind, chatId, o) { C[id] = Object.assign({ id, kind, chat: chatId, st: 'open', v: 1, notes: {} }, o || {}); if (chatId) T[chatId].lines.push({ k: 'card', id }); return C[id]; }
  const say = (id, text, o) => { T[id].lines.push(Object.assign({ k: 'h', text }, o || {})); };

  chat('main', 'helper', '', 'Your helper');
  chat('home', 'epic', 'PIL-40', 'New Home page', { state: 'work', lead: true, why: '3 tickets · 1 holds up the others' });
  chat('shop', 'space', '', 'Shop move', { lead: true, why: '4 tickets · the move is on 1 March' });
  chat('sale', 'space', '', 'Spring sale', { lead: true, why: '3 tickets' });

  chat('choice', 'ticket', 'PIL-44', 'Build the layout', { parent: 'home' });
  say('choice', 'The words and three layouts are ready. Two tickets wait for this one.');
  card('choice', 'choice', 'choice', {
    holds: 'holds up 2 tickets', say: 'Which layout do we build?',
    opts: [{ id: 'a', name: 'Layout A', say: 'Three columns', sug: true, zones: ['the three columns', 'the first column'] }, { id: 'b', name: 'Layout B', say: 'One list', zones: ['the list', 'the first row'] }, { id: 'c', name: 'Layout C', say: 'Picture on top', zones: ['the picture on top', 'the three cards'] }],
    talk: 'I would take Layout A: on a wide screen all three groups stay in view, and on a phone they stack in the same order. B reads calmer but hides what waits below the fold.',
  });

  chat('result', 'ticket', 'PIL-21', 'Trip page: Naples to Palermo');
  T.result.lines.push({ k: 'me', text: 'Make a page for the Sicily week: flight, ferry, one hotel near the port.', t: 'yesterday 16:40' });
  say('result', 'Done, have a look.');
  card('result', 'result', 'result', {
    say: 'The page for the Sicily week, with prices from today.',
    got: ['Flight and night ferry with times and prices', 'A map of the way', 'Three hotels near the port'], left: 'Left: you have not chosen the hotel.',
    parts: [{ n: 'the flight', a: 'Flight Zurich to Naples', b: 'Sat 14 June, 08:40', p: 'CHF 186' }, { n: 'the night ferry', a: 'Night ferry Naples to Palermo', b: 'Sat 20:15, arrives Sun 06:30 · cabin for two', p: 'CHF 148' },
      { n: 'the hotel', a: 'Hotel near the port, Palermo', b: '3 nights · not chosen yet', p: 'from CHF 390' }, { n: 'the flight home', a: 'Flight Palermo to Zurich', b: 'Wed 18 June, 17:05', p: 'CHF 164' }],
    spots: [{ n: 'Naples', x: 150, y: 70 }, { n: 'the night ferry', x: 166, y: 108 }, { n: 'Palermo', x: 138, y: 152 }],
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
    doc: { title: 'We are moving on 1 March', len: '1 page · 180 words', paras: [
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
    say('timed', 'Twelve invoices are more than 30 days late. The reminders are written.');
    card('timed', 'question', 'timed', { holds: 'goes by itself', time: { when: 'Sends Friday 08:00', nothing: 'If you do nothing, the 12 reminders are sent on Friday as written.' }, say: 'Send the 12 payment reminders as written?', facts: ['12 invoices, together CHF 3,860.', 'The oldest is from 4 November.'],
      opts: [{ id: 'send', name: 'Send as written', sug: true }, { id: 'hold', name: 'Hold them' }], parts: [{ n: 'the invoices', a: '12 invoices, together CHF 3,860', b: 'All more than 30 days late' }, { n: 'the reminder text', a: '“A friendly reminder…”', b: 'The same text as in autumn' }], talk: 'It is the same friendly text as in autumn; 9 of 11 paid within a week then.' });
    chat('two', 'ticket', 'PIL-71', 'Newsletter text', { parent: 'sale' });
    say('two', 'The first draft of the newsletter.');
    const old = card('two0', 'document', 'two', { st: 'out', at: 'yesterday 17:20', say: 'The newsletter, first draft.' }); old.doc = { title: '', len: '', paras: [] };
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

  /* ================= the state of this visit ================= */
  const ui = { openCard: {}, six: 'open', sel: 'main', view: 'chat', big: null, side: 0, text: {}, about: {}, strip: null, bottom: {}, fold: {}, wholeChat: false, menu: false, shown: {}, handled: 0 };
  const openCards = (it) => it.lines.filter((l) => l.k === 'card' && !l.guest && C[l.id].st === 'open').map((l) => C[l.id]);
  const waits = (it) => openCards(it).length > 0;
  const holds = (it) => openCards(it).some((c) => fam(c) !== 'look');
  const newest = (it) => { const o = openCards(it); return o.find((c) => c.id === ui.openCard[it.id]) || o.pop() || null; };
  const guestOf = (it) => it.lines.filter((l) => l.k === 'card' && l.guest && C[l.id].st === 'open').map((l) => C[l.id]).pop() || null;
  const queue = () => ORDER.filter((id) => T[id].listed && id !== 'main' && waits(T[id])).sort((a, b) => (holds(T[b]) - holds(T[a])) || ((T[a].later ? 1 : 0) - (T[b].later ? 1 : 0)));
  const batches = () => openCards(T.main).length;
  const count = () => queue().length + batches();
  const working = () => ORDER.filter((id) => T[id].listed && !waits(T[id]) && T[id].state === 'work');
  function nextOf(id) { const q = queue(); const at = q.indexOf(id); const n = q.filter((x) => x !== id); if (!n.length) return batches() && id !== 'main' ? 'main' : null; return at < 0 ? n[0] : q[(at + 1) % q.length]; }
  const endLine = () => 'Nothing waits for you. ' + (working().length ? plural(working().length, 'is', 'are') + ' working; I tell you when one is ready.' : '');

  /* ================= the card: one frame for every kind ================= */
  /* K[kind]: small(c) the thing in the chat, big(c) the thing when bigger, answers(c) the buttons; a kind may leave any out */
  const K = {}; const ACT = {}; const UNDO = {}; // what the kinds add
  let afterRender = null;
  const isAbout = (c, n) => (ui.about[c.chat] || []).includes(n);
  /* a part you can point at when the card is bigger */
  const part = (c, n, inner, cls) => '<button type="button" class="d-part ' + (cls || '') + '"' + act('part', c.id, n) + ' aria-pressed="' + isAbout(c, n) + '"' + (c.notes[n] ? ' data-changed' : '') + '>' + inner +
    (c.notes[n] ? '<span class="d-part-new"><span class="badge">New</span>' + esc(c.notes[n]) + '</span>' : '') + '</button>';
  const prow = (c, p) => part(c, p.n, '<span class="d-prow"><strong>' + esc(p.a) + '</strong>' + (p.p ? '<span class="d-prow-p">' + esc(p.p) + '</span>' : '') + (p.b ? '<span class="meta d-prow-s">' + esc(p.b) + '</span>' : '') + '</span>');
  const spot = (c, s) => '<g class="d-spot" tabindex="0" role="button" aria-label="' + esc(cap(s.n)) + '" aria-pressed="' + isAbout(c, s.n) + '"' + act('part', c.id, s.n) + (c.notes[s.n] ? ' data-changed' : '') + '><circle class="d-spot-hit" cx="' + s.x + '" cy="' + s.y + '" r="22"/><circle class="d-spot-ring" cx="' + s.x + '" cy="' + s.y + '" r="9"/></g>';
  const sug = (o) => (o.sug ? ' primary d-sug' : ' outline');
  const optBtn = (c, o) => '<button type="button" class="btn sm' + sug(o) + '"' + act('ans', c.id, o.id) + '>' + esc(o.name) + (o.sug ? '<span class="d-sug-w">suggested</span>' : '') + '</button>';
  const lookAns = (c) => '<button type="button" class="btn outline sm"' + act('ans', c.id, 'done') + '>Done</button><button type="button" class="btn ghost sm"' + act('ans', c.id, 'later') + '>Later</button>';

  K.choice = {
    own: true, // the pictures are the answers
    small: (c) => '<div class="d-opts" role="group" aria-label="' + esc(c.say) + '">' + c.opts.map((o) => '<button type="button" class="d-opt"' + act('ans', c.id, o.id) + '>' + layoutPic(o.id) +
      '<span class="d-opt-t"><strong>' + esc(o.name) + '</strong><span class="meta">' + esc(o.say) + (o.sug ? ' · suggested' : '') + '</span></span></button>').join('') + '</div>',
    big: (c) => '<div class="d-bigopts">' + c.opts.map((o) => '<figure class="d-bigopt">' + layoutPic(o.id, o.name + ': ' + o.say) + '<figcaption><strong>' + esc(o.name) + '</strong><span class="meta">' + esc(o.say) + (o.sug ? ' · suggested' : '') + '</span></figcaption>' +
      '<div class="d-parts">' + o.zones.map((z) => part(c, o.name + ', ' + z, '<span class="d-prow"><strong>' + esc(cap(z)) + '</strong></span>')).join('') + '</div></figure>').join('') + '</div>',
    did: (c, o) => 'You chose ' + o.name,
  };
  K.result = {
    small: (c) => '<div class="d-res"><button type="button" class="d-res-pic"' + act('big', c.id) + ' aria-label="Bigger: ' + esc(T[c.chat].title) + '">' + mapPic() + '</button><div class="d-res-t"><ul class="d-got">' + c.got.slice(0, 3).map((g) => '<li>' + ic('check', 14) + '<span>' + esc(g) + '</span></li>').join('') + '</ul>' +
      (c.left ? '<p class="meta">' + esc(c.left) + '</p>' : '') + '</div></div>',
    big: (c) => '<div class="d-spotwrap">' + svg(320, 200, mapPic().replace(/^<svg[^>]*>|<\/svg>$/g, '') + c.spots.map((s) => spot(c, s)).join(''), 'd-map', 'Map: Naples to Palermo by night ferry') + '</div>' +
      '<div class="d-parts">' + c.parts.map((p) => prow(c, p)).join('') + '</div>',
  };
  const rowsOf = (c) => '<div class="d-parts">' + c.parts.map((p) => prow(c, p)).join('') + '</div>';
  const factsOf = (c) => c.facts && c.facts.length ? '<ul class="d-facts">' + c.facts.slice(0, 2).map((f) => '<li>' + esc(f) + '</li>').join('') + '</ul>' : '';
  const gotOf = (c) => '<ul class="d-got">' + c.got.slice(0, 3).map((g) => '<li>' + ic('check', 14) + '<span>' + esc(g) + '</span></li>').join('') + '</ul>';
  const inner = (s) => s.replace(/^<svg[^>]*>|<\/svg>$/g, '');

  /* ----- Decide ----- */
  K.question = { small: factsOf, big: rowsOf };
  K.ideas = {
    small: (c) => { const ids = c.sorted ? c.ideas.map((x, i) => i).filter((i) => c.sort[i] === 'keep') : c.keep; const show = ids.slice(0, 3);
      return '<ol class="d-ideas">' + show.map((i) => '<li><span class="meta">' + (i + 1) + '</span><span>' + esc(c.ideas[i]) + '</span></li>').join('') + '</ol><p class="meta">' + (c.sorted ? 'You keep ' + ids.length + ', ' + c.ideas.filter((x, i) => c.sort[i] === 'no').length + ' are out. Not saved yet.' : (c.ideas.length - show.length) + ' more') + '</p>'; },
    answers: (c) => c.sorted ? '<button type="button" class="btn sm primary d-sug"' + act('ans', c.id, 'save') + '>Save</button><button type="button" class="btn ghost sm"' + act('big', c.id) + '>Sort all ' + c.ideas.length + '</button>'
      : '<button type="button" class="btn sm primary d-sug"' + act('ans', c.id, 'keep3') + '>Keep these 3</button><button type="button" class="btn outline sm"' + act('big', c.id) + '>Sort all ' + c.ideas.length + '</button>',
    big: (c) => '<ol class="d-sorter">' + c.ideas.map((t, i) => { const s = c.sort[i] || (c.sorted ? 'later' : c.keep.includes(i) ? 'keep' : 'later');
      return '<li>' + part(c, 'idea ' + (i + 1), '<span class="d-prow"><strong>' + (i + 1) + '. ' + esc(t) + '</strong></span>') + '<span class="d-seg" role="group" aria-label="Idea ' + (i + 1) + '">' + [['keep', 'Keep'], ['later', 'Later'], ['no', 'No']].map((o) => '<button type="button" class="btn ghost xs"' + act('idea', c.id, i + ':' + o[0]) + ' aria-pressed="' + (s === o[0]) + '">' + o[1] + '</button>').join('') + '</span></li>'; }).join('') + '</ol>',
    answer: (c, arg) => { if (arg === 'keep3') { c.sort = {}; c.ideas.forEach((x, i) => { c.sort[i] = c.keep.includes(i) ? 'keep' : 'later'; }); } const n = c.ideas.filter((x, i) => c.sort[i] === 'keep').length; return 'You keep ' + n + ' of ' + c.ideas.length + ' ideas'; },
    reset: (c) => { c.sorted = true; },
    words: (c, text, low) => { const nums = (low.match(/\d+/g) || []).map(Number).filter((n) => n >= 1 && n <= c.ideas.length); if (!/keep|take|only/.test(low) || !nums.length) return false;
      c.ideas.forEach((x, i) => { c.sort[i] = nums.includes(i + 1) ? 'keep' : 'later'; }); c.sorted = true; reply(c.chat, 'Sorted: keep ' + listWords(nums.map(String)) + ', the rest later. Press Save when it is right.'); return true; },
    demoDone: (c) => answer(c, 'keep3'),
  };
  ACT.idea = (id, arg) => { const c = C[id]; const p = arg.split(':'); if (!c.sorted) { c.ideas.forEach((x, i) => { c.sort[i] = c.keep.includes(i) ? 'keep' : 'later'; }); c.sorted = true; } c.sort[+p[0]] = p[1]; render(); };
  function tagPic(after, label, extra) {
    return svg(320, 200, r(0, 0, 320, 200, 'p-1', 0) + r(60, 26, 200, 148, 'p-bg', 8) + '<text class="p-t" x="80" y="66">A week in Sicily</text>' + r(80, 76, 90, 3, 'p-2') +
      (after ? '<text class="p-tm" x="80" y="106">CHF 980</text>' + r(78, 101, 58, 1.5, 'p-3', 0) + '<text class="p-big" x="80" y="150">CHF 888</text>' : '<text class="p-tm" x="80" y="150">CHF 888</text>') + (extra || ''), '', label);
  }
  K.beforeafter = {
    small: (c) => '<div class="d-pair"><figure>' + tagPic(false, 'The price tag before') + '<figcaption class="meta">Before</figcaption></figure><figure>' + tagPic(true, 'The price tag after') + '<figcaption class="meta">After</figcaption></figure></div><p class="d-onechange">' + esc(c.change) + '</p>',
    big: (c) => '<div class="d-ba" data-ba>' + tagPic(false, 'Before') + '<div class="d-ba-after">' + tagPic(true, 'After', c.spots.map((s) => spot(c, s)).join('')) + '</div><span class="d-ba-line" aria-hidden="true"></span></div>' +
      '<label class="d-ba-l"><span class="meta">Before</span><input type="range" min="0" max="100" value="30" data-slide aria-label="How much of the new price tag shows"><span class="meta">After</span></label><p class="d-onechange">' + esc(c.change) + '</p>',
    did: (c, o) => o.id === 'new' ? 'You use the new price tag' : 'You keep the old price tag',
  };
  K.words = {
    small: (c) => '<ul class="d-chg">' + c.changes.slice(0, 2).map((x) => '<li><del>' + esc(x.o) + '</del><ins>' + esc(x.t) + '</ins></li>').join('') + '</ul>' + (c.changes.length > 2 ? '<p class="meta">' + (c.changes.length - 2) + ' more</p>' : ''),
    big: (c) => '<div class="d-parts">' + c.changes.map((x) => part(c, x.n, '<span class="d-chg1"><span class="meta">' + esc(x.w) + '</span><del>' + esc(x.o) + '</del><ins>' + esc(x.t) + '</ins></span>')).join('') + '</div>',
    did: (c, o) => o.id === 'new' ? 'You use the new words' : 'You keep the old words',
  };
  /* one question from several tickets: one answer for all, or one by one */
  K.same = {
    small: (c) => '<ul class="d-same">' + c.rows.map((id, i) => '<li><button type="button" class="btn ghost sm d-same-t"' + act('go', id) + '>' + esc(T[id].title) + '</button>' + (c.one ? '<span class="d-seg" role="group" aria-label="' + esc(T[id].title) + '">' + [['yes', 'Yes'], ['no', 'No']].map((o) => '<button type="button" class="btn ghost xs"' + act('each', c.id, i + ':' + o[0]) + ' aria-pressed="' + (c.each[i] === o[0]) + '">' + o[1] + '</button>').join('') + '</span>' : '') + '</li>').join('') + '</ul>',
    answers: (c) => c.one ? '<button type="button" class="btn ghost sm"' + act('one', c.id) + '>One answer for all 4</button>' : c.opts.map((o) => optBtn(c, o)).join('') + '<button type="button" class="btn ghost sm"' + act('one', c.id) + '>Answer one by one</button>',
    answer: (c, arg) => { c.rows.forEach((id, i) => { const a = arg === 'each' ? c.each[i] : arg; T[id].lines.push({ k: 'note', text: 'You said ' + a + ', from Your helper' }); T[id].listed = true; T[id].step = a === 'yes' ? 'step 2 of 4' : 'step 2 of 4, with free pictures'; T[id].why = ''; });
      const y = c.rows.filter((id, i) => (arg === 'each' ? c.each[i] : arg) === 'yes').length; return arg === 'each' ? 'You said yes for ' + y + ', no for ' + (c.rows.length - y) : 'You said ' + arg + ' for all 4'; },
    reset: (c) => { c.each = {}; c.one = false; },
  };
  ACT.one = (id) => { C[id].one = !C[id].one; render(); };
  ACT.each = (id, arg) => { const c = C[id]; const p = arg.split(':'); c.each[+p[0]] = p[1]; if (c.rows.every((x, i) => c.each[i])) answer(c, 'each'); else render(); };

  /* ----- Look ----- */
  function photo(i, label, extra) {
    const a = (i * 37) % 60; const b = (i * 53) % 40; const sun = 40 + (i * 71) % 240; const hz = 120 + (i * 29) % 40; const t = i % 3;
    return svg(320, 200, r(0, 0, 320, 200, t === 2 ? 'p-2' : 'p-sea', 0) + '<circle class="p-3" cx="' + sun + '" cy="' + (30 + b) + '" r="' + (t === 1 ? 20 : 12) + '"/>' +
      '<path class="p-land" d="M0 ' + (hz - a) + 'L' + (50 + a) + ' ' + (hz - 50 + b / 2) + 'L' + (150 + b) + ' ' + (hz - a / 3) + 'L' + (240 - a) + ' ' + (hz - 40 + b / 2) + 'L320 ' + (hz - b / 2) + 'V200H0z"/>' +
      r(0, hz, 320, 200 - hz, t === 0 ? 'p-1' : 'p-bg', 0) + r(20 + a * 4, hz - 14, 40 + b, 22, 'p-1') + r(28 + a * 4, hz - 8, 10, 8, 'p-acc') + (extra || ''), 'd-photo', label).replace('<svg ', '<svg preserveAspectRatio="xMidYMid slice" ');
  }
  const PHOTOS = ['Harbour', 'Old town lane', 'Market stall', 'Ferry deck', 'Cathedral square', 'Beach', 'Hotel front', 'Lemon grove', 'Fishing boats', 'Hill road'].flatMap((p) => ['morning', 'noon', 'evening'].map((t) => p + ', ' + t));
  K.pictures = {
    small: (c) => '<div class="d-thumbs">' + [0, 1, 2].map((i) => '<button type="button" class="d-thumb"' + act('pic', c.id, 'open:' + i) + ' aria-label="Bigger: ' + esc(PHOTOS[i]) + '">' + photo(i) + '</button>').join('') +
      '<button type="button" class="d-thumb d-thumb--more"' + act('big', c.id) + ' aria-label="All ' + PHOTOS.length + ' photos">+' + (PHOTOS.length - 3) + '</button></div>',
    big: (c) => { const i = c.at; const pins = Object.keys(c.pins).filter((n) => c.pins[n].i === i && (isAbout(c, n) || c.notes[n])).map((n) => '<circle class="d-pin" cx="' + c.pins[n].x + '" cy="' + c.pins[n].y + '" r="8"' + (c.notes[n] ? ' data-changed' : '') + '/>').join('');
      const notes = Object.keys(c.notes).filter((n) => c.pins[n] ? c.pins[n].i === i : n === 'photo ' + (i + 1));
      return '<div class="d-gal"><div class="d-gal-top"><button type="button" class="btn ghost icon sm"' + act('pic', c.id, 'prev') + ' aria-label="The photo before">' + ic('chevron-left') + '</button><p class="d-gal-n" role="status"><strong>' + esc(PHOTOS[i]) + '</strong><span class="meta">' + (i + 1) + ' of ' + PHOTOS.length + '</span></p>' +
        '<button type="button" class="btn ghost icon sm"' + act('pic', c.id, 'next') + ' aria-label="The next photo">' + ic('chevron-right') + '</button></div>' +
        '<button type="button" class="d-gal-pic"' + act('pin', c.id) + ' aria-label="Photo ' + (i + 1) + ', ' + esc(PHOTOS[i]) + ': point at a spot">' + photo(i, '', pins) + '</button>' +
        notes.map((n) => '<p class="d-part-new"><span class="badge">New</span>' + esc(cap(n) + ': ' + c.notes[n]) + '</p>').join('') +
        '<div class="d-gal-thumbs">' + PHOTOS.map((p, j) => '<button type="button" class="d-thumb"' + act('pic', c.id, 'at:' + j) + (j === i ? ' aria-current="true"' : '') + ' aria-label="Photo ' + (j + 1) + ': ' + esc(p) + '">' + photo(j) + '</button>').join('') + '</div></div>'; },
  };
  ACT.pic = (id, arg) => { const c = C[id]; const n = PHOTOS.length; const p = arg.split(':');
    if (p[0] === 'open') { c.at = +p[1]; return setBig(id, 'beside', '[data-act="pin"]'); }
    c.at = p[0] === 'at' ? +p[1] : (c.at + (arg === 'next' ? 1 : n - 1)) % n; render(); };
  root.addEventListener('click', (ev) => { // point at a spot in the photo: where you clicked is named in words
    const b = ev.target.closest('[data-act="pin"]'); if (!b) return; const c = C[b.dataset.id]; const q = b.getBoundingClientRect(); let name = 'photo ' + (c.at + 1);
    if (ev.detail > 0) { const x = (ev.clientX - q.left) / q.width; const y = (ev.clientY - q.top) / q.height; name += ', ' + (y < 0.34 ? 'upper ' : y > 0.66 ? 'lower ' : 'middle ') + (x < 0.34 ? 'left' : x > 0.66 ? 'right' : x < 0.5 && y >= 0.34 && y <= 0.66 ? 'left' : 'right'); c.pins[name] = { i: c.at, x: Math.round(x * 320), y: Math.round(y * 200) }; }
    togglePart(c, name);
  });
  K.document = {
    small: (c) => '<button type="button" class="d-docsm"' + act('big', c.id) + ' aria-label="Bigger: ' + esc(c.doc.title) + '"><strong>' + esc(c.doc.title) + '</strong><span class="d-doc3">' + esc(c.doc.paras.map((p) => p.t).join(' ')) + '</span><span class="meta">' + esc(c.doc.len) + '</span></button>',
    big: (c) => '<div class="d-doc"><h3>' + esc(c.doc.title) + '</h3>' + c.doc.paras.map((p) => part(c, p.n, '<span>' + esc(p.t) + '</span>', 'd-pass')).join('') + '<p class="meta">' + esc(c.doc.len) + '</p></div>',
    change: (n, text) => { n.doc = JSON.parse(JSON.stringify(n.doc)); const p = n.doc.paras[1] || n.doc.paras[0]; if (/short|brief|less/.test(text.toLowerCase())) { p.t = p.t.split('. ')[0].replace(/\.?$/, '.'); n.doc.len = n.doc.len.replace(/\d+ words/, (w) => Math.round(parseInt(w, 10) * 0.8) + ' words'); } else p.t = p.t + ' ' + cap(text).replace(/\.?$/, '.'); },
  };
  K.result.change = (n, text) => { n.left = ''; n.parts = n.parts.concat([{ n: 'what is new', a: cap(text), b: 'New, as you wrote', p: '' }]); };
  K.tests = {
    small: (c) => { const bad = c.checks.filter((x) => x.fail); return gotOf(c) + '<p class="d-checks">' + (bad.length ? (c.checks.length - bad.length) + ' of ' + c.checks.length + ' checks passed' : 'All ' + c.checks.length + ' checks passed') + '</p>' +
      bad.map((x) => '<p class="d-failed">' + ic('triangle-alert', 14) + '<span><strong>' + esc(x.a) + '</strong> ' + esc(x.b.replace(/^Failed: /, '· ')) + '</span></p>').join(''); },
    big: (c) => '<div class="d-parts">' + c.checks.slice().sort((a, b) => (b.fail ? 1 : 0) - (a.fail ? 1 : 0)).map((x) => part(c, x.n + ', ' + x.a.charAt(0).toLowerCase() + x.a.slice(1), '<span class="d-prow"><strong>' + (x.fail ? ic('triangle-alert', 14) : '') + esc(x.a) + '</strong><span class="meta d-prow-s">' + esc(x.b) + '</span></span>', x.fail ? 'd-part--bad' : '')).join('') + '</div>',
    words: (c, text, low) => { if (!/fix|repair|mend/.test(low)) return false; newVersion(c, text, (n) => { n.checks = n.checks.map((x) => Object.assign({}, x, { fail: false, b: x.fail ? 'Passed, after the fix' : x.b })); n.talk = 'All 24 pass now. Without a phone number the form asks for one.'; }); return true; },
  };
  /* numbers: one small chart and the one number that matters; bigger, the chart and the whole table, drawn in windows */
  const NAMES = ['Keller', 'Meier', 'Huber', 'Frei', 'Baumann', 'Graf', 'Wyss', 'Roth', 'Suter', 'Vogel', 'Moser', 'Kunz']; const CITIES = ['Zurich', 'Lucerne', 'Bern', 'Basel', 'Zug']; const TRIPS = ['Sicily week', 'Lisbon weekend', 'Madeira on foot', 'Porto and the Douro', 'Seville in spring'];
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const BOOK = Array.from({ length: 400 }, (x, i) => ({ no: i + 1, m: Math.min(11, Math.floor(i / 400 * 12 + ((i * 7) % 5) / 5)), d: 1 + (i * 11) % 28, name: NAMES[(i * 5 + 3) % 12], city: CITIES[(i * 3 + (i >> 3)) % 5], trip: TRIPS[(i * 11 + (i >> 2)) % 5], chf: 380 + ((i * 137) % 61) * 20 }));
  const QUARTER = ['Jan to Mar', 'Apr to Jun', 'Jul to Sep', 'Oct to Dec']; const QUARTER_LONG = ['January to March', 'April to June', 'July to September', 'October to December'];
  const money = (n) => 'CHF ' + String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const bookOf = (c) => { const rows = BOOK.filter((b) => !c.city || b.city === c.city); const k = c.sort.key; return rows.sort((a, b) => (a[k] < b[k] ? -1 : a[k] > b[k] ? 1 : a.no - b.no) * c.sort.dir); };
  BOOK.forEach((b) => { b.day = b.m * 100 + b.d; });
  const weeksOf = (c) => [0, 1, 2, 3].map((w) => BOOK.filter((b) => (!c.city || b.city === c.city) && Math.floor(b.m / 3) === w).reduce((s, b) => s + b.chf, 0));
  function chartPic(c, bigOne) {
    const w = weeksOf(c); const max = Math.max.apply(null, w) || 1;
    return svg(320, 140, r(0, 0, 320, 140, 'p-bg', 0) + r(16, 118, 288, 1, 'p-2', 0) + w.map((v, i) => { const h = Math.round(v / max * 92); const x = 40 + i * 64;
      return r(x, 118 - h, 48, h, i === w.indexOf(max) ? 'p-acc' : 'p-2') + '<text class="p-tm" x="' + (x + 24) + '" y="134" text-anchor="middle">' + QUARTER[i] + '</text>' + (bigOne ? spot(c, { n: QUARTER_LONG[i], x: x + 24, y: 118 - h / 2 }) : ''); }).join(''), 'd-chart', bigOne ? 'Bookings by quarter' : '');
  }
  const totalOf = (c) => bookOf(c).reduce((s, b) => s + b.chf, 0);
  K.numbers = {
    small: (c) => '<div class="d-num"><button type="button" class="d-num-pic"' + act('big', c.id) + ' aria-label="Bigger: the chart and the table">' + chartPic(c) + '</button><p class="d-num-t"><strong class="d-num-n">' + money(totalOf(c)) + '</strong><span>' + bookOf(c).length + ' bookings' + (c.city ? ', only ' + c.city : '') + '</span><span class="meta">' + (c.city ? 'of ' + money(totalOf({ city: '', sort: c.sort })) + ' in all' : '12% more than in 2025') + '</span></p></div>',
    big: (c) => { const th = (k, w, cls) => '<button type="button" role="columnheader" class="d-th ' + (cls || '') + '"' + act('sort', c.id, k) + ' aria-sort="' + (c.sort.key === k ? (c.sort.dir > 0 ? 'ascending' : 'descending') : 'none') + '">' + w + (c.sort.key === k ? ic(c.sort.dir > 0 ? 'chevron-up' : 'chevron-down', 12) : '') + '</button>';
      return '<p class="d-num-t d-num-t--big"><strong class="d-num-n">' + money(totalOf(c)) + '</strong><span>' + bookOf(c).length + ' bookings in 2026' + (c.city ? ', only ' + c.city : '') + '</span></p><div class="d-spotwrap">' + chartPic(c, true) + '</div>' +
        '<div class="d-tab" role="table" aria-label="Every booking in 2026" aria-rowcount="' + bookOf(c).length + '"><div class="d-tr d-tr--h" role="row">' + th('day', 'Date') + th('name', 'Customer') + th('city', 'From', 'd-wide') + th('trip', 'Trip', 'd-wide') + th('chf', 'CHF', 'd-numc') + '</div>' +
        '<div class="d-win" data-win="' + c.id + '" tabindex="0" aria-label="The rows; scroll to see more"><div class="d-win-in"></div></div></div><p class="meta">' + bookOf(c).length + ' rows. Click a row to write about it.</p>'; },
    words: (c, text, low) => { const m = low.match(/only (?:in |for |from )?([a-z]+)/); const city = m && CITIES.find((x) => x.toLowerCase() === m[1]); if (!city) return false; newVersion(c, text, (n) => { n.city = city; n.sort = { key: 'day', dir: 1 }; }); return true; },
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
      return '<button type="button" role="row" aria-rowindex="' + (start + i + 2) + '" class="d-tr d-part"' + act('part', c.id, n) + ' aria-pressed="' + isAbout(c, n) + '"' + (c.notes[n] ? ' data-changed title="New: ' + esc(c.notes[n]) + '"' : '') + '><span role="cell">' + b.d + ' ' + MON[b.m] + '</span><span role="cell" class="truncate">' + esc(b.name) + (c.notes[n] ? ' <span class="badge">New</span>' : '') + '</span><span role="cell" class="d-wide">' + b.city + '</span><span role="cell" class="d-wide truncate">' + b.trip + '</span><span role="cell" class="d-numc">' + String(b.chf).replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '</span></button>'; }).join('') + '</div>';
    box.firstElementChild.style.transform = 'translateY(' + start * H + 'px)';
    if (had) { const f = Array.from(box.querySelectorAll('[data-arg]')).find((x) => x.dataset.arg === had); if (f) f.focus({ preventScroll: true }); }
  }
  afterRender = () => { root.querySelectorAll('[data-win]').forEach(drawWin); root.querySelectorAll('[data-ba]').forEach((el) => el.style.setProperty('--at', (ui.slide == null ? 30 : ui.slide) + '%')); root.querySelectorAll('[data-slide]').forEach((el) => { el.value = ui.slide == null ? 30 : ui.slide; }); };
  root.addEventListener('input', (ev) => { if (ev.target.dataset.slide == null) return; ui.slide = +ev.target.value; root.querySelectorAll('[data-ba]').forEach((el) => el.style.setProperty('--at', ui.slide + '%')); });
  /* a set: you go through it in place, and the chat gets one line at the end */
  const poster = (c, i, label, extra) => inner(photo(i + 3)) + r(0, 140, 320, 60, 'p-bg', 0) + '<text class="p-t" x="16" y="166">' + esc(c.names[i]) + '</text><text class="p-tm" x="16" y="186">from CHF ' + (480 + i * 102) + '</text>' + r(248, 152, 56, 28, 'p-acc', 4) + (extra || '');
  K.set = {
    small: (c) => '<div class="d-res"><button type="button" class="d-res-pic"' + act('big', c.id) + ' aria-label="Bigger: poster ' + (c.at + 1) + '">' + svg(320, 200, poster(c, c.at)) + '</button><p class="d-res-t"><strong>' + esc(c.names[c.at]) + '</strong><span class="meta" role="status">' + (c.at + 1) + ' of ' + c.names.length + '</span></p></div>',
    big: (c) => '<div class="d-spotwrap">' + svg(320, 200, poster(c, c.at, '', [{ n: 'the picture', x: 160, y: 70 }, { n: 'the name', x: 120, y: 160 }, { n: 'the price tag', x: 276, y: 166 }].map((s) => spot(c, { n: 'poster ' + (c.at + 1) + ', ' + s.n, x: s.x, y: s.y })).join('')), '', 'Poster ' + (c.at + 1) + ': ' + c.names[c.at]) + '</div><p class="d-gal-n"><strong>' + esc(c.names[c.at]) + '</strong><span class="meta">' + (c.at + 1) + ' of ' + c.names.length + '</span></p>',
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

  /* ----- Only you: the act and its reach in the button, then one plain step. Words never press it. ----- */
  const onlyK = {
    small: (c) => '<dl class="d-kv">' + c.facts.map((f) => '<div><dt class="meta">' + esc(f[0]) + '</dt><dd>' + esc(f[1]) + '</dd></div>').join('') + '</dl>',
    big: rowsOf,
    answers: (c) => c.arm ? '<p class="d-step" role="status">' + esc(c.act.step) + '</p><button type="button" class="btn outline sm"' + act('ans', c.id, 'now') + '>' + ic(c.act.icon, 14) + esc(c.act.now) + '</button><button type="button" class="btn ghost sm"' + act('ans', c.id, 'no') + '>Not yet</button>'
      : '<button type="button" class="btn outline sm d-actbtn"' + act('ans', c.id, 'arm') + '>' + ic(c.act.icon, 14) + esc(c.act.label) + '</button><button type="button" class="btn ghost sm"' + act('ans', c.id, 'off') + '>' + esc(c.act.off) + '</button>',
    answer: (c, arg) => {
      if (arg === 'arm') { c.arm = true; render('[data-act="ans"][data-arg="now"]'); return true; }
      if (arg === 'no') { c.arm = false; render('[data-act="ans"][data-arg="arm"]'); return true; }
      if (arg === 'off' && c.kind === 'live') { T[c.chat].later = true; strip(ui.sel, 'Later: it waits at the end of the line', 'unlater:' + c.chat); render(); return true; }
      if (arg === 'off') return 'Left off';
      c.undo = c.act.undo; return c.act.did;
    },
    reset: (c) => { if (c.ans === 'now') T[c.chat].lines.push({ k: 'note', text: c.act.back + ' · ' + NOW }); c.arm = false; c.undo = null; },
    demoDone: (c) => { answer(c, 'arm'); answer(c, 'now'); },
  };
  K.live = Object.assign({}, onlyK, { big: (c) => '<div class="d-spotwrap">' + layoutPic('c', 'The Sicily week page') + '</div>' + rowsOf(c) });
  K.run = onlyK;

  /* ----- Needs you: no review card. The helper talks, with ways on; or a short list you tick. ----- */
  K.blocked = {
    small: (c) => '<p class="meta">What I tried:</p><ul class="d-facts">' + c.tried.map((t) => '<li>' + esc(t) + '</li>').join('') + '</ul>',
    big: rowsOf,
    answer: (c, arg) => { const it = T[c.chat]; const o = c.opts.find((x) => x.id === arg); if (arg !== 'stop') { it.state = 'work'; it.step = arg === 'again' ? 'trying again' : 'using last week’s list'; } reply(c.chat, arg === 'again' ? 'Trying again now.' : arg === 'old' ? 'I use last week’s list. Nine new people are not on it.' : 'Stopped. Nothing was sent.'); return 'You chose ' + o.name; },
    reset: (c) => { T[c.chat].state = 'quiet'; },
    words: (c, text, low) => { if (isQ(low)) return false; const it = T[c.chat]; c.st = 'done'; c.did = 'Next try, as you wrote: “' + text + '”'; it.state = 'work'; it.step = 'trying your idea'; ui.handled += 1; reply(c.chat, 'I try that now.'); return true; },
  };
  const readerPic = (c, extra) => svg(320, 200, r(0, 0, 320, 200, 'p-1', 0) + r(110, 20, 100, 160, 'p-bg', 10) + r(122, 34, 76, 44, 'p-sea', 4) + '<text class="p-t" x="160" y="61" text-anchor="middle">Paid</text>' + [0, 1, 2].map((y) => [0, 1, 2].map((x) => r(124 + x * 26, 92 + y * 24, 20, 16, 'p-2', 3)).join('')).join('') + r(150, 164, 20, 6, 'p-acc', 3) + (extra || ''), '', 'The card reader');
  K.try = {
    small: (c) => '<ol class="d-steps">' + c.steps.map((s, i) => '<li><button type="button" class="d-tick" role="checkbox" aria-checked="' + !!c.ticks[i] + '"' + act('tick', c.id, i) + '><span class="d-tickbox" aria-hidden="true">' + (c.ticks[i] ? ic('check', 12) : '') + '</span><span>' + esc(s) + '</span></button></li>').join('') + '</ol>',
    big: (c) => '<div class="d-spotwrap">' + readerPic(c, [{ n: 'the screen', x: 188, y: 42 }, { n: 'the keys', x: 160, y: 124 }].map((s) => spot(c, s)).join('')) + '</div><div class="d-parts">' + c.steps.map((s, i) => part(c, 'step ' + (i + 1), '<span class="d-prow"><strong>' + (i + 1) + '. ' + esc(s) + '</strong></span>')).join('') + '</div>',
    answers: (c) => '<button type="button" class="btn outline sm"' + act('ans', c.id, 'works') + '>It works</button><button type="button" class="btn ghost sm"' + act('ans', c.id, 'not') + '>It does not work</button>',
    answer: (c, arg) => { if (arg === 'works') { reply(c.chat, 'Good. I pay the CHF 1.00 back to the card.'); return 'It works'; } say(c.chat, 'What went wrong? Write it here, or add a picture of the screen.'); ui.bottom[c.chat] = true; render('#box-' + c.chat); return true; },
    reset: (c) => { c.ticks = {}; },
    words: (c, text, low) => { if (isQ(low)) return false; if (/\b(works|worked|paid|fine)\b/.test(low) && !/\b(not|no|never)\b|n’t|n't/.test(low)) { answer(c, 'works'); return true; }
      const it = T[c.chat]; c.st = 'done'; c.did = 'It does not work: “' + text + '”'; it.state = 'work'; it.step = 'looking at the card reader'; ui.handled += 1; reply(c.chat, 'Thanks. I look at it and come back here.'); return true; },
    demoDone: (c) => answer(c, 'works'),
  };
  ACT.tick = (id, arg) => { const c = C[id]; c.ticks[arg] = !c.ticks[arg]; render(); };

  const topLine = (c, short) => {
    const f = fam(c); const you = c.st === 'open';
    const bits = short ? [] : [c.holds || (f === 'look' ? 'finished' : f === 'only' ? 'only you can' : ''), c.time ? c.time.when : ''].filter(Boolean);
    return (f === 'only' ? '<span class="d-lock"' + (you ? ' data-on' : '') + '>' + ic('lock', 12) + '</span>' : '<span class="d-dot"' + (you ? ' data-on' : '') + '></span>') + '<strong>' + KIND[c.kind][1] + '</strong>' + (c.v > 1 ? '<span class="meta">changed</span>' : '') + bits.map((b) => '<span class="meta' + (c.time && c.time.last && b === c.time.when ? ' d-last' : '') + '">' + esc(b) + '</span>').join('');
  };
  const answers = (c) => {
    const k = K[c.kind]; if (k.answers) return k.answers(c);
    if (fam(c) === 'look') return lookAns(c);
    return k.own ? '' : (c.opts || []).map((o) => optBtn(c, o)).join('');
  };
  const bigBtn = (c) => K[c.kind].big ? '<button type="button" class="btn ghost sm d-bigbtn"' + act('big', c.id) + '>' + ic('expand', 14) + 'Bigger</button>' : '';
  /* o.guest: shown in the chat of the epic, asked by a ticket inside; o.sheet: on the sheet of all cards (no buttons that act) */
  function cardHtml(c, o) {
    o = o || {}; const f = fam(c); const k = K[c.kind];
    if (c.st === 'out') return '<p class="d-fold" data-card="' + c.id + '" data-st="out"><span class="meta">' + KIND[c.kind][1] + ' from ' + esc(c.at || 'before') + ' · a newer one is below</span></p>';
    if (c.st === 'done') return '<p class="d-fold" data-card="' + c.id + '" data-st="done">' + ic('check', 14) + '<span>' + (o.guest ? esc(T[c.chat].title) + ': ' : '') + esc(c.did) + '</span>' +
      (c.fixed ? '' : '<button type="button" class="btn ghost xs d-inline"' + act('reopen', c.id) + '>' + (c.undo || (f === 'look' ? 'Open again' : 'Change')) + '</button>') + '</p>';
    const beside = ui.big && ui.big.card === c.id && !o.sheet;
    const a = answers(c);
    return '<article class="d-card" data-card="' + c.id + '" data-fam="' + f + '" data-kind="' + c.kind + '"' + (beside ? ' data-beside' : '') + ' aria-label="' + KIND[c.kind][1] + ': ' + esc(c.say) + '">' +
      '<header class="d-card-top"><p class="d-topline">' + topLine(c) + '</p>' + (o.sheet ? '' : bigBtn(c)) + '</header>' +
      (c.checked ? '<p class="meta d-checked">' + ic('check', 12) + 'Checked by the Reviewer: looks right</p>' : '') +
      '<p class="d-card-say">' + (o.guest ? '<span class="meta">' + esc(T[c.chat].title) + ' asks: </span>' : '') + esc(c.say) + '</p>' +
      (c.changed ? '<p class="d-part-new"><span class="badge">New</span>' + esc(cap(c.changed)) + '</p>' : '') +
      (c.time ? '<p class="meta d-card-time">' + esc(c.time.nothing) + '</p>' : '') +
      (k.small ? '<div class="d-thing" data-thing="' + c.id + '">' + k.small(c) + '</div>' : '') +
      (a ? '<div class="d-ans">' + a + '</div>' : '') + '</article>';
  }
  const bigThing = (c) => '<div class="d-thing d-thing--big" data-thing="' + c.id + '">' + (K[c.kind].big || K[c.kind].small)(c) + '</div>';

  /* ================= what an answer does ================= */
  const strip = (id, text, undo) => { ui.strip = { id, text, undo }; };
  function answer(c, arg) {
    const f = fam(c); const k = K[c.kind]; const it = T[c.chat];
    const r0 = k.answer ? k.answer(c, arg) : null; if (r0 === true) return;
    if (f === 'look' && arg === 'later') { it.later = true; strip(ui.sel, 'Later: it waits at the end of the line', 'unlater:' + it.id); return render(); }
    const o = (c.opts || []).find((x) => x.id === arg);
    c.st = 'done'; c.did = typeof r0 === 'string' ? r0 : f === 'look' ? 'Done' : k.did ? k.did(c, o) : 'You chose ' + o.name; c.ans = arg; ui.handled += 1;
    if (ui.big && ui.big.card === c.id) ui.big = null;
    const real = f === 'only' && arg === 'now'; strip(ui.sel, f === 'look' ? 'Done' : real ? c.act.short : 'Answered', real ? null : 'reopen:' + c.id);
    ui.bottom[ui.sel] = true; render('.d-strip .d-next || .d-strip [data-act=undo]');
  }
  function reopen(c) { if (K[c.kind].reset) K[c.kind].reset(c); c.st = 'open'; c.ans = null; ui.strip = null; render('[data-card="' + c.id + '"] .btn'); }

  /* ================= the pretend helper: what words do ================= */
  const isQ = (low) => /\?\s*$/.test(low) || /^(why|what|how|is|are|can|does|do|which|when|who|where|would|should)\b/.test(low);
  function reply(id, text, o) { replyTo(id, text, o); }
  function replyTo(id, text, o) { if (C[id] && !T[id]) id = C[id].chat; if (ui.sel !== id && T[ui.sel].lead && guestOf(T[ui.sel])) id = ui.sel; later(() => { say(id, text, o); ui.bottom[id] = true; render(); }, 700); }
  function findOpt(c, low) {
    const opts = c.opts || []; if (!opts.length) return null;
    const ord = { first: 0, second: 1, third: 2, fourth: 3 }; for (const w in ord) if (new RegExp('\\b' + w + '\\b').test(low) && opts[ord[w]]) return opts[ord[w]];
    if (/\blast\b/.test(low)) return opts[opts.length - 1];
    const byName = opts.filter((o) => low.includes(o.name.toLowerCase())); if (byName.length === 1) return byName[0];
    const letter = low.match(/^(?:layout |option )?([a-d])\b/); if (letter) { const o = opts.find((x) => x.id === letter[1]); if (o) return o; }
    if (/^(yes|ok|okay|do it|go ahead|the suggested|as you suggest|your pick)\b/.test(low)) return opts.find((o) => o.sug) || null;
    return null;
  }
  /* a change in words on a finished thing: the helper works, a new card comes, the old one folds */
  function newVersion(c, text, change) {
    const it = T[c.chat]; const w = { k: 'work', text: 'Working on “' + text + '”', at: 1, of: 2 }; it.lines.push(w); it.state = 'work';
    later(() => { w.at = 2; render(); }, 900);
    later(() => {
      w.done = true; c.st = 'out'; c.at = NOW;
      const n = card(c.id + '~', c.kind, c.chat, Object.assign({}, c, { id: c.id + '~', st: 'open', v: c.v + 1, changed: text, notes: {}, at: null }));
      if (change) change(n, text); else if (K[c.kind].change) K[c.kind].change(n, text);
      it.state = 'quiet'; it.later = false;
      if (ui.big && ui.big.card === c.id) ui.big.card = n.id;
      ui.bottom[it.id] = true; render();
    }, 1900);
    ui.bottom[it.id] = true; render();
  }
  function send(id, raw) {
    const it = T[id]; const text = (raw != null ? raw : ui.text[id] || '').trim(); if (!text) return;
    const about = (ui.about[id] || []).slice(); const low = text.toLowerCase();
    const c = ui.big && C[ui.big.card].chat === id ? C[ui.big.card] : id === 'main' ? null : it.lead ? guestOf(it) : newest(it) || it.lines.filter((l) => l.k === 'card' && C[l.id].st === 'done').map((l) => C[l.id]).pop() || null;
    it.lines.push({ k: 'me', text, t: NOW, about }); ui.text[id] = ''; ui.about[id] = []; ui.strip = null; ui.bottom[id] = true;
    const f = c ? fam(c) : '';
    if (about.length && c) { // about exactly these parts
      if (isQ(low)) reply(id, 'About ' + listWords(about) + ': ' + (c.talk || 'it is as the result shows.') + ' Nothing is changed.');
      else later(() => { about.forEach((n) => { c.notes[n] = text; }); say(id, 'Changed ' + listWords(about) + '. It is marked where you pointed.'); ui.bottom[id] = true; render(); }, 900);
    } else if (id === 'main' || (it.lead && !c)) mainSays(low, id);
    else if (!c) reply(id, it.state === 'work' ? 'I read it and take it into the work.' : 'Tell me what to change, and I start.');
    else if (c.st === 'done' && f !== 'look') reply(id, cap(c.did.replace(/^You /, 'you ')) + '. Press Change on it to answer again.');
    else if (K[c.kind].words && K[c.kind].words(c, text, low) === true) { /* the kind took it */ }
    else if (f === 'decide') {
      const o = isQ(low) ? null : findOpt(c, low);
      if (o) { const rest = text.replace(/^[^,;]*?(,|;| but | with )/i, '$1').replace(/^[,;\s]+/, ''); const more = rest !== text && rest.length > 2 ? rest.replace(/^but\s+/i, '') : '';
        answer(c, o.id); if (more) { c.did += ', ' + more; reply(id, o.name + ', ' + more + '. I build it that way.'); } }
      else reply(id, isQ(low) || /would you|suggest/.test(low) ? (c.talk || 'Either works. It stays open until you choose.') : 'That does not tell me which one. It stays open; the answers are on the card.');
    } else if (f === 'look') {
      if (c.st === 'open' && /^(done|looks good|good|fine|ok|okay|thanks|thank you|perfect)\b/.test(low)) answer(c, 'done');
      else if (isQ(low)) reply(id, c.talk || 'It is as the result shows. Say what to change, and I do it.');
      else { if (c.st === 'done') c.st = 'open'; newVersion(c, text); }
    } else if (f === 'only') {
      if (/\b(put|go|make|set).*\blive\b|^(run|do|press|start|send)\b|^(yes|ok|okay|go ahead)\b/.test(low) && !isQ(low)) reply(id, 'I don’t press it by myself. The button is on the card.', { focus: c.id });
      else if (isQ(low)) reply(id, c.talk || 'It changes what the card says, nothing else.');
      else newVersion(c, text);
    } else reply(id, c.talk || 'I read it.');
    render('#box-' + id);
  }
  function mainSays(low, at) {
    const q = queue(); const first = q[0]; const reply = (x, text, o) => replyTo(at, text, o);
    const hit = ORDER.find((id) => id !== 'main' && T[id].title.toLowerCase().split(/[^a-z]+/).some((w) => w.length > 3 && low.includes(w)));
    if (hit) return reply('main', T[hit].title + ': ' + (waits(T[hit]) ? 'it waits for you.' : T[hit].state === 'work' ? 'a helper works on it.' : 'nothing waits there.'), { offer: { go: hit, label: 'Open ' + T[hit].title } });
    if (/first|start|most|important|hold/.test(low) && first) return reply('main', T[first].title + ' first: ' + (newest(T[first]).holds || 'it is the oldest') + '.', { offer: { go: first, label: 'Open ' + T[first].title } });
    if (/work/.test(low)) return reply('main', working().length ? listWords(working().map((id) => T[id].title)) + '.' : 'Nothing is being worked on.');
    reply('main', count() ? plural(count(), 'thing waits', 'things wait') + ' for you. Ask me about one by its name, or press Next.' : endLine());
  }

  /* ================= the parts of the page ================= */
  const mark = (st) => '<span class="d-mark" data-st="' + st + '" aria-hidden="true"></span>';
  const stOf = (it) => it.id === 'main' ? (batches() ? 'you' : 'quiet') : waits(it) ? 'you' : it.state === 'work' ? 'work' : 'quiet';
  function why(it) {
    if (it.id === 'main') return batches() ? plural(batches(), 'waits', 'wait') + ' here' : 'Nothing waits here';
    const c = newest(it);
    if (c) return (fam(c) === 'look' ? 'Finished: ' : '') + c.say + (it.later ? ' · later' : '');
    const was = it.lines.filter((l) => l.k === 'card' && !l.guest && C[l.id].st === 'done').map((l) => C[l.id]).pop();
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
  function listPart() {
    const q = queue(); const hold = q.filter((id) => holds(T[id])); const look = q.filter((id) => !holds(T[id]));
    const rest = ORDER.filter((id) => T[id].listed && id !== 'main' && !q.includes(id)); const work = rest.filter((id) => T[id].state === 'work'); const quiet = rest.filter((id) => T[id].state !== 'work');
    const sec = (key, name, ids, keep) => { // a long group folds after its first rows
      if (!ids.length) return ''; const open = keep > 100 ? ui.fold[key] === true : ui.fold[key] === true || ids.length <= keep; const shown = open ? ids : ids.slice(0, keep > 100 ? 0 : keep); const more = ids.length - shown.length;
      const head = keep > 100 ? '<button type="button" class="d-sec d-sec--fold"' + act('fold', key) + ' aria-expanded="' + open + '">' + ic(open ? 'chevron-down' : 'chevron-right', 14) + '<span>' + name + '</span><span class="d-sec-n">' + ids.length + '</span></button>'
        : '<h2 class="d-sec" data-grp="' + key + '"><span>' + name + '</span><span class="d-sec-n">' + ids.length + '</span></h2>';
      return head + (keep > 100 && !open ? '' : shown.map(row).join('')) + (more && keep <= 100 ? '<button type="button" class="d-more"' + act('fold', key) + '>' + more + ' more</button>' : '');
    };
    const n = count();
    return '<div class="d-list-head"><h1 class="chat-list-title">Chat</h1><p class="d-sum"><span class="d-sum-you"' + (n ? ' data-on' : '') + '>' + mark(n ? 'you' : 'quiet') + '<span data-count>' + (n ? plural(n, 'waits', 'wait') + ' for you' : 'Nothing waits') + '</span></span>' +
      (working().length ? '<span class="meta">' + working().length + ' working</span>' : '') + '</p></div>' +
      '<nav class="d-list-rows" aria-label="All chats" data-scroll="list">' + row('main') +
      sec('hold', 'Holds up work', hold, MANY ? 8 : 99) + sec('look', 'Finished, have a look', look, MANY ? 4 : 99) + sec('work', 'Working', work, MANY ? 101 : 99) + sec('quiet', 'Quiet', quiet, 101) + '</nav>';
  }
  function head(it) {
    const up = it.parent ? T[it.parent] : null;
    return '<header class="chat-thread-head d-head"><div class="chat-head-top">' +
      '<button type="button" class="btn ghost sm d-back"' + act('list') + '>' + ic('chevron-left', 14) + 'Chat</button>' +
      '<div class="chat-head-text"><p class="d-over">' + (up ? '<button type="button" class="d-up"' + act('go', up.id) + ' aria-label="Up to ' + esc(up.title) + '">' + ic('chevron-left', 12) + '<span class="truncate">' + esc(up.title) + '</span></button>' : '') +
      '<span class="meta">' + esc(it.kind === 'space' ? 'Space' : it.kind === 'helper' ? 'Knows every ticket' : it.kind === 'chat' ? 'Chat' : (it.kind === 'epic' ? 'Epic · ' : '') + it.key) + '</span></p>' +
      '<h2 class="truncate" id="d-title" tabindex="-1">' + esc(it.title) + '</h2>' + stateLine(it) + '</div>' +
      (it.id === 'main' ? '' : '<span class="d-menuwrap"><button type="button" class="btn ghost icon sm"' + act('menu') + ' aria-expanded="' + ui.menu + '" aria-label="Tasks, files and history" title="Tasks, files and history">' + ic('more') + '</button>' +
        (ui.menu ? '<span class="d-menu" role="menu">' + ['Tasks', 'Files', 'History', 'Earlier results'].map((w) => '<button type="button" role="menuitem" class="btn ghost sm"' + act('menu') + '>' + w + '</button>').join('') + '</span>' : '') + '</span>') +
      '</div></header>';
  }
  function lineHtml(it, l, i) {
    if (l.k === 'me') return '<article class="thread-line msg-row mine chat-message chat-out"><div class="chat-mine"><div class="msg-bubble">' + (l.about && l.about.length ? '<span class="meta d-me-about">About ' + esc(listWords(l.about)) + '</span>' : '') +
      '<div class="thread-line-text chat-message-text">' + esc(l.text) + '</div><span class="msg-time">' + esc(l.t) + '</span></div></div></article>';
    if (l.k === 'h') return '<article class="chat-answer chat-message d-says">' + (it.lead ? '<span class="meta d-who">Lead</span>' : '') + '<p>' + esc(l.text) + '</p>' +
      (l.offer && i === it.lines.length - 1 ? '<button type="button" class="btn outline sm d-offer"' + act('go', l.offer.go) + '>' + esc(l.offer.label) + '</button>' : '') + '</article>';
    if (l.k === 'card') { const c = C[l.id]; if (c.st === 'open' && !l.guest && it.id !== 'main' && newest(it) !== c) return '<button type="button" class="d-waitline"' + act('opencard', c.id) + '><span class="d-dot" data-on></span><strong>' + KIND[c.kind][1] + '</strong><span class="truncate">' + esc(c.say) + '</span>' + ic('chevron-down', 14) + '</button>';
      return cardHtml(c, { guest: l.guest }); }
    if (l.k === 'work') return l.done ? '' : '<p class="d-work" role="status"><span class="spinner"></span><span>' + esc(l.text) + ' · step ' + l.at + ' of ' + l.of + '</span></p>';
    if (l.k === 'note') return '<p class="meta d-note">' + esc(l.text) + '</p>';
    if (l.k === 'div') return '<p class="d-div" id="d-div" role="separator"><span>' + esc(l.text) + '</span></p>';
    if (l.k === 'kid') { const k = T[l.id]; return '<button type="button" class="d-kid"' + act('go', k.id) + '>' + mark(stOf(k)) + '<span class="d-kid-t"><strong class="truncate">' + esc(k.title) + '</strong><span class="meta truncate">' + esc(why(k)) + '</span></span>' + ic('chevron-right', 14) + '</button>'; }
    if (l.k === 'x') return l.html(it);
    return '';
  }
  function logHtml(it, skip) { // skip: the card that is shown large above is not drawn a second time
    const from = Math.max(0, it.lines.length - (ui.shown[it.id] || 60));
    return (from ? '<p class="meta d-note d-older" data-older>Older lines load as you go up</p>' : '') + it.lines.map((l, i) => i < from || (skip && l.k === 'card' && l.id === skip) ? '' : lineHtml(it, l, i)).join('');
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
  function composer(it) {
    const id = 'box-' + it.id; const has = (ui.text[it.id] || '').trim(); const about = ui.about[it.id] || [];
    return '<div class="chat-box-host attachment-composer composer-box d-box"><form data-form="' + it.id + '">' +
      (about.length ? '<p class="d-about" role="status">' + about.map((n) => '<span class="d-chip">About: ' + esc(n) + '<button type="button" class="d-chip-x"' + act('unabout', it.id, n) + ' aria-label="Remove ' + esc(n) + '">' + ic('x', 12) + '</button></span>').join('') + '</p>' : '') +
      '<label class="sr-only" for="' + id + '">Message about ' + esc(it.title) + '</label>' +
      '<textarea class="composer-field" id="' + id + '" rows="2" placeholder="' + esc(about.length ? 'Say what to change there, or ask' : boxWords(it)) + '" data-text="' + it.id + '">' + esc(ui.text[it.id] || '') + '</textarea>' +
      '<div class="composer-foot"><button class="btn ghost icon sm d-attach" type="button" aria-label="Add a file" title="Add a file">' + ic('clip') + '</button><span class="grow"></span>' +
      '<button class="btn ' + (has ? 'primary' : 'outline') + ' sm d-send" type="submit" data-send="' + it.id + '">Send</button></div></form></div>';
  }
  function chatPart(it) {
    return '<div class="chat-page d-chat" data-chat="' + it.id + '"><div class="chat-main">' + head(it) +
      '<div class="chat-log" role="log" aria-live="polite" aria-label="Messages" data-log="' + it.id + '" tabindex="0">' + logHtml(it) + '</div>' +
      '<div class="chat-composer-area d-dock">' + stripHtml(it) + composer(it) + '</div></div></div>';
  }
  /* bigger: Beside shows only the thing. Whole screen keeps the answers, the box, and the helper's last line above it. */
  const fits = () => !narrow() && root.clientWidth >= 232 + 480 + 320;
  function sideHead(c, whole) {
    return '<header class="d-side-h"><div class="d-side-t"><p class="d-topline">' + topLine(c, !whole || phone()) + '</p>' + (whole ? '<h2 class="truncate" id="d-big-title" tabindex="-1">' + esc(T[c.chat].title) + '</h2>' : '') + '</div>' +
      (whole ? (fits() ? '<button type="button" class="btn ghost sm"' + act('size', c.id, 'beside') + '>' + ic('split-right', 14) + 'Beside</button>' : '') : '<button type="button" class="btn ghost sm"' + act('size', c.id, 'whole') + '>' + ic('full-screen', 14) + 'Whole screen</button>') +
      '<button type="button" class="btn ghost sm"' + act('size', c.id, '') + '>' + ic('x', 14) + 'Back to the chat</button></header>';
  }
  function sidePart(c) {
    return '<div class="d-pull" role="separator" tabindex="0" aria-orientation="vertical" aria-label="Pull to make it wider or narrower" aria-valuemin="33" aria-valuemax="75" aria-valuenow="50" data-pull></div>' +
      '<aside class="d-side" aria-label="' + esc(T[c.chat].title) + ', bigger">' + sideHead(c) + '<div class="d-side-b" data-scroll="side">' + bigThing(c) + '</div></aside>';
  }
  function wholePart(c) {
    const it = T[c.chat]; const last = it.lines.filter((l) => l.k === 'h').pop(); const a = c.st === 'open' ? answers(c) : '';
    const ownSmall = K[c.kind].own && c.st === 'open' ? '<div class="d-ans d-ans--own">' + c.opts.map((o) => optBtn(c, o)).join('') + '</div>' : '';
    return '<section class="d-whole" role="dialog" aria-modal="true" aria-label="' + esc(it.title) + ', whole screen">' + sideHead(c, true) +
      '<div class="d-side-b" data-scroll="whole">' + bigThing(c) + '</div>' +
      '<footer class="d-whole-f">' + (ui.wholeChat ? '<div class="chat-page d-whole-log"><div class="chat-log" role="log" aria-label="Messages" data-log="' + it.id + '" tabindex="0">' + logHtml(it, c.id) + '</div></div>' : '') +
      '<button type="button" class="d-lastline"' + act('wholechat') + ' aria-expanded="' + ui.wholeChat + '">' + ic(ui.wholeChat ? 'chevron-down' : 'chevron-up', 14) + '<span class="truncate">' + esc(last ? last.text : 'The chat') + '</span><span class="meta">' + (ui.wholeChat ? 'Fold the chat' : 'Show the chat') + '</span></button>' +
      (c.st === 'open' ? '<p class="d-card-say">' + esc(c.say) + '</p>' : '<p class="d-fold" data-st="done">' + ic('check', 14) + '<span>' + esc(c.did) + '</span></p>') +
      (ownSmall || (a ? '<div class="d-ans">' + a + '</div>' : '')) + '<div class="chat-page d-whole-box">' + (ui.strip && ui.strip.id === it.id ? stripHtml(it) : '') + composer(it) + '</div></footer></section>';
  }
  const barPart = () => '<p class="d-bar"><span>Draft H</span><span class="d-bar-sw" role="group" aria-label="How much waits"><a href="h.html"' + (MANY ? '' : ' aria-current="true"') + '>7 wait</a><a href="h.html?v=41"' + (MANY ? ' aria-current="true"' : '') + '>41 wait</a></span>' +
    '<span class="grow"></span><a href="cards.html">All cards</a><a href="index.html">All drafts</a></p>';

  /* ================= drawing the page ================= */
  const keep = {};
  const ZONES = ['.d-list', '.d-strip', '.d-side', '.d-whole-f', '.d-whole', '.chat-log', '.d-head'];
  const selOf = (el) => el.dataset.act ? (ZONES.find((z) => el.closest(z)) || '') + ' [data-act="' + el.dataset.act + '"]' + (el.dataset.id ? '[data-id="' + el.dataset.id + '"]' : '') + (el.dataset.arg ? '[data-arg="' + el.dataset.arg + '"]' : '') : null;
  function layout() {
    const app = root.querySelector('.d-app'); if (!app) return;
    if (narrow() || !app.querySelector('.d-side')) { app.style.gridTemplateColumns = ''; return; }
    const W = app.clientWidth; const LMAX = W >= 1500 ? 320 : 304; const LMIN = 232; const CH = 480;
    const want = ui.side || Math.max(360, Math.min(Math.round(W * 0.42), W - LMAX - CH));
    const s = Math.max(320, Math.min(want, W - LMIN - CH, Math.round((W - LMIN) * 0.75)));
    const list = Math.max(LMIN, Math.min(LMAX, W - s - CH));
    app.style.gridTemplateColumns = list + 'px minmax(0,1fr) ' + s + 'px';
    const p = app.querySelector('[data-pull]'); if (p) { p.style.right = s + 'px'; p.setAttribute('aria-valuenow', Math.round(s / (W - list) * 100)); }
  }
  function render(focusSel) {
    const a = document.activeElement; const inRoot = a && root.contains(a);
    const fk = focusSel ? { sel: focusSel } : !inRoot ? null : a.id ? { id: a.id, s: a.selectionStart, e: a.selectionEnd } : selOf(a) ? { sel: selOf(a) } : { lost: true };
    root.querySelectorAll('[data-log],[data-scroll]').forEach((el) => { if (!el.getClientRects().length) return; const k = el.dataset.log ? 'l' + el.dataset.log : 's' + el.dataset.scroll; keep[k] = el.scrollTop; if (el.dataset.log && el.scrollHeight - el.scrollTop - el.clientHeight < 24) ui.bottom[el.dataset.log] = true; });
    const it = T[ui.sel]; const c = ui.big ? C[ui.big.card] : null; const whole = c && ui.big.size === 'whole';
    root.innerHTML = barPart() + (whole ? '<section class="d-app" data-size="whole">' + wholePart(c) + '</section>'
      : '<section class="d-app" data-view="' + ui.view + '"' + (c ? ' data-size="beside"' : '') + '><aside class="chat-page d-list" aria-label="Chat">' + listPart() + '</aside>' + chatPart(it) + (c ? sidePart(c) : '') + '</section>');
    layout();
    root.querySelectorAll('[data-log]').forEach((el) => { const id = el.dataset.log; if (ui.toDiv === id && el.querySelector('#d-div')) { el.scrollTop = el.querySelector('#d-div').offsetTop - el.offsetTop - 8; ui.toDiv = null; } else if (ui.bottom[id] || keep['l' + id] == null) el.scrollTop = el.scrollHeight; else el.scrollTop = keep['l' + id];
      if (ui.land === id) { ui.land = null; const c = el.querySelector('.d-card'); const t = c && c.previousElementSibling && c.previousElementSibling.classList.contains('d-says') ? c.previousElementSibling : c; if (t && t.getBoundingClientRect().top < el.getBoundingClientRect().top) el.scrollTop = t.offsetTop - el.offsetTop - 16; } });
    root.querySelectorAll('[data-scroll]').forEach((el) => { const k = 's' + el.dataset.scroll; if (keep[k] != null) el.scrollTop = keep[k]; });
    ui.bottom = {};
    if (fk) {
      let el = fk.id ? document.getElementById(fk.id) : fk.sel ? fk.sel.split(' || ').map((q) => root.querySelector(q)).find(Boolean) || null : null;
      if (el && (el.disabled || !el.getClientRects().length)) el = null;
      if (!el) el = phone() ? document.getElementById('d-big-title') || document.getElementById('d-title') : root.querySelector('.d-box textarea') || document.getElementById('d-title');
      if (el) { el.focus({ preventScroll: true }); if (fk.s != null && el.setSelectionRange) { try { el.setSelectionRange(fk.s, fk.e); } catch (err) { /* not a text field */ } } }
    }
    oneFilled(); frame(); if (afterRender) afterRender();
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
    const cur = ui.big ? ui.big.card : id; const vis = (cid) => Array.from(root.querySelectorAll('[data-thing="' + cid + '"]')).filter((el) => el.getClientRects().length).pop();
    const from = vis(cur); const a = from ? from.getBoundingClientRect() : null;
    if (size === 'beside' && !fits()) size = 'whole';
    ui.big = size ? { card: id, size } : null; ui.wholeChat = false; if (!size) ui.about[C[id].chat] = [];
    if (C[id].chat !== ui.sel && size) { ui.sel = C[id].chat; }
    render(focusSel);
    const to = vis(id); if (!to) return;
    if (!size) to.scrollIntoView({ block: 'nearest' });
    if (!a || calm() || !to.animate) return;
    const b = to.getBoundingClientRect(); if (!b.width || !a.width) return;
    const ms = parseFloat(getComputedStyle(root).getPropertyValue('--dur-slow')) || 240; const ease = getComputedStyle(root).getPropertyValue('--ease-move').trim() || 'ease';
    to.animate([{ transformOrigin: '0 0', transform: 'translate(' + (a.left - b.left) + 'px,' + (a.top - b.top) + 'px) scale(' + (a.width / b.width) + ')', opacity: 0.4 }, { transformOrigin: '0 0', transform: 'none', opacity: 1 }], { duration: ms, easing: ease });
  }
  function stepDown() { // Esc: one size down, and the focus goes back to where it came from
    if (!ui.big) return false; const id = ui.big.card;
    if (ui.big.size === 'whole' && fits()) setBig(id, 'beside', '[data-act="size"][data-arg="whole"]'); else setBig(id, '', '[data-act="big"][data-id="' + id + '"]');
    return true;
  }
  function go(id, still) {
    if (!T[id]) return;
    ui.sel = id; ui.view = 'chat'; ui.big = null; ui.strip = null; ui.menu = false; ui.bottom[id] = true; ui.land = id; if (T[id].div) ui.toDiv = id;
    if (!still) { try { history.pushState(null, '', location.pathname + location.search + '#' + id); } catch (err) { /* a file opened from disk */ } }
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
      case 'big': setBig(id, 'beside', '#d-big-title || [data-act="size"][data-arg="whole"]'); break;
      case 'size': if (arg) setBig(id, arg, arg === 'whole' ? '#d-big-title' : '[data-act="size"][data-arg="whole"]'); else setBig(id, '', '[data-act="big"][data-id="' + id + '"]'); break;
      case 'part': togglePart(C[id], arg); break;
      case 'unabout': ui.about[id] = (ui.about[id] || []).filter((n) => n !== arg); render('#box-' + id); break;
      case 'wholechat': ui.wholeChat = !ui.wholeChat; ui.bottom[ui.sel] = true; render(); break;
      case 'fold': ui.fold[id] = !(ui.fold[id] === true); render(); break;
      case 'menu': ui.menu = !ui.menu; render(); break;
      case 'opencard': ui.openCard[C[id].chat] = id; render('[data-card="' + id + '"] .btn'); break;
      default: if (ACT[b.dataset.act]) ACT[b.dataset.act](id, arg, b);
    }
  });
  root.addEventListener('input', (ev) => {
    const t = ev.target; if (!t.dataset.text) return; ui.text[t.dataset.text] = t.value;
    const has = !!t.value.trim(); const b = root.querySelector('[data-send="' + t.dataset.text + '"]');
    if (b) { b.classList.toggle('primary', has); b.classList.toggle('outline', !has); }
    oneFilled();
  });
  root.addEventListener('keydown', (ev) => {
    const t = ev.target;
    if (ev.key === 'Escape') { if (ui.menu) { ui.menu = false; ev.preventDefault(); return render('[data-act="menu"]'); } if (stepDown()) ev.preventDefault(); return; }
    if (t.dataset && t.dataset.pull != null && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(ev.key)) { ev.preventDefault(); const s = root.querySelector('.d-side').getBoundingClientRect().width; ui.side = ev.key === 'Home' ? 9999 : ev.key === 'End' ? 320 : s + (ev.key === 'ArrowLeft' ? 32 : -32); return layout(); }
    if (t.closest && t.closest('.d-spot') && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); return t.closest('.d-spot').dispatchEvent(new MouseEvent('click', { bubbles: true })); }
    if (t.dataset && t.dataset.text && ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); send(t.dataset.text); }
  });
  root.addEventListener('submit', (ev) => { ev.preventDefault(); const f = ev.target.closest('[data-form]'); if (f) send(f.dataset.form); });
  /* the pull line between the chat and Beside */
  root.addEventListener('pointerdown', (ev) => {
    const p = ev.target.closest('[data-pull]'); if (!p) return; ev.preventDefault(); p.setPointerCapture(ev.pointerId); p.dataset.on = '';
    const app = root.querySelector('.d-app'); const right = app.getBoundingClientRect().right;
    const move = (e) => { ui.side = Math.round(right - e.clientX); layout(); };
    const up = () => { p.removeEventListener('pointermove', move); p.removeEventListener('pointerup', up); delete p.dataset.on; };
    p.addEventListener('pointermove', move); p.addEventListener('pointerup', up);
  });
  /* a long chat: older lines load above, and what you read stays where it is */
  root.addEventListener('scroll', (ev) => {
    const el = ev.target; if (el.dataset && el.dataset.win) return drawWin(el);
    if (!el.dataset || !el.dataset.log || el.scrollTop > 80) return; const it = T[el.dataset.log]; const n = ui.shown[it.id] || 60; if (n >= it.lines.length) return;
    const h = el.scrollHeight; const top = el.scrollTop; ui.shown[it.id] = n + 40; el.innerHTML = logHtml(it, ui.big && ui.big.size === 'whole' ? ui.big.card : null); el.scrollTop = top + (el.scrollHeight - h);
  }, true);
  document.addEventListener('click', (ev) => { const a = ev.target.closest('[data-d-go]'); if (a) { ev.preventDefault(); go(a.dataset.dGo); } const n = ev.target.closest('[data-d-new]'); if (n) newChat(); });
  function newChat() { const id = 'n' + ORDER.length; chat(id, 'chat', '', 'New chat'); go(id); }
  window.addEventListener('popstate', () => { const id = decodeURIComponent(location.hash.slice(1)); if (T[id]) go(id, true); });
  let wasN = null;
  window.addEventListener('resize', () => { frame(); rail(); const k = narrow() + ':' + phone() + ':' + fits(); if (k !== wasN) { wasN = k; if (ui.big && ui.big.size === 'beside' && !fits()) ui.big.size = 'whole'; render(); } else layout(); });
  const rail = () => { const sh = document.querySelector('.shell'); if (!sh) return; if (window.innerWidth < 1600 && !phone()) sh.dataset.side = 'rail'; else delete sh.dataset.side; };

  /* ================= a state by address, for pictures ================= */
  function preset(s) {
    frozen = true; const m = s.match(/^([a-z]+)(?:-(beside|whole|done))?$/); const kind = m && KINDS.includes(m[1]) ? m[1] : null;
    if (kind) {
      ui.sel = kind; const c = newest(T[kind]);
      if (m[2] === 'beside' || m[2] === 'whole') ui.big = { card: c.id, size: m[2] === 'beside' && !phone() ? 'beside' : 'whole' };
      if (m[2] === 'done') { const k = K[c.kind]; if (k.demoDone) k.demoDone(c); else answer(c, fam(c) === 'look' ? 'done' : (c.opts.find((o) => o.sug) || c.opts[0]).id); }
    } else if (PRESET[s]) PRESET[s]();
    frozen = false;
  }
  const PRESET = {
    helper: () => { ui.sel = 'main'; }, batch: () => { ui.sel = 'main'; C.same.one = true; C.same.each = { 0: 'yes', 1: 'yes' }; }, set: () => { ui.sel = 'main'; answer(C.set, 'use'); ui.strip = null; },
    long: () => { ui.sel = 'long'; }, two: () => { ui.sel = 'two'; }, timed: () => { ui.sel = 'timed'; },
    end: () => { ui.sel = 'main'; answer(C.same, 'yes'); K.set.demoDone(C.set); ACT.six('closed'); queue().forEach((id) => { ui.sel = id; openCards(T[id]).forEach((c) => { const k = K[c.kind]; if (k.demoDone) k.demoDone(c); else answer(c, fam(c) === 'look' ? 'done' : (c.opts.find((o) => o.sug) || c.opts[0]).id); }); }); },
    epic: () => { ui.sel = 'home'; }, space: () => { ui.sel = 'shop'; }, volume: () => { ui.sel = 'main'; if (narrow()) ui.view = 'list'; },
    point: () => { ui.sel = 'result'; ui.big = { card: 'result', size: phone() ? 'whole' : 'beside' }; ui.about.result = ['the night ferry', 'the hotel']; ui.text.result = 'Take the day ferry, and a hotel with breakfast'; },
    changed: () => { ui.sel = 'result'; send('result', 'Add a hotel near the port'); },
  };

  /* ================= start ================= */
  const pre = (c) => { const f = fam(c); c.st = 'done'; c.ans = 'pre'; if (c.kind === 'ideas') K.ideas.answer(c, 'keep3'); c.did = f === 'look' ? 'Done' : c.kind === 'ideas' ? 'You keep 3 of 12 ideas' : f === 'only' ? 'Left off' : c.kind === 'try' ? 'It works' : K[c.kind].did ? K[c.kind].did(c, c.opts[0]) : 'You chose ' + (c.opts.find((o) => o.sug) || c.opts[0]).name; };
  if (!MANY) KINDS.filter((k) => !SEVEN.includes(k)).forEach((k) => pre(C[k]));
  if (PAGE === 'cards') {
    const FAMLINE = { decide: 'The answers are the card. Answered, it folds to what you chose, with Change.', look: 'The thing itself. Done and Later are quiet on it; writing goes on.', only: 'A real act, on its own surface. Words never press it, and one plain step follows the button.', needs: 'No review card: the helper talks with ways on, or a short list you tick.' };
    const LINE = { question: 'Two to four answers; the suggested one is marked.', choice: 'Each picture is an answer.', ideas: 'The helper suggests three. Bigger, you sort all twelve.', beforeafter: 'Two small pictures and the one change in words. Bigger, a slider.', words: 'Old and new words, two at first. Bigger, every change.',
      result: 'Finished work: a small picture, what you got, what is left.', tests: 'Checks are one line in a result. Only a failed one gets a line of its own.', pictures: 'Three at first. Bigger, one large, and you point at a spot.', document: 'The title and the first lines. Bigger, the page to read.', numbers: 'One small chart and the number that matters. Bigger, the whole table.',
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
  T.main.lines.unshift({ k: 'h', text: 'Good morning, Anna. ' + count() + ' wait for you, ' + (queue().filter((id) => holds(T[id])).length + 1) + ' of them hold up work.' + (MANY ? ' The rest is finished and needs only a look.' : '') });
  if (phone()) ui.view = 'list';
  rail();
  if (S) { preset(S); if (S !== 'volume') ui.view = 'chat'; }
  const h0 = decodeURIComponent(location.hash.slice(1)); if (T[h0]) { ui.sel = h0; ui.view = 'chat'; }
  if (T[ui.sel].div) ui.toDiv = ui.sel;
  ui.land = ui.sel;
  wasN = narrow() + ':' + phone() + ':' + fits();
  render();
  if (ui.big && ui.big.size === 'beside' && !fits()) { ui.big.size = 'whole'; render(); }
  window.d7008h = { T, C, ui, count, queue, send };
})();
