/* ORCH-7008, round 2: three drafts of one solid chat. One data block, one pretend helper, ONE chat part (head, lines,
   question, box, panel at the right) used by all three. The drafts differ only in what leads to the next thing:
   E the list, F the page and its bar, G your helper (body data-draft e|f|g).
   Everything here is invented demo data and a simulation: no helper runs, nothing is saved. */
(function () {
  'use strict';
  const DRAFT = document.body.dataset.draft || 'e';
  const root = document.getElementById('d7008s');
  const ic = (n, s) => window.icon(n, s || 16);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const STEP_MS = 1000;   // one step of a change
  const READ_MS = 2500;   // until the helper read what you wrote while it works
  const LIVE_MS = 6000;   // one of the working helpers moves on
  const NEW_MS = 8000;    // after your first message another thing finishes
  const phone = () => window.matchMedia('(max-width:720px)').matches;
  const drawer = () => window.matchMedia(DRAFT === 'e' ? '(max-width:1263px)' : '(max-width:1099px)').matches; // the panel does not fit beside the chat: it is a sheet
  const calm = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ================= the demo data: 30 conversations ================= */
  const T = {}; const ALL = [];
  /* a thing with a chat: ticket, epic, space, or a chat without a ticket */
  function add(id, kind, key, title, parent, state, o) {
    const it = Object.assign({ id, kind, key, title, parent, state, results: [], chat: [], tasks: [], files: [], hist: [] }, o);
    if (!it.chat.length) {
      it.chat.push({ k: 'me', text: it.ask, t: it.t || 'Tue 09:10' });
      if (it.res) {
        it.results.push(Object.assign({ n: 1, asked: it.ask }, it.res));
        it.chat.push({ k: 'work', state: 'done', took: it.took || '5 min', steps: it.did || it.tasks });
        if (it.say) it.chat.push({ k: 'h', text: it.say });
        it.chat.push({ k: 'res', n: 1 });
      }
      if (state === 'ask') { if (!it.res) it.chat.push({ k: 'work', state: 'done', took: it.took || '3 min', steps: it.did || it.tasks.slice(0, 2) }); it.chat.push({ k: 'h', text: it.sayQ }); }
      if (state === 'work') it.chat.push({ k: 'work', state: 'run', bg: true, steps: it.live, at: it.at || 0 });
      if (state === 'problem') { it.chat.push({ k: 'work', state: 'stopped', steps: it.did, at: it.did.length - 1 }); it.chat.push({ k: 'h', text: it.sayQ }); }
      if (state === 'quiet' && !it.res && it.say) it.chat.push({ k: 'h', text: it.say });
      if (state === 'done') it.chat.push({ k: 'note', text: 'Done · ' + (it.doneWhen || 'last week') });
    }
    if (!it.results.length && it.res) it.results.push(Object.assign({ n: 1, asked: it.ask }, it.res));
    if (!it.hist.length) {
      it.hist.push([it.t || 'Tue 09:10', 'You asked for it']);
      if (it.results.length) it.hist.push([it.t2 || 'Tue 09:15', 'The helper finished Result 1']);
      if (state === 'ask') it.hist.push([it.t2 || 'today 08:40', 'The helper stopped with a question']);
      if (state === 'work') it.hist.push([it.t2 || 'today 10:02', 'The helper started']);
      if (state === 'problem') it.hist.push([it.t2 || 'today 09:31', 'The helper stopped: ' + it.why]);
      if (state === 'done') it.hist.push([it.doneWhen || 'last week', 'You said it is done']);
    }
    T[id] = it; ALL.push(id); return it;
  }
  const text1 = (head, text) => [{ id: 'a', type: 'text', head, text }];

  /* --- the trip ticket, by hand --- */
  const tripParts = () => [
    { id: 'pic', type: 'pic', url: 'Trip page', cap: 'Naples to Palermo · 5 May · for 2' },
    { id: 'night', type: 'row', name: 'Night ferry', say: '20:15 to 06:30 · cabin for 2', price: '€148', badge: 'Pick' },
    { id: 'day', type: 'row', name: 'Day ferry', say: '09:00 to 19:10 · two seats', price: '€104' },
    { id: 'flight', type: 'row', name: 'Flight', say: '1 h 05 · one bag each', price: '€166' },
    { id: 'pick', type: 'text', head: 'Pick', text: 'Night ferry with a cabin. You sleep on board and save one hotel night.' },
  ];
  const hotelPart = (rows) => ({ id: 'hotel', type: 'rows', head: 'Hotel near the port', fresh: true, rows });
  add('trip', 'ticket', 'PIL-21', 'Trip page: Naples to Palermo', null, 'look', {
    why: 'Two ferries and a flight, with prices and a pick.', t: 'yesterday 17:20',
    ans: 'The page has two ferries and a flight for 5 May, all with prices for two. My pick is the night ferry.',
    results: [{ n: 1, title: 'Trip page', say: 'Two ferries and a flight, with prices for 2 and a pick.',
      asked: 'Find a ferry or a flight from Naples to Palermo on 5 May, for two. Make a page with prices and your pick.',
      got: ['Two ferries and one flight', 'Prices for two people', 'One pick, with the reason'], parts: tripParts() }],
    chat: [
      { k: 'me', text: 'Find a ferry or a flight from Naples to Palermo on 5 May, for two. Make a page with prices and your pick.', t: 'yesterday 17:20' },
      { k: 'work', state: 'done', took: '6 min', steps: ['Read the ferry times', 'Read the flight times', 'Compared the prices for two', 'Chose one', 'Made the page'] },
      { k: 'h', text: 'The trip page is ready: two ferries and a flight, prices for two, and my pick. Want a hotel with it, or another day?' },
      { k: 'res', n: 1 },
    ],
    tasks: ['Find the ferries', 'Find the flights', 'Compare the prices for two', 'Make the page with a pick'],
    files: [['Trip page', 'Page'], ['Prices, 5 May', 'Table']],
    hist: [['yesterday 17:20', 'You asked for it'], ['yesterday 17:26', 'The helper finished Result 1']],
    script: [
      [/night ferry.*cheap|cheap.*night ferry/i, { mode: 'ask', text: 'No. The night ferry is €148 for two, the day ferry €104. But on the night ferry you sleep on board, so one hotel night of about €90 falls away.' }],
      [/hotel.*cheap|cheap.*hotel/i, { mode: 'ask', text: 'Probably. Near the port the cheapest is Casa Cala at €82. A little further away there are rooms from about €70.', offer: { label: 'Look for a cheaper one', act: 'cheaper' } }],
      [/^(please |and |also )?(add|find|look for|put|include|book)\b.*hotel/i, { mode: 'change', act: 'hotel' }],
    ],
    acts: {
      hotel: { steps: ['Reads the trip page', 'Looks for hotels near the port of Palermo', 'Compares two for the night of 6 May', 'Adds them to the page'],
        title: 'Trip page with a hotel', say: 'Now with a hotel near the port for the night of 6 May.', done: 'Added a hotel near the port: Albergo Molo, 6 minutes on foot, €96 for the night of 6 May.',
        got: ['Two hotels near the port', 'Both free on 6 May', 'The rest of the page as before'],
        parts: () => [hotelPart([['Albergo Molo', '6 minutes on foot · breakfast', '€96', 'Pick'], ['Casa Cala', '9 minutes on foot', '€82', '']])].concat(tripParts()) },
      cheaper: { steps: ['Reads the hotels on the page', 'Looks a little further from the port', 'Checks the night of 6 May', 'Changes the page'],
        title: 'Trip page with a cheaper hotel', say: 'The hotel is now Pensione Vela, €68, 14 minutes on foot.', done: 'Found a cheaper one: Pensione Vela, 14 minutes on foot, €68 for the night of 6 May.',
        got: ['A hotel under €70', 'Free on 6 May', 'The rest of the page as before'],
        parts: () => [hotelPart([['Pensione Vela', '14 minutes on foot', '€68', 'Pick'], ['Casa Cala', '9 minutes on foot', '€82', '']])].concat(tripParts()) },
    },
  });

  /* --- the epic New Home page, by hand: six tickets, one of them asks --- */
  add('e40', 'epic', 'PIL-40', 'New Home page', null, 'quiet', {
    lead: true, why: 'Two parts are finished. One question is open.', t: 'Mon 09:00',
    ans: 'The words and the two layouts are finished, the pictures are being taken. Build the layout waits for your answer, and two tickets wait for it.',
    route: [[/word|text|line|short/i, 'p41'], [/picture|photo/i, 'p42'], [/draw|layout/i, 'p43']],
    results: [{ n: 1, title: 'Where the new Home page stands', say: 'Two parts are finished. One question is open.',
      asked: 'Make a new Home page: fewer words, what waits for me on top.', got: ['Words for the page', 'Two layouts as pictures'],
      parts: [{ id: 'a', type: 'text', head: 'Finished', text: 'The words (three short lines) and two layouts, both as pictures.' },
        { id: 'b', type: 'text', head: 'Open', text: 'Which layout to build. Phone version and moving the old pages wait for that.' }] }],
    chat: [
      { k: 'me', text: 'Make a new Home page: fewer words, what waits for me on top.', t: 'Mon 09:00' },
      { k: 'h', text: 'I split it into six tickets. Each has its own helper; I keep them together and tell you where it stands.' },
      { k: 'res', n: 1 },
      { k: 'h', text: 'The words and the two layouts are finished. Build the layout cannot start before you choose one. {pics}' },
    ],
    files: [['Layout A', 'Picture'], ['Layout B', 'Picture'], ['Words for the page', 'Text']],
    hist: [['Mon 09:00', 'You asked for it'], ['Mon 09:04', 'The lead made six tickets'], ['today 09:58', 'Build the layout stopped with a question']],
  });
  add('p41', 'ticket', 'PIL-41', 'Words for the page', 'e40', 'done', { ask: 'Write the words for the new Home page. Three short lines.', doneWhen: 'Tue', say: 'Three short lines, ready to use.',
    res: { title: 'Words for the page', say: 'Three short lines.', parts: text1('The words', 'What waits for you. What your helpers do now. What got done this week.') }, tasks: ['Read the page as it is', 'Write three lines', 'Cut every word that is not needed'] });
  add('p42', 'ticket', 'PIL-42', 'Pictures of the page today', 'e40', 'work', { ask: 'Take pictures of the Home page as it is today, at three sizes.', t: 'today 09:40',
    live: ['Opens the page as it is today', 'Takes the picture at desk size', 'Takes the picture at phone size', 'Puts the three side by side'], at: 2, tasks: ['Desk size', 'Wide screen', 'Phone size', 'Side by side'] });
  add('p43', 'ticket', 'PIL-43', 'Two layouts drawn', 'e40', 'done', { ask: 'Draw two layouts for the new Home page.', doneWhen: 'yesterday', say: 'Two layouts, both as pictures: three columns, and one list.',
    res: { title: 'Two layouts', say: 'Layout A has three columns, Layout B is one list.', parts: text1('The two', 'Layout A: three columns, what waits on the left. Layout B: one list, what waits on top.') }, tasks: ['Draw three columns', 'Draw one list', 'Make both pictures'] });
  add('p44', 'ticket', 'PIL-44', 'Build the layout', 'e40', 'ask', { ask: 'Build the new Home page from the layout I choose.', t: 'today 09:50', t2: 'today 09:58', holds: 'Holds up 2 tickets.',
    sayQ: 'Everything is ready to build. Which layout do we build? {pics} I suggest Layout A: what waits for you stays in view on a wide screen.',
    ans: 'Layout A shows three columns side by side, so what waits for you stays in view. Layout B is one list: calmer, but you scroll more.',
    did: ['Read the words', 'Looked at both layouts'], tasks: ['Read the words and the layouts', 'Build the layout you choose', 'Put in the words and pictures', 'Check it on a phone'],
    q: { text: 'Which layout do we build?', pics: true, advice: 'I would take Layout A: what waits for you stays in view on a wide screen. Layout B is calmer, but you scroll more.', opts: [
      { id: 'a', name: 'Layout A', rx: /three columns|columns/i, say: 'Three columns', img: '../assets/layout-a.png', sug: true, then: 'work', reply: 'Layout A it is. I build the three columns now.', steps: ['Sets up the page', 'Builds the three columns', 'Puts in the words and pictures', 'Checks it on a phone'] },
      { id: 'b', name: 'Layout B', rx: /one list|the list/i, say: 'One list', img: '../assets/layout-b.png', then: 'work', reply: 'Layout B it is. I build the one list now.', steps: ['Sets up the page', 'Builds the one list', 'Puts in the words and pictures', 'Checks it on a phone'] }] } });
  add('p45', 'ticket', 'PIL-45', 'Phone version', 'e40', 'quiet', { ask: 'Make the new Home page work on a phone.', quietWhy: 'waits for Build the layout', say: 'I start as soon as Build the layout is finished.', tasks: ['One column', 'Big enough to tap', 'Check on two phones'] });
  add('p46', 'ticket', 'PIL-46', 'Move the old pages over', 'e40', 'quiet', { ask: 'Move what is on the old Home page to the new one.', quietWhy: 'waits for Build the layout', say: 'I start as soon as Build the layout is finished.', tasks: ['List what is on the old page', 'Move it over', 'Check nothing is lost'] });

  /* --- the space Shop move, by hand: a result plus live work --- */
  add('shop', 'space', 'Shop move', 'Shop move', null, 'look', {
    lead: true, why: 'Three movers compared, with a pick.', t: 'Mon 08:15',
    ans: 'Blitz Move is my pick: one day, they pack for you, CHF 2,100. Keys from the landlord is still working, and one letter waits for your yes.',
    route: [[/key|landlord/i, 'p52'], [/address|customer|letter/i, 'p53'], [/sign|door/i, 'p54'], [/internet/i, 'p55']],
    results: [{ n: 1, title: 'Three movers compared', say: 'Three quotes for the move day, and a pick.',
      asked: 'We move the shop on 28 February. Plan it: movers, keys, internet, and tell the customers.', got: ['Three quotes for 28 February', 'What each one does', 'One pick, with the reason'],
      parts: [
        { id: 'm1', type: 'row', name: 'Blitz Move', say: 'One day · they pack for you', price: 'CHF 2,100', badge: 'Pick' },
        { id: 'm2', type: 'row', name: 'Keller Transport', say: 'Two days · they pack for you', price: 'CHF 1,850' },
        { id: 'm3', type: 'row', name: 'Nord Cargo', say: 'One day · you pack', price: 'CHF 1,640' },
        { id: 'mp', type: 'text', head: 'Pick', text: 'Blitz Move. The shop is closed for one day only.' }] }],
    chat: [
      { k: 'me', text: 'We move the shop on 28 February. Plan it: movers, keys, internet, and tell the customers.', t: 'Mon 08:15' },
      { k: 'h', text: 'I made six tickets for it. I look after all of them and bring you what matters.' },
      { k: 'work', state: 'done', took: '14 min', steps: ['Asked three movers for a quote', 'Read the three quotes', 'Compared days and prices', 'Chose one'] },
      { k: 'h', text: 'The movers are compared: three quotes, and my pick is Blitz Move. The keys are still open: that helper is asking the landlord right now.' },
      { k: 'res', n: 1 },
      { k: 'kid', id: 'p52' },
    ],
    files: [['Three movers compared', 'Table'], ['Quote Blitz Move', 'Letter'], ['Quote Keller Transport', 'Letter'], ['Quote Nord Cargo', 'Letter']],
    hist: [['Mon 08:15', 'You asked for it'], ['Mon 08:19', 'The lead made six tickets'], ['today 08:15', 'The lead finished Result 1']],
  });
  add('p51', 'ticket', 'PIL-51', 'Compare movers', 'shop', 'done', { ask: 'Get three quotes for the move day and compare them.', doneWhen: 'today', say: 'Three quotes are in and compared. The lead has them.',
    res: { title: 'Three quotes', say: 'Blitz Move, Keller Transport and Nord Cargo.', parts: text1('In short', 'CHF 2,100, CHF 1,850 and CHF 1,640. Only Nord Cargo does not pack for you.') }, tasks: ['Ask three movers', 'Read the quotes', 'Compare them'] });
  add('p52', 'ticket', 'PIL-52', 'Keys from the landlord', 'shop', 'work', { ask: 'Find out when we get the keys for the new shop.', t: 'today 09:12',
    ans: 'The contract says the keys are handed over "at the latest on 25 February". I am asking the landlord for the exact day.',
    live: ['Reads the rental contract', 'Finds the hand-over date', 'Writes to the landlord', 'Asks the landlord when the keys are ready', 'Puts the date in the plan'], at: 3,
    screen: ['Rental contract, page 4', 'Rental contract, page 7', 'Letter to the landlord', 'Letter to the landlord', 'Plan for the move'],
    tasks: ['Read the contract', 'Ask the landlord', 'Put the date in the plan'] });
  add('p53', 'ticket', 'PIL-53', 'Tell customers the new address', 'shop', 'ask', { ask: 'Write a short letter with the new address and send it to our customers.', t: 'yesterday 16:00', t2: 'today 08:40',
    sayQ: 'The letter is written: five lines with the new address and the first day. It would go to all 412 customers by mail. Sending cannot be taken back, so I wait for your yes.',
    ans: 'The letter has five lines: the new address, the first day there (2 March), and that the phone number stays.',
    did: ['Wrote the letter', 'Made the list of 412 customers'], tasks: ['Write the letter', 'Make the list of customers', 'Send it'],
    res: { title: 'Letter: we are moving', say: 'Five lines, ready to send.', parts: text1('The letter', 'From 2 March you find us at Seestrasse 14. Same team, same phone number, more room. Our last day at the old shop is 27 February. We look forward to seeing you.') },
    q: { text: 'Send the letter to all 412 customers?', real: true, what: 'Send the letter to ', scope: { who: 'all 412 customers', short: '412 customers' },
      advice: 'I would send it: the letter is short and the move is in eight weeks. Nothing goes out before you press the button.', opts: [
      { id: 'send', name: 'Send to 412 customers', then: 'done', fixed: true, said: 'Sent to 412 customers', reply: 'Two addresses came back as wrong; I put them in the list.' },
      { id: 'no', name: 'Not yet', then: 'quiet', quiet: 'the letter waits for your yes', said: 'You said: not yet', reply: 'Nothing is sent. The letter waits here until you say so.' }] } });
  add('p54', 'ticket', 'PIL-54', 'New sign for the door', 'shop', 'work', { ask: 'Make a sign for the new door with our name and the opening hours.', t: 'today 09:55',
    live: ['Measures the door from your photo', 'Draws the sign at door size', 'Tries two colours', 'Makes the file for the printer'], at: 1, tasks: ['Measure the door', 'Draw the sign', 'Make the print file'] });
  add('p55', 'ticket', 'PIL-55', 'Internet at the new shop', 'shop', 'problem', { ask: 'Order internet for the new shop, ready on 1 March.', t: 'today 09:20', t2: 'today 09:31', why: 'the provider’s page did not open',
    sayQ: 'I could not go on: the provider’s page did not open, three times in ten minutes. Nothing is ordered yet.',
    ans: 'Nothing is ordered. I had chosen the plan with 500 Mbit for CHF 59 a month and was about to fill in the address.',
    did: ['Compared three plans', 'Chose one', 'Opened the order page'], tasks: ['Compare the plans', 'Order for 1 March', 'Put the date in the plan'],
    q: { text: 'The provider’s page did not open. Try again?', problem: true, advice: 'I would try again: pages like this are often back after a few minutes. Nothing is ordered yet.', opts: [
      { id: 'again', name: 'Try again', then: 'work', said: 'Trying again', reply: 'Trying again: I open the provider’s page once more.', steps: ['Opens the provider’s page', 'Fills in the new address', 'Orders for 1 March'] },
      { id: 'leave', name: 'Leave it for now', then: 'quiet', quiet: 'stopped by you', said: 'You said: leave it for now', reply: 'I leave it. Write here when I should try again.' }] } });
  add('p57', 'ticket', 'PIL-57', 'Pack list for the stock room', 'shop', 'done', { ask: 'Make a pack list for the stock room from my photos.', doneWhen: 'Mon', say: 'The pack list is ready: 38 boxes, by shelf.',
    res: { title: 'Pack list', say: '38 boxes, by shelf.', parts: text1('The list', 'Shelf A: 9 boxes. Shelf B: 12 boxes. Shelf C: 11 boxes. Loose things: 6 boxes.') }, tasks: ['Count the shelves', 'Write the list'] });

  /* --- the space Spring sale, with the epic Spring newsletter --- */
  add('sale', 'space', 'Spring sale', 'Spring sale', null, 'quiet', { lead: true, ask: 'Plan the spring sale, 14 to 16 March: newsletter, poster, price tags, opening hours.', t: 'last Fri 11:00',
    say: 'I made one epic and three tickets for it. I look after all of them and bring you what matters.',
    ans: 'The opening hours are done. Poster, price tags and photos are being worked on. The newsletter text is ready to look at, and the send list has a question.',
    route: [[/poster/i, 'p75'], [/price|tag/i, 'p74'], [/hour/i, 'p76'], [/newsletter|mail/i, 'e70']] });
  add('e70', 'epic', 'PIL-70', 'Spring newsletter', 'sale', 'quiet', { lead: true, ask: 'One newsletter for the spring sale, sent on 10 March.', t: 'Mon 10:00',
    say: 'Three tickets: the text, the photos and the send list.', ans: 'The text is ready for you to look at. The photos are being cut. The send list has one question for you.',
    route: [[/text|word/i, 'p71'], [/photo|picture/i, 'p72'], [/list|people/i, 'p73']] });
  add('p71', 'ticket', 'PIL-71', 'Newsletter text', 'e70', 'look', { ask: 'Write the newsletter for the spring sale. Short, friendly, one button.', t: 'yesterday 15:00', t2: 'today 08:05',
    why: 'The text is ready: 180 words and one button.', say: 'The text is ready: 180 words, one button, "See what is on sale".', took: '8 min',
    ans: 'It has a greeting, three things on sale with prices, the three days, and one button.',
    res: { title: 'Newsletter text', say: '180 words and one button.', got: ['Short and friendly', 'One button'], parts: text1('How it starts', 'Spring is here, and so is our sale. From 14 to 16 March everything for the garden is 20% off.') }, tasks: ['Read last year’s newsletter', 'Write the text', 'Cut it to 180 words'] });
  add('p72', 'ticket', 'PIL-72', 'Photos for the newsletter', 'e70', 'work', { ask: 'Pick six photos from the last shoot for the newsletter.', t: 'today 10:05',
    live: ['Picks six photos from the shoot', 'Cuts the photos to the same size', 'Makes them lighter', 'Puts them in the newsletter'], at: 1, tasks: ['Pick six', 'Same size', 'Into the newsletter'] });
  add('p73', 'ticket', 'PIL-73', 'Send list', 'e70', 'ask', { ask: 'Make the list of people who get the spring newsletter.', t: 'yesterday 15:10', t2: 'today 08:20', holds: 'Holds up the sending on 10 March.',
    sayQ: 'The list has 1,204 people. 38 of them never opened one of our mails in two years. I suggest leaving them out: fewer mails land as unwanted.',
    ans: '38 of the 1,204 people never opened a mail from us in two years. Leaving them out changes nothing for the others.',
    did: ['Read the customer list', 'Counted who opens our mails'], tasks: ['Read the customer list', 'Take out who does not want mail', 'Make the send list'],
    q: { text: 'Keep the 38 people who never opened a mail?', advice: 'I would leave them out: fewer mails land as unwanted, and nothing changes for the others.', opts: [
      { id: 'out', name: 'Leave them out', rx: /leave.*out|without them|take.*out|drop them/i, sug: true, then: 'work', reply: 'I leave them out and finish the list.', steps: ['Takes the 38 out', 'Checks the list once more', 'Saves the send list'] },
      { id: 'keep', name: 'Keep them', rx: /keep (them|all)|all of them|everyone/i, then: 'work', reply: 'I keep them and finish the list.', steps: ['Keeps all 1,204', 'Checks the list once more', 'Saves the send list'] }] } });
  add('p74', 'ticket', 'PIL-74', 'Price tags for the window', 'sale', 'work', { ask: 'Make price tags for the 24 things in the window, with the sale price.', t: 'today 09:48',
    live: ['Reads the price list', 'Sets the sale prices on the tags', 'Makes one page to print'], at: 1, tasks: ['Read the price list', 'Set the sale prices', 'One page to print'],
    fin: { title: 'Price tags', say: '24 tags on one page, ready to print.', why: '24 price tags on one page, ready to print.', done: 'The price tags are ready: 24 tags on one page, old price crossed out, sale price large.', got: ['24 tags', 'Old and sale price', 'One page to print'],
      parts: text1('The page', '24 tags, six in a row. The old price is crossed out, the sale price is large.') } });
  add('p75', 'ticket', 'PIL-75', 'Sale poster', 'sale', 'work', { ask: 'Make a poster for the window: Spring sale, 14 to 16 March.', t: 'today 09:30',
    live: ['Reads last year’s poster', 'Tries a bigger headline', 'Checks it from three metres away', 'Makes the print file'], at: 1, tasks: ['Read last year’s poster', 'Draw the new one', 'Make the print file'] });
  add('p76', 'ticket', 'PIL-76', 'Opening hours on the sale days', 'sale', 'done', { ask: 'Set longer opening hours for the three sale days, on the website too.', doneWhen: 'Tue', say: 'Done: 9 to 20 on all three days, on the door sign text and on the website.',
    res: { title: 'Opening hours', say: '9 to 20 on 14, 15 and 16 March.', parts: text1('Changed', 'The website and the text for the door sign now say 9 to 20 on the three sale days.') }, tasks: ['Change the website', 'Write the text for the door'] });

  /* --- loose tickets --- */
  add('p12', 'ticket', 'PIL-12', 'New business cards', null, 'done', {
    why: '250 cards ordered. They arrive on 9 Jan.', ans: 'The 250 cards are ordered and arrive on 9 Jan. They look like the old ones, matte.',
    results: [{ n: 1, title: 'Order: 250 business cards', say: '250 cards ordered. They arrive on 9 Jan.', asked: 'Order 250 business cards like the old ones.', got: ['250 cards, matte', 'Same look as the old ones', 'Arrive on 9 Jan'],
      parts: text1('Ordered', '250 cards, matte, same look as the old ones. CHF 64 with delivery. They arrive on 9 Jan.') }],
    chat: [
      { k: 'me', text: 'Order 250 business cards like the old ones.', t: 'Mon 14:05' },
      { k: 'work', state: 'done', took: '3 min', steps: ['Found the old order', 'Checked the look', 'Showed you the price'] },
      { k: 'h', text: 'Same cards as last time: 250, matte, CHF 64 with delivery. Ordering costs money, so I wait for your yes.' },
      { k: 'picked', text: 'You ordered 250 cards for CHF 64', fixed: true },
      { k: 'h', text: 'Ordered. They arrive on 9 Jan.' },
      { k: 'res', n: 1 },
      { k: 'note', text: 'Done · yesterday' },
    ],
    tasks: ['Find the old order', 'Show the price', 'Order after your yes'], files: [['Order: 250 business cards', 'Receipt']], doneWhen: 'yesterday',
    hist: [['Mon 14:05', 'You asked for it'], ['Mon 14:08', 'The helper stopped with a question'], ['Mon 15:30', 'You ordered 250 cards for CHF 64'], ['yesterday', 'You said it is done']],
  });
  add('p30', 'ticket', 'PIL-30', 'Phone bill: find a cheaper plan', null, 'ask', { ask: 'My phone bill is CHF 49 a month. Find a cheaper plan.', t: 'yesterday 18:30', t2: 'today 07:50', holds: 'Your plan renews on 15 Jan.',
    sayQ: 'I found four plans between CHF 19 and CHF 39. Which one fits depends on one thing I cannot see.',
    ans: 'There are four plans between CHF 19 and CHF 39 a month. The cheapest has 5 GB of data.',
    did: ['Read your bill', 'Found four cheaper plans'], tasks: ['Read the bill', 'Find cheaper plans', 'Pick one with you'],
    q: { text: 'How much data do you use in a month?', advice: 'I cannot see that from here. If you are not sure, choose “I do not know” and I read it from your last three bills.',
      whyAsk: 'The cheapest plan has 5 GB. If you use more than that it gets expensive again, so your answer decides which plan fits.', opts: [
      { id: 'a', name: 'Under 5 GB', rx: /under 5|less than 5|\b[0-4] ?gb|very little|almost none/i, then: 'work', reply: 'Then the plan for CHF 19 is enough. I write down how to switch.', steps: ['Takes the plan for CHF 19', 'Checks how to keep your number', 'Writes down how to switch'] },
      { id: 'b', name: '5 to 20 GB', rx: /\b([5-9]|1\d|20) ?gb/i, then: 'work', reply: 'Then the plan for CHF 29 fits. I write down how to switch.', steps: ['Takes the plan for CHF 29', 'Checks how to keep your number', 'Writes down how to switch'] },
      { id: 'c', name: 'More than 20 GB', rx: /\bmore\b|\b(2[1-9]|[3-9]\d|\d{3,}) ?gb|unlimited|a lot/i, then: 'work', reply: 'Then the plan without a limit for CHF 39. I write down how to switch.', steps: ['Takes the plan for CHF 39', 'Checks how to keep your number', 'Writes down how to switch'] },
      { id: 'd', name: 'I do not know', rx: /do(n.?t| not) know|no idea|not sure/i, then: 'work', reply: 'No problem. I read it from your last three bills.', steps: ['Reads your last three bills', 'Adds up the data', 'Takes the plan that fits'] }] } });
  add('p33', 'ticket', 'PIL-33', 'Receipts 2026 for the tax form', null, 'work', { ask: 'Sort my 2026 receipts for the tax form.', t: 'today 08:30',
    live: ['Reads receipt 41 of 96', 'Sorts them by month', 'Adds up each kind', 'Writes the list for the tax form'], at: 0, tasks: ['Read all 96 receipts', 'Sort by month', 'Add up each kind', 'List for the tax form'] });
  add('p35', 'ticket', 'PIL-35', 'Birthday dinner for Mara', null, 'quiet', { ask: 'Book a table for eight for Mara’s birthday, Saturday evening, somewhere quiet.', t: 'Tue 12:00',
    why: 'Table for 8 booked: Saturday 19:30, Zum Hirschen.', say: 'Booked: a table for 8 on Saturday at 19:30 at Zum Hirschen, in the back room.', ans: 'Saturday 19:30 at Zum Hirschen, back room, eight people. They know it is a birthday.',
    res: { title: 'Table for Mara’s birthday', say: 'Saturday 19:30, Zum Hirschen, 8 people.', parts: text1('Booked', 'Zum Hirschen, back room, Saturday 19:30, eight people. Free to cancel until Friday noon.') }, tasks: ['Find three quiet places', 'Book the table'] });
  add('p36', 'ticket', 'PIL-36', 'Printer in the office', null, 'work', { ask: 'The office printer prints stripes. Find out why.', t: 'today 10:10',
    live: ['Reads the printer’s own report', 'Prints a test page', 'Waits for the printer to restart', 'Prints a second test page'], at: 2, tasks: ['Read the report', 'Test page', 'Say what to do'] });

  /* --- two chats without a ticket --- */
  add('c1', 'chat', '', 'A fair price for a used cargo bike', null, 'quiet', { chat: [
    { k: 'me', text: 'What is a fair price for a used cargo bike, three years old?', t: 'Tue 20:14' },
    { k: 'h', text: 'Between CHF 2,400 and CHF 3,200 for the common makes, if the battery is still good. Ask for the battery report before you pay.' }],
    ans: 'For a three-year-old one, CHF 2,400 to 3,200. The battery makes most of the difference.', hist: [['Tue 20:14', 'You asked']] });
  add('c2', 'chat', '', 'Ideas for the team day', null, 'quiet', { chat: [
    { k: 'me', text: 'Give me five ideas for a team day in June. Eight people, half a day, outside.', t: 'Mon 16:40' },
    { k: 'h', text: 'A boat trip on the lake with lunch. A hike to the Rigi hut. A cooking class outdoors. A bike tour along the river. A game of boules and a barbecue.' }],
    ans: 'My favourite of the five is the boat trip: nobody has to be fit, and it works in light rain.', hist: [['Mon 16:40', 'You asked']] });

  /* what the list looks like at rest: who waits first, and why */
  const RANK = { ask: 0, look: 1, work: 2, problem: 3, quiet: 4, done: 4 };
  const FIRST = ['p44', 'p53', 'p73', 'p30', 'trip', 'shop', 'p71'];

  /* ================= the state of the page ================= */
  const ui = {
    sel: 'trip',        // the thing whose chat is open
    text: {},           // words in each box
    tab: {}, resn: {},  // panel: which tab, which result
    watch: {},          // the helper's screen is in the panel
    fold: {},           // a work line opened to its steps
    sheet: null,        // phone: 'panel' over the chat; F: 'all'
    view: 'chat',       // E on a phone: 'list' or 'chat'
    strip: null,        // the line after Done, Later or an answer: what happened, Undo, Next
    fresh: [],          // finished while you were somewhere else: waits under "1 new"
    quietOpen: false,   // the quiet rows of the list
    order: [], grp: {}, // the list as it was drawn last: frozen while you are here
    bottom: {},
    g: { log: [], at: null, write: null, handed: [] }, // the chat with your main helper (G's Home, E's first row), and in G the thing that is open (at)
    arm: null,          // a real act one step before it happens: "Send now" / "Not yet"
    handled: 0,         // how many you answered or finished here: from then on the count says "5 left"
    from: null,         // you came up from a ticket to its epic or space: "Back to <ticket>"
    jump: null,         // the list scrolls to a group once
  };
  let frozen = false;   // pictures of a state do not tick
  let firstSend = true;
  const kids = (it) => ALL.filter((id) => T[id].parent === it.id).map((id) => T[id]);
  const under = (it) => kids(it).reduce((a, k) => a.concat([k], under(k)), []);
  const run = (it) => it.chat.find((m) => m.k === 'work' && m.state === 'run');
  const latest = (it) => it.results[it.results.length - 1];
  const waits = (it) => !!it && (it.state === 'ask' || it.state === 'look');
  const count = (st) => ALL.filter((id) => (st === 'wait' ? waits(T[id]) : st === 'quiet' ? (T[id].state === 'quiet' || T[id].state === 'done') : T[id].state === st) && !ui.fresh.includes(id)).length;
  const now = () => { const d = new Date(); return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); };
  const kindIcon = (it) => ic(it.kind === 'ticket' ? 'ticket' : it.kind === 'epic' ? 'cards' : it.kind === 'space' ? 'space' : 'chat');
  const kindWord = (it) => ({ ticket: 'Ticket', epic: 'Epic', space: 'Space', chat: 'Chat' }[it.kind]);
  const helperOf = (it) => it.lead ? 'the lead' : 'the helper';
  const hist = (it, text) => it.hist.push(['today ' + now(), text]);
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
  /* the open question of this thing, or of a ticket inside it: one question, shown once, counted once */
  const optOf = (q) => q.picked === '*skip' ? SKIPPED : q.opts.find((x) => x.id === q.picked);
  const SKIPPED = { id: '*skip', name: 'to skip it', said: 'You skipped the question', then: 'quiet', quiet: 'you skipped the question', reply: 'Fine, I wait. The question is here when you want it.' };
  const grpOf = (it) => it.state === 'done' ? 'quiet' : it.state;
  const countWords = () => { const n = count('wait'); return !n ? 'Nothing waits' : ui.handled ? n + ' left' : plural(n, 'waits', 'wait') + ' for you'; };
  const endLine = () => 'That was all that waits. ' + (count('work') ? plural(count('work'), 'is', 'are') + ' working, I tell you when one is ready.' : 'Nobody is working right now.');
  const holdLine = () => { const n = ALL.filter((id) => T[id].state === 'ask').length; return n ? plural(n, 'holds', 'hold') + ' up work' : count('wait') ? plural(count('wait'), 'is', 'are') + ' ready to look at' : 'Nothing waits for you'; };
  const asker = (it) => (it.q && !it.q.picked && (it.state === 'ask' || it.state === 'problem')) ? it : under(it).find((k) => k.q && !k.q.picked && k.state === 'ask') || null; // a ticket's problem stays at the ticket

  /* the order of the list. It is made once and again only when you ask for it ("1 new"): nothing moves under your hands. */
  function sortList() {
    const rank = (id) => RANK[T[id].state] * 100 + (T[id].later ? 50 : 0) + (FIRST.indexOf(id) >= 0 ? FIRST.indexOf(id) : 20 + ALL.indexOf(id) / 10);
    ui.order = ALL.slice().sort((a, b) => rank(a) - rank(b));
    ALL.forEach((id) => { ui.grp[id] = T[id].state === 'done' ? 'quiet' : T[id].state; });
  }
  const queue = () => ui.order.filter((id) => waits(T[id]) && !ui.fresh.includes(id)).sort((a, b) => (T[a].later ? 1 : 0) - (T[b].later ? 1 : 0));
  function nextOf(id) {
    const q = queue(); if (!q.length) return null;
    const at = q.indexOf(id); const rest = at < 0 ? q : q.slice(at + 1).concat(q.slice(0, at));
    return rest.find((x) => x !== id && !T[x].later) || rest.find((x) => x !== id) || null;
  }
  function prevOf(id) { const q = queue(); const at = q.indexOf(id); if (!q.length) return null; return at < 0 ? q[q.length - 1] : q[(at - 1 + q.length) % q.length] === id ? null : q[(at - 1 + q.length) % q.length]; }

  /* the state in words: never only a colour */
  function stateOf(it) {
    const s = it.state;
    if (s === 'ask') return { st: 'you', strong: 'Your turn', rest: 'stopped until you answer' };
    if (s === 'look') return { st: 'look', strong: 'Your turn', rest: 'finished, have a look' };
    if (s === 'work') { const w = run(it); return { st: 'work', strong: 'Working', rest: w ? 'step ' + Math.min(w.at + 1, w.steps.length) + ' of ' + w.steps.length : '' }; }
    if (s === 'problem') return { st: 'bad', strong: 'Stopped', rest: it.why, colon: true };
    if (s === 'done') { const w = it.lead ? under(it).filter((k) => k.state === 'work').length : 0; return { st: 'done', strong: 'Done', rest: w ? w + ' still working' : '' }; }
    if (it.lead) {
      const u = under(it); const a = u.filter(waits).length; const w = u.filter((k) => k.state === 'work').length;
      if (asker(it)) return { st: 'you', strong: 'Your turn', rest: 'one ticket has a question' };
      if (a) return { st: 'look', strong: 'Your turn', rest: plural(a, 'ticket waits', 'tickets wait') + ' for you' };
      if (w) return { st: 'work', strong: 'Working', rest: plural(w, 'ticket', 'tickets') };
    }
    return { st: 'quiet', strong: 'Quiet', rest: it.quietWhy || '' };
  }
  const stateWords = (it) => { const s = stateOf(it); return s.strong + (s.rest ? (s.colon ? ': ' : ' · ') + s.rest : ''); };
  const mark = (st) => st === 'you' || st === 'look' ? '<span class="d-mark" data-st="' + st + '" aria-hidden="true"></span>' : st === 'work' ? '<span class="d-mark" data-st="work" aria-hidden="true"><span class="spinner"></span></span>'
    : '<span class="d-mark" data-st="' + st + '" aria-hidden="true">' + (st === 'bad' ? ic('triangle-alert', 14) : st === 'done' ? ic('check', 14) : '') + '</span>';
  /* why a row is in the list, in one line */
  function rowWhy(it) {
    if (it.q && it.q.picked) { const o = optOf(it.q); return (o.said || 'You chose ' + o.name) + (it.state === 'work' ? ' · working' : ''); }
    if (it.state === 'ask') return it.q.text + (it.holds ? ' ' + it.holds : '');
    if (it.state === 'look') return it.why || latest(it).say;
    if (it.state === 'work') { const w = run(it); return w ? w.steps[Math.min(w.at, w.steps.length - 1)] : 'Working'; }
    if (it.state === 'problem') return 'Stopped: ' + it.why;
    if (it.state === 'done') return 'Done';
    const s = stateOf(it); return s.st === 'quiet' ? (it.quietWhy ? 'Quiet · ' + it.quietWhy : (it.why || 'Quiet')) : stateWords(it);
  }

  /* a row of the list that changed since the list was put in order keeps its place and says so */
  const moved = (it) => ui.grp[it.id] != null && ui.grp[it.id] !== grpOf(it);
  const rowText = (it) => (moved(it) && !(it.q && it.q.picked) && it.state !== 'done' ? 'Now ' + stateOf(it).strong.toLowerCase() + ' · ' + rowWhy(it).replace(/^./, (c) => c.toLowerCase()) : rowWhy(it));

  /* ================= the pretend helper ================= */
  const THANKS = /^(thanks|thank you|thx|ok|okay|great|perfect|nice|super|good|cool|fine|👍)[\s.!,]*(thanks|thank you)?[\s.!]*$/i;
  const ASKS = /\?\s*$|^(is|are|was|were|do|does|did|can|could|would|will|what|why|how|which|when|where|who|show|tell)\b/i;
  const NEVER = /^(oh[, ]+|actually[, ]+|no[, ]+|wait[, ]+)*(never ?mind|forget it|cancel( it| that)?|stop( it| that| now)?|leave it)[\s.!]*$/i;
  const GOON = /^(ok[, ]+|yes[, ]+|please[, ]+)*(go on|continue|carry on|resume|keep going)[\s.!]*$/i;
  const NO = /^(no|nope|nah|not really|no thanks)[\s.!]*$/i;
  const SKIP = /^(please )?skip( this| the| that)?( question| one)?[\s.!]*$/i;
  const FILL = /^(h+m+|u+h+|e+h+|well|so|hi|hello|hey|yes|yep|maybe)[\s.!?,]*$/i;
  const ADVICE = /what would you|what do you (think|suggest)|you suggest|recommend|not sure|\bh+m+\b|which (one|should)|should i|your pick|you choose|up to you/i;
  const WHYNOT = /not (yet )?(finished|done|ready)|still (not|open|working)|how long|when (is|will)|what (holds|takes)|so long/i;
  /* a clear change: a verb that changes something, and what */
  const CLEAR = /^(please\s+|can you\s+|could you\s+|ok[, ]+|and\s+|also\s+|then\s+|now\s+)*(add|change|make|remove|look for|use|put|set|move|replace|write|find|book|cut|take out|delete|rename|shorten|try|swap|translate|turn|fix|update|include|drop|compare|check|draw)\s+(?!(it|that|this)[\s.!]*$)\S+/i;
  /* sending something out of the house is a real act: never on words */
  const OUT = /\b(send|mail|e-?mail|forward|post|publish|share)\b(?:\s+\w+){0,3}?\s+(?:to|with)\s+((?:the\s+|my\s+)?[\w-]+)/i;
  const clip = (t, n) => t.length > n ? t.slice(0, n - 1).trim() + '…' : t;
  const matchOpt = (q, low) => { const nth = ['first', 'second', 'third', 'fourth']; return q.opts.find((o, i) => low === o.name.toLowerCase() || low.includes(o.name.toLowerCase()) || (o.rx && o.rx.test(low)) || new RegExp('^(the )?' + nth[i] + '( one)?$').test(low)); };
  /* why is this not finished: the plain state of the thing */
  function whyNot(it) {
    const w = run(it); const a = asker(it);
    if (it.state === 'work' && w) return 'It is at step ' + Math.min(w.at + 1, w.steps.length) + ' of ' + w.steps.length + ': ' + low1(w.steps[Math.min(w.at, w.steps.length - 1)]) + '. I tell you when it is ready.';
    if (a) return (a !== it ? a.title + ' waits' : 'It waits') + ' for you: ' + a.q.text;
    if (it.state === 'look') return 'It is finished: Result ' + latest(it).n + ' is ready. It waits only for you to look. Press Done on the result when it is right.';
    if (it.state === 'done') return 'It is done.';
    if (it.lead) return stateWords(it) + '.';
    return it.quietWhy ? 'It is quiet: ' + it.quietWhy + '.' : 'Nothing is open here.';
  }
  /* how the helper takes your words. There is no switch: it says so in its first line. */
  function guess(it, text) {
    const t = text.trim(); const low = t.toLowerCase().replace(/[.!]/g, '').trim();
    const own = asker(it);
    if (own) { // an open question stays until it is answered, or skipped by name. Anything else is talk.
      const q = own.q; const hit = matchOpt(q, low);
      if (q.real) {
        const only = /\bonly\b.*\b(in|from)\s+([A-Z][\w-]+)/.exec(t);
        if (only) return { mode: 'scope', own, place: only[2] };
        if (/\b(everyone|everybody|all of them|all customers|all 412)\b/i.test(low) && q.scope.place) return { mode: 'scope', own, place: null };
        if ((hit && hit.fixed) || /^(ok[, ]+|yes[, ]+)*(yes|send|go|do it|ok do it)\b/i.test(low)) return { mode: 'real', own };
      }
      if (hit) return { mode: 'answer', own, opt: hit };
      if (SKIP.test(t)) return { mode: 'answer', own, opt: SKIPPED };
      const mine = own === it;
      if (NO.test(t)) return { mode: 'talk', own, text: 'Then nothing starts. ' + q.advice + ' To leave it, write “Skip this question”.' };
      if (ADVICE.test(t)) return { mode: 'talk', own, text: q.advice };
      if (mine && !THANKS.test(t)) return { mode: 'talk', own, text: ASKS.test(t) ? (/why|matter|what for/i.test(t) && q.whyAsk ? q.whyAsk : WHYNOT.test(t) ? whyNot(it) : own.ans) : 'I wait for your answer before I do anything. ' + q.advice };
    }
    if (THANKS.test(t)) return { mode: 'none' };
    if (NEVER.test(t)) return { mode: 'never' };
    if (GOON.test(t)) return { mode: 'goon' };
    /* words that go against an answer already given: ask, with the button */
    const prev = [it].concat(under(it)).find((k) => k.q && k.q.picked && k.q.picked !== '*skip' && !optOf(k.q).fixed && !k.q.problem);
    if (prev && prev.q.whyAsk && /\bwhy\b|matter|what for/i.test(t)) return { mode: 'ask', text: prev.q.whyAsk };
    if (prev) { const h = matchOpt(prev.q, low); if (h && h.id !== prev.q.picked) return { mode: 'ask', took: 'Nothing changed yet.', text: 'You chose ' + optOf(prev.q).name + '. Change it to ' + low1(h.name) + '?', offer: { label: 'Change to ' + h.name, act: '*repick', own: prev.id, opt: h.id } }; }
    const out = OUT.exec(t);
    if (out) return { mode: 'out', who: out[2].replace(/^./, (c) => c.toUpperCase()), rest: t.slice(0, out.index).replace(/[\s,]*(and|then|,)?\s*$/i, '').trim() };
    const sc = (it.script || []).find((r) => r[0].test(t));
    if (sc) return Object.assign({}, sc[1]);
    if (WHYNOT.test(t)) return { mode: 'ask', text: whyNot(it) };
    if (NO.test(t)) return { mode: 'none', text: 'Fine, I leave it as it is.' };
    if (ASKS.test(t) || ADVICE.test(t)) return { mode: 'ask' };
    if (CLEAR.test(t)) return { mode: 'change' };
    if (FILL.test(t) || t.length < 3) return { mode: 'none', text: 'Say what to change, or ask me about it.' };
    return { mode: 'ask', took: 'Nothing started.', text: 'I am not sure what to change. Is it this?', offer: { label: 'Change it: “' + clip(t, 40) + '”', act: '*do', text: t } };
  }
  function later(fn, ms) { if (frozen) fn(); else setTimeout(fn, ms); }
  function strip(id, text, undo) { ui.strip = { id, text, undo }; }

  function send(id, raw) {
    const it = T[id]; const text = (raw == null ? ui.text[id] || '' : raw).trim();
    if (!text) return;
    ui.text[id] = ''; ui.bottom[id] = true; ui.strip = null; ui.arm = null;
    const g = guess(it, text);
    const me = { k: 'me', text, t: now() };
    const acts = !['none', 'never', 'goon', 'talk', 'real', 'scope'].includes(g.mode);
    if (it.state === 'done' && acts && !(g.mode === 'answer')) { it.state = 'quiet'; it.quietWhy = ''; it.chat = it.chat.filter((m) => !m.doneNote); it.chat.push({ k: 'note', text: 'Open again' }); hist(it, 'You wrote: it is open again'); }
    it.chat.push(me);
    if (firstSend && !frozen) { firstSend = false; setTimeout(() => finishOther('p74'), NEW_MS); }
    const w = run(it);
    if (g.mode === 'none') { it.chat.push({ k: 'h', took: 'Nothing started.', text: g.text }); return render(); }
    if (g.mode === 'talk') { it.chat.push({ k: 'h', took: 'Only an answer, the question stays open.', text: g.text }); return render(); }
    if (g.mode === 'real') { it.chat.push({ k: 'h', took: 'Nothing is sent.', text: 'I don’t send on words alone. Here is the button.' }); return render(); }
    if (g.mode === 'scope') { rescope(g.own, g.place); it.chat.push({ k: 'h', took: 'Nothing is sent.', text: g.place ? 'That changes who gets it: 38 of the 412 customers are in ' + g.place + '. So I ask again.' : 'Back to all 412 customers. So I ask again.' }); return render(); }
    if (g.mode === 'answer') { pick(g.own.id, g.opt.id, id, true); return render(); }
    if (g.mode === 'never') {
      if (w) it.chat.push({ k: 'h', took: 'Nothing is stopped yet.', text: 'Should I stop this work?', offer: { label: 'Stop', act: '*stop' } });
      else it.chat.push({ k: 'h', took: 'Nothing started.', text: 'Fine. Nothing changed.' });
      return render();
    }
    if (g.mode === 'goon') {
      const old = stoppedWork(it);
      if (w) it.chat.push({ k: 'h', took: 'It is working.', text: 'Nothing was stopped. ' + whyNot(it) });
      else if (old) return resume(id);
      else it.chat.push({ k: 'h', took: 'Nothing started.', text: 'Nothing is stopped here. ' + whyNot(it) });
      return render();
    }
    if (w && !(g.offer && g.offer.act === '*repick')) { // the helper is busy: your words wait until it reads them
      me.wait = 'wait'; render();
      return later(() => { if (me.wait !== 'wait' || w.state !== 'run') return; me.wait = 'read'; it.chat.push(g.mode === 'ask' ? { k: 'h', took: 'Only an answer, the work goes on.', text: g.text || it.ans || 'I am in the middle of it. More when this step is finished.', offer: g.offer } : g.mode === 'out' ? { k: 'h', took: 'Read.', text: 'I don’t send by myself. Ask me again when this work is finished, and you get the button.' } : { k: 'h', text: 'Read. I take it into this work.' }); ui.bottom[id] = true; render(); }, READ_MS);
    }
    if (g.mode === 'out') { // "send it to Tom": named, and a button. The rest of the sentence is taken as usual.
      it.chat.push({ k: 'h', took: 'Nothing is sent.', text: 'I don’t send by myself. Here is the button.' });
      it.chat.push({ k: 'act', what: 'Send ' + (latest(it) ? '“' + latest(it).title + '”' : 'this') + ' to ', who: g.who });
      if (g.rest && CLEAR.test(g.rest)) return startChange(it, null, g.rest);
      if (g.rest && !FILL.test(g.rest)) it.chat.push({ k: 'h', took: 'Nothing started.', text: 'And the rest, is it this?', offer: { label: 'Change it: “' + clip(g.rest, 40) + '”', act: '*do', text: g.rest } });
      return render();
    }
    if (g.mode === 'ask') {
      it.chat.push({ k: 'h', took: g.took || 'Only an answer, nothing changed.', text: g.text || it.ans || 'In short: ' + (it.why || (latest(it) || {}).say || 'nothing is open here.'), offer: g.offer });
      return render();
    }
    startChange(it, g.act ? it.acts[g.act] : null, text);
  }
  /* a real act asked again for other people */
  function rescope(own, place) {
    const q = own.q; q.scope = place ? { who: '38 customers in ' + place, short: '38 customers in ' + place, place } : { who: 'all 412 customers', short: '412 customers' };
    q.text = q.what + q.scope.who + '?'; const o = q.opts.find((x) => x.fixed); o.name = 'Send to ' + q.scope.short; o.said = 'Sent to ' + q.scope.short; o.reply = place ? 'Only the ' + q.scope.short + ' got it. The others did not.' : 'Two addresses came back as wrong; I put them in the list.';
  }
  /* a change: live steps as the last line of the chat, then a new numbered result in the panel */
  function startChange(it, act, text) {
    const n = it.results.length + 1;
    const to = !act && it.route ? (it.route.find((r) => r[0].test(text)) || [])[1] : null;
    act = act || { steps: ['Reads what you wrote', to ? 'Gives it to ' + T[to].title : 'Changes it', 'Checks the result'],
      title: (latest(it) || it).title, say: 'Changed as you wrote: “' + text + '”', done: 'Changed' + (to ? ' by ' + T[to].title : '') + ': “' + text + '”. Have a look.', got: ['What you wrote is in', 'The rest as before'],
      parts: () => [{ id: 'chg', type: 'text', head: 'Changed', text, fresh: true }].concat(latest(it) ? latest(it).parts.map((p) => Object.assign({}, p, { fresh: false })) : []) };
    const w = { k: 'work', state: 'run', steps: act.steps, at: 0, n, act, asked: text };
    it.back = it.state; it.state = 'work';
    it.chat.push({ k: 'h', took: 'Changing it. Result ' + n + ' comes', w }); it.chat.push(w);
    hist(it, 'You asked for a change');
    ui.bottom[it.id] = true; render();
    if (!frozen) tickChange(it, w);
  }
  function tickChange(it, w) {
    setTimeout(() => {
      if (w.state !== 'run') return;
      w.at += 1;
      if (w.at >= w.steps.length) return finishChange(it, w);
      ui.bottom[it.id] = true; render(); tickChange(it, w);
    }, STEP_MS);
  }
  function finishChange(it, w) {
    w.state = 'done'; w.took = w.steps.length + ' s'; w.at = w.steps.length;
    it.results.push({ n: w.n, title: w.act.title, say: w.act.say, asked: w.asked, got: w.act.got, parts: w.act.parts() });
    it.chat.push({ k: 'h', text: w.act.done }); it.chat.push({ k: 'res', n: w.n, w });
    it.state = 'look'; it.why = w.act.say; it.later = false;
    ui.resn[it.id] = w.n; ui.tab[it.id] = 'result'; ui.watch[it.id] = false;
    hist(it, helperOf(it).replace(/^t/, 'T') + ' finished Result ' + w.n);
    ui.bottom[it.id] = true; render();
  }
  /* Stop: one place for it, whatever is running */
  function stop(id) {
    const it = T[id]; const w = run(it); if (!w) return;
    w.state = 'stopped'; ui.watch[id] = false;
    it.chat.forEach((m) => { if (m.k === 'me' && m.wait === 'wait') m.wait = 'unread'; }); // what the helper has not read is not read
    if (w.bg) { it.state = 'quiet'; it.quietWhy = 'stopped by you'; it.chat.push({ k: 'h', took: 'Stopped.', text: 'Nothing is lost. Write what to do next, or let me go on.', offer: { label: 'Go on', act: '*resume' } }); }
    else { it.state = it.back || 'look'; it.chat.push({ k: 'h', took: 'Stopped.', text: 'Nothing changed' + (latest(it) ? ', Result ' + latest(it).n + ' stays.' : '.') }); }
    hist(it, 'You stopped the work'); ui.bottom[id] = true; render();
  }
  const stoppedWork = (it) => it.chat.slice().reverse().find((m) => m.k === 'work' && m.state === 'stopped' && !m.resumed);
  function resume(id) {
    const it = T[id]; const old = stoppedWork(it); if (!old) return;
    it.chat.forEach((m) => { if (m.offer && m.offer.act === '*resume') m.offer = null; });
    old.resumed = true;
    const w = Object.assign({}, old, { state: 'run', resumed: false, at: Math.min(old.at, old.steps.length - 1) });
    if (!w.bg) it.back = it.state;
    it.state = 'work'; it.quietWhy = ''; it.chat.push({ k: 'h', took: 'Going on where it stopped.' }); it.chat.push(w);
    hist(it, helperOf(it).replace(/^t/, 'T') + ' goes on'); ui.bottom[id] = true; render();
    if (!w.bg && !frozen) tickChange(it, w);
  }
  function resend(id, i) { const it = T[id]; const m = it.chat[i]; if (!m || m.wait !== 'unread') return; m.wait = 'again'; send(id, m.text); }
  function undoChange(id, n) {
    const it = T[id]; if (latest(it).n !== n || n < 2) return;
    it.results.pop(); it.chat.forEach((m) => { if (m.k === 'res' && m.n === n) { m.gone = true; if (m.w) m.w.state = 'undone'; } });
    it.chat.push({ k: 'note', text: 'Undone. Result ' + (n - 1) + ' is back.' });
    ui.resn[id] = n - 1; it.why = latest(it).say; hist(it, 'You took Result ' + n + ' back'); ui.bottom[id] = true; render();
  }
  function offer(id, i) {
    const it = T[id]; const m = it.chat[i]; const of = m && m.offer; if (!of) return;
    m.offer = null;
    if (of.act === '*resume') return resume(id);
    if (of.act === '*stop') return stop(id);
    if (of.act === '*do') return startChange(it, null, of.text);
    if (of.act === '*repick') { unpick(of.own, true); return pick(of.own, of.opt, id); }
    startChange(it, it.acts[of.act], it.acts[of.act].title);
  }
  /* an answer: by a button above the box or by writing. One question, one state: every place that shows it changes at once. */
  function pick(ownId, optId, ctxId, quiet) {
    const own = T[ownId]; const q = own.q; const o = optId === '*skip' ? SKIPPED : q.opts.find((x) => x.id === optId); if (!o || q.picked) return;
    q.picked = optId; q.back = own.state; q.backWhy = own.quietWhy; ui.arm = null;
    const line = { k: 'picked', own: ownId, text: (o.said || 'You chose ' + o.name) + (o.fixed ? ' · ' + now() : ''), fixed: !!o.fixed || !!q.problem };
    own.chat.push(line);
    if (o.then === 'work') { own.state = 'work'; q.work = { k: 'work', state: 'run', bg: true, steps: o.steps, at: 0 }; own.chat.push({ k: 'h', text: o.reply, q: true }); own.chat.push(q.work); }
    else { own.state = o.then; own.quietWhy = o.quiet || ''; own.chat.push({ k: 'h', text: o.reply, q: true }); if (o.then === 'done') own.chat.push({ k: 'note', text: 'Done · today ' + now(), q: true }); }
    own.later = false;
    if (ctxId && ctxId !== ownId && T[ctxId]) { const c = T[ctxId]; c.chat.push(line); c.chat.push({ k: 'h', text: own.title + (o.then === 'work' ? ' goes on: ' : ': ') + o.reply, q: ownId }); ui.bottom[ctxId] = true; }
    hist(own, line.text); ui.bottom[ownId] = true;
    if (!q.problem && optId !== '*skip' && optId !== 'no') ui.handled += 1;
    strip(ctxId || ownId, q.problem ? o.said : optId === '*skip' ? 'Skipped' : o.fixed ? o.said : 'Answered');
    if (!quiet) render();
  }
  function unpick(ownId, quiet) {
    const own = T[ownId]; const q = own.q; if (!q.picked) return;
    ALL.forEach((id) => { T[id].chat = T[id].chat.filter((m) => !(m.k === 'picked' && m.own === ownId) && m.q !== ownId && m !== q.work && !(id === ownId && m.q === true)); });
    if (!q.problem && q.picked !== '*skip' && q.picked !== 'no') ui.handled = Math.max(0, ui.handled - 1);
    q.picked = null; q.work = null; own.state = q.back; own.quietWhy = q.backWhy || ''; ui.watch[ownId] = false;
    if (quiet) return;
    own.chat.push({ k: 'note', text: 'The question is open again' }); hist(own, 'You opened the question again');
    ui.strip = null; ui.bottom[ownId] = true; ui.bottom[ui.sel] = true; render();
  }
  /* a real act (send, pay): first the button with the act and its number, then one plain step, in place */
  function actGo(key, ctx) {
    const p = key.split(':'); ui.arm = null;
    if (p[0] === 'q') return pick(p[1], T[p[1]].q.opts.find((o) => o.fixed).id, ctx);
    const it = T[p[1]]; const m = it.chat[+p[2]]; m.state = 'sent'; m.when = now(); hist(it, 'You sent it to ' + m.who); ui.bottom[it.id] = true; render();
  }
  function actNo(key, ctx) {
    const p = key.split(':'); ui.arm = null;
    if (p[0] === 'q') return pick(p[1], 'no', ctx);
    T[p[1]].chat[+p[2]].state = 'no'; render();
  }
  /* a real end, never a locked one */
  function done(id) {
    const it = T[id]; it.wasWait = waits(it); it.back = it.state; it.state = 'done'; it.wasLater = it.later; it.later = false;
    const w = it.lead ? under(it).filter((k) => k.state === 'work').length : 0;
    it.chat.push({ k: 'note', text: 'Done · today ' + now(), doneNote: true }); hist(it, 'You said it is done');
    if (it.wasWait) ui.handled += 1;
    strip(id, w ? 'Done for now, ' + w + ' still working.' : 'Done', 'undone'); ui.bottom[id] = true; render();
  }
  function undone(id) { const it = T[id]; if (it.wasWait) ui.handled = Math.max(0, ui.handled - 1); it.state = it.back || 'quiet'; it.later = it.wasLater; it.chat = it.chat.filter((m) => !m.doneNote); it.hist.pop(); ui.strip = null; render(); }
  /* while you are somewhere else another helper finishes: it waits under "1 new", nothing moves */
  function finishOther(id) {
    const it = T[id]; const w = run(it); if (!w || !it.fin) return;
    w.state = 'done'; w.took = '21 min'; w.at = w.steps.length; w.bg = false;
    it.results.push({ n: 1, title: it.fin.title, say: it.fin.say, asked: it.ask, got: it.fin.got, parts: it.fin.parts });
    it.chat.push({ k: 'h', text: it.fin.done }); it.chat.push({ k: 'res', n: 1 });
    it.state = 'look'; it.why = it.fin.why; hist(it, 'The helper finished Result 1');
    if (ui.sel !== id || DRAFT === 'g') ui.fresh.push(id);
    render();
  }
  /* "1 new": now the list takes it in */
  function takeNew() {
    const ids = ui.fresh.slice(); ui.fresh = []; sortList();
    ids.forEach((id) => { ui.g.log.push({ k: 'h', text: 'New: ' + T[id].title + ' is finished. Have a look when you like.' }); if (DRAFT === 'g') hand(id); });
    ui.bottom.main = true; render();
  }
  /* the helpers that work in the background move on, one at a time; only their words change */
  function liveTick() {
    const ids = ALL.filter((id) => T[id].state === 'work' && run(T[id]) && run(T[id]).bg); if (!ids.length) return;
    liveTick.i = ((liveTick.i || 0) + 1) % ids.length;
    const it = T[ids[liveTick.i]]; const w = run(it);
    if (w.at >= w.steps.length - 1) return;
    w.at += 1;
    const shown = DRAFT === 'g' ? ui.g.at || lastCard() : ui.sel === 'main' ? lastCard() : ui.sel;
    if (shown === it.id || (T[shown] && under(T[shown]).includes(it))) return render();
    root.querySelectorAll('[data-live="' + it.id + '"]').forEach((el) => { el.textContent = el.dataset.liveRow != null ? rowText(it) : rowWhy(it); });
  }

  /* ================= the one chat part: head, lines, question, box ================= */
  const picSvg = () => '<svg class="d-map" viewBox="0 0 320 132" role="img" aria-label="Map: the sea route from Naples to Palermo">' +
    '<rect class="d-map-sea" width="320" height="132"/>' +
    '<path class="d-map-land" d="M0 0h150l-8 14 22 10 14 22-20 6-30-18-34 4-30-14-64 6z"/><path class="d-map-land" d="M196 96l30-8 40 4 54-10v50H180z"/>' +
    '<path class="d-map-route" d="M150 38c30 10 54 28 66 54"/>' +
    '<circle class="d-map-dot" cx="150" cy="38" r="5"/><circle class="d-map-dot" cx="216" cy="92" r="5"/>' +
    '<text class="d-map-t" x="162" y="34">Naples</text><text class="d-map-t" x="228" y="112">Palermo</text>' +
    '<g class="d-map-ship" transform="translate(176 56)"><path d="M0 8h26l-5 8H5z"/><path d="M7 8V2h10v6"/></g></svg>';
  const act = (name, id, arg) => ' data-act="' + name + '"' + (id != null ? ' data-id="' + id + '"' : '') + (arg != null ? ' data-arg="' + esc(arg) + '"' : '');
  const low1 = (s) => s.replace(/^./, (c) => c.toLowerCase());
  /* where the pictures of a choice are: in the question when the panel is not in sight, else at the right */
  const txt = (t, it) => esc(t).replace(' {pics}', it && asker(it) && asker(it).q.pics ? (drawer() ? ' Both pictures are here.' : ' Both pictures are at the right.') : '');
  const says = (t, it) => '<div class="thread-line-text chat-message-text"><article class="fv-md"><p>' + txt(t, it) + '</p></article></div>';

  function stateLine(it, extra) {
    const s = stateOf(it);
    return '<p class="d-state" data-st="' + s.st + '" data-state="' + it.id + '">' + mark(s.st) + '<span><strong>' + esc(s.strong) + '</strong>' + (s.rest ? (s.colon ? ': ' : ' · ') + esc(s.rest) : '') +
      (it.later && waits(it) ? ' · later' : '') + (extra ? ' · ' + esc(extra) : '') + '</span></p>';
  }
  function head(it, o) {
    const up = it.parent ? T[it.parent] : null; const from = ui.from && ui.from.at === it.id && T[ui.from.id] ? T[ui.from.id] : null;
    const stop = it.state === 'work' ? '<button type="button" class="btn outline sm d-stop-head"' + act('stop', it.id) + '>' + ic('stop', 14) + 'Stop</button>' : '';
    const tabs = panelTabs(it);
    const open = tabs ? '<button type="button" class="btn ghost sm d-head-open"' + act('sheet', it.id, 'panel') + '>' + ic(it.lead ? 'list' : 'page', 14) + (it.lead ? 'Tickets' : 'Result') + '</button>' : '';
    return '<header class="chat-thread-head d-head"><div class="chat-head-top">' +
      (o.back ? '<button type="button" class="btn ghost sm d-back' + (o.backAlways ? ' is-always' : '') + '"' + act(o.back[0]) + '>' + ic('chevron-left', 14) + esc(o.back[1]) + (o.backNew && ui.fresh.length ? '<span class="badge needs d-back-new">' + ui.fresh.length + ' new</span>' : '') + '</button>' : '') +
      '<span class="avatar chat-avatar d-kindpic" aria-hidden="true"><span class="ic-wrap">' + kindIcon(it) + '</span></span>' +
      '<div class="chat-head-text">' +
      '<div class="d-over">' + (from ? '<button type="button" class="d-up d-backto"' + act('go', from.id) + '>' + ic('chevron-left', 12) + '<span class="truncate">Back to ' + esc(from.title) + '</span></button>'
        : up ? '<button type="button" class="d-up"' + act('go', up.id) + ' aria-label="Up to ' + esc(kindWord(up).toLowerCase() + ' ' + up.title) + '">' + ic('chevron-left', 12) + '<span class="truncate">' + esc(up.title) + '</span></button>' : '') +
      '<span class="meta d-key">' + esc(it.kind === 'space' ? 'Space' : it.kind === 'chat' ? 'Chat' : (it.kind === 'epic' ? 'Epic · ' : '') + it.key) + '</span></div>' +
      '<' + o.h + ' class="truncate" id="d-title" tabindex="-1">' + esc(it.title) + '</' + o.h + '>' + stateLine(it) + '</div>' +
      (open || stop ? '<span class="d-head-acts">' + open + stop + '</span>' : '') + '</div></header>';
  }
  /* the helper's screen: a drawing. Small in the chat while it works, large in the panel (phone: large in place) */
  function screen(it, w) {
    const at = Math.min(w.at, w.steps.length - 1); const page = (it.screen || [])[at] || it.title;
    return '<span class="d-prev-bar"><i></i><i></i><i></i><span class="meta truncate">' + esc(page) + '</span></span><span class="d-screen-b"><strong>' + esc(page) + '</strong>' +
      '<span class="d-screen-l" data-w="5"></span><span class="d-screen-l" data-w="4"></span><span class="d-screen-l is-now" data-w="' + (2 + at % 3) + '"></span><span class="d-screen-l" data-w="3"></span></span>';
  }
  function workBlock(it, w, wi, o) {
    const key = it.id + ':' + wi; const live = w.state === 'run'; const isOpen = ui.fold[key] != null ? ui.fold[key] : live;
    const n = w.steps.length; const at = Math.min(w.at == null ? n : w.at, n);
    const li = !isOpen ? '' : '<ol class="work-l" id="wl-' + it.id + '-' + wi + '">' + w.steps.map((s, i) => {
      const st = live ? (i < at ? 'done' : i === at ? 'now' : 'todo') : w.state === 'stopped' ? (i < at ? 'done' : 'todo') : 'done';
      if (st === 'todo' && live && !w.bg) return '';
      return '<li class="work-step' + (st === 'now' && !w.bg ? ' is-new' : '') + '" data-s="' + (st === 'todo' ? '' : st) + '"><div class="work-step-b"><span class="ic-wrap">' + (st === 'now' ? '<span class="spinner"></span>' : st === 'done' ? ic('check') : ic('minus')) + '</span><span class="grow work-step-w">' + esc(s) + '</span></div></li>';
    }).join('') + '</ol>';
    const big = !!ui.watch[it.id];
    const mini = !live || !isOpen ? '' : '<button type="button" class="d-mini"' + act('watch', it.id) + ' aria-pressed="' + big + '" aria-label="The helper’s screen, live. ' + (big ? 'Make it small' : 'Make it large') + '">' + screen(it, w) +
      '<span class="d-mini-cap">' + ic(big ? 'full-exit' : 'expand', 12) + '<span class="d-mini-w" data-w="small">Make it large</span><span class="d-mini-w" data-w="right">Large at the right</span><span class="d-mini-w" data-w="here">Make it small</span></span></button>';
    const word = live ? 'Working · ' + low1(w.steps[Math.min(at, n - 1)]) : w.state === 'stopped' ? 'Stopped at step ' + Math.min(at + 1, n) + ' of ' + n : 'Worked ' + (w.took || n + ' s') + ' · ' + plural(n, 'step', 'steps');
    return '<article class="chat-answer chat-message d-work"><div class="work" data-state="' + (live ? 'live' : w.state === 'stopped' ? 'stopped' : 'done') + '"><div class="work-top">' +
      '<button type="button" class="btn ghost sm work-h"' + act('fold', it.id, wi) + ' aria-expanded="' + isOpen + '"><span class="work-i">' + (live ? '<span class="spinner"></span>' : '<span class="ic-wrap">' + ic(w.state === 'stopped' ? 'stop' : 'check') + '</span>') + '</span>' +
      '<span' + (live ? ' role="status"' : '') + '>' + esc(word) + '</span><span class="ic-wrap">' + ic('chevron-down', 12) + '</span></button>' +
      (live && !(o && o.card) ? '<span class="grow"></span><button type="button" class="btn outline sm d-stop-block"' + act('stop', it.id) + '>' + ic('stop', 14) + 'Stop</button>' : '') +
      '</div>' + (isOpen && live ? '<div class="d-live"' + (big ? ' data-large' : '') + '>' + li + mini + '</div>' : li) + '</div></article>';
  }
  /* the result in the chat IS the review card: picture, title, one line, what you got, what is new; Later and Done stand on it */
  const panelTab = (it) => { const t0 = panelTabs(it); if (!t0) return null; const tabs = ui.watch[it.id] && run(it) ? ['watch'].concat(t0) : t0; return tabs.includes(ui.tab[it.id]) ? ui.tab[it.id] : tabs[0] === 'result' && !it.results.length && it.tasks.length ? 'tasks' : tabs[0]; };
  const shownRight = (it, n) => !drawer() && panelTab(it) === 'result' && (ui.resn[it.id] || latest(it).n) === n;
  const hasCard = (it) => !!latest(it) && it.chat.some((m) => m.k === 'res' && !m.gone && m.n === latest(it).n);
  const canDone = (it) => it.state !== 'work' && it.state !== 'done' && it.state !== 'ask' && !(it.state !== 'look' && asker(it));
  function resLine(it, m, o) {
    o = o || {};
    const r = it.results.find((x) => x.n === m.n);
    if (m.gone || !r) return '<p class="meta d-note">Result ' + m.n + ' · taken back</p>';
    if (latest(it).n !== m.n) return '<article class="chat-answer chat-message d-resline"><button type="button" class="d-resold"' + act('show', it.id, m.n) + '>' + ic('page', 14) + '<span class="truncate">Result ' + m.n + ' · ' + esc(r.title) + '</span><span class="d-rescard-go">Open' + ic('chevron-right', 12) + '</span></button></article>';
    const right = shownRight(it, m.n); const s = it.state;
    const nw = m.n > 1 ? r.parts.find((p) => p.fresh) : null;
    const fresh = nw ? '<p class="d-rc-new"><span class="badge active">New</span><span>' + esc(nw.head + (nw.rows ? ': ' + nw.rows[0][0] + ', ' + nw.rows[0][2] : '')) + '</span></p>' : '';
    const acts = o.card ? '' : (waits(it) && !it.later ? '<button type="button" class="btn ghost sm"' + act('later', it.id) + '>Later</button>' : '') +
      (canDone(it) ? '<button type="button" class="btn outline sm"' + act('done', it.id) + '>' + ic('check', 14) + 'Done</button>' : '');
    const foot = '<footer class="d-rc-f">' + (right ? '<span class="meta d-rc-right">Shown at the right</span>' : '<button type="button" class="btn outline sm d-rc-open"' + act('show', it.id, m.n) + '>Open' + ic('chevron-right', 14) + '</button>') +
      '<span class="grow"></span>' + acts + '</footer>';
    const undo = m.w && s !== 'work' ? '<button type="button" class="btn ghost xs d-undo"' + act('undo', it.id, m.n) + '>' + ic('undo', 12) + 'Undo this change</button>' : '';
    const label = '<span class="meta">Result ' + m.n + (it.results.length > 1 ? ' · newest' : '') + '</span><strong>' + esc(r.title) + '</strong>';
    if (right) return '<article class="chat-answer chat-message d-rc d-rc--short" data-rc="' + it.id + '" data-n="' + m.n + '"><div class="d-rc-top"><span class="d-rescard-i">' + ic('page') + '</span><div class="d-rc-t">' + label + fresh + undo + '</div></div>' + foot + '</article>';
    return '<article class="chat-answer chat-message d-rc" data-rc="' + it.id + '" data-n="' + m.n + '"><div class="d-rc-top">' +
      (it.id === 'trip' ? '<button type="button" class="d-rc-pic"' + act('show', it.id, m.n) + ' aria-label="Open Result ' + m.n + ' large">' + picSvg() + '</button>' : '<span class="d-rescard-i">' + ic('page') + '</span>') +
      '<div class="d-rc-t">' + label + '<span class="d-rc-say">' + esc(r.say) + '</span><ul class="d-rc-got">' + (r.got || []).slice(0, 3).map((g) => '<li>' + ic('check', 14) + '<span>' + esc(g) + '</span></li>').join('') + '</ul>' + fresh + undo + '</div></div>' + foot + '</article>';
  }
  /* a real act: its own block, the act and its number in the button, then one plain step in place */
  function actBlock(key, a) {
    const armed = ui.arm === key;
    return '<div class="d-act" role="group" aria-label="This cannot be taken back" data-actblock="' + key + '"><span class="d-act-i" aria-hidden="true">' + ic('send') + '</span><div class="d-act-b"><p>' + (a.who || '') + '<strong>' + esc(a.text) + '</strong> <span class="meta">It cannot be taken back.</span></p><div class="d-ask-o">' +
      (armed ? '<button type="button" class="btn primary sm"' + act('actgo', null, key) + ' data-ctx="' + a.ctx + '">Send now</button><button type="button" class="btn ghost sm"' + act('actno', null, key) + ' data-ctx="' + a.ctx + '">Not yet</button>'
        : '<button type="button" class="btn outline sm"' + act('arm', null, key) + '>' + ic('send', 14) + esc(a.label) + '</button><button type="button" class="btn ghost sm"' + act('actno', null, key) + ' data-ctx="' + a.ctx + '">Not yet</button>') +
      '</div></div></div>';
  }
  function logLines(it, from, o) {
    const lastMe = it.chat.map((m) => m.k).lastIndexOf('me'); // a button the helper offers is for its newest words only
    return it.chat.map((m, i) => {
      if (i < (from || 0)) return '';
      if (m.k === 'me') return '<article class="thread-line msg-row mine chat-message chat-out"><div class="chat-mine"><div class="msg-bubble"><div class="thread-line-text chat-message-text">' + esc(m.text) + '</div><span class="msg-time">' + esc(m.t) + '</span></div></div></article>' +
        (m.wait === 'wait' ? '<p class="meta d-after" role="status"><span class="spinner"></span>Waits for ' + helperOf(it) + ' to read it</p>' : m.wait === 'read' ? '<p class="meta d-after" role="status">' + ic('check', 12) + 'Read</p>'
          : m.wait === 'unread' ? '<p class="meta d-after d-after--no" role="status">Not read<span aria-hidden="true">·</span><button type="button" class="btn ghost xs d-inline"' + act('resend', it.id, i) + '>Send again</button></p>' : '');
      if (m.k === 'h') return '<article class="chat-answer chat-message">' + (it.lead && !m.took ? '<span class="meta d-who">Lead</span>' : '') +
          (m.took ? '<p class="d-took">' + esc(m.took) + '</p>' : '') + (m.text ? says(m.text, it) : '') +
          (m.offer && i > lastMe ? '<button type="button" class="btn outline sm d-offer"' + act('offer', it.id, i) + '>' + esc(m.offer.label) + '</button>' : '') + '</article>';
      if (m.k === 'work') return workBlock(it, m, i, o);
      if (m.k === 'res') return resLine(it, m, o);
      if (m.k === 'act') return m.state === 'sent' ? '<p class="d-note d-note--ok">' + ic('check', 14) + '<span>Sent to ' + esc(m.who) + ' · ' + m.when + '</span></p>' : m.state === 'no' ? '<p class="meta d-note">Not sent to ' + esc(m.who) + '</p>'
        : '<article class="chat-answer chat-message">' + actBlock('m:' + it.id + ':' + i, { text: m.what + m.who + '?', label: 'Send to ' + m.who, ctx: it.id }) + '</article>';
      if (m.k === 'picked') return '<p class="d-note d-note--ok">' + ic('check', 14) + '<span>' + esc(m.text) + '</span>' + (m.fixed || !m.own ? '' : '<span aria-hidden="true">·</span><button type="button" class="btn ghost xs d-inline"' + act('unpick', m.own) + '>Change</button>') + '</p>';
      if (m.k === 'note') return '<p class="meta d-note">' + esc(m.text) + '</p>';
      if (m.k === 'kid') { const k = T[m.id]; const s = stateOf(k); // a ticket inside shows as a line with the same light
        return '<button type="button" class="d-trow d-kid"' + act('go', k.id) + '>' + mark(s.st) + '<span class="d-trow-t"><strong class="truncate">' + esc(k.title) + '</strong><span class="meta"' + (k.state === 'work' ? ' role="status" data-live="' + k.id + '"' : '') + '>' + esc(k.state === 'work' ? rowWhy(k) : stateWords(k)) + '</span></span>' + ic('chevron-right', 14) + '</button>'; }
      return '';
    }).join('');
  }
  /* a question belongs to the box: it stands right above it, with its answers */
  function askDock(it, o) {
    const own = asker(it); if (!own) return '';
    const q = own.q; const who = own !== it ? '<span class="d-ask-who">' + esc(own.title) + ' asks: </span>' : '';
    if (q.real) return actBlock('q:' + own.id, { who, text: q.text, label: q.opts.find((x) => x.fixed).name, ctx: it.id });
    const here = q.pics && drawer(); // the panel is not in sight: each answer is its picture
    const laterBtn = !(o && o.card) && own === it && it.state === 'ask' && !it.later && !hasCard(it) ? '<span class="grow"></span><button type="button" class="btn ghost sm"' + act('later', it.id) + '>Later</button>' : '';
    return '<div class="d-ask" role="group" aria-label="Question for you" data-kind="' + (q.problem ? 'bad' : 'you') + '"><p class="d-ask-t">' + mark(q.problem ? 'bad' : 'you') +
      '<span>' + who + '<strong>' + esc(q.text) + '</strong></span></p><div class="d-ask-o' + (here ? ' d-ask-o--pics' : '') + '">' +
      q.opts.map((x) => here ? '<button type="button" class="d-ask-pic"' + act('pick', own.id, x.id) + ' data-ctx="' + it.id + '"><img src="' + x.img + '" alt="' + esc(x.say) + '" loading="eager"><span><strong>' + esc(x.name) + '</strong><span class="meta">' + esc(x.say) + (x.sug ? ' · suggested' : '') + '</span></span></button>'
        : '<button type="button" class="btn outline sm"' + act('pick', own.id, x.id) + ' data-ctx="' + it.id + '">' + esc(x.name) + (x.sug ? '<span class="meta">suggested</span>' : '') + '</button>').join('') + laterBtn + '</div></div>';
  }
  /* after Done, Later or an answer: what happened, Undo, how many are left, and the next one. It never moves by itself. */
  const nextBtn = (id, a, word) => id ? '<button type="button" class="btn outline sm d-next"' + act(a || 'go', id) + ' aria-label="' + (word || 'Next') + ': ' + esc(T[id].title) + '"><span>' + (word || 'Next') + ':&nbsp;</span><span class="truncate">' + esc(T[id].title) + '</span>' + ic('chevron-right', 14) + '</button>' : '';
  const leads = (id, a) => count('wait') ? nextBtn(nextOf(id), a) : '<span class="d-end">' + esc(endLine()) + '</span>';
  function stripLine(it, lead) {
    const s = ui.strip; if (!s || s.id !== it.id) return '';
    const n = count('wait');
    return '<div class="d-strip"><span class="d-strip-t" role="status">' + ic('check', 14) + esc(s.text) + '</span>' + (s.undo ? '<button type="button" class="btn ghost xs d-inline"' + act(s.undo, it.id) + '>Undo</button>' : '') +
      (n ? '<span class="meta d-strip-n">' + n + ' left</span>' : '') + '<span class="grow"></span>' + (lead ? lead(it) : '') + '</div>';
  }
  function composer(key, label, ph, small) {
    const id = 'box-' + key; const has = (ui.text[key] || '').trim();
    return '<div class="chat-box-host attachment-composer composer-box d-box' + (small ? ' d-box--small' : '') + '"><form data-form="' + key + '">' +
      '<label class="sr-only" for="' + id + '">' + esc(label) + '</label>' +
      '<textarea class="composer-field" id="' + id + '" rows="' + (small ? 1 : 2) + '" placeholder="' + esc(ph) + '" data-text="' + key + '">' + esc(ui.text[key] || '') + '</textarea>' +
      '<div class="composer-foot"><button class="btn ghost icon sm d-attach" type="button" aria-label="Add a file" title="Add a file">' + ic('clip') + '</button><span class="grow"></span>' +
      '<button class="btn primary sm" type="submit" data-send="' + key + '" data-state="' + (has ? 'ready' : 'empty') + '">Send</button></div></form></div>';
  }
  function boxWords(it) {
    const who = it.lead ? 'the lead' : 'the helper';
    return asker(it) ? 'Answer, or ask about it' : it.state === 'work' ? 'Write to ' + who + ' while it works' : it.state === 'done' ? 'Write, and it is open again' : 'Ask, or say what to change';
  }
  /* o: h (heading tag), back ([act, word]), lead (what leads on, after something happened), bar (a line that always stands above the box) */
  function chatPart(it, o) {
    const lines = logLines(it);
    return '<div class="chat-page d-chat" data-chat="' + it.id + '"><div class="chat-main">' + head(it, o) +
      '<div class="chat-log" role="log" aria-live="polite" aria-label="Messages" data-log="' + it.id + '" tabindex="0">' +
      (lines || '<div class="empty-state"><span class="ico">' + ic('chat') + '</span><p>Write what you need. A ticket is made when work starts.</p></div>') + '</div>' +
      '<div class="chat-composer-area d-dock">' + stripLine(it, o.lead) + (o.bar ? o.bar(it) : '') + askDock(it) + composer(it.id, 'Message about ' + it.title, boxWords(it)) + '</div></div></div>';
  }

  /* ================= the panel at the right: the result, large ================= */
  function panelTabs(it) { return it.kind === 'chat' && !it.results.length ? null : it.lead ? ['tickets', 'result', 'files', 'history'] : ['result', 'tasks', 'files', 'history']; }
  const TABW = { watch: 'Watch', tickets: 'Tickets', result: 'Result', tasks: 'Tasks', files: 'Files', history: 'History' };
  function partHtml(p) {
    const fresh = p.fresh ? '<span class="badge active d-new">New</span>' : '';
    if (p.type === 'pic') return '<div class="d-part d-part--pic"><span class="d-prev"><span class="d-prev-bar"><i></i><i></i><i></i><span class="meta">' + esc(p.url) + '</span></span>' + picSvg() + '<span class="d-prev-cap">' + esc(p.cap) + '</span></span></div>';
    const row = (name, say, price, badge) => '<span class="d-prow"><span class="d-prow-t"><strong>' + esc(name) + '</strong>' + (badge ? '<span class="badge done">' + esc(badge) + '</span>' : '') + '</span><span class="d-prow-p">' + esc(price) + '</span><span class="meta d-prow-s">' + esc(say) + '</span></span>';
    if (p.type === 'row') return '<div class="d-part">' + row(p.name, p.say, p.price, p.badge) + '</div>';
    if (p.type === 'rows') return '<div class="d-part' + (p.fresh ? ' is-new' : '') + '"><span class="d-sub"><span class="d-sub-h"><strong>' + esc(p.head) + '</strong>' + fresh + '</span>' + p.rows.map((r) => row(r[0], r[1], r[2], r[3])).join('') + '</span></div>';
    return '<div class="d-part' + (p.fresh ? ' is-new' : '') + '"><span class="d-ptext"><span class="d-sub-h"><strong>' + esc(p.head) + '</strong>' + fresh + '</span><span>' + esc(p.text) + '</span></span></div>';
  }
  function tabResult(it) {
    if (!it.results.length) return '<div class="empty-state"><span class="ico">' + ic('page') + '</span><p>No result yet. It shows up here when ' + helperOf(it) + ' finishes.</p></div>';
    const last = latest(it); const r = it.results.find((x) => x.n === ui.resn[it.id]) || last;
    const pick = it.results.length > 1 ? '<div class="segmented d-resn" role="group" aria-label="Which result">' + it.results.map((x) => '<button type="button" class="btn sm"' + act('show', it.id, x.n) + ' aria-pressed="' + (x.n === r.n) + '">Result ' + x.n + (x.n === last.n ? ' · newest' : '') + '</button>').join('') + '</div>'
      : '<span class="badge d-resn1">Result 1</span>';
    const isLast = r.n === last.n;
    const parts = (isLast ? r.parts.filter((p) => p.fresh).concat(r.parts.filter((p) => !p.fresh)) : r.parts).map((p) => partHtml(isLast ? p : Object.assign({}, p, { fresh: false })));
    return '<div class="d-res" data-res="' + it.id + '" data-n="' + r.n + '"><div class="d-res-top">' + pick + '</div><h3>' + esc(r.title) + '</h3><p class="d-res-say">' + esc(r.say) + '</p>' +
      '<dl class="d-proof"><div><dt>You asked for</dt><dd>“' + esc(r.asked || it.ask || '') + '”</dd></div><div><dt>You got</dt><dd>' + (r.got || [r.say]).map((g) => '<span>' + ic('check', 14) + esc(g) + '</span>').join('') + '</dd></div></dl>' +
      '<div class="d-parts">' + parts.join('') + '</div></div>';
  }
  function tabTasks(it) {
    const n = it.tasks.length; const w = run(it);
    const doneN = it.state === 'done' || it.state === 'look' ? n : it.state === 'work' && w ? Math.min(n - 1, Math.floor(n * w.at / w.steps.length)) : it.results.length ? n : it.state === 'ask' || it.state === 'problem' ? Math.max(0, Math.min(n - 1, (it.did || []).length - 1)) : 0;
    if (!n) return '<div class="empty-state"><p>No tasks yet.</p></div>';
    return '<ul class="d-rows">' + it.tasks.map((t, i) => '<li class="d-lrow"><span class="d-mark" data-st="' + (i < doneN ? 'done' : i === doneN && it.state === 'work' ? 'work' : 'quiet') + '">' + (i < doneN ? ic('check', 14) : i === doneN && it.state === 'work' ? '<span class="spinner"></span>' : '') + '</span><span class="d-lrow-t">' + esc(t) + '</span><span class="meta">' + (i < doneN ? 'Done' : i === doneN && it.state === 'work' ? 'Now' : 'Open') + '</span></li>').join('') + '</ul>';
  }
  function tabFiles(it) {
    const f = it.files.length ? it.files : it.results.map((r) => [r.title, 'Result ' + r.n]);
    if (!f.length) return '<div class="empty-state"><p>No files yet.</p></div>';
    return '<ul class="d-rows">' + f.map((x) => '<li class="d-lrow"><span class="d-lrow-i">' + ic(/Picture/.test(x[1]) ? 'image' : /Table/.test(x[1]) ? 'table' : 'file') + '</span><span class="d-lrow-t">' + esc(x[0]) + '</span><span class="meta">' + esc(x[1]) + '</span></li>').join('') + '</ul>';
  }
  function tabHistory(it) { return '<ol class="d-rows">' + it.hist.slice().reverse().map((h) => '<li class="d-lrow"><span class="meta d-lrow-w">' + esc(h[0]) + '</span><span class="d-lrow-t">' + esc(h[1]) + '</span></li>').join('') + '</ol>'; }
  function tabTickets(it) {
    return '<ul class="d-rows d-rows--tickets">' + kids(it).map((k) => { const s = stateOf(k);
      return '<li><button type="button" class="d-trow"' + act('go', k.id) + '>' + mark(s.st) + '<span class="d-trow-t"><strong class="truncate">' + esc(k.title) + '</strong><span class="meta"' + (k.state === 'work' ? ' data-live="' + k.id + '"' : '') + '>' + esc(k.state === 'work' ? rowWhy(k) : stateWords(k)) + '</span></span>' + ic('chevron-right', 14) + '</button></li>'; }).join('') + '</ul>';
  }
  /* the helper's screen, large */
  function tabWatch(it) {
    const w = run(it); if (!w) return '<div class="empty-state"><p>Nothing to watch: ' + helperOf(it) + ' is not working.</p></div>';
    return '<div class="d-screen" data-screen="' + it.id + '">' + screen(it, w) + '<p class="d-screen-now" role="status"><span class="spinner"></span>' + esc(w.steps[Math.min(w.at, w.steps.length - 1)]) + '</p></div>' +
      '<p class="meta d-screen-say">You see what the helper sees. You can write while it works.</p>';
  }
  function panel(it) {
    const tabs0 = panelTabs(it); if (!tabs0) return '';
    const watching = ui.watch[it.id] && run(it); const tabs = watching ? ['watch'].concat(tabs0) : tabs0;
    const tab = panelTab(it);
    const own = asker(it); const q = own && own.q.pics ? own.q : null;
    const pics = q ? '<div class="d-pics" role="group" aria-label="The choices as pictures">' + q.opts.map((o) => '<figure class="d-pic"><img src="' + o.img + '" alt="' + esc(o.name + ': ' + o.say) + '" loading="eager"><figcaption><strong>' + esc(o.name) + '</strong><span class="meta">' + esc(o.say) + (o.sug ? ' · suggested' : '') + '</span></figcaption></figure>').join('') + '</div>' : '';
    const body = { watch: tabWatch, tickets: tabTickets, result: tabResult, tasks: tabTasks, files: tabFiles, history: tabHistory }[tab](it);
    const n = { tickets: kids(it).length, tasks: it.tasks.length, files: (it.files.length || it.results.length) };
    return '<aside class="d-panel" aria-label="' + esc(it.title) + ': result, tasks and files" data-panel="' + it.id + '"><header class="d-panel-h"><h2 class="truncate">' + esc(it.title) + '</h2><button type="button" class="btn ghost sm"' + act('closesheet') + '>' + ic('x', 14) + 'Close</button></header>' + pics +
      '<div class="tabs d-tabs" role="tablist" aria-label="About this ' + kindWord(it).toLowerCase() + '">' + tabs.map((t) => '<button type="button" role="tab" aria-selected="' + (t === tab) + '"' + act('tab', it.id, t) + '>' + TABW[t] + (n[t] ? '<sup>' + n[t] + '</sup>' : '') + '</button>').join('') + '</div>' +
      '<div class="d-panel-b" role="tabpanel" data-scroll="panel-' + it.id + '-' + tab + '">' + body + '</div></aside>' + (ui.sheet === 'panel' ? '<div class="d-scrim" data-for="panel"' + act('closesheet') + '></div>' : '');
  }

  /* ================= the list (E's left side, F's sheet): by turn, each row says why ================= */
  function row(id) {
    const it = T[id]; const s = stateOf(it); const up = it.parent ? T[it.parent] : null;
    return '<button type="button" class="chat-list-row d-row"' + act('go', id) + (id === ui.sel ? ' aria-current="true"' : '') + (moved(it) ? ' data-moved' : '') + '>' + mark(s.st) +
      '<span class="chat-row-text">' + (up ? '<small class="d-row-in">' + esc(up.title) + '</small>' : '') + '<strong>' + esc(it.title) + '</strong><small class="d-row-why" data-live="' + id + '" data-live-row>' + esc(rowText(it)) + '</small></span>' +
      (it.later && waits(it) ? '<span class="badge d-row-tag">Later</span>' : '') + '</button>';
  }
  function listPart(o) {
    /* a heading counts what is still so; a row that changed keeps its place, with its new words, until the list is put in order */
    const sec = (grp, name, st) => { const ids = ui.order.filter((id) => ui.grp[id] === grp && !ui.fresh.includes(id)); return ids.length ? '<h2 class="chat-hist-day d-sec" data-st="' + st + '" data-grp="' + grp + '"><span class="d-sec-w">' + mark(st) + name + '</span><span class="d-sec-n">' + (ids.filter((id) => !moved(T[id])).length || (grp === 'ask' ? 'all answered' : grp === 'look' ? 'all seen' : '0')) + '</span></h2>' + ids.map((id) => row(id)).join('') : ''; };
    const quiet = ui.order.filter((id) => ui.grp[id] === 'quiet');
    const tops = []; quiet.forEach((id) => { let t = T[id]; while (t.parent) t = T[t.parent]; const name = T[id].parent || T[id].lead ? t.title : T[id].kind === 'chat' ? 'Chats without a ticket' : 'Tickets on their own'; let g = tops.find((x) => x[0] === name); if (!g) tops.push(g = [name, []]); g[1].push(id); });
    const nNew = ui.fresh.length; const nMoved = ALL.filter((id) => moved(T[id])).length;
    const main = o.main ? '<button type="button" class="chat-list-row d-row d-row-main"' + act('go', 'main') + (ui.sel === 'main' ? ' aria-current="true"' : '') + '><span class="avatar chat-avatar chat-helper-pic d-row-pic" aria-hidden="true"><span class="ic-wrap">' + ic('spark', 14) + '</span></span>' +
      '<span class="chat-row-text"><strong>Your helper</strong><small class="d-row-why">' + esc(holdLine()) + '</small></span></button>' : '';
    return '<div class="d-list-head"><' + o.h + ' class="chat-list-title">' + o.title + '</' + o.h + '>' + (o.close ? '<button type="button" class="btn ghost sm"' + act('closesheet') + '>' + ic('x', 14) + 'Close</button>' : '<button type="button" class="btn outline sm"' + act('newchat') + '>' + ic('plus', 14) + 'New chat</button>') + '</div>' +
      '<p class="d-list-sum"><button type="button" class="btn ghost sm d-sum-you" data-st="' + (count('wait') ? 'you' : 'quiet') + '"' + act('jump', null, 'ask') + '>' + mark(count('wait') ? 'you' : 'quiet') + '<strong data-count="wait">' + (count('wait') ? plural(count('wait'), 'waits', 'wait') + ' for you' : 'Nothing waits') + '</strong></button><button type="button" class="btn ghost sm d-sum-work"' + act('jump', null, 'work') + '>' + count('work') + ' working</button>' +
      (nNew ? '<span class="grow"></span><button type="button" class="btn outline sm d-newpill"' + act('takenew') + '>' + nNew + ' new</button>' : nMoved ? '<span class="grow"></span><button type="button" class="btn ghost xs d-inline d-sort"' + act('takenew') + '>Put in order</button>' : '') +
      '</p><div class="d-list-body">' +
      '<nav class="d-list-rows" aria-label="All conversations" data-scroll="list">' + main +
      sec('ask', 'Stopped until you answer', 'you') + sec('look', 'Finished, have a look', 'look') + sec('work', 'Working', 'work') + sec('problem', 'Stopped by a problem', 'bad') +
      '<button type="button" class="d-quiet"' + act('quiet') + ' aria-expanded="' + ui.quietOpen + '">' + ic(ui.quietOpen ? 'chevron-down' : 'chevron-right', 14) + '<span>' + quiet.length + ' quiet</span></button>' +
      (ui.quietOpen ? tops.map((g) => '<h2 class="chat-hist-day d-sec"><span>' + esc(g[0]) + '</span></h2>' + g[1].map((id) => row(id)).join('')).join('') : '') + '</nav></div>';
  }

  /* ================= the chat with your main helper: G's Home, and the first row of E's list ================= */
  const newPill = () => ui.fresh.length ? '<button type="button" class="btn outline sm d-newpill"' + act('takenew') + '>' + ui.fresh.length + ' new</button>' : '';
  const attrs = (it) => (it && panelTabs(it) ? '' : ' data-nopanel') + (ui.sheet ? ' data-sheet="' + ui.sheet + '"' : '');
  const lastCard = () => { const c = ui.g.log.filter((e) => e.k === 'card').pop(); return c ? c.id : null; };
  function hand(id) { ui.g.log.push({ k: 'card', id, from: T[id].chat.length }); if (DRAFT === 'g') ui.sel = id; ui.g.write = null; ui.strip = null; ui.bottom.main = true; }
  function gAsk(kind) {
    const ids = kind === 'wait' ? queue() : ui.order.filter((id) => kind === 'quiet' ? (T[id].state === 'quiet' || T[id].state === 'done') : T[id].state === kind);
    const n = ids.length;
    const say = { wait: n ? plural(n, 'waits', 'wait') + ' for you. The ones that hold up work come first.' : 'Nothing waits for you.', work: n ? plural(n, 'is', 'are') + ' working right now.' : 'Nobody is working right now.',
      problem: n ? plural(n, 'is', 'are') + ' stopped by a problem.' : 'Nothing is stopped by a problem.', quiet: plural(n, 'is', 'are') + ' quiet or done.' }[kind];
    ui.g.log.push({ k: 'h', text: say, rows: ids }); ui.bottom.main = true;
  }
  function gFind(low) {
    const skip = ['show', 'that', 'with', 'what', 'about', 'please', 'give', 'open', 'ticket', 'have', 'from', 'your', 'this', 'does', 'where', 'the', 'most', 'working', 'work', 'wait', 'waits', 'quiet', 'done', 'stopped', 'send', 'make', 'finished', 'first', 'should', 'would'];
    const words = low.split(/[^a-z0-9-]+/).filter((w) => w.length > 3 && !skip.includes(w));
    const asks = /^(show|open|give|hand|bring|where|how is|what about)\b/.test(low);
    let best = null, score = 0;
    ALL.forEach((id) => { const t = (T[id].title + ' ' + T[id].key).toLowerCase().split(/[^a-z0-9-]+/); const n = words.filter((w) => t.includes(w)).length; if (n > score) { score = n; best = id; } });
    return score >= 2 || (score === 1 && (asks || words.length === 1)) ? best : null;
  }
  function gSend() {
    const text = (ui.text.main || '').trim(); if (!text) return;
    ui.text.main = ''; const L = ui.g.log; const low = text.toLowerCase();
    L.push({ k: 'me', text, t: now() });
    if (firstSend && !frozen) { firstSend = false; setTimeout(() => finishOther('p74'), NEW_MS); }
    const hit = gFind(low); const cur = T[lastCard()]; const about = cur ? 'About ' + cur.title + ': ' : '';
    const own = cur ? asker(cur) : null;
    if (THANKS.test(text)) L.push({ k: 'h', took: 'Nothing started.' });
    else if (hit) { L.push({ k: 'h', text: 'Here it is.' }); hand(hit); }
    else if (/\bnext\b/.test(low)) { const n = nextOf(lastCard()); if (n) { L.push({ k: 'h', text: 'Here is the next one.' }); hand(n); } else L.push({ k: 'h', text: endLine() }); }
    else if (/\bfirst\b|start with|where (do|should) i start/.test(low)) { const f = queue()[0]; if (f) { L.push({ k: 'h', text: 'Start with ' + T[f].title + (T[f].holds ? ': it ' + low1(T[f].holds) : '.') }); hand(f); } else L.push({ k: 'h', text: endLine() }); }
    else if (/hold|important|urgent|most/.test(low)) { L.push({ k: 'h', text: 'Build the layout holds up the most: two tickets wait for it.' }); hand('p44'); }
    else if (cur && WHYNOT.test(text)) L.push({ k: 'h', took: 'Only an answer, nothing changed.', text: about + low1(whyNot(cur)) });
    else if (cur && ADVICE.test(text)) L.push({ k: 'h', took: 'Only an answer, nothing changed.', text: about + (own ? own.q.advice : cur.ans || whyNot(cur)) });
    else if (NO.test(text) || NEVER.test(text) || FILL.test(text)) L.push({ k: 'h', took: 'Nothing started.', text: cur ? cur.title + ' stays as it is.' : '' });
    else if (GOON.test(text)) L.push({ k: 'h', took: 'Nothing started.', text: 'Nothing is stopped. For the next one that waits, press Next.' });
    else if (OUT.test(text) || CLEAR.test(text)) L.push({ k: 'h', took: 'Nothing started.', text: (OUT.test(text) ? 'I don’t send by myself, and a ' : 'A ') + 'change goes to its ticket, so it is clear what changes.' + (cur ? ' Is it about this one?' : ' Name the ticket and I bring it.'), btn: cur ? { id: cur.id, label: 'Write about ' + cur.title } : null });
    else if (/work|busy|doing/.test(low)) gAsk('work');
    else if (/problem|stuck|stopped/.test(low)) gAsk('problem');
    else if (/quiet|done|finished/.test(low)) gAsk('quiet');
    else if (/wait|all|everything|list|open/.test(low)) gAsk('wait');
    else L.push({ k: 'h', took: 'Nothing started.', text: 'I can hand you any of the ' + count('wait') + ' that wait, show who is working, or bring a ticket by its name. To change one, write in its own card.' });
    ui.bottom.main = true; render();
  }
  function gCard(e) {
    const it = T[e.id]; const up = it.parent ? T[it.parent] : null; const s = stateOf(it);
    const since = logLines(it, e.from, { card: true });
    const lastH = it.chat.slice(0, e.from).reverse().find((m) => m.k === 'h' && m.text); const lastR = it.chat.slice(0, e.from).reverse().find((m) => m.k === 'res' && !m.gone);
    const intro = (lastH ? '<article class="chat-answer chat-message">' + says(lastH.text, it) + '</article>' : '') + (lastR ? resLine(it, lastR, { card: true }) : '');
    const st = it.state; const writing = ui.g.write === it.id;
    const foot = '<button type="button" class="btn outline sm"' + act('gwrite', it.id) + ' aria-expanded="' + writing + '">' + ic('comment', 14) + 'Write about this</button><button type="button" class="btn ghost sm"' + act('go', it.id) + '>Open' + ic('chevron-right', 14) + '</button><span class="grow"></span>' +
      (st === 'work' ? '<button type="button" class="btn ghost sm"' + act('stop', it.id) + '>' + ic('stop', 14) + 'Stop</button>' : '') +
      ((st === 'ask' || st === 'look' || st === 'problem') && !it.later ? '<button type="button" class="btn ghost sm"' + act('later', it.id) + '>Later</button>' : '') +
      (canDone(it) ? '<button type="button" class="btn ghost sm"' + act('done', it.id) + '>' + ic('check', 14) + 'Done</button>' : '');
    return '<article class="card d-gcard" data-st="' + s.st + '" data-card="' + it.id + '"><header class="d-gcard-h"><span class="avatar chat-avatar d-kindpic" aria-hidden="true"><span class="ic-wrap">' + kindIcon(it) + '</span></span>' +
      '<div class="d-gcard-t"><h2 class="truncate">' + esc(it.title) + '</h2><span class="meta truncate">' + esc((up ? up.title + ' · ' : '') + (it.kind === 'space' ? 'Space' : it.key || 'Chat')) + '</span></div></header>' +
      stateLine(it, st === 'ask' && it.holds ? low1(it.holds).replace(/\.$/, '') : '') + '<div class="d-gcard-b">' + intro + since + '</div>' + askDock(it, { card: true }) +
      '<footer class="d-gcard-f">' + foot + '</footer>' + (writing ? composer(it.id, 'Message about ' + it.title, 'Write about ' + it.title, true) : '') + '</article>';
  }
  function gEntry(e, i, last) {
    if (e.k === 'me') return '<article class="thread-line msg-row mine chat-message chat-out"><div class="chat-mine"><div class="msg-bubble"><div class="thread-line-text chat-message-text">' + esc(e.text) + '</div><span class="msg-time">' + esc(e.t) + '</span></div></div></article>';
    if (e.k === 'h') return '<article class="chat-answer chat-message">' + (e.took ? '<p class="d-took">' + esc(e.took) + '</p>' : '') + (e.text ? says(e.text) : '') +
      (e.btn && i > last ? '<button type="button" class="btn outline sm d-offer"' + act('gwrite', e.btn.id, 'on') + '>' + esc(e.btn.label) + '</button>' : '') +
      (e.chips ? '<div class="d-chips">' + [['work', count('work') + ' working'], ['problem', count('problem') + ' stopped by a problem'], ['quiet', count('quiet') + ' quiet'], ['wait', 'All ' + count('wait') + ' that wait']].map((c) => '<button type="button" class="btn ghost sm"' + act('gask', null, c[0]) + '>' + c[1] + '</button>').join('') + '</div>' : '') +
      (e.rows && e.rows.length ? '<ul class="d-rows d-rows--tickets d-grows">' + e.rows.map((id) => { const k = T[id]; const s = stateOf(k); return '<li><button type="button" class="d-trow"' + act('go', id) + '>' + mark(s.st) + '<span class="d-trow-t"><strong class="truncate">' + esc(k.title) + '</strong><span class="meta"' + (k.state === 'work' ? ' data-live="' + id + '"' : '') + '>' + esc(rowWhy(k)) + '</span></span>' + ic('chevron-right', 14) + '</button></li>'; }).join('') + '</ul>' : '') + '</article>';
    if (e.k === 'card') {
      if (i === last) return gCard(e);
      const it = T[e.id]; const s = stateOf(it); // a card you had in hand folds to one line
      return '<button type="button" class="d-trow d-gline"' + act('go', e.id) + '>' + mark(s.st) + '<span class="d-gline-t truncate"><strong>' + esc(it.title) + '</strong><span class="meta"> · ' + esc(low1(rowWhy(it))) + '</span></span><span class="meta">Open</span>' + ic('chevron-right', 14) + '</button>';
    }
    return '';
  }
  /* o: h, back. One box at a time: while a card's own box is open, the main box is one quiet line. */
  function homePart(o) {
    const L = ui.g.log; const last = L.map((e) => e.k).lastIndexOf('card'); const cur = last >= 0 ? T[L[last].id] : null;
    const s = ui.strip && cur && ui.strip.id === cur.id ? ui.strip : null; const n = count('wait');
    const lead = cur ? '<div class="d-strip d-gnext">' + (s ? '<span class="d-strip-t" role="status">' + ic('check', 14) + esc(s.text) + '</span>' + (s.undo ? '<button type="button" class="btn ghost xs d-inline"' + act(s.undo, cur.id) + '>Undo</button>' : '') : '') +
      (n && (s || ui.handled) ? '<span class="meta d-strip-n">' + n + ' left</span>' : '') + '<span class="grow"></span>' + leads(cur.id, 'ghand') + '</div>' : '';
    const writing = cur && ui.g.write === cur.id;
    return '<div class="chat-page d-chat d-home" data-chat="main"><div class="chat-main">' +
      '<header class="chat-thread-head d-head"><div class="chat-head-top">' + (o.back ? '<button type="button" class="btn ghost sm d-back"' + act(o.back[0]) + '>' + ic('chevron-left', 14) + esc(o.back[1]) + '</button>' : '') +
      '<span class="avatar chat-avatar chat-helper-pic" aria-hidden="true"><span class="ic-wrap">' + ic('spark') + '</span></span><div class="chat-head-text"><' + o.h + ' class="truncate" id="d-title" tabindex="-1">Your helper</' + o.h + '>' +
      '<div class="d-head-meta"><p class="d-state" data-st="' + (n ? 'you' : 'quiet') + '">' + mark(n ? 'you' : 'quiet') + '<span><strong data-count="wait">' + (n ? plural(n, 'waits', 'wait') + ' for you' : 'Nothing waits') + '</strong> · ' + count('work') + ' working</span></p></div></div></div></header>' +
      '<div class="chat-log" role="log" aria-live="polite" aria-label="Messages" data-log="main" tabindex="0">' + L.map((e, i) => gEntry(e, i, last)).join('') + lead + '</div>' +
      '<div class="chat-composer-area d-dock">' + (ui.fresh.length && DRAFT === 'g' ? '<div class="d-strip">' + newPill() + '<span class="meta">finished while you were here</span></div>' : '') +
      (writing ? '<button type="button" class="d-mainline"' + act('gwrite', cur.id, 'off') + '>' + ic('spark', 14) + '<span>Ask your helper something else</span></button>' : composer('main', 'Message to your helper', 'Ask your helper, or name a ticket')) + '</div></div></div>';
  }

  /* ================= what leads to the next thing: the only part that differs ================= */
  /* E: everything in one place. The list leads; its first row is the chat with your helper. */
  function layoutE() {
    const list = '<aside class="chat-page d-list" aria-label="Chat">' + listPart({ h: 'h1', title: 'Chat', main: true }) + '</aside>';
    if (ui.sel === 'main') { const cur = T[lastCard()]; return '<section class="d-app dE" data-view="' + ui.view + '"' + attrs(cur) + '>' + list + homePart({ h: 'h2', back: ['list', 'Chat'] }) + (cur ? panel(cur) : '') + '</section>'; }
    const it = T[ui.sel];
    /* on a phone the way on always stands above the box */
    const bar = () => '<div class="d-ebar">' + (count('wait') ? '<span class="d-ebar-n">' + mark('you') + '<span data-count="bar">' + esc(countWords()) + '</span></span><span class="grow"></span>' + nextBtn(nextOf(it.id)) : '<span class="d-end">' + esc(endLine()) + '</span>') + '</div>';
    return '<section class="d-app dE" data-view="' + ui.view + '"' + attrs(it) + '>' + list + chatPart(it, { h: 'h2', back: ['list', 'Chat'], backNew: true, lead: () => leads(it.id), bar }) + panel(it) + '</section>';
  }

  /* F: the page leads. No list in sight: a slim bar under every page, and the whole list one click away. */
  function layoutF() {
    const it = T[ui.sel]; const nx = nextOf(it.id); const pv = prevOf(it.id); const n = count('wait');
    const bar = '<div class="d-fbar" role="group" aria-label="What waits for you">' + (n ? '<span class="d-fbar-turn">' + mark('you') + '<strong data-count="bar"><span class="d-cnt-long">' + esc(countWords()) + '</span><span class="d-cnt-short">' + n + (ui.handled ? ' left' : ' wait') + '</span></strong></span>' : '') +
      (n ? '<button type="button" class="btn ghost sm d-fbar-back"' + (pv ? act('go', pv) + ' title="' + esc(T[pv].title) + '"' : ' disabled') + ' aria-label="Back' + (pv ? ': ' + esc(T[pv].title) : '') + '">' + ic('chevron-left', 14) + '<span class="d-fbar-w">Back</span></button>' + nextBtn(nx)
        : '<span class="d-end">' + esc(endLine()) + '</span>') +
      newPill() + '<span class="grow"></span>' +
      '<button type="button" class="btn ghost sm d-fbar-work"' + act('sheet', it.id, 'all-work') + '>' + count('work') + ' working</button>' +
      '<button type="button" class="btn ghost sm d-fbar-all"' + act('sheet', it.id, 'all') + ' aria-haspopup="dialog" aria-expanded="' + (ui.sheet === 'all') + '">' + ic('list', 14) + 'All</button></div>';
    const sheet = ui.sheet === 'all' ? '<div class="d-scrim"' + act('closesheet') + '></div><div class="chat-page d-list d-all" role="dialog" aria-modal="true" aria-label="All conversations">' + listPart({ h: 'h2', title: 'All', close: true }) + '</div>' : '';
    return '<section class="d-app dF"' + attrs(it) + '>' + chatPart(it, { h: 'h1' }) + panel(it) + bar + sheet + '</section>';
  }

  /* G: your helper leads. Home is the chat with your main helper; it hands you one thing at a time. */
  function layoutG() {
    if (ui.g.at) {
      const it = T[ui.g.at]; const n = count('wait');
      return '<section class="d-app dG"' + attrs(it) + '>' + chatPart(it, { h: 'h1', back: ['home', 'Your helper'], backAlways: true, backNew: true,
        lead: () => '<button type="button" class="btn outline sm d-next"' + act('home') + '>' + ic('chevron-left', 14) + '<span>Back to your helper</span></button>' }) + panel(it) + '</section>';
    }
    const cur = T[lastCard()];
    return '<section class="d-app dG" data-home' + attrs(cur) + '>' + homePart({ h: 'h1' }) + (cur ? panel(cur) : '') + '</section>';
  }

  /* ================= drawing ================= */
  const LAYOUT = { e: layoutE, f: layoutF, g: layoutG };
  let down = false, pending = false; // never swap the page under a finger: a click that spans a redraw would be lost
  root.addEventListener('pointerdown', () => { down = true; }, true);
  ['pointerup', 'pointercancel'].forEach((n) => window.addEventListener(n, () => { down = false; if (pending) { pending = false; setTimeout(render, 0); } }, true));
  const selOf = (el) => '[data-act="' + el.dataset.act + '"]' + (el.dataset.id ? '[data-id="' + el.dataset.id + '"]' : '') + (el.dataset.arg ? '[data-arg="' + el.dataset.arg + '"]' : '');
  const keep = {}; // where each list and chat was scrolled to: coming back keeps the place
  function render(focusSel) {
    if (down) { pending = true; return; }
    const a = document.activeElement; const inRoot = a && root.contains(a);
    const fk = focusSel ? { sel: focusSel } : !inRoot ? null : a.dataset.text ? { id: a.id, s: a.selectionStart, e: a.selectionEnd } : a.dataset.act ? { sel: selOf(a) } : a.id ? { id: a.id } : { lost: true };
    root.querySelectorAll('[data-log],[data-scroll]').forEach((el) => { if (!el.getClientRects().length) return; const k = el.dataset.log ? 'l' + el.dataset.log : 's' + el.dataset.scroll; keep[k] = el.scrollTop; if (el.dataset.log && el.scrollHeight - el.scrollTop - el.clientHeight < 24) ui.bottom[el.dataset.log] = true; });
    root.innerHTML = LAYOUT[DRAFT]();
    root.querySelectorAll('[data-log]').forEach((el) => { const id = el.dataset.log; if (ui.bottom[id] || keep['l' + id] == null) el.scrollTop = el.scrollHeight; else el.scrollTop = keep['l' + id]; });
    root.querySelectorAll('[data-scroll]').forEach((el) => { const k = 's' + el.dataset.scroll; if (keep[k] != null) el.scrollTop = keep[k]; });
    ui.bottom = {};
    if (ui.jump) { const h = root.querySelector('.d-list-rows .d-sec[data-grp="' + ui.jump + '"]') || (ui.jump === 'ask' ? root.querySelector('.d-list-rows .d-sec[data-grp="look"]') : null); if (h) { const box = h.closest('.d-list-rows'); box.scrollTop = h.offsetTop - box.offsetTop; } ui.jump = null; }
    if (fk) {
      let el = fk.id ? document.getElementById(fk.id) : fk.sel ? root.querySelector(fk.sel) : null;
      if (el && (el.disabled || !el.getClientRects().length)) el = null;
      if (!el) el = phone() ? document.getElementById('d-title') : root.querySelector('.d-dock textarea') || document.getElementById('d-title');
      if (el) { el.focus({ preventScroll: true }); if (fk.s != null) { try { el.setSelectionRange(fk.s, fk.e); } catch (err) { /* not a text field */ } } }
    }
    frame();
  }
  /* the menu count, the crumb, which menu entry is the current one; in E the phone's tab bar steps away inside a chat */
  function frame() {
    const n = count('wait'); const it = T[DRAFT === 'g' ? ui.g.at || '' : ui.sel];
    document.querySelectorAll('[data-d-count]').forEach((c) => { c.textContent = n; c.hidden = n === 0; c.title = plural(n, 'waits', 'wait') + ' for you'; c.setAttribute('aria-label', c.title); });
    const crumb = document.getElementById('crumb');
    const where = !it ? 'Home' : it.kind === 'space' ? 'Spaces › ' + it.title : it.kind === 'chat' ? 'Chats' : 'Tickets › ' + it.key;
    if (crumb) crumb.textContent = DRAFT === 'e' ? 'Chat' : DRAFT === 'g' ? (it ? 'Home › ' + (it.key || it.title) : 'Home') : where;
    if (DRAFT === 'f') document.querySelectorAll('[data-d-nav]').forEach((a) => { const on = a.dataset.dNav === (it.kind === 'space' ? it.id : it.kind === 'chat' ? '' : 'tickets'); if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
    document.body.toggleAttribute('data-d-inchat', DRAFT === 'e' && ui.view === 'chat');
    const tb = document.querySelector('.topbar'); if (tb) document.body.style.setProperty('--d-top', Math.round(tb.getBoundingClientRect().bottom) + 'px'); // a top bar that wraps on a narrow phone still leaves the box on screen
  }

  /* ================= every chat has its own address: #PIL-21. The browser's Back works. ================= */
  const slug = (id) => id === 'main' ? 'helper' : !T[id] ? '' : T[id].kind === 'ticket' || T[id].kind === 'epic' ? T[id].key : T[id].kind === 'space' ? T[id].title.replace(/\s+/g, '-') : id;
  const bySlug = (h) => h.toLowerCase() === 'helper' ? 'main' : ALL.find((id) => slug(id).toLowerCase() === h.toLowerCase());
  function addr(id, swap) {
    const h = id ? '#' + slug(id) : ''; if ((location.hash || '') === h) return;
    try { history[swap ? 'replaceState' : 'pushState'](null, '', location.pathname + location.search + h); } catch (err) { /* a file opened from disk */ }
  }
  function fromAddr() {
    const id = bySlug(decodeURIComponent(location.hash.slice(1)));
    if (id && (id !== 'main' || DRAFT === 'e')) return go(id, true);
    ui.sheet = null; ui.strip = null;
    if (DRAFT === 'g') { ui.g.at = null; return render('#box-main'); }
    if (DRAFT === 'e') { if (phone()) { ui.view = 'list'; return render(); } return go('main', true); }
    go(START, true);
  }
  window.addEventListener('popstate', fromAddr);

  /* ================= what a click does ================= */
  function go(id, still) {
    if (!T[id] && !(id === 'main' && DRAFT === 'e')) return;
    const prev = DRAFT === 'g' ? ui.g.at : ui.sel;
    ui.from = T[id] && T[prev] && under(T[id]).includes(T[prev]) ? { at: id, id: prev } : ui.from && ui.from.at === id ? ui.from : null;
    ui.sheet = null; ui.strip = null; ui.arm = null; ui.sel = id; ui.bottom[id] = true; ui.view = 'chat';
    if (DRAFT === 'g') ui.g.at = id;
    if (ui.fresh.includes(id)) { ui.fresh = ui.fresh.filter((x) => x !== id); }
    if (!still) addr(id);
    render(phone() ? '#d-title' : '#box-' + id);
  }
  function newChat() {
    const id = 'n' + ALL.length;
    add(id, 'chat', '', 'New chat', null, 'quiet', { chat: [{ k: 'note', text: '' }], hist: [['today ' + now(), 'You started a chat']], ans: 'Tell me a little more, and I look into it.' });
    T[id].chat = []; ui.order.push(id); ui.grp[id] = 'quiet'; go(id);
  }
  let opener = null;
  function openSheet(kind, from) { opener = from ? selOf(from) : null; ui.sheet = kind; render(kind === 'panel' ? '.d-panel-h .btn' : '.d-all .d-list-head .btn'); }
  function closeSheet() { if (!ui.sheet) return; ui.sheet = null; render(opener || '#d-title'); opener = null; }
  root.addEventListener('click', (ev) => {
    const b = ev.target.closest('[data-act]'); if (!b || b.disabled) return;
    const id = b.dataset.id, arg = b.dataset.arg;
    switch (b.dataset.act) {
      case 'go': go(id); break;
      case 'list': ui.view = 'list'; ui.strip = null; addr(null); render('.d-row[aria-current]'); break;
      case 'home': ui.g.at = null; ui.sheet = null; ui.strip = null; addr(null); render('#box-main'); break;
      case 'show': ui.resn[id] = +arg; ui.tab[id] = 'result'; if (drawer() && ui.sheet !== 'panel') openSheet('panel', b); else render(); break;
      case 'tab': ui.tab[id] = arg; render(); break;
      case 'sheet': if (arg === 'panel') openSheet('panel', b); else { ui.jump = arg === 'all-work' ? 'work' : null; openSheet('all', b); } break;
      case 'closesheet': closeSheet(); break;
      case 'jump': ui.jump = arg; render(); break;
      case 'fold': ui.fold[id + ':' + arg] = b.getAttribute('aria-expanded') !== 'true'; render(); break;
      /* the helper's screen, large: in the panel; on a phone in place, so the message box stays below it */
      case 'watch': ui.watch[id] = !ui.watch[id]; ui.bottom[id] = true; ui.bottom.main = true; if (phone()) render(); else { ui.tab[id] = ui.watch[id] ? 'watch' : null; if (ui.watch[id] && drawer()) openSheet('panel', b); else render(); } break;
      case 'stop': stop(id); break;
      case 'resend': resend(id, +arg); break;
      case 'later': T[id].later = true; strip(id, 'Later: it waits at the end of the line', 'unlater'); render(); break;
      case 'unlater': T[id].later = false; ui.strip = null; render(); break;
      case 'done': done(id); break;
      case 'undone': undone(id); break;
      case 'undo': undoChange(id, +arg); break;
      case 'offer': offer(id, +arg); break;
      case 'pick': pick(id, arg, b.dataset.ctx); break;
      case 'unpick': unpick(id); break;
      case 'arm': ui.arm = arg; render('[data-act="actgo"]'); break;
      case 'actgo': actGo(arg, b.dataset.ctx); break;
      case 'actno': actNo(arg, b.dataset.ctx); break;
      case 'takenew': takeNew(); break;
      case 'quiet': ui.quietOpen = !ui.quietOpen; render(); break;
      case 'newchat': newChat(); break;
      case 'gwrite': ui.g.write = arg === 'off' ? null : arg === 'on' ? id : ui.g.write === id ? null : id; ui.bottom.main = true; render(ui.g.write ? '#box-' + id : '#box-main'); break;
      case 'ghand': ui.g.log.push({ k: 'h', text: 'Here is the next one.' }); hand(id); render('#box-main'); break;
      case 'gask': gAsk(arg); render(); break;
    }
  });
  root.addEventListener('input', (ev) => { const t = ev.target; if (!t.dataset.text) return; ui.text[t.dataset.text] = t.value; const b = root.querySelector('[data-send="' + t.dataset.text + '"]'); if (b) b.dataset.state = t.value.trim() ? 'ready' : 'empty'; });
  const submit = (key) => (key === 'main' ? gSend() : send(key));
  root.addEventListener('keydown', (ev) => {
    const t = ev.target;
    if (ev.key === 'Escape' && ui.sheet) { ev.preventDefault(); return closeSheet(); }
    if (ev.key === 'Escape' && ui.arm) { ev.preventDefault(); ui.arm = null; return render(); }
    if (t.getAttribute && t.getAttribute('role') === 'tab' && (ev.key === 'ArrowRight' || ev.key === 'ArrowLeft')) { const n = ev.key === 'ArrowRight' ? t.nextElementSibling : t.previousElementSibling; if (n) { ev.preventDefault(); n.focus(); n.click(); } return; }
    if (t.dataset && t.dataset.text && ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); submit(t.dataset.text); }
  });
  root.addEventListener('submit', (ev) => { ev.preventDefault(); const f = ev.target.closest('[data-form]'); if (f) submit(f.dataset.form); });
  /* the spaces in the menu open their chat too */
  document.addEventListener('click', (ev) => { const a = ev.target.closest('[data-d-go]'); if (a) { ev.preventDefault(); go(a.dataset.dGo); } });

  /* ================= a state by address, for pictures ================= */
  /* ?s=start|asked|working|watch|result2|epic|answered|space|act|done|end|all|new, and for E also helper */
  function preset(s) {
    frozen = true;
    const open = (id) => { ui.sel = id; ui.view = 'chat'; if (DRAFT === 'g') ui.g.at = id; };
    const trip = () => { if (DRAFT === 'g') { ui.text.main = 'Show me the trip page'; gSend(); ui.g.write = 'trip'; } else open('trip'); };
    if (['asked', 'working', 'result2', 'done', 'new'].includes(s)) trip();
    if (['asked', 'working', 'result2', 'new'].includes(s)) send('trip', 'Is the night ferry cheaper?');
    if (s === 'working' || s === 'result2') { send('trip', 'Add a hotel near the port'); const w = run(T.trip); if (s === 'working') w.at = 2; else finishChange(T.trip, w); }
    if (s === 'watch') { open('p52'); ui.watch.p52 = true; ui.tab.p52 = 'watch'; if (drawer() && !phone()) ui.sheet = 'panel'; }
    if (s === 'epic') open('e40');
    if (s === 'answered') { if (DRAFT === 'g') pick('p44', 'a', 'p44', true); else { open('e40'); pick('p44', 'a', 'e40', true); } }
    if (s === 'space') open('shop');
    if (s === 'act') { open('p53'); ui.arm = 'q:p53'; }
    if (s === 'done') done('trip');
    if (s === 'end') { // all seven, one after the other
      pick('p44', 'a', 'p44', true); pick('p53', 'send', 'p53', true); pick('p73', 'out', 'p73', true); pick('p30', 'b', 'p30', true);
      if (DRAFT === 'g') { ['p53', 'p73', 'p30', 'trip', 'shop', 'p71'].forEach((id) => hand(id)); } else open('p71');
      ['trip', 'shop', 'p71'].forEach((id) => done(id));
    }
    if (s === 'helper' && DRAFT === 'e') { ui.sel = 'main'; ui.view = 'chat'; }
    if (s === 'all') { if (DRAFT === 'e') ui.view = 'list'; else if (DRAFT === 'f') ui.sheet = 'all'; else gAsk('wait'); }
    if (s === 'new') finishOther('p74');
    frozen = s === 'working';
  }
  const START = DRAFT === 'e' ? 'main' : 'trip';
  sortList();
  ui.g.log.push({ k: 'h', text: 'Good morning, Anna. 7 wait for you, 4 of them hold up work. I hand you one at a time, those first.', chips: true });
  hand('p44'); ui.sel = DRAFT === 'g' ? 'p44' : START;
  if (DRAFT === 'e' && phone()) ui.view = 'list'; // on a phone E opens on the list
  /* E at a normal screen: the menu is closed to its icons, so the list gets room and titles are readable */
  const rail = () => { const sh = document.querySelector('.shell'); if (!sh || DRAFT !== 'e') return; if (window.innerWidth < 1600 && !phone()) sh.dataset.side = 'rail'; else delete sh.dataset.side; };
  rail();
  const s = new URLSearchParams(location.search).get('s');
  if (s && s !== 'start') preset(s);
  const h0 = bySlug(decodeURIComponent(location.hash.slice(1)));
  if (h0 && (h0 !== 'main' || DRAFT === 'e')) { ui.sel = h0; ui.view = 'chat'; if (DRAFT === 'g') ui.g.at = h0; }
  else addr(DRAFT === 'g' ? ui.g.at : DRAFT === 'e' && ui.view === 'list' ? null : ui.sel, true);
  render();
  const stick = () => root.querySelectorAll('[data-log]').forEach((el) => { el.scrollTop = el.scrollHeight; });
  window.addEventListener('load', stick); if (document.fonts && document.fonts.ready) document.fonts.ready.then(stick);
  if (!frozen) setInterval(liveTick, LIVE_MS);
  let wasDrawer = drawer(), wasPhone = phone();
  window.addEventListener('resize', () => { rail(); frame(); if (wasDrawer === drawer() && wasPhone === phone()) return; wasDrawer = drawer(); wasPhone = phone(); if (ui.sheet === 'panel' && !drawer()) ui.sheet = null; render(); });
  window.d7008s = { T, ALL, ui, count, queue }; // for the click-through script
})();
