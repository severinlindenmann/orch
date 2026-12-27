/* orch iPhone app mockup (visual source of truth; owner picked ORCH-2516 draft A, 29 Nov 2026). Demo data only, no network. */
(function () {
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

/* ---------- icons ---------- */
const P = {
  back: '<path d="M15 4l-8 8 8 8"/>',
  download: '<path d="M12 4v14M6 12l6 6 6-6"/>', next: '<path d="M9 5l7 7-7 7"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
  compose: '<path d="M12 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-6"/><path d="M18.5 3.5l2 2L12 14l-3 1 1-3z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>',
  send: '<path d="M4 12l16-8-6 16-3-6z"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7"/>',
  checks: '<path d="M2 12.5l4.5 4.5L15 8"/><path d="M11 16l1.5 1.5L22 8"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  alert: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5v5.5M12 16.5v.2"/>',
  file: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  image: '<rect x="3.5" y="5" width="17" height="14" rx="2"/><circle cx="9" cy="10" r="1.6"/><path d="M4 17l5-4 4 3 3-2 4 3"/>',
  play: '<path d="M8 5l11 7-11 7z" fill="currentColor"/>',
  pause: '<path d="M8 5v14M16 5v14"/>',
  eyeoff: '<path d="M3 3l18 18"/><path d="M10.6 5.100A9.800 9.800 0 0 1 12 5c5 0 8.500 4 9.500 7a13 13 0 0 1-2.500 3.900M6.500 6.500A13 13 0 0 0 2.500 12c1 3 4.500 7 9.500 7a9.600 9.600 0 0 0 4.500-1.200"/>',
  belloff: '<path d="M6 16V11a6 6 0 0 1 9-5.2M18 11v5l1.5 2H9"/><path d="M10 20a2 2 0 0 0 4 0M4 4l16 16"/>',
  bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
  users: '<circle cx="9" cy="9" r="3.2"/><path d="M3 19a6 6 0 0 1 12 0"/><circle cx="17" cy="8" r="2.5"/><path d="M16.5 13.2A5 5 0 0 1 21 18"/>',
  userplus: '<circle cx="10" cy="9" r="3.2"/><path d="M4 19a6 6 0 0 1 12 0M19 7v6M16 10h6"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8"/>',
  chats: '<path d="M4 6a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2H9l-4 3v-3.5A2 2 0 0 1 4 11z"/><path d="M19 9a2 2 0 0 1 1.5 2v4a2 2 0 0 1-1 1.7V20l-3.500-3H12"/>',
  key: '<circle cx="8" cy="15" r="3.5"/><path d="M10.500 12.500L19 4M15.500 7.500l2.500 2.500M18 5l2 2"/>',
  lock: '<rect x="5.500" y="10.500" width="13" height="9.500" rx="2"/><path d="M8.500 10.500V8a3.500 3.500 0 0 1 7 0v2.500"/>',
  share: '<path d="M12 15V4M8 7.500l4-4 4 4"/><path d="M6 11v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1v-8"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  sun: '<circle cx="12" cy="12" r="3.800"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.600 5.600L7 7M17 17l1.400 1.400M5.600 18.400L7 17M17 7l1.400-1.400"/>',
  keyboard: '<rect x="3" y="6.500" width="18" height="11" rx="2"/><path d="M7 10h.2M10.300 10h.2M13.600 10h.2M17 10h.2M8 14h8"/>',
  camera: '<path d="M4 8h3.500L9 6h6l1.500 2H20v11H4z"/><circle cx="12" cy="13" r="3.200"/>',
  offline: '<path d="M4 4l16 16M2.500 9a14 14 0 0 1 4-2.600M10 5.200A14 14 0 0 1 21.500 9M6 12.500a8.500 8.500 0 0 1 3-1.900M14 10.400a8.500 8.500 0 0 1 4 2.100M9.500 16a3.600 3.600 0 0 1 5 0"/><path d="M12 19.500v.2"/>',
  undo: '<path d="M8 5L4 9l4 4"/><path d="M4 9h10a5 5 0 0 1 0 10h-3"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor"/>',
  globe: '<circle cx="12" cy="12" r="8.500"/><path d="M3.500 12h17M12 3.500c3 3 3 14 0 17M12 3.500c-3 3-3 14 0 17"/>'
};
const ic = (n, c = '') => `<svg class="ic ${c}" viewBox="0 0 24 24" aria-hidden="true">${P[n]}</svg>`;

/* ---------- demo data ---------- */
const WS = [
  { id: 'orch', name: 'ORCH Development', ini: 'OD', hue: 'a', pre: 'ORCH', next: 2517 },
  { id: 'fern', name: 'Fernscout', ini: 'F', hue: 'b', pre: 'FERN', next: 27 },
  { id: 'mgmt', name: 'Management', ini: 'M', hue: 'c', pre: 'MGMT', next: 23 },
  { id: 'huber', name: 'Bakery Huber', ini: 'BH', hue: 'd', pre: 'BH', next: 5, offline: '08:12' },
  { id: 'pers', name: 'Personal', ini: 'P', hue: 'e', pre: 'ME', next: 1 }
];
const PEOPLE = {
  me: { id: 'me', name: 'You', ini: 'S', hue: 'a', person: true },
  anna: { id: 'anna', name: 'Anna Keller', ini: 'AK', hue: 'f', person: true }
};
const STATUS = { ask: 'Waiting for your answer', work: 'Helper is working', done: 'Finished', fresh: 'Not started', held: 'Waiting to send', refused: 'Not allowed' };

/* shared things: every one is a private link (publish); never a raw token in text */
const IT = {
  shot1: { t: 'img', name: 'Screenshot 1, Säntis trail', ph: 1, chat: 'fern-20', life: 'open until 6 Dec', from: 'fern', when: 'Today' },
  onpc1: { t: 'img', away: true, name: 'menu-open.jpg', ph: 3, chat: 'fern-20', life: '', from: 'fern', when: 'Today' },
  onpc2: { t: 'img', away: true, name: 'start-page-390.png', ph: 4, chat: 'fern-20', life: '', from: 'fern', when: 'Today' },
  walk: { t: 'pdf', badge: 'MP4', act: 'Play', name: 'Trail-walk.mp4', meta: '0:48 · 6 MB', chat: 'fern-20', life: '', from: 'fern', when: 'Today' },
  sheet: { t: 'pdf', badge: 'XLSX', act: 'Share', name: 'Test-devices.xlsx', meta: '18 KB · opens in another app', chat: 'fern-20', life: '', from: 'fern', when: 'Today' },
  onpc3: { t: 'pdf', away: true, badge: 'PDF', name: 'Offer-spring-fair.pdf', meta: '240 KB · on the computer', chat: 'fern-20', life: '', from: 'fern', when: 'Today' },
  notes: { t: 'pdf', name: 'Release-notes-1.4.pdf', meta: '2 pages · 84 KB', chat: 'fern-20', life: 'stays open', from: 'fern', when: 'Today' },
  test: { t: 'link', name: 'Mini GPS 1.4: test page', desc: 'Try the new version before it goes to the App Store.', ph: 2, chat: 'fern-20', life: 'open until 6 Dec', from: 'fern', when: 'Today' },
  shot2: { t: 'img', name: 'Screenshot 2, offline maps', ph: 3, chat: 'fern-20', life: 'open until 6 Dec', from: 'fern', when: 'Today', extra: true },
  shot3: { t: 'img', name: 'Screenshot 3, height profile', ph: 4, chat: 'fern-20', life: 'open until 6 Dec', from: 'fern', when: 'Today', extra: true },
  shot4: { t: 'img', name: 'Screenshot 4, dark mode', ph: 5, chat: 'fern-20', life: 'open until 6 Dec', from: 'fern', when: 'Today', extra: true },
  icon: { t: 'img', name: 'App icon, winter version', ph: 6, chat: 'fern-20', life: 'stays open', from: 'me', when: 'Yesterday', extra: true },
  store: { t: 'link', name: 'App Store page (draft)', desc: 'How the page will look with the new pictures.', ph: 4, chat: 'fern-20', life: 'open until 6 Dec', from: 'fern', when: 'Yesterday', extra: true },
  check: { t: 'pdf', name: 'Checkliste-Release.pdf', meta: '1 page · 31 KB', chat: 'fern-20', life: 'stays open', from: 'me', when: 'Yesterday', extra: true },
  oldshots: { t: 'pdf', name: 'Screenshots-1.3-alt.pdf', meta: '5 pages · 2.1 MB', chat: 'fern-20', ended: '14 Nov', from: 'fern', when: '7 Nov', extra: true },
  trail1: { t: 'img', name: 'Winterweg Ebenalp', ph: 5, chat: 'fern-18', life: 'stays open', from: 'fern', when: 'Yesterday' },
  trail2: { t: 'img', name: 'Seealpsee im Schnee', ph: 3, chat: 'fern-18', life: 'stays open', from: 'fern', when: 'Yesterday' },
  trail3: { t: 'img', name: 'Schäfler Grat', ph: 6, chat: 'fern-18', life: 'stays open', from: 'fern', when: 'Yesterday' },
  trail4: { t: 'img', name: 'Hütte Meglisalp', ph: 1, chat: 'fern-18', life: 'stays open', from: 'fern', when: 'Yesterday' },
  site: { t: 'link', name: 'fernscout.ch: winter page (preview)', desc: '12 new photos, not public yet.', ph: 5, chat: 'fern-18', life: 'open until 3 Dec', from: 'fern', when: 'Yesterday' },
  plan: { t: 'pdf', name: 'Backup-plan.pdf', meta: '3 pages · 120 KB', chat: 'mgmt-22', life: 'stays open', from: 'mgmt', when: 'Today' },
  price26: { t: 'pdf', name: 'Preisliste-2026.pdf', meta: '2 pages · 96 KB', chat: 'bh-4', ended: '14 Nov', from: 'huber', when: 'Yesterday' },
  price27: { t: 'pdf', name: 'Preisliste-2027-Entwurf.pdf', meta: '2 pages · 101 KB', chat: 'bh-4', life: 'open until 5 Dec', from: 'huber', when: 'Yesterday' },
  tafel: { t: 'img', name: 'Foto Preistafel', ph: 5, chat: 'bh-4', pending: true, life: 'not sent yet', from: 'me', when: 'Today' },
  scanshot: { t: 'img', name: 'What Fernscout sees when the app is refused', ph: 2, chat: 'orch-rule', life: 'open until 6 Dec', from: 'orch', when: 'Today' },
  scanlist: { t: 'pdf', name: 'Scan-refused-lines.pdf', meta: '2 pages · 48 KB', chat: 'orch-rule', life: 'stays open', from: 'orch', when: 'Today' },
  scanmd: { t: 'pdf', badge: 'MD', name: 'scan-refused-lines-2026-11-29.md', meta: '1 page · 6 KB', chat: 'orch-2512', life: 'stays open', from: 'orch', when: 'Today' },
  mock: { t: 'img', name: 'First sketch of the list', ph: 2, chat: 'orch-2516', life: 'open until 6 Dec', from: 'orch', when: 'Today' }
};

const QS = {
  q1: { type: 'mc', because: 'You open the workspace that wrote last nine times out of ten.', text: 'How should the Workspaces list be sorted?', opts: [{ l: 'Newest message first', sug: true }, { l: 'Alphabetical' }, { l: 'Unread first' }, { l: 'None of these', no: true }] },
  q2: { type: 'yn', text: 'Keep search at the top of the Workspaces list?', opts: [{ l: 'Yes' }, { l: 'No' }] },
  q3: { type: 'mc', text: 'What should a tap on a shared file do?', opts: [{ l: 'Open it inside the app', sug: true }, { l: 'Open it in Safari' }, { l: 'Ask every time' }, { l: 'None of these', no: true }] },
  q4: { type: 'free', text: 'What should stand under the app icon on the home screen?' },
  q5: { type: 'done', text: '12 winter photos are on the website preview, with German and English captions. Have a look at the pictures and the page above.', opts: [{ l: 'Looks good' }, { l: 'Ask for changes', free: true }, { l: 'No', no: true }] },
  q6: { type: 'yn', text: 'Start the test of the second server on Saturday night?', opts: [{ l: 'Yes' }, { l: 'No' }] },
  s1: { type: 'yn', key: 'FERN-34', ticket: 'Payments in the shop', time: '10:42', text: 'Which way to pay goes in first? Twint is what Swiss shops expect, Stripe is faster to build.', opts: [{ l: 'Twint first' }, { l: 'Stripe first' }] },
  s2: { type: 'yn', key: 'FERN-37', ticket: 'Launch mail', time: '11:05', text: 'Send the launch mail to all 1,240 customers on 10 January?', opts: [{ l: 'Yes' }, { l: 'No' }] }
};
// ORCH-4228: the open Spaces of a workspace. Each has one chat (its lead helper's); its questions belong to its tickets.
const SPACES = [
  { id: 'winter', space: true, ws: 'fern', title: 'Winter launch', icon: '⛷️', goal: 'Winter tours bookable in the shop by 15 January', facts: 'Ends 15 Jan · 9 open · 5 done · 3 helpers working', working: 3, time: '11:05', members: ['fern', 'me'], msgs: [
    { k: 'day', text: 'Today' },
    { k: 'text', from: 'fern', text: 'Three helpers are on it: the shop page, the pictures and the payments.', time: '10:40' },
    { k: 'q', from: 'fern', q: 's1', time: '10:42' },
    { k: 'text', from: 'me', text: 'Can you also make the picture page work without internet, for the screen in the shop?', time: '10:52', tick: 'read' },
    { k: 'text', from: 'fern', text: 'Yes. It is small. I send a helper on it as soon as the upload is done.', time: '10:53' },
    { k: 'report', from: 'fern', key: 'FERN-36', title: 'Picture page without internet', text: 'It is finished and in Review (4 of 4 steps done).', time: '11:04' },
    { k: 'q', from: 'fern', q: 's2', time: '11:05' },
    { k: 'working', text: 'Lead helper is working…' }] },
  { id: 'camp', space: true, ws: 'fern', title: 'Summer camp 2027', icon: '⛺️', goal: 'One week in Braunwald for 40 children', facts: '4 open · 1 helper working', working: 1, time: '', members: ['fern', 'me'], msgs: [] },
  { id: 'wengen', space: true, ws: 'huber', title: 'Second shop in Wengen', icon: '🥐', goal: 'Open the second shop on 1 February', facts: 'Ends 1 Feb · 3 open · 6 done', working: 0, time: 'Yesterday', members: ['huber', 'me'], msgs: [
    { k: 'day', text: 'Yesterday' },
    { k: 'text', from: 'huber', text: 'The rent contract is checked and the oven is ordered.', time: '16:20' }] }
];

const CHATS = [
  { id: 'orch-2516', ws: 'orch', key: 'ORCH-2516', title: 'iPhone app redo', status: 'ask', unread: 3, time: '10:42', hue: 'a', members: ['orch', 'me'], msgs: [
    { k: 'day', text: 'Today' },
    { k: 'text', from: 'me', text: 'The phone app should only show the chats, like WhatsApp. Workspaces first, then the chats. Nothing else.', time: '10:24', tick: 'read' },
    { k: 'text', from: 'orch', text: 'Understood. I will draw it first. A few quick questions so I do not guess.', time: '10:25' },
    { k: 'q', from: 'orch', q: 'q1', time: '10:26' },
    { k: 'item', from: 'orch', item: 'mock', text: 'First sketch, sorted the way you picked.', time: '10:38', at: 'sketch' },
    { k: 'q', from: 'orch', q: 'q2', time: '10:40', at: 'open' },
    { k: 'q', from: 'orch', q: 'q3', time: '10:41' },
    { k: 'q', from: 'orch', q: 'q4', time: '10:42' }
  ] },
  { id: 'orch-2467', ws: 'orch', key: 'ORCH-2467', title: 'Dashboard: fixes at phone width', status: 'work', unread: 0, time: '09:15', hue: 'c', members: ['orch', 'me'], msgs: [
    { k: 'day', text: 'Today' },
    { k: 'text', from: 'me', text: 'The ticket list is cut off on my phone. Please fix.', time: '09:02', tick: 'read' },
    { k: 'text', from: 'orch', text: 'I see it: the last column is too wide. Fixing it now.', time: '09:15' },
    { k: 'working', text: 'Helper is working: checking the page at phone width' }
  ] },
  { id: 'orch-2498', ws: 'orch', key: 'ORCH-2498', title: 'Merge line is slow on Mondays', status: 'done', unread: 0, time: 'Fri', hue: 'b', members: ['orch', 'me'], msgs: [
    { k: 'day', text: 'Friday' },
    { k: 'text', from: 'me', text: 'Why does everything wait so long on Monday mornings?', time: '08:40', tick: 'read' },
    { k: 'text', from: 'orch', text: 'Too many checks started at the same time. They now run in groups. Monday should be about twice as fast.', time: '11:05' },
    { k: 'text', from: 'me', text: 'Danke!', time: '11:20', tick: 'read' }
  ] },
  { id: 'fern-20', ws: 'fern', key: 'FERN-20', title: 'Mini GPS: App Store release', status: 'work', unread: 2, time: '10:36', hue: 'b', members: ['fern', 'me'], msgs: [
    { k: 'day', text: 'Yesterday' },
    { k: 'text', from: 'me', text: 'Bitte Mini GPS 1.4 in den App Store bringen. Die Screenshots sind noch die alten.', time: '16:02', tick: 'read' },
    { k: 'text', from: 'fern', text: 'Mach ich. I will make new screenshots, write the release notes and upload the new version.', time: '16:03' },
    { k: 'text', from: 'me', text: 'Release notes in German and English please.', time: '16:05', tick: 'read' },
    { k: 'voice', from: 'me', id: 'v1', dur: 14, text: 'Und schau bitte, dass die Karte im ersten Screenshot den Wanderweg am Säntis zeigt, nicht Zürich.', time: '16:06', tick: 'read', at: 'voice' },
    { k: 'text', from: 'fern', text: 'Verstanden: Säntis statt Zürich im ersten Bild.', time: '16:07' },
    { k: 'day', text: 'Today' },
    { k: 'steps', from: 'fern', time: '10:12', steps: [['New screenshots', 2], ['Release notes in German and English', 2], ['Upload the new version', 2], ['Check by Apple', 1], ['Release in the App Store', 0]] },
    { k: 'item', from: 'fern', item: 'shot1', text: 'New first screenshot, with the Säntis trail.', time: '10:20', at: 'files' },
    { k: 'item', from: 'fern', item: 'notes', time: '10:31' },
    { k: 'item', from: 'fern', item: 'test', text: 'Here you can try version 1.4 yourself.', time: '10:34' },
    { k: 'text', from: 'me', text: 'Sieht gut aus. Wie lange braucht Apple?', time: '10:35', tick: 'deliv' },
    { k: 'text', from: 'fern', text: 'Usually one day. I will write here as soon as Apple answers.', time: '10:36' },
    { k: 'working', text: 'Helper is working: Check by Apple' }
  ] },
  { id: 'fern-18', ws: 'fern', key: 'FERN-18', title: 'Winter trail photos for the website', status: 'ask', unread: 1, time: 'Yesterday', hue: 'e', members: ['fern', 'me'], msgs: [
    { k: 'day', text: 'Yesterday' },
    { k: 'text', from: 'me', text: 'Die neuen Winterfotos vom Alpstein bitte auf die Website, mit kurzen Bildtexten.', time: '14:10', tick: 'read' },
    { k: 'album', from: 'fern', items: ['trail1', 'trail2', 'trail3', 'trail4'], more: 8, text: '12 photos, cut to the same size.', time: '17:42' },
    { k: 'item', from: 'fern', item: 'site', time: '17:44' },
    { k: 'q', from: 'fern', q: 'q5', time: '17:45' }
  ] },
  { id: 'fern-21', ws: 'fern', key: 'FERN-21', title: 'Newsletter Dezember', status: 'fresh', unread: 0, time: 'Wed', hue: 'd', members: ['fern', 'me'], msgs: [
    { k: 'day', text: 'Wednesday' },
    { k: 'text', from: 'me', text: 'Newsletter für Dezember: Winterwege, Mini GPS 1.4, Öffnungszeiten der Hütten.', time: '18:30', tick: 'read' },
    { k: 'text', from: 'fern', text: 'Entwurf kommt morgen. Ich sende nichts an Kunden, bevor du Ja sagst.', time: '18:32' },
    { k: 'text', from: 'me', id: 'f1', text: 'Schick ihn gleich an alle 2400 Adressen.', time: '18:40', tick: 'fail', why: 'Fernscout refused this message' }
  ] },
  { id: 'mgmt-22', ws: 'mgmt', key: 'MGMT-22', title: 'Backup relay + publish', status: 'work', unread: 1, time: '09:58', hue: 'c', members: ['mgmt', 'orch', 'me', 'anna'], msgs: [
    { k: 'day', text: 'Yesterday' },
    { k: 'sys', text: 'You started this chat with Management' },
    { k: 'text', from: 'me', text: 'We need a second copy of relay and publish in case the first server is down. Plan first, please.', time: '15:12', tick: 'read' },
    { k: 'text', from: 'mgmt', text: 'Plan: a second small server that takes over when the first one does not answer. For the software part I need ORCH Development.', time: '15:20' },
    { k: 'sys', text: 'You added ORCH Development' },
    { k: 'text', from: 'orch', text: 'I can prepare the install steps. One thing is not mine to decide: the monthly cost of about CHF 12.', time: '15:31' },
    { k: 'sys', text: 'You added Anna Keller' },
    { k: 'day', text: 'Today' },
    { k: 'text', from: 'anna', text: 'CHF 12 pro Monat ist ok. Bitte beim gleichen Anbieter wie bisher.', time: '09:41' },
    { k: 'item', from: 'mgmt', item: 'plan', text: 'The plan with Anna\'s point in it.', time: '09:50' },
    { k: 'text', from: 'me', text: 'Gut. ORCH, bitte Schritte vorbereiten.', time: '09:52', tick: 'read' },
    { k: 'text', from: 'orch', text: 'The install steps are ready. Order and test go on in the chat Second server (MGMT-24).', time: '09:58' }
  ] },
  { id: 'mgmt-19', ws: 'mgmt', key: 'MGMT-19', title: 'Server costs November', status: 'done', unread: 0, time: 'Mon', hue: 'f', members: ['mgmt', 'me'], msgs: [
    { k: 'day', text: 'Monday' },
    { k: 'text', from: 'me', text: 'Was haben die Server im November gekostet?', time: '08:05', tick: 'read' },
    { k: 'text', from: 'mgmt', text: 'CHF 41.80 in total, CHF 6 less than in October because the old server is gone.', time: '08:07' }
  ] },
  { id: 'bh-4', ws: 'huber', key: 'BH-4', title: 'Price list 2027 for the bakery', status: 'held', unread: 0, time: '08:31', hue: 'd', members: ['huber', 'me'], msgs: [
    { k: 'day', text: 'Yesterday' },
    { k: 'text', from: 'me', text: 'Preisliste 2027: alle Brote plus 4 %, Gipfeli bleiben gleich.', time: '17:20', tick: 'read' },
    { k: 'item', from: 'huber', item: 'price26', text: 'Last year\'s list to compare.', time: '17:24' },
    { k: 'item', from: 'huber', item: 'price27', text: 'Draft for 2027 with your numbers.', time: '17:40' },
    { k: 'day', text: 'Today' },
    { k: 'text', from: 'me', text: 'Zopf bitte auf CHF 6.80 setzen.', time: '08:29', tick: 'wait' },
    { k: 'item', from: 'me', item: 'tafel', text: 'So sieht die Tafel im Laden heute aus.', time: '08:30', tick: 'wait' },
    { k: 'text', from: 'me', text: 'Und druckfertig als PDF, A4 quer.', time: '08:31', tick: 'wait' }
  ] },
  { id: 'bh-3', ws: 'huber', key: 'BH-3', title: 'Öffnungszeiten Weihnachten', status: 'done', unread: 0, time: 'Tue', hue: 'e', members: ['huber', 'me'], msgs: [
    { k: 'day', text: 'Tuesday' },
    { k: 'text', from: 'me', text: 'Bitte Aushang für die Festtage: 24. bis 13 Uhr, 25. und 26. zu.', time: '11:02', tick: 'read' },
    { k: 'text', from: 'huber', text: 'Der Aushang ist fertig und liegt im Ordner Laden.', time: '11:30' }
  ] }
];

/* ---------- state ---------- */
const state = {
  ans: { q1: { opt: 0, text: 'Newest message first', time: '10:31' } },
  mute: { 'mgmt-19': true }, muteAll: false, lang: 'Automatic',
  reply: null, play: null, playPos: 0, sheet: null, kb: false, menu: null, deskRead: null, open: {}, deskTab: 'media', deskView: null, lastChat: 'orch-2301',
  rec: null, added: false, pasted: false, helper: {}, noted: null,
  hidden: {}, hiddenOpen: false, swipe: null, wsMenu: null // Read all and Hide on this phone (ORCH-6215)
};
const DESK = document.body.classList.contains('w-desk');
let depth = 0, goingBack = false, fromIndex = false, replacing = false, timers = [];

const ws = id => WS.find(w => w.id === id);
const chat = id => CHATS.find(c => c.id === id) || SPACES.find(s => s.id === id);
const chatsOf = id => CHATS.filter(c => c.ws === id);
const who = id => PEOPLE[id] || ws(id);
const multi = c => c.members.length > 2;
const now = () => '9:41';
const av = (o, cls = '') => `<span class="w-av w-hue-${o.hue} ${cls}">${o.glyph ? ic(o.glyph) : esc(o.ini)}</span>`;
const chatAv = (c, cls = '') => av({ hue: c.hue, ini: c.title[0].toUpperCase(), glyph: multi(c) ? 'users' : null }, cls);

function tick(t) {
  if (t === 'read') return `<span class="w-tk w-read" aria-label="Read">${ic('checks')}</span>`;
  if (t === 'deliv') return `<span class="w-tk" aria-label="Delivered">${ic('checks')}</span>`;
  if (t === 'sent') return `<span class="w-tk" aria-label="Sent">${ic('check')}</span>`;
  if (t === 'wait') return `<span class="w-tk" aria-label="Waiting to send">${ic('clock')}</span>`;
  if (t === 'fail') return `<span class="w-tk w-bad" aria-label="Not sent">${ic('alert')}</span>`;
  return '';
}
function msgText(m) {
  if (m.k === 'q') return QS[m.q].text;
  if (m.k === 'item') return (m.text ? m.text + ' ' : '') + IT[m.item].name;
  if (m.k === 'md') return (m.summary ? m.summary + ' ' : '') + plain(m.text);
  if (m.k === 'cmd' || m.k === 'mycmd') return m.title + ' ' + (m.summary || '');
  if (m.k === 'text' || m.k === 'voice' || m.k === 'album') return m.text || '';
  return '';
}
function lastMsg(c) {
  for (let i = c.msgs.length - 1; i >= 0; i--) if (!['day', 'sys', 'note'].includes(c.msgs[i].k)) return c.msgs[i];
  return null;
}
function preview(c, quiet) {
  let m = lastMsg(c);
  if (m && m.k === 'working' && quiet) m = [...c.msgs].reverse().find(x => !['day', 'sys', 'note', 'working'].includes(x.k)) || m;
  if (!m) return '';
  if (m.k === 'working') return `<span class="w-typing">working…</span>`;
  const mine = m.from === 'me' ? tick(m.tick) : '';
  const name = multi(c) && m.from !== 'me' ? esc(who(m.from).name) + ': ' : '';
  if (m.k === 'voice') return `${mine}${ic('mic', 'w-pi')}Voice message (0:${String(m.dur).padStart(2, '0')})`;
  if (m.k === 'item') { const it = IT[m.item]; return `${mine}${name}${ic(it.t === 'img' ? 'image' : it.t === 'pdf' ? 'file' : 'link', 'w-pi')}${esc(it.name)}`; }
  if (m.k === 'album') return `${mine}${ic('image', 'w-pi')}${esc(m.text)}`;
  if (m.k === 'md') return (who(m.from).ext ? 'From ' + esc(who(m.from).name) + ': ' : '') + esc(m.summary || plain(m.text).split('\n')[0]);
  if (m.k === 'cmd') return state.cmd[m.id] ? esc(cmdResult(m)) : `${esc(who(m.from).name)} ${m.ask ? 'asks you' : WANTS[m.what]}: ${esc(m.title)}`;
  if (m.k === 'mycmd') return `${tick(m.tick)}Start a ticket: ${esc(m.title)}`;
  if (m.k === 'q') { const a = state.ans[m.q]; return a ? `${tick('read')}${esc(a.text)}` : `${name}${esc(QS[m.q].title || QS[m.q].text)}`; }
  return `${mine}${name}${esc(m.text)}`;
}
const unreadOf = id => chatsOf(id).reduce((n, c) => n + c.unread, 0);
function newest(id) { return chatsOf(id)[0]; }

/* ---------- pieces ---------- */
const backLink = (href, label = '') => `<a class="w-back" data-back href="${href}" aria-label="Back">${ic('back')}${label ? `<span>${esc(label)}</span>` : ''}</a>`;
const searchField = (attrs = '') => `<label class="w-search">${ic('search')}<input type="search" placeholder="Search" aria-label="Search chats and messages" autocomplete="off" ${attrs}></label>`;
const toggle = (on, act, label) => `<button class="w-sw ${on ? 'on' : ''}" role="switch" aria-checked="${on}" aria-label="${label}" data-act="${act}"><i></i></button>`;

/* ---------- screens: lists ---------- */
// ORCH-5922: what waits for you, from every workspace. Questions that hold up work, then results to check.
function needs() {
  const open = [...CHATS, ...SPACES].filter(c => !state.hidden[c.ws]).flatMap(c => c.msgs.filter(m => m.q && !state.ans[m.q]).map(m => ({ c, m, q: QS[m.q] })));
  if (state.nothing) return { holds: [], results: [] }; // the two sample states of the list: #/needs?nothing, #/needs?one
  return { holds: state.oneLook ? [] : open.filter(x => x.q.type !== 'done'), results: open.filter(x => x.q.type === 'done') };
}
function tabs(on) {
  const n = needs(), count = n.holds.length + n.results.length;
  const tab = (id, href, label, badge) => `<a href="${href}" class="${on === id ? 'on' : ''}">${label}${badge ? `<span class="w-ub">${badge}</span>` : ''}</a>`;
  return `<nav class="w-tabs">${tab('needs', '#/needs', 'Needs you', count)}${tab('tickets', '#/tickets', 'Tickets')}${tab('home', '#/', 'Workspaces')}${tab('inbox', '#/needs', 'Inbox')}</nav>`;
}
// one card that holds up work: on Needs you, and in the Needs you part of a Space
const needCard = ({ c, m, q }, inSpace) => `<div class="w-card w-need w-holds"><a href="#/${c.space ? 'space' : 'chat'}/${c.id}"><small class="w-warn">Question · ${inSpace ? q.key : `${esc(ws(c.ws).name)} · ${c.space ? esc(c.title) : c.key}`}</small><b>${esc(q.ticket || c.title)}</b></a><p>${esc(q.text)}</p>${whyLine(q)}<div class="w-needbtns">${(q.opts || []).filter(o => !o.no).map((o, i) => `<button class="w-btn ${o.sug || (!q.opts.some(x => x.sug) && !i) ? '' : 'w-ghost'}" data-act="ans" data-q="${m.q}" data-i="${i}">${esc(o.l)}</button>`).join('') || `<a class="w-btn w-ghost" href="#/${c.space ? 'space' : 'chat'}/${c.id}?reply=${m.q}">Reply</a>`}</div><div class="w-needfoot"><a href="#/${c.space ? 'space' : 'chat'}/${c.id}?reply=${m.q}">Write your own</a><button data-act="discard" data-q="${m.q}">Discard</button><time>${q.time || c.time}</time></div></div>`;
// ORCH-6361: why an answer is suggested. No reason, no line.
const whyLine = q => { const o = q.because && (q.opts || []).find(x => x.sug); return o ? `<p class="w-because"><b>Suggested: ${esc(o.l)}.</b> ${esc(q.because)}</p>` : ''; };
// ORCH-6361: a result that is one picture or page stands on its card, large enough to check. #/needs?one shows it.
const oneCard = ({ c, m, q }) => `<div class="w-card w-need"><a href="#/chat/${c.id}"><small>Result · ${esc(ws(c.ws).name)} · ${c.key}</small><b>${esc(c.title)}</b></a><a class="w-att w-img" href="#/open/shot1" aria-label="Open the picture in full"><span class="w-ph w-ph1"></span></a><div class="w-needbtns"><button class="w-btn" data-act="acceptone" data-q="${m.q}">Accept</button><a class="w-btn w-ghost" href="#/chat/${c.id}?reply=${m.q}">Ask for changes</a></div></div>`;
// ORCH-6361: nothing needs you: what is worked on now and what was finished today, three of each at most.
function idle() {
  const all = WS.filter(w => !state.hidden[w.id]).flatMap(w => chatsOf(w.id)).filter(c => c.key);
  const row = (c, st, say, i) => `<a class="w-row w-hit" href="#/chat/${c.id}"><span class="w-rc"><span class="w-r1"><b>${esc(c.title)}</b><time>${st === 'done' ? `0${8 - i}:${i}5` : esc(c.time || '')}</time></span><span class="w-r2"><span class="w-pv one">${c.key} · ${esc(ws(c.ws).name)}</span></span><span class="w-tst w-tst-${st}">${say}</span></span></a>`;
  const part = (title, st, say) => { const list = all.filter(c => c.status === st).slice(0, 3); return list.length ? `<h3 class="w-sec">${title}</h3><div class="w-list">${list.map((c, i) => row(c, st, say(c), i)).join('')}</div>` : ''; };
  return part('Working now', 'work', c => ws(c.ws).offline ? 'Computer not reachable' : 'Working · step 2 of 4: Check the result') + part('Finished today', 'done', () => 'Done');
}
// ORCH-6361: after an answer in a chat, the next one that needs you. Next opens it, the X closes the bar.
function nextBar(id) {
  const { holds, results } = needs(), all = [...holds, ...results];
  if (state.walk !== id || !all.length || all.some(x => x.c.id === id)) return '';
  const { c, q } = all[0];
  return `<div class="w-nextbar" role="status"><span><b>${all.length === 1 ? '1 more needs you' : all.length + ' more need you'}</b><span>${esc(q.ticket || c.title)}</span><small>${q.type === 'done' ? 'Result' : 'Question'} · ${esc(ws(c.ws).name)}</small></span><a class="w-btn w-ghost" data-replace href="#/${c.space ? 'space' : 'chat'}/${c.id}">Next</a><button data-act="walkend" aria-label="Close">${ic('x')}</button></div>`;
}
function scrNeeds() {
  const { holds, results } = needs();
  const result = (x) => state.oneLook ? oneCard(x) : openCard(x), openCard = ({ c }) => `<div class="w-card w-need"><small>Result · ${esc(ws(c.ws).name)} · ${c.key}</small><b>${esc(c.title)}</b><div class="w-needbtns"><a class="w-btn" href="#/chat/${c.id}">Open the result</a></div></div>`;
  const body = holds.length + results.length ? `${holds.length ? `<h3 class="w-needh">Holds up work</h3>${holds.map(x => needCard(x)).join('')}` : ''}${results.length ? `<h3 class="w-needh">Results to check</h3>${results.map(result).join('')}` : ''}` : '<p class="w-foot">Nothing needs you.</p>' + idle();
  return `<div class="w-scr"><header class="w-nb"><h1 class="w-lt">Needs you</h1></header><div class="w-body">${body}</div>${tabs('needs')}</div>`;
}

// ORCH-6215: a swipe to the left (or a long press) on a workspace: Read all, Hide. Hiding is this phone's own choice.
const HIDE_SAY = 'Hidden only on this phone, with no notifications. Nothing is deleted, and your computer and other phones still show it.';
function hiddenLine() {
  const away = WS.filter(w => state.hidden[w.id]), all = away.length === WS.length;
  if (!away.length) return '';
  return `<button class="w-hidline" data-act="hidline" aria-expanded="${state.hiddenOpen || all}">${ic('eyeoff')}<span>${away.length} hidden on this phone</span>${ic('next', 'w-chev')}</button>${state.hiddenOpen || all ? `<div class="w-card">${away.map(w => `<div class="w-cell w-hidrow">${av(w)}<span>${esc(w.name)}</span><button class="w-btn w-ghost" data-act="wsshow" data-id="${w.id}" aria-label="Show ${esc(w.name)}">Show</button></div>`).join('')}</div><p class="w-foot w-hidsay">${HIDE_SAY}</p>` : ''}`;
}
function scrHome() {
  const rows = WS.filter(w => !state.hidden[w.id]).map(w => {
    const c = newest(w.id), n = unreadOf(w.id);
    let pv, time = c ? c.time : '';
    if (w.offline) pv = `<span class="w-warn">${ic('offline', 'w-pi')}Computer not reachable</span>${c ? `<br><span class="w-who">${esc(c.title)}</span>` : ''}`;
    else if (!c) pv = 'No chats yet';
    else pv = `<span class="w-who">${esc(c.title)}:</span> ${preview(c)}`;
    const row = `<a class="w-row" href="#/ws/${w.id}" data-wsrow="${w.id}">${av(w, w.offline ? 'w-off' : '')}<span class="w-rc"><span class="w-r1"><b>${esc(w.name)}</b><time class="${n ? 'hot' : ''}">${time}</time></span><span class="w-r2"><span class="w-pv">${pv}</span>${n ? `<span class="w-ub">${n}</span>` : ''}</span></span></a>`;
    const acts = [n ? ['readall', 'chats', 'Read all', 'Read all'] : null, ['wshide', 'eyeoff', 'Hide', 'Hide on this phone']].filter(Boolean);
    const menu = state.wsMenu === w.id ? `<div class="w-card w-ctxmenu w-wsmenu" role="menu">${acts.map(([a, i, , l]) => `<button class="w-cell" role="menuitem" data-act="${a}" data-id="${w.id}"><span>${l}</span>${ic(i)}</button>`).join('')}</div>` : '';
    return `<div class="w-swrow${state.swipe === w.id ? ' on' : ''}" data-n="${acts.length}"><div class="w-swacts">${[...acts].reverse().map(([a, i, t, l]) => `<button class="${a === 'wshide' ? 'w-quiet' : ''}" data-act="${a}" data-id="${w.id}" aria-label="${l}"${state.swipe === w.id ? '' : ' tabindex="-1" aria-hidden="true"'}>${ic(i)}<span>${t}</span></button>`).join('')}</div>${row}</div>${menu}`;
  }).join('');
  return `<div class="w-scr"><header class="w-nb"><div class="w-nbrow"><a class="w-act w-gear" href="#/settings" aria-label="Settings">${ic('gear')}</a><a class="w-act" href="#/new" aria-label="New chat">${ic('compose')}</a></div><h1 class="w-lt">Workspaces</h1></header>
  <div class="w-body"><a class="w-searchlink" href="#/search" aria-label="Search chats and messages">${ic('search')}<span>Search</span></a>${rows ? `<div class="w-list">${rows}</div>` : '<p class="w-foot">All workspaces are hidden on this phone.</p>'}${hiddenLine()}
  <p class="w-foot">${ic('lock', 'w-pi')}Your chats stay on your own computers.</p></div>${tabs('home')}</div>`;
}

/* ---------- Spaces (ORCH-4228, owner pick A) ---------- */
const spaceAv = (s, cls = '') => `<span class="w-av w-spav ${cls}" aria-hidden="true">${s.icon}</span>`;
const spaceHolds = s => needs().holds.filter(x => x.c === s);
function spaceRow(s) {
  const n = spaceHolds(s).length;
  const st = ws(s.ws).offline ? '<span class="w-st w-st-ask">Computer not reachable</span>' : n ? `<span class="w-st w-st-ask">${n} waiting</span>` : s.working ? `<span class="w-st w-st-work">${s.working === 1 ? '1 helper working' : s.working + ' helpers working'}</span>` : '<span class="w-st">Nothing waits</span>';
  return `<a class="w-row" href="#/space/${s.id}">${spaceAv(s)}<span class="w-rc"><span class="w-r1"><b>${esc(s.title)}</b><time class="${n ? 'hot' : ''}">${s.time}</time></span><span class="w-r15">${st}</span><span class="w-r2"><span class="w-pv one">${esc(s.goal)}</span></span></span></a>`;
}
const spacesBlock = id => { const l = SPACES.filter(s => s.ws === id); return l.length ? `<h3 class="w-glabel">Spaces</h3><div class="w-card">${l.map(spaceRow).join('')}</div><h3 class="w-glabel">Chats</h3>` : ''; };
function scrSpace(id, part) {
  const s = SPACES.find(x => x.id === id) || SPACES[0], w = ws(s.ws), holds = spaceHolds(s), needsPart = part === 'needs';
  const working = s.msgs.some(m => m.k === 'working'), rq = state.reply && state.reply.chat === s.id;
  const lead = w.offline ? 'Computer not reachable' : 'Lead helper' + (working ? ' · <span class="w-typing">working…</span>' : '');
  const head = `<header class="w-cb">${backLink('#/ws/' + s.ws)}<div class="w-cbid">${spaceAv(s, 'sm')}<span><b>${esc(s.title)}</b><small>${lead}</small></span></div></header>
  <div class="w-spgoal"><b>${esc(s.goal)}</b><span>${s.facts}</span></div>
  <div class="w-spparts"><nav class="w-seg" aria-label="Parts of this Space"><a data-replace class="${needsPart ? '' : 'on'}" href="#/space/${s.id}">Chat</a><a data-replace class="${needsPart ? 'on' : ''}" href="#/space/${s.id}/needs">Needs you${holds.length ? `<span class="w-ub">${holds.length}</span>` : ''}</a></nav></div>`;
  if (needsPart) return `<div class="w-scr w-chat">${head}<div class="w-body">${holds.length ? holds.map(x => needCard(x, true)).join('') : '<p class="w-foot">Nothing needs you here.</p>'}</div></div>`;
  const body = s.msgs.length ? `<div class="w-body w-wall" id="thread">${s.msgs.map((m, i) => { const n = s.msgs[i + 1]; return msgHTML(s, m, !n || n.from !== m.from ? 'tail' : ''); }).join('')}</div>`
    : '<div class="w-body" id="thread"><div class="w-empty"><h2>Nothing said yet</h2><p>Tell the lead helper what you need. It keeps this one chat for the whole Space.</p></div></div>';
  return `<div class="w-scr w-chat">${head}${body}${replyBarHTML(s)}<footer class="w-cp"><button class="w-cpb" data-act="attach" aria-label="Share or start something">${ic('plus')}</button><label class="w-cpf"><input id="msg" type="text" placeholder="${rq ? 'Type your answer' : 'Tell the lead helper what you need'}" aria-label="Message" autocomplete="off"></label><button class="w-cpb w-cpsend" id="sendbtn" data-act="send" aria-label="Voice message">${ic('mic')}</button></footer></div>`;
}

function scrWs(id) {
  const w = ws(id);
  id = w.id;
  const list = chatsOf(id);
  const rows = list.map(c => {
    const st = c.status;
    return `<a class="w-row" href="#/chat/${c.id}">${chatAv(c)}<span class="w-rc"><span class="w-r1"><b>${esc(c.title)}</b><time class="${c.unread ? 'hot' : ''}">${c.time}</time></span>
    <span class="w-r15"><span class="w-key">${c.key}</span><span class="w-st w-st-${st}">${STATUS[st]}</span></span>
    <span class="w-r2"><span class="w-pv one">${preview(c, true)}</span>${state.mute[c.id] ? ic('belloff', 'w-mutei') : ''}${c.unread ? `<span class="w-ub">${c.unread}</span>` : ''}</span></span></a>`;
  }).join('');
  const empty = `<div class="w-empty">${av(w, 'xl')}<h2>No chats yet</h2><p>Start the first chat with ${esc(w.name)}. Say or type what you need.</p><a class="w-btn" href="#/new/${w.id}/talk">${ic('compose')}New chat</a></div>`;
  const banner = w.offline ? `<div class="w-banner">${ic('offline')}<span><b>Computer not reachable</b> since ${w.offline}. You can read everything. New messages wait here and send when it is back.</span></div>` : '';
  return `<div class="w-scr"><header class="w-nb"><div class="w-nbrow">${backLink('#/', 'Workspaces')}<button class="w-act" data-act="wsplus" aria-label="New in ${esc(w.name)}">${ic('plus')}</button></div><h1 class="w-lt">${esc(w.name)}</h1></header>
  <div class="w-body">${banner}<div class="w-pins"><button class="w-btn w-ghost" data-act="safari">Dashboard</button><button class="w-btn w-ghost" data-act="safari">Board</button></div>${spacesBlock(id)}${list.length ? `<div class="w-list">${rows}</div>` : empty}</div>${state.sheet === 'wsplus' ? wsSheet(w) : ''}</div>`;
}

/* ---------- search ---------- */
/* ORCH-6358: a search goes by words, as the computers' does: each one is there, in any order, no capitals, no accents. */
const folded = t => t.toLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
const wordsOf = q => q.trim().split(/\s+/).filter(Boolean);
const allWords = (t, q) => wordsOf(folded(q)).every(w => folded(t).includes(w));
function hl(text, q) {
  const e = esc(text), rx = new RegExp('(' + wordsOf(q).map(w => esc(w).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'ig');
  return e.replace(rx, '<mark>$1</mark>');
}
function snippet(t, q) {
  const i = folded(t).indexOf(wordsOf(folded(q))[0]);
  const from = Math.max(0, i - 28);
  return (from ? '…' : '') + t.slice(from, from + 90);
}
/* ORCH-5923: tickets the phone no longer holds; its search asks the computers for them. `&ask=1` = still asking. */
const OLD = [
  { ws: 'fern', key: 'FERN-4', title: 'Release checklist 2025, which store texts', when: 'Done 14 Mar', open: 'fern-18' },
  { ws: 'fern', key: 'FERN-2', title: 'First release to the App Store', when: 'Done 2 Mar', open: 'fern-18' },
];
function older(q) {
  const asking = /[?&]ask=1/.test(location.hash);
  const hits = asking ? [] : OLD.filter(o => allWords(o.key + ' ' + o.title, q));
  const off = WS.filter(w => w.offline).map(w => `<p class="w-foot">${esc(w.name)} is off, so its older tickets are not searched.</p>`).join('');
  const wait = asking ? `<p class="w-foot" role="status"><i class="w-spin"></i> Asking Fernscout…</p>` : '';
  return { n: hits.length, asking, html: `<h3 class="w-sec">Older, from your computers<span>${hits.length || ''}</span></h3><div class="w-list">${hits.map(o => `<a class="w-row w-hit" href="#/chat/${o.open}"><span class="w-rc"><span class="w-r1"><b>${hl(o.title, q)}</b></span><span class="w-r2"><span class="w-pv one">${o.key} · ${esc(ws(o.ws).name)} · ${o.when}</span></span></span></a>`).join('')}</div>${wait}${off}` };
}
function results(q) {
  q = q.trim();
  if (!q) return `<div class="w-hint">${ic('search')}<p>Search all workspaces: chat names and every message.</p></div>`;
  let total = 0;
  const out = WS.map(w => {
    const hits = [];
    chatsOf(w.id).forEach(c => {
      if (allWords(c.title + ' ' + c.key, q)) hits.push(`<a class="w-row w-hit" href="#/chat/${c.id}">${chatAv(c, 'md')}<span class="w-rc"><span class="w-r1"><b>${hl(c.title, q)}</b><time>${c.time}</time></span><span class="w-r2"><span class="w-pv one">${hl(c.key, q)} · Chat</span></span></span></a>`);
      c.msgs.forEach(m => {
        const t = msgText(m);
        if (t && allWords(t, q)) hits.push(`<a class="w-row w-hit" href="#/chat/${c.id}">${chatAv(c, 'md')}<span class="w-rc"><span class="w-r1"><b>${esc(c.title)}</b><time>${m.time || ''}</time></span><span class="w-r2"><span class="w-pv">${m.from === 'me' ? 'You: ' : ''}${hl(snippet(t, q), q)}</span></span></span></a>`);
      });
    });
    total += hits.length;
    return hits.length ? `<h3 class="w-sec">${av(w, 'xs')}${esc(w.name)}<span>${hits.length}</span></h3><div class="w-list">${hits.join('')}</div>` : '';
  }).join('');
  const old = q.length > 1 ? older(q) : { n: 0, html: '' };
  if (!total && !old.n) return `<div class="w-hint">${ic('search')}<h2>Nothing found for “${esc(q)}”</h2><p>${old.asking ? 'No match on this phone.' : 'No match on this phone or the computers that answered.'} Check the spelling or try another word.</p></div>${old.html}`;
  return out + old.html;
}
function scrSearch(q) {
  return `<div class="w-scr"><header class="w-nb w-nbsearch"><div class="w-nbrow">${searchField(`id="q" value="${esc(q)}"`)}<a class="w-cancel" data-back href="#/">Cancel</a></div></header>
  <div class="w-body" id="results">${results(q)}</div></div>`;
}

/* ORCH-5923: the Tickets tab. Pinned, then recent tickets of all workspaces; `?q=` searches them and the computers. */
const PINNED = new Set(['fern-18']);
// the states of the app (TopicStatus): one colour set for every screen
const TSTATE = { ask: 'Needs your OK', work: 'Working', done: 'Done', fresh: 'Not started', held: 'Paused', refused: 'Stopped' };
// ORCH-6362: a working ticket names its step, or says that its computer is not reachable; the steps are the ones in its chat
const stepsOf = (c) => (c.msgs.find(m => m.k === 'steps') || { steps: [] }).steps;
const tkState = (c) => {
  if (c.status !== 'work') return TSTATE[c.status];
  if (ws(c.ws).offline) return '<span class="w-warn">Computer not reachable</span>';
  const s = stepsOf(c), i = s.findIndex(x => x[1] !== 2);
  return i < 0 ? TSTATE.work : `Working · step ${i + 1} of ${s.length}: ${esc(s[i][0])}`;
};
// the row under the title of a ticket: its steps and everything shared in it
const ticketHead = (c) => {
  const s = stepsOf(c), n = itemsOf(c.id).length;
  return !s.length && !n ? '' : `<div class="w-thead">${s.length ? `<span>${s.filter(x => x[1] === 2).length} of ${s.length} steps done</span>` : '<span></span>'}${n ? `<a href="#/media/${c.id}/all">Files and links · ${n}</a>` : ''}</div>`;
};
const awayLine = (w) => w.offline ? `<p class="w-awayline">Not reachable since ${w.offline}. It reads your text when it is back.</p>` : '';
const tkRow = (c, q) => `<a class="w-row w-hit" href="#/chat/${c.id}"><span class="w-rc"><span class="w-r1"><b>${q ? hl(c.title, q) : esc(c.title)}</b><time>${esc(c.time || '')}</time></span><span class="w-r2"><span class="w-pv one">${c.key} · ${esc(ws(c.ws).name)}</span></span><span class="w-tst w-tst-${c.status}">${tkState(c)}</span></span></a>`;
const tkList = (title, list, q) => list.length ? `<h3 class="w-sec">${title}</h3><div class="w-list">${list.map(c => tkRow(c, q)).join('')}</div>` : '';
// by the day of the last change; the sample times are "10:42", "Yesterday" or a date
const tkDays = (list) => { const day = c => /^\d\d:\d\d$/.test(c.time || '') ? 'Today' : c.time || 'Earlier'; const heads = [...new Set(list.map(day))].sort((a, b) => ['Today', 'Yesterday'].includes(b) - ['Today', 'Yesterday'].includes(a) || (b === 'Today') - (a === 'Today')); return heads.map(h => tkList(h, list.filter(c => day(c) === h).sort((a, b) => (b.time || '').localeCompare(a.time || '')))).join(''); };
function scrTickets(q) {
  q = q.trim();
  const all = WS.flatMap(w => chatsOf(w.id)).filter(c => c.key && STATUS[c.status]);
  let body;
  if (q.length < 2) body = tkList('Pinned', all.filter(c => PINNED.has(c.id))) + tkDays(all.filter(c => !PINNED.has(c.id)).slice(0, 20));
  else {
    const here = all.filter(c => allWords(c.key + ' ' + c.title, q)), old = older(q);
    body = tkList('On this phone', here, q) + (here.length || old.n ? '' : '<p class="w-foot">No match on this phone or the computers that answered.</p>') + old.html;
  }
  return `<div class="w-scr"><header class="w-nb"><h1 class="w-lt">Tickets</h1></header><div class="w-body"><label class="w-search" style="margin:4px 16px">${ic('search')}<input type="search" id="tq" placeholder="Search tickets" aria-label="Search tickets" autocomplete="off" value="${esc(q)}"></label>${body}</div>${q ? '' : `<a class="w-newtk" href="#/new" aria-label="New ticket">${ic('compose')}</a>`}${tabs('tickets')}</div>`;
}

/* ---------- conversation ---------- */
function life(it) {
  if (it.pending) return `<span class="w-life">${ic('clock', 'w-pi')}Link is made when it sends</span>`;
  if (it.ended) return `<span class="w-life w-ended">${ic('link', 'w-pi')}This link ended</span>`;
  if (!it.life) return '';
  return `<span class="w-life">${ic('lock', 'w-pi')}Private link · ${it.life}</span>`;
}
function attHTML(it, id) {
  if (it.t === 'img') return `<a class="w-att w-img" href="#/open/${id}" aria-label="Open picture ${esc(it.name)}"><span class="w-ph w-ph${it.ph}"></span></a>`;
  if (it.t === 'pdf') return `<a class="w-att w-doc ${it.ended ? 'gone' : ''}" href="#/open/${id}"><span class="w-docic">${it.badge || 'PDF'}</span><span class="w-doct"><b>${esc(it.name)}</b><small>${it.meta} · ${it.badge || 'PDF'}</small></span></a>`;
  return `<a class="w-att w-lnk" href="#/open/${id}"><span class="w-ph w-ph${it.ph}"></span><span class="w-lnkt"><b>${esc(it.name)}</b><small>${esc(it.desc)}</small><small class="w-host">${ic('link', 'w-pi')}Private page</small></span></a>`;
}
function wave(id, n = 34) {
  let s = 7, bars = '';
  const played = state.play === id || state.playPos && state.playId === id ? state.playPos : 0;
  for (let i = 0; i < n; i++) { s = (s * 73 + 31) % 97; bars += `<i class="${i < played ? 'p' : ''}" style="height:${5 + (s % 19)}px"></i>`; }
  return bars;
}
function qButtons(qid) {
  const q = QS[qid];
  if (q.type === 'free') return `<div class="w-qopts"><button class="w-qb w-prim" data-act="reply" data-q="${qid}">${ic('compose')}Write your answer</button></div>`;
  if (q.type === 'mc') return `<div class="w-qopts">${q.opts.map((o, i) => o.no ? `<button class="w-qb w-qno" data-act="ans" data-q="${qid}" data-i="${i}">${esc(o.l)}</button>` : `<button class="w-qb w-qmc ${o.sug ? 'w-prim' : ''}" data-act="ans" data-q="${qid}" data-i="${i}"><span class="w-let">${'ABC'[i]}</span><span>${esc(o.l)}</span>${o.sug ? '<em>Suggested</em>' : ''}</button>`).join('')}</div>`;
  return `<div class="w-qopts w-two">${q.opts.map((o, i) => `<button class="w-qb ${i === 0 ? 'w-prim' : ''} ${o.no || o.l === 'No' ? 'w-qno' : ''}" data-act="${o.free ? 'reply' : 'ans'}" data-q="${qid}" data-i="${i}">${esc(o.l)}</button>`).join('')}</div>`;
}
function qHTML(c, m) {
  const q = QS[m.q], a = state.ans[m.q];
  let body;
  // ORCH-3434: the answer shows at once; the line says where it is (Sent, then Accepted once the workspace wrote again)
  if (a) body = `<div class="w-qdone">${ic('check')}<span>${a.discard ? 'You discarded this question' : `You answered: <b>${esc(a.text)}</b>`} · ${a.accepted ? 'Accepted' : 'Sent'}</span><button data-act="undo" data-q="${m.q}">${ic('undo')}Undo</button></div>`;
  // ORCH-3336: Discard closes a question that no longer matters (the dashboard's word); never on a Finished card
  else body = whyLine(q) + qButtons(m.q) + (q.type === 'done' ? '' : `<div class="w-qopts"><button class="w-qb w-qno" data-act="discard" data-q="${m.q}">Discard</button></div>`);


  const label = q.key ? `<span class="w-qtag">Question</span><div class="w-nm w-from">${q.key} · ${esc(q.ticket)}</div>` : q.type === 'done' ? `<span class="w-qtag w-qfin">${ic('check')}Finished</span>` : `<span class="w-qtag">Question</span>`;
  let html = `<div class="w-m in tail" ${m.at ? `data-at="${m.at}"` : ''}>${grpAv(c, m)}<div class="w-bb w-q">${nameLine(c, m)}${label}${q.long ? `<p><b>${esc(q.title)}</b></p><span class="w-mt">${m.time}</span><a class="w-morerow w-qdetails" href="#/read/${c.id}/${m.id}"><span>Details<small>${readLabel(q.text)}</small></span>${ic('next', 'w-chev')}</a>${DESK && state.open[m.id] ? `<div class="w-md w-qfull">${mdBlocks(q.text).map(b => blockHTML(b, 'reader')).join('')}</div>` : ''}` : `<p>${esc(q.text)}</p><span class="w-mt">${m.time}</span>`}${body}</div></div>`;
  // ORCH-6358: Accept on a finished ticket is one quiet line; the changes asked for are the person's own message
  if (a && q.type === 'done' && a.text === q.opts[0].l) html += `<div class="w-day w-sys"><span>${ic('check', 'w-pi')} You accepted this · ${a.time}</span></div>`;
  else if (a && !a.discard) html += `<div class="w-m out tail"><div class="w-bb"><div class="w-quote"><b>${esc(who(m.from).name)}</b><span>${esc(q.title || q.text)}</span></div><p>${esc(a.text)}</p><span class="w-mt">${a.time}${tick('read')}</span></div></div>`;
  return html;
}
const nameLine = (c, m, first = true) => who(m.from).ext ? `<div class="w-nm w-hue-${who(m.from).hue}">From ${esc(who(m.from).name)}</div>` : first && multi(c) && m.from !== 'me' ? `<div class="w-nm w-hue-${who(m.from).hue}">${esc(who(m.from).name)}${who(m.from).person ? '' : '<small>workspace</small>'}</div>` : '';
const grpAv = (c, m, tail = 'tail') => multi(c) && m.from !== 'me' ? (tail ? av(who(m.from), 'xs w-gav') : '<span class="w-gsp"></span>') : '';

function msgHTML(c, m, tail = 'tail', first = true) {
  if (m.k === 'day') return `<div class="w-day"><span>${m.text}</span></div>`;
  if (m.k === 'sys') return `<div class="w-day w-sys"><span>${esc(m.text)}</span></div>`;
  if (m.k === 'note') return `<div class="w-note">${ic('lock', 'w-pi')}Files and links in this chat are private links. They open inside the app, only for the people in this chat.</div>`;
  if (m.k === 'working') return `<div class="w-m in"><div class="w-bb w-wk"><span class="w-dots"><i></i><i></i><i></i></span><span>${esc(m.text)}</span></div></div>`;
  if (m.k === 'q') return qHTML(c, m);
  if (m.k === 'report') return `<div class="w-m in tail"><div class="w-bb"><span class="w-qtag w-qfin">${ic('check')}Finished</span><div class="w-nm w-from">${m.key} · ${esc(m.title)}</div><p>${esc(m.text)}</p><span class="w-mt">${m.time}</span></div></div>`;
  if (m.k === 'cmd') return cmdHTML(c, m);
  if (m.k === 'mycmd') return myCmdHTML(c, m);
  const out = m.from === 'me';
  const meta = `<span class="w-mt">${m.time}${out ? tick(m.tick) : ''}</span>`;
  let inner = nameLine(c, m, first), cls = '';
  if (m.k === 'md') { inner += `${mdBubble(c, m)}<div class="w-mdmeta">${meta}</div>`; cls = 'w-mdbb'; }
  else if (m.k === 'text') inner += `${m.quote ? `<div class="w-quote"><b>${esc(m.quote.name)}</b><span>${esc(m.quote.text)}</span></div>` : ''}<p>${mtext(m.text)}</p>${meta}`;
  else if (m.k === 'voice') {
    const on = state.play === m.id;
    inner += `<div class="w-voice"><button class="w-play" data-act="play" data-id="${m.id}" data-dur="${m.dur}" aria-label="${on ? 'Pause' : 'Play'} voice message">${ic(on ? 'pause' : 'play')}</button><span class="w-wave">${wave(m.id)}</span><span class="w-vmic">${ic('mic')}</span></div><div class="w-vmeta"><span>0:${String(m.dur).padStart(2, '0')}</span>${meta}</div><p class="w-tr">${esc(m.text)}</p>`;
    cls = 'w-hasvoice';
  } else if (m.k === 'steps') {
    const done = m.steps.filter(s => s[1] === 2).length;
    inner += `<div class="w-steps"><div class="w-stephead"><b>Steps</b><span>${done} of ${m.steps.length}</span></div><div class="w-bar"><i style="width:${done / m.steps.length * 100}%"></i></div><ul>${m.steps.map(s => `<li class="s${s[1]}"><span>${s[1] === 2 ? ic('check') : s[1] === 1 ? '<i class="w-spin"></i>' : ''}</span>${esc(s[0])}${s[1] === 1 ? '<em>now</em>' : ''}</li>`).join('')}</ul></div>${meta}`;
    cls = 'w-wide';
  } else if (m.k === 'item') {
    const it = IT[m.item];
    inner += `${attHTML(it, m.item)}${m.text ? `<p>${esc(m.text)}</p>` : ''}<div class="w-attfoot">${life(it)}${meta}</div>`;
    cls = 'w-hasatt';
  } else if (m.k === 'album') {
    inner += `<div class="w-album">${m.items.map((id, i) => `<a href="#/open/${id}" aria-label="Open picture ${esc(IT[id].name)}"><span class="w-ph w-ph${IT[id].ph}"></span>${i === 3 && m.more ? `<b>+${m.more}</b>` : ''}</a>`).join('')}</div><p>${esc(m.text)}</p><div class="w-attfoot">${life(IT[m.items[0]])}${meta}</div>`;
    cls = 'w-hasatt';
  }
  let after = '';
  if (m.tick === 'fail') after = `<div class="w-after w-bad">Not sent${m.why ? ' · ' + esc(m.why) : ''}<button data-act="retry" data-id="${m.id}">Try again</button></div>`;
  if (m.tick === 'wait' && tail) after = `<div class="w-after">${ic('clock', 'w-pi')}Waiting to send</div>`;
  return `<div class="w-m ${out ? 'out' : 'in'} ${tail}" data-i="${c.msgs.indexOf(m)}" ${m.at ? `data-at="${m.at}"` : ''}>${grpAv(c, m, tail)}<div class="w-bb ${cls}">${inner}</div>${after}</div>`;
}

/* ORCH-5928: "Working ›" on top of a chat whose helper works; the sheet stops it, and lets it go on after that */
const HELP = { 'orch-2467': ['Checks the page at phone width', '09:02'], 'fern-20': ['Check by Apple', '10:12'] };
const helperOf = c => !HELP[c.id] || !c.msgs.some(m => m.k === 'working') ? null : state.helper[c.id] || 'working';
function helperPill(c) {
  const h = helperOf(c);
  return h ? `<button class="w-helper ${h === 'stopped' ? 'w-off' : ''}" data-act="helper" aria-label="Helper: ${{ working: 'Working', stopped: 'Stopped' }[h] || 'Stopping…'}">${{ working: 'Working', stopped: 'Stopped' }[h] || 'Stopping…'}${ic('next', 'w-pi')}</button>` : '';
}
function helperSheet(c) {
  const h = helperOf(c), [doing, since] = HELP[c.id];
  const title = { working: 'The helper is working', stopping: 'Stopping…', waiting: 'Will stop when the computer is back.', stopped: 'Stopped at 14:03' }[h];
  const line = h === 'stopped' ? 'What is done stays done.' : `${doing} · since ${since} · on ${esc(ws(c.ws).name)}`;
  const btn = h === 'working' ? '<button class="w-btn" data-act="stophelper">Stop</button>' : h === 'stopped' ? '<button class="w-btn w-line" data-act="gohelper">Continue</button>' : '';
  return `<div class="w-sheet w-helpsheet" role="dialog" aria-label="Helper"><h3>${title}</h3><p>${line}</p>${btn}</div>`;
}
function scrChat(id, q) {
  const c = chat(id), w = ws(c.ws);
  id = c.id;
  c.unread = 0;
  state.lastChat = c.id;
  const last = lastMsg(c);
  // ORCH-6383: a result accepted here, until the computer answers
  const q0 = last && last.k === 'q' && QS[last.q].type === 'done' && state.ans[last.q], took = q0 && q0.text === QS[last.q].opts[0].l;
  const sub = took ? `<span class="w-typing">${ic('check', 'w-pi')} Accepted</span> · ${w.name}` : multi(c) ? c.members.map(x => x === 'me' ? 'You' : who(x).person ? who(x).name.split(' ')[0] : who(x).name).join(', ')
    : w.offline ? `<span class="w-warn">Computer not reachable</span> · ${w.name}` : last && last.k === 'working' && !helperOf(c) ? `${w.name} · <span class="w-typing">working…</span>` : `${w.name} · ${c.key}`;
  const others = WS.reduce((s, x) => s + unreadOf(x.id), 0);
  const rq = state.reply && state.reply.chat === id && state.reply.q;
  const replyBar = replyBarHTML(c);
  const sheet = state.sheet === 'attach' ? `<div class="w-scrim" data-act="closesheet">${plusSheet(c)}</div>` : state.sheet === 'keyask' && state.keyask ? `<div class="w-scrim" data-act="closesheet">${keySheet(c)}</div>` : state.sheet === 'helper' && helperOf(c) ? `<div class="w-scrim" data-act="closesheet">${helperSheet(c)}</div>` : '';
  return `<div class="w-scr w-chat"><header class="w-cb">${backLink('#/ws/' + c.ws, others ? String(others) : '')}<a class="w-cbid w-two" href="#/info/${c.id}" aria-label="Chat info">${chatAv(c, 'sm')}<span><b>${esc(c.title)}</b><small>${sub}</small></span></a>${helperPill(c)}</header>
  ${ticketHead(c)}<div class="w-body w-wall" id="thread">${c.msgs.map((m, i) => { if (m.k === 'working' && helperOf(c) === 'stopped') return ''; const n = c.msgs[i + 1], p = c.msgs[i - 1]; return msgHTML(c, m, !n || n.from !== m.from || m.tick === 'fail' ? 'tail' : '', !p || p.from !== m.from); }).join('')}</div>
  ${nextBar(id)}${replyBar}${awayLine(w)}<footer class="w-cp ${state.kb ? 'w-onkb2' : ''}"><button class="w-cpb" data-act="attach" aria-label="Share or start something">${ic('plus')}</button><label class="w-cpf"><input id="msg" type="text" placeholder="${rq ? 'Type your answer' : 'Message'}" aria-label="Message" autocomplete="off"></label><button class="w-cpb w-cpsend" id="sendbtn" data-act="send" aria-label="Voice message">${ic('mic')}</button></footer>${state.kb ? keyboard() : ''}${sheet}${sheetWrap(c)}${state.menu != null ? ctxMenu(c) : ''}</div>`;
}

/* ---------- opening a shared thing ---------- */
function paper(it) {
  if (it.name.startsWith('Release')) return `<div class="w-paper"><h4>Mini GPS 1.4</h4><h5>Release notes · Deutsch / English</h5><p><b>Neu</b></p><p>· Winterwege im Alpstein, auch ohne Netz<br>· Höhenprofil für jede Route<br>· Dunkler Modus für die Stirnlampe</p><p><b>New</b></p><p>· Winter trails in the Alpstein, also offline<br>· Height profile for every route<br>· Dark mode for the head torch</p><p><b>Behoben / Fixed</b></p><p>· Karte sprang nach dem Sperren zurück<br>· Map jumped back after locking the phone</p><span>1 of 2</span></div>`;
  if (/^scan/i.test(it.name)) return `<div class="w-paper"><h4>Refused lines</h4><h5>Fernscout app · 28 lines, no real values</h5><table><tr><td>CSS class names</td><td>9</td></tr><tr><td>Keyboard key checks</td><td>5</td></tr><tr><td>Sign-in state set to a plain word</td><td>3</td></tr><tr><td>Storage and cookie names</td><td>4</td></tr><tr><td>Example mail address in a comment</td><td>1</td></tr><tr><td>Test fixtures and map code</td><td>6</td></tr></table><span>1 of 2</span></div>`;
  if (it.name.startsWith('Backup')) return `<div class="w-paper"><h4>Backup plan</h4><h5>Second server for relay and publish</h5><p><b>1. What</b></p><p>A second small server at the same provider. It takes over when the first one does not answer for two minutes.</p><p><b>2. Cost</b></p><p>About CHF 12 per month (agreed by Anna Keller).</p><p><b>3. Test</b></p><p>Saturday night: switch the first server off for ten minutes and watch that every chat still arrives.</p><span>1 of 3</span></div>`;
  return `<div class="w-paper"><h4>${esc(it.name.replace('.pdf', '').replace(/-/g, ' '))}</h4><h5>Bäckerei Huber</h5><table><tr><td>Ruchbrot 500 g</td><td>4.70</td></tr><tr><td>Bauernbrot 1 kg</td><td>7.30</td></tr><tr><td>Zopf 500 g</td><td>6.50</td></tr><tr><td>Gipfeli</td><td>1.60</td></tr><tr><td>Nussgipfel</td><td>3.20</td></tr><tr><td>Birnbrot</td><td>8.90</td></tr></table><span>1 of 2</span></div>`;
}
function scrOpen(id) {
  const pr = /^pr-(\d{3,5})$/.exec(id);
  if (!pr && !Object.prototype.hasOwnProperty.call(IT, id)) throw new Error('unknown item');
  const it = pr ? { t: 'link', pr: pr[1], name: 'Pull request #' + pr[1], desc: 'Merged. Nothing else is open.', ph: 4, chat: state.lastChat, life: 'stays open' } : IT[id], c = chat(it.chat);
  id = esc(id);
  const backTo = '#/chat/' + it.chat;
  if (it.ended) return `<div class="w-scr w-view"><header class="w-vb"><a class="w-done" data-back href="${backTo}">Done</a><span class="w-vt"><b>${esc(it.name)}</b><small>${esc(c.title)}</small></span><span class="w-vsp"></span></header>
    <div class="w-body w-endbody"><span class="w-endic">${ic('link')}</span><h2>This link ended</h2><p>It was open until ${it.ended}. The file is still with the chat on the computer. Ask for a new link and it comes back here.</p>
    <button class="w-btn" data-act="asklink" data-id="${id}">Ask for a new link</button><a class="w-btn2" data-back href="${backTo}">Back to the chat</a></div></div>`;
  const keyline = `<div class="w-keyline">${ic('lock')}<span>Only people in this chat can open this.</span></div>`;
  let body;
  if (it.t === 'pdf') body = `<div class="w-body w-pdfbody">${paper(it)}</div>`;
  else if (it.t === 'img') body = `<div class="w-body w-imgbody"><span class="w-ph w-big w-ph${it.ph}"></span><p>${esc(it.name)}<small>From ${it.from === 'me' ? 'you' : esc(who(it.from).name)} · ${it.when}</small></p></div>`;
  else body = `<div class="w-body w-webbody"><div class="w-web"><span class="w-ph w-hero w-ph${it.ph}"></span><h4>${esc(it.name)}</h4><p>${esc(it.desc)}</p>${it.pr ? '<span class="w-webbtn">See what changed</span><p class="w-websmall">Only people in this chat can open this.</p>' : it.chat === 'fern-20' ? '<p>Version 1.4 · ready to try on your iPhone.</p><span class="w-webbtn">Install the test version</span><p class="w-websmall">Only people in this chat can open this.</p>' : '<p>12 new winter photos from the Alpstein with short texts in German and English.</p><span class="w-webbtn">See the photos</span><p class="w-websmall">Only people in this chat can open this.</p>'}</div></div>`;
  const title = it.t === 'link' ? `<span class="w-addr">${ic('lock', 'w-pi')}Private page</span>` : `<b>${esc(it.name)}</b><small>${esc(c.title)}</small>`;
  return `<div class="w-scr w-view"><header class="w-vb"><a class="w-done" data-back href="${backTo}">Done</a><span class="w-vt">${title}</span><button class="w-vsp" aria-label="Save or open" data-act="sharesheet">${ic('dots')}</button></header>${keyline}
  <div class="w-loading" id="loading"><i class="w-spin"></i>Opening with your access key…</div>${body}${state.sheet === 'share' ? `<div class="w-scrim" data-act="closesheet"><div class="w-sheet" role="dialog" aria-label="${esc(it.name)}"><h3>${esc(it.name)}</h3><div class="w-card w-sheetlist"><button class="w-cell" data-act="saved">${ic('file')}<span>Save to Files</span></button>${it.t === 'link' ? `<button class="w-cell" data-act="safari">${ic('globe')}<span class="w-stack"><b>Open in Safari</b><small>Opens with your access key</small></span></button>` : ''}</div><p>${ic('lock', 'w-pi')}Only people in this chat can open this.</p><button class="w-sheetcancel" data-act="closesheet">Cancel</button></div></div>` : ''}</div>`;
}

/* ---------- chat info ---------- */
const itemsOf = (id, t) => Object.entries(IT).filter(([, it]) => it.chat === id && (!t || it.t === t));
function memberRows(c) {
  return c.members.map(x => { const o = who(x); return `<div class="w-row w-static">${av(o, 'md')}<span class="w-rc"><span class="w-r1"><b>${esc(o.name)}</b>${x === c.ws ? '<time>started here</time>' : ''}</span><span class="w-r2"><span class="w-pv one">${o.person ? (x === 'me' ? 'Person · that is you' : 'Person') : (o.offline ? 'Workspace · computer not reachable' : 'Workspace · its helper answers here')}</span></span></span></div>`; }).join('');
}
function scrInfo(id) {
  const c = chat(id), w = ws(c.ws);
  id = c.id;
  const all = itemsOf(id), media = itemsOf(id, 'img');
  const muted = !!state.mute[id];
  const strip = all.length ? `<div class="w-strip">${all.slice(0, 4).map(([k, it]) => it.t === 'img' ? `<a href="#/open/${k}" aria-label="${esc(it.name)}"><span class="w-ph w-ph${it.ph}"></span></a>` : `<a href="#/open/${k}" class="w-stripdoc" aria-label="${esc(it.name)}">${ic(it.t === 'pdf' ? 'file' : 'link')}<small>${it.t === 'pdf' ? 'PDF' : 'Link'}</small></a>`).join('')}</div>` : `<p class="w-none">Nothing shared in this chat yet.</p>`;
  return `<div class="w-scr w-info"><header class="w-cb w-plainbar">${backLink('#/chat/' + id)}<b class="w-ctitle">Chat info</b><span class="w-vsp"></span></header>
  <div class="w-body"><div class="w-hero1">${chatAv(c, 'xxl')}<h2>${esc(c.title)}</h2><p>${c.key} · ${esc(w.name)}</p><p class="w-st w-st-${c.status}">${STATUS[c.status]}</p></div>
  <div class="w-card"><a class="w-cell" href="#/media/${id}/all"><span class="w-celli w-hue-b">${ic('image')}</span><span>Media, links and files</span><em>${all.length}</em>${ic('next', 'w-chev')}</a>${strip}</div>
  <div class="w-card"><div class="w-cell"><span class="w-celli w-hue-a">${ic('plus')}</span><span>${PINNED.has(id) ? 'Unpin' : 'Pin this ticket'}</span></div></div>
  <div class="w-card"><div class="w-cell"><span class="w-celli w-hue-e">${ic('belloff')}</span><span>Mute this chat</span>${toggle(muted, 'mute" data-id="' + id, 'Mute this chat')}</div></div>
  <h3 class="w-glabel">${c.members.length} in this chat</h3>
  <div class="w-card"><a class="w-cell w-addrow" href="#/add/${id}"><span class="w-celli w-hue-a">${ic('plus')}</span><span>Add workspace or person</span></a>${memberRows(c)}</div>
  ${maySection(c)}<p class="w-foot">${ic('lock', 'w-pi')}Only people in this chat can open what is shared here.</p></div>${sheetWrap(c)}</div>`;
}
function scrMedia(id, tab) {
  if (!['all', 'media', 'files', 'links'].includes(tab)) tab = 'all';
  const c = chat(id);
  id = c.id;
  const seg = ['all', 'media', 'files', 'links'].map(t => `<a href="#/media/${id}/${t}" data-replace class="${t === tab ? 'on' : ''}">${t[0].toUpperCase() + t.slice(1)}</a>`).join('');
  const type = { media: 'img', files: 'pdf', links: 'link' }[tab]; // all: every kind, newest first
  const items = itemsOf(id, type);
  const groups = {};
  items.forEach(e => (groups[e[1].when] = groups[e[1].when] || []).push(e));
  let body = '';
  if (!items.length) body = `<div class="w-hint">${ic(tab === 'media' ? 'image' : tab === 'files' ? 'file' : 'link')}<h2>No ${tab === 'all' ? 'files' : tab} yet</h2><p>${tab === 'media' ? 'Pictures' : tab === 'files' ? 'Files' : 'Links'} shared in this chat show up here.</p></div>`;
  else Object.entries(groups).forEach(([when, list]) => {
    body += `<h3 class="w-glabel">${when}</h3>`;
    if (tab === 'media') body += `<div class="w-mgrid">${list.map(([k, it]) => it.away ? `<a class="w-fetch" href="#/open/${k}" aria-label="Fetch and open ${esc(it.name)}">${ic('download')}<span>${esc(it.name)}</span></a>` : `<a href="#/open/${k}" aria-label="${esc(it.name)}"><span class="w-ph w-ph${it.ph}"></span></a>`).join('')}</div>`;
    else if (tab === 'all') body += `<div class="w-card w-flat">${list.map(([k, it]) => `<a class="w-frow" href="#/open/${k}">${it.t === 'pdf' ? `<span class="w-docic">${it.badge || 'PDF'}</span>` : `<span class="w-ph w-sq w-ph${it.ph}"></span>`}<span class="w-doct"><b>${esc(it.name)}</b><small>${it.meta || (it.t === 'img' ? 'Picture' : 'Link')}</small></span>${ic(it.away ? 'download' : 'next', 'w-chev')}</a>`).join('')}</div>`;
    else if (tab === 'files') body += `<div class="w-card w-flat">${list.map(([k, it]) => `<a class="w-frow ${it.ended ? 'gone' : ''}" href="#/open/${k}"><span class="w-docic">${it.badge || 'PDF'}</span><span class="w-doct"><b>${esc(it.name)}</b><small>${it.meta} · from ${it.from === 'me' ? 'you' : esc(who(it.from).name)}</small>${life(it)}</span>${it.away ? ic('download') : `<em class="w-act">${it.act || 'Open'}</em>`}</a>`).join('')}</div>`;
    else body += `<div class="w-card w-flat">${list.map(([k, it]) => `<a class="w-frow" href="#/open/${k}"><span class="w-ph w-sq w-ph${it.ph}"></span><span class="w-doct"><b>${esc(it.name)}</b><small>${esc(it.desc)}</small>${life(it)}</span>${ic('next', 'w-chev')}</a>`).join('')}</div>`;
  });
  if (items.some(([, it]) => it.away)) body += `<p class="w-foot">Tap a name: the phone fetches that one ${tab === 'media' ? 'picture' : 'file'} from your computer and opens it.</p>`;
  return `<div class="w-scr w-info"><header class="w-cb w-plainbar">${backLink('#/info/' + id)}<div class="w-seg">${seg}</div><span class="w-vsp"></span></header>
  <div class="w-body">${body}<p class="w-foot">${esc(c.title)} · ${itemsOf(id).length} shared</p></div></div>`;
}
function scrAdd(id) {
  const c = chat(id);
  id = c.id;
  const row = (o, kind) => { const inn = c.members.includes(o.id); return `<div class="w-row w-static">${av(o, 'md')}<span class="w-rc"><span class="w-r1"><b>${esc(o.name)}</b></span><span class="w-r2"><span class="w-pv one">${o.offline ? 'Computer not reachable' : inn ? kind.split(' · ')[0] : kind}</span></span></span>${inn ? '<span class="w-inn">In this chat</span>' : `<button class="w-addb" data-act="addmember" data-chat="${id}" data-id="${o.id}">Add</button>`}</div>`; };
  return `<div class="w-scr w-modal"><header class="w-mb"><a class="w-cancel" data-back href="#/info/${id}">Close</a><b>Add to this chat</b><span class="w-vsp"></span></header>
  <div class="w-body"><p class="w-lead">Bring another workspace or person into “${esc(c.title)}”. They see the chat from the start.</p>
  <h3 class="w-glabel">Workspaces</h3><div class="w-card">${WS.map(w => row(w, 'Workspace · its helper joins')).join('')}</div>
  <h3 class="w-glabel">People</h3><div class="w-card">${row(PEOPLE.anna, 'Person')}${row({ id: 'jonas', name: 'Jonas Huber', ini: 'JH', hue: 'd', person: true }, 'Person')}</div></div></div>`;
}

/* ---------- new chat ---------- */
function scrNewPick() {
  return `<div class="w-scr w-modal"><header class="w-mb"><a class="w-cancel" data-back href="#/">Cancel</a><b>New chat</b><span class="w-vsp"></span></header>
  <div class="w-body"><p class="w-lead">Which workspace is it for?</p><div class="w-card">${WS.map(w => `<a class="w-row" href="#/new/${w.id}/talk">${av(w, 'md' + (w.offline ? ' w-off' : ''))}<span class="w-rc"><span class="w-r1"><b>${esc(w.name)}</b></span><span class="w-r2"><span class="w-pv one">${w.offline ? '<span class="w-warn">Not reachable · your message waits</span>' : chatsOf(w.id).length + ' chats'}</span></span></span>${ic('next', 'w-chev')}</a>`).join('')}</div></div></div>`;
}
const SAY = 'Bitte die Wanderkarte vom Alpstein aktualisieren und die neuen Winterwege einzeichnen. Bis Freitag reicht.'.split(' ');
function newHead(w, mode) {
  return `<header class="w-mb"><a class="w-cancel" data-back href="#/new">Cancel</a><b>New chat<small>${esc(w.name)}</small></b><span class="w-vsp"></span></header>
  <div class="w-segwrap"><div class="w-seg"><a data-replace href="#/new/${w.id}/talk" class="${mode === 'talk' ? 'on' : ''}">${ic('mic')}Talk</a><a data-replace href="#/new/${w.id}/type" class="${mode === 'type' ? 'on' : ''}">${ic('keyboard')}Type</a></div></div>`;
}
function scrTalk(id) {
  const w = ws(id), r = state.rec;
  id = w.id;
  const on = r && r.on, has = r && r.n > 0;
  const text = r ? SAY.slice(0, r.n).join(' ') : '';
  const t = r ? r.sec : 0;
  return `<div class="w-scr w-modal w-talk ${on ? 'rec' : ''}">${newHead(w, 'talk')}
  <div class="w-body w-talkbody">
    <div class="w-live ${has ? '' : 'idle'}" aria-live="polite">${has ? `<p>${esc(text)}${on ? '<i class="w-caret"></i>' : ''}</p>` : `<p>Say what you need. Your words show up here while you talk.</p>`}</div>
    ${has && !on ? `<p class="w-unsent">Nothing is sent yet.</p><div class="w-afterstop"><button class="w-btn w-ghost" data-act="recagain">${ic('mic')}Talk again</button><button class="w-btn" data-act="recsend" data-ws="${id}">${ic('send')}Send</button></div><p class="w-michint">Send starts the chat in ${esc(w.name)}.</p>` : `
    <div class="w-awake ${on ? 'on' : ''}">${ic('sun')}<span>${on ? 'Screen stays on while you talk' : 'The screen stays on while you talk'}</span></div>
    <div class="w-time">${on ? `0:${String(t).padStart(2, '0')}` : '&nbsp;'}</div>
    <div class="w-microw"><button class="w-bigmic ${on ? 'on' : ''}" data-act="rec" aria-label="${on ? 'Stop' : 'Talk'}">${ic(on ? 'stop' : 'mic')}</button></div>
    <p class="w-michint">${on ? 'Tap to stop. Nothing is sent until you press Send.' : 'Tap to talk, or hold while you talk.'}</p>`}
  </div></div>`;
}
function keyboard() {
  const rows = ['qwertzuiop', 'asdfghjkl', 'yxcvbnm'];
  return `<div class="w-kb" aria-hidden="true"><div class="w-kr">${[...rows[0]].map(k => `<button tabindex="-1" data-key="${k}">${k}</button>`).join('')}</div><div class="w-kr w-kr2">${[...rows[1]].map(k => `<button tabindex="-1" data-key="${k}">${k}</button>`).join('')}</div><div class="w-kr"><button tabindex="-1" class="w-kfn">⇧</button>${[...rows[2]].map(k => `<button tabindex="-1" data-key="${k}">${k}</button>`).join('')}<button tabindex="-1" class="w-kfn" data-key="del">⌫</button></div><div class="w-kr"><button tabindex="-1" class="w-kfn w-k123">123</button><button tabindex="-1" class="w-kspace" data-key=" ">Leerzeichen</button><button tabindex="-1" class="w-kfn w-kret">Return</button></div></div>`;
}
function scrType(id, ticket) {
  const w = ws(id);
  id = w.id;
  return `<div class="w-scr w-modal w-type">${ticket ? `<header class="w-mb"><a class="w-cancel" data-back href="#/ws/${id}">Cancel</a><b>Start a ticket<small>${esc(w.name)}</small></b><span class="w-vsp"></span></header>` : newHead(w, 'type')}
  <div class="w-body w-wall w-typebody"><div class="w-note">${ticket ? `${ic('bolt', 'w-pi')}Say what the ticket is about. ${esc(w.name)} decides if this phone may start it.` : `${ic('compose', 'w-pi')}Your first message starts the chat. The helper gives the chat its name.`}</div>${w.offline ? `<div class="w-note w-notewarn">${ic('offline', 'w-pi')}Computer not reachable. Your message waits and sends when it is back.</div>` : ''}</div>
  <footer class="w-cp w-onkb"><label class="w-cpf"><input id="first" type="text" placeholder="Message to ${esc(w.name)}" aria-label="First message" autocomplete="off" value="${ticket ? 'Wanderkarte Alpstein: Winterwege' : 'Bitte die Wanderkarte vom Alpstein aktualisieren'}"></label><button class="w-cpb w-cpsend on" data-act="typesend" data-ws="${id}" ${ticket ? 'data-ticket="1"' : ''} aria-label="Send">${ic('send')}</button></footer>${keyboard()}</div>`;
}

/* ---------- settings ---------- */
// ORCH-6362: one screen. The workspaces stand behind one line, the two security settings behind another.
const setPage = (title, body) => `<div class="w-scr w-info"><header class="w-cb w-plainbar">${backLink('#/settings', 'Settings')}<b class="w-ctitle">${title}</b><span class="w-vsp"></span></header><div class="w-body">${body}</div></div>`;
function scrSetWorkspaces() {
  return setPage('Workspaces', `<div class="w-card">${WS.map(w => `<div class="w-row w-static">${av(w, 'md' + (w.offline ? ' w-off' : ''))}<span class="w-rc"><span class="w-r1"><b>${esc(w.name)}</b></span><span class="w-r2"><span class="w-pv one">${w.offline ? `last seen ${w.offline}` : 'Online'}</span></span></span>${ic('next', 'w-chev')}</div>`).join('')}</div>`);
}
function scrSetSecurity() {
  return setPage('Security', `<div class="w-card"><div class="w-cell"><span>Accepted workspaces only</span>${toggle(true, 'accepted', 'Accepted workspaces only')}</div></div><p class="w-cardnote">Messages from a workspace you have not accepted are not shown</p>
  <div class="w-card"><div class="w-cell"><span class="w-stack"><b>Fingerprint</b><small>7f3a 91c2 0be4 55d8</small></span></div></div><p class="w-cardnote">Your workspaces show this when they accept this phone. Check that it matches.</p>`);
}
function scrSettings() {
  const away = WS.filter(w => w.offline), line = !away.length ? 'All online' : `${WS.length - away.length} online · ${away.length === 1 ? esc(away[0].name) : away.length} not reachable`;
  const cell = (href, icon, title, sub) => `<a class="w-cell" href="${href}"><span class="w-celli w-hue-b">${ic(icon)}</span><span class="w-stack"><b>${title}</b><small>${sub}</small></span>${ic('next', 'w-chev')}</a>`;
  return `<div class="w-scr"><header class="w-nb"><div class="w-nbrow">${backLink('#/', 'Workspaces')}<span></span></div><h1 class="w-lt">Settings</h1></header>
  <div class="w-body w-setbody"><h3 class="w-glabel">Notifications</h3><div class="w-card"><div class="w-cell"><span class="w-celli w-hue-e">${ic('belloff')}</span><span>Mute all</span>${toggle(state.muteAll, 'muteall', 'Mute all')}</div></div>
  <h3 class="w-glabel">Workspaces</h3><div class="w-card"><div class="w-cell"><span>Connection</span><em>Connected</em></div>${cell('#/settings/workspaces', 'bolt', `${WS.length} workspaces`, line)}<a class="w-cell w-addrow" href="#/settings/add"><span class="w-celli w-hue-a">${ic('plus')}</span><span>Add workspace</span></a></div>
  <h3 class="w-glabel">This phone</h3><div class="w-card">${cell('#/settings/language', 'globe', 'Voice', 'Voice and languages')}<div class="w-cell"><span class="w-stack"><b>Archive old chats automatically</b><small>A new message brings them back.</small></span>${toggle(true, 'archive', 'Archive old chats automatically')}</div>${cell('#/settings/security', 'lock', 'Security', 'Accepted workspaces only, fingerprint')}</div></div></div>`;
}
function scrLang() {
  const opts = [['Automatic', 'Deutsch and English, mixed is fine'], ['Deutsch (Schweiz)', ''], ['Deutsch (Deutschland)', ''], ['English', '']];
  return `<div class="w-scr w-info"><header class="w-cb w-plainbar">${backLink('#/settings', 'Settings')}<b class="w-ctitle">Voice language</b><span class="w-vsp"></span></header>
  <div class="w-body"><div class="w-card w-top">${opts.map(o => `<button class="w-cell" data-act="lang" data-v="${o[0]}"><span class="w-stack"><b>${o[0]}</b>${o[1] ? `<small>${o[1]}</small>` : ''}</span>${state.lang === o[0] ? ic('check', 'w-sel') : ''}</button>`).join('')}</div></div></div>`;
}
function scrAddWs() {
  const field = state.pasted ? `<div class="w-chip">${ic('link')}<span><b>Invite link</b><small>Atelier Keller · from Anna Keller</small></span><button data-act="unpaste" aria-label="Remove">${ic('x')}</button></div>`
    : `<div class="w-paste"><input id="invite" type="text" placeholder="Paste invite link" aria-label="Invite link" autocomplete="off"><button data-act="paste">Paste</button></div>`;
  return `<div class="w-scr w-info"><header class="w-cb w-plainbar">${backLink('#/settings', 'Settings')}<b class="w-ctitle">Add workspace</b><span class="w-vsp"></span></header>
  <div class="w-body"><p class="w-lead">Paste the invite link you got from the owner of the workspace. The link is used once and is not kept.</p>${field}
  <button class="w-btn w-full" data-act="addws" ${state.pasted ? '' : 'disabled'}>Add workspace</button>
  ${state.added ? `<p class="w-okline">${ic('check')}Atelier Keller is added. It shows in your Workspaces list.</p>` : ''}</div></div>`;
}


/* ---------- round 2: long and markdown messages from helpers ---------- */
P.copy = '<rect x="8" y="8" width="11" height="12" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h8"/>';
P.table = '<rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M3.5 10h17M3.5 14.5h17M10 5v14"/>';
P.code = '<path d="M9 7l-5 5 5 5M15 7l5 5-5 5"/>';
const FENCE = '`'.repeat(3);
/* real helper messages of 29 Nov (shortened where the sample was cut) */
const DIGEST = ['Accepted for you since yesterday: 37 tickets',
  '- ORCH-2509 Answers reach the wrong helper and idle helpers must be nudged (Fernscout report 2): Pull request #3538 merged and nothing else is open.',
  '- ORCH-2495 later: findings beside release 54 (Review card-from-address flake, Windows timing test, security Lows): Pull request #3523 merged and nothing else is open.',
  '- ORCH-2498 Security review: pull request #3523 ORCH-2495 / ORCH-2486: fix release 54 timing and UI leftovers: The security review of pull request #3523 found nothing for you: UI and test only; portal skip link is a fixed in-page anchor; Low: nested picture link can make a same-origin /api/file img in chat excerpt (already there).',
  "- ORCH-2497 Reviewer second look 2026-11-29 (3): The Reviewer's second look found nothing for you: every ticket it looked at has a verdict; what it left for you waits on its own card.",
  "- ORCH-2473 Reviewer second look 2026-11-28 (1): The Reviewer's second look found nothing for you: every ticket it looked at has a verdict; what it left for you waits on its own card.",
  '- ORCH-2482 Install requires tmux on Mac and Linux: Pull request #3524 merged and nothing else is open.',
  "- ORCH-2487 Security review: pull request #3519 UI: the owner's 28 Nov decisions (walk, 12 batches): The security review of pull request #3519 found nothing for you: No High/Medium. Low: relay admin message search holds the DB lock up to 2000 rows (admin.rs:774); ticket attach keeps pptx/docx/xlsx/pdf unscanned (tickets.py:6096).",
  '- ORCH-2429 Security review: pull request #3474 Merge queue: #3472: The security review of pull request #3474 found nothing for you: No High/Medium. Low: start_note may keep the folder-settings agent command (runs.py:1971) in the run record and reports; hider and secret scan cover reports.',
  '- ORCH-2428 Security review: pull request #3480 Merge queue: #3478: The security review of pull request #3480 found nothing for you: No High/Medium. Low: Make ticket binds the ticket to the newest workspace message in the exchange (chat.py:709), which may be an unrelated workspace.',
  '- ORCH-2490 Security review: pull request #3512 Merge queue: #3506: The security review of pull request #3512 found nothing for you: Two Low: logview cuts tool args/results before redact and splits message text before redact; terminal still behind sign-in.',
  '- ORCH-2488 Security review: pull request #3520 Merge queue: #3507: The security review of pull request #3520 found nothing for you: No findings: app settings name/args checked, app ops need the sign-in.',
  '- ORCH-2489 Security review: pull request #3518 Merge queue: #3517: The security review of pull request #3518 found nothing for you: No High/Medium. Low: unsandboxed publish server lets apps read other apps env files (documented trusted-only).',
  '- ORCH-2491 Security review: pull request #3511 Merge queue: #3510: The security review of pull request #3511 found nothing for you: No High/Medium; Low: PATCH link change does not cut an already streaming response (apps.rs settings leaves process running).',
  '- ORCH-2465 Show published apps on the dashboard Publish page: Pull requests #3507, #3510 merged and nothing else is open.',
  '- ORCH-2484 Publish: give mini apps their own environment variables: Pull request #3517 merged and nothing else is open.',
  '- ORCH-2464 Always show a helper terminal in Live/Focus on every platform and start mode: Pull request #3506 merged and nothing else is open.'].join('\n');
const MSG_REPORT = ['I looked at the report (Settings > Add-ons empty).', '',
  'What I found: the data was fine. The page your browser had open at that moment already held the full list (Automation, Dashboard-tester, Factory and the rest, with their switches), and every add-on request answered OK. So the list was in the page but not drawn. Your picture shows only a thin line under the tabs.', '',
  'Not found yet: why it was not drawn. My best guess is a drawing problem when the page refreshes every 2 seconds, or the picture was taken in the ~6 seconds the tab takes to load its add-on details one by one. To be sure I need to open the tab in a test copy, and I cannot do that from Chat.', '',
  'Not related: the report also flags the relay (9 failed sends in that window). That is a separate thing.', '',
  'Fix: reproduce on a test workspace, find why the list is not drawn, add a click-through that checks the Add-ons tab shows its rows. Also load the add-on details together, not one after the other.', '',
  'Ready. Shall I make this a ticket?'].join('\n');
const MSG_FERN = ['Fernscout sent 7 bug reports and a new publish problem. All 7 already have tickets.',
  '- The scan fix went into develop today at 14:16. Fernscout runs an older build: an `orch update` to the newest develop should let their app publish. What is left (comments and shell placeholders) is in its own ticket, waiting to start.',
  '- Terminal and Chat look, files refused, Chat helper cannot pass things on: tickets ready to start.',
  '- Wrong helper getting answers, two helpers on one job, links not clickable: done, waiting for your review.',
  'I cannot send relay messages from Chat. Please tell Fernscout to update to develop, or start the scan ticket so its helper answers them.'].join('\n');
const MSG_MD1 = ['## Fernscout: app still refused by the scan',
  '**Fernscout updated to the 15:52 build** that has the scan fix. Their docker app is still refused on **28 lines of ordinary code** with no real values:',
  '- CSS class names', '- keyboard key checks', '- a JS sign-in state set to a plain word', '- a storage name and the same-origin cookie option', '- a cookie name in Rust', '- an example mail address in a comment', '- a cache key from a hash, test fixtures and minified map code',
  'It looks like JS and CSS files get the strict rule, or short plain words count as values.',
  '> They will not change the app to get past the scan and want to know when a build lets it through.',
  '### Next',
  '1. Put these new cases into the follow-up scan ticket, which has not started yet.',
  '2. Tell Fernscout which build lets the app through.',
  '3. Read [how the scan decides](private-page) before changing the rule.',
  'The file and line list is on their ticket: ~/workspace-fernscout/reports/scan-refused-lines-2026-11-29.md'].join('\n');
const MSG_MD2 = ['The refused lines look like this:',
  FENCE + 'js', "if (event.key === 'Enter') { submitForm() }", "state.signIn = 'pending'", "const STORE = 'fernscout-settings'", 'cookie.set_same_site(SameSite::Strict)', '// write to hello@example.com', '.btn-primary { padding: 8px 12px }', FENCE,
  'Low notes from the security reviews of pull requests #3519 and #3474, for comparison:',
  '| Pull request | Ticket | Low note |', '|---|---|---|',
  '| #3519 | ORCH-2487 | message search holds the lock up to 2000 rows |',
  '| #3474 | ORCH-2429 | start note may keep the agent command |',
  '| #3480 | ORCH-2428 | Make ticket may bind to an unrelated workspace |',
  '| #3512 | ORCH-2490 | log view cuts text before it hides values |',
  '| #3518 | ORCH-2489 | apps can read other apps env files |',
  '| #3511 | ORCH-2491 | a link change does not cut a running response |'].join('\n');
const MSG_RULE = ['**37 tickets were accepted for you since yesterday. Nothing needs you.**',
  '- Merged, nothing left open: tmux at install (ORCH-2482), published apps on the Publish page (ORCH-2465), wrong helper getting answers (ORCH-2509).',
  '- The security reviews found nothing High or Medium. The Low notes are on each ticket.',
  "- The Reviewer's second looks of 28 and 29 Nov found nothing for you."].join('\n');
QS.q7 = { type: 'yn', title: 'Answer buttons: one look for every answer?', long: true,
  text: "Answer buttons (your marked spot: 'improve the buttons below to look similar and not buggy for different formats').\n\n**Now:** circles in two sizes with the word and key below, Later different again, and a Factory start had a third style.\n\n**Proposal:** every answer is the same button on every card and every width:\n- same height, icon and word (the key hint only on a desk)\n- the approving one (Merge, Looks good) filled, the others outlined with a coloured icon\n- a Factory start's Not now / Change it / Start are the same button, all outlined\n- on a phone the buttons share the width in equal columns\n\nThe merge card itself is as in round 2. Phone pictures of a Factory start and a result are on the ticket's files.",
  opts: [{ l: 'Yes, do it' }, { l: 'Ask for changes', free: true }, { l: 'No', no: true }] };
QS.q8 = { type: 'yn', text: 'Make this a ticket?', opts: [{ l: 'Yes' }, { l: 'No' }] };
CHATS.push(
  { id: 'orch-2301', ws: 'orch', key: 'ORCH-2301', title: "Daily reports · today's style", status: 'ask', unread: 0, time: '15:58', hue: 'e', members: ['orch', 'me'], msgs: [
    { k: 'day', text: 'Today' },
    { k: 'md', id: 'digest', from: 'orch', text: DIGEST, counts: { merged: 16, sec: 19, look: 2 }, time: '07:30', at: 'digest' },
    { k: 'text', from: 'me', text: 'Settings > Add-ons was empty this morning, report is sent.', time: '09:12', tick: 'read' },
    { k: 'md', id: 'report', from: 'orch', text: MSG_REPORT, time: '09:20', at: 'long' },
    { k: 'md', id: 'fern', from: 'orch', text: MSG_FERN, time: '14:40', at: 'list' },
    { k: 'q', id: 'q7', from: 'orch', q: 'q7', time: '15:58' }
  ] },
  { id: 'orch-2512', ws: 'orch', key: 'ORCH-2512', title: "Scan refuses ordinary code · today's style", status: 'work', unread: 0, time: '16:05', hue: 'd', members: ['orch', 'me'], msgs: [
    { k: 'day', text: 'Today' },
    { k: 'md', id: 'md1', from: 'orch', text: MSG_MD1, time: '16:02' },
    { k: 'md', id: 'md2', from: 'orch', text: MSG_MD2, time: '16:05', at: 'code' }
  ] },
  { id: 'orch-rule', ws: 'orch', key: 'ORCH-2301', title: 'Daily reports · with a summary', status: 'ask', unread: 0, time: '16:05', hue: 'a', members: ['orch', 'me'], msgs: [
    { k: 'day', text: 'Today' },
    { k: 'md', id: 'digest', type: 'digest', from: 'orch', summary: 'Nothing needs you. 37 tickets were accepted for you since yesterday.', text: DIGEST, counts: { merged: 16, sec: 19, look: 2 }, time: '07:30' },
    { k: 'text', from: 'me', text: 'Settings > Add-ons was empty this morning, report is sent.', time: '09:12', tick: 'read' },
    { k: 'md', id: 'report', from: 'orch', summary: 'The Add-ons list was loaded but not drawn. I have not found why yet.', text: MSG_REPORT, time: '09:20' },
    { k: 'q', id: 'q8', from: 'orch', q: 'q8', time: '09:20', at: 'cards' },
    { k: 'md', id: 'fern', from: 'orch', summary: 'Fernscout sent 7 bug reports. All 7 already have tickets.', text: MSG_FERN, time: '14:40' },
    { k: 'cmd', id: 'c3', from: 'orch', what: 'tell', noAlways: true, title: 'Ask Fernscout to update to develop', summary: 'After the update their app should publish.', text: '', done: 'message sent to Fernscout', time: '14:40' },
    { k: 'md', id: 'scan', type: 'result', from: 'orch', summary: "Fernscout's app is still refused by the scan, on 28 lines of ordinary code. They want to know when a build lets it through.", text: MSG_MD1 + '\n' + MSG_MD2, att: ['scanshot', 'scanlist'], time: '16:05', at: 'result' },
    { k: 'q', id: 'q7', from: 'orch', q: 'q7', time: '16:10' }
  ] }
);

/* ORCH-3550: a shared file's link with its key, or an app's link with its token, opens without sign-in (the app's MessageChips.hasWholeLink) */
const wholeLink = u => /^https:\/\/[^\/\s]+\/f\/[^\/#\s]+#(?:.*&)?k=[^&\s]/.test(u) || /^https:\/\/[^\/\s]+\/a\/[^\/?\s]+\/[^\s]*[?&]token=[^&\s]/.test(u);
function inline(t) {
  const rx = /`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)]+)\)|((?:~|\.)?\/[\w.\-]+(?:\/[\w.\-]+)*\/([\w.\-]+\.[A-Za-z]{1,5}))(?![\w\/])|\b((?:[\w\-]+\/)*([\w\-]+\.(?:py|rs|js|md|yml|css|swift)):\d+)|\b([A-Z]{2,6}-\d+)\b|#(\d{3,5})\b/g;
  let out = '', last = 0, m;
  while ((m = rx.exec(t))) {
    out += esc(t.slice(last, m.index)); last = rx.lastIndex;
    if (m[1] != null) out += `<code>${esc(m[1])}</code>`;
    else if (m[2] != null) out += `<b>${inline(m[2])}</b>`;
    else if (m[3] != null) out += `<a class="w-mdlink" data-act="toast" data-msg="Opens inside the app, as a private page">${esc(m[3])}</a>`;
    else if (m[5] != null) { const fk = Object.keys(IT).find(k => IT[k].name === m[6]); out += fk ? `<a class="w-fchip" href="#/open/${fk}">${ic('file')}${esc(m[6])}</a>` : `<a class="w-fchip" data-act="toast" data-msg="${esc(m[6])} is on the computer of this workspace">${ic('file')}${esc(m[6])}</a>`; }
    else if (m[7] != null) out += `<a class="w-fchip" data-act="toast" data-msg="${esc(m[8])} is on the computer of this workspace">${ic('file')}${esc(m[8])}</a>`;
    else if (m[9] != null) out += `<a class="w-kchip" data-act="key" data-key="${esc(m[9])}">${esc(m[9])}</a>`;
    else out += `<a class="w-kchip w-pr" href="#/open/pr-${m[10]}">#${m[10]}</a>`;
  }
  return out + esc(t.slice(last));
}
const plain = t => String(t).replace(/^#+\s*/gm, '').replace(/\*\*/g, '').replace(/`/g, '').replace(/\[([^\]]+)\]\([^)]+\)/g, '$1').replace(/^[-*] /gm, '');
function mdBlocks(text) {
  const L = text.split('\n'), out = [];
  const cells = l => l.replace(/^\||\|$/g, '').split('|').map(x => x.trim());
  for (let i = 0; i < L.length; i++) {
    const l = L[i];
    if (!l.trim()) continue;
    if (l.startsWith(FENCE)) { const lines = []; i++; while (i < L.length && !L[i].startsWith(FENCE)) lines.push(L[i++]); out.push({ t: 'code', lines }); continue; }
    if (l.startsWith('|') && /^\|[\s:|-]+\|$/.test(L[i + 1] || '')) { const head = cells(l), rows = []; i += 2; while (i < L.length && L[i].startsWith('|')) rows.push(cells(L[i++])); i--; out.push({ t: 'table', head, rows }); continue; }
    let m;
    if ((m = l.match(/^(#{1,4})\s+(.*)/))) { out.push({ t: 'h', lvl: m[1].length, text: m[2] }); continue; }
    if (l.startsWith('> ')) { const q = [l.slice(2)]; while ((L[i + 1] || '').startsWith('> ')) q.push(L[++i].slice(2)); out.push({ t: 'q', text: q.join(' ') }); continue; }
    if (/^[-*] /.test(l)) { const items = [l.slice(2)]; while (/^[-*] /.test(L[i + 1] || '')) items.push(L[++i].slice(2)); out.push({ t: 'ul', items }); continue; }
    if (/^\d+\. /.test(l)) { const items = [l.replace(/^\d+\. /, '')]; while (/^\d+\. /.test(L[i + 1] || '')) items.push(L[++i].replace(/^\d+\. /, '')); out.push({ t: 'ol', items }); continue; }
    out.push({ t: 'p', text: l });
  }
  return out;
}
const wraps = t => Math.max(1, Math.ceil(plain(t).length / 34));
const est = b => b.t === 'ul' || b.t === 'ol' ? b.items.reduce((n, x) => n + wraps(x), 0) : b.t === 'code' ? b.lines.length : b.t === 'table' ? b.rows.length + 1 : wraps(b.text);
function blockHTML(b, mode, href, clamp, take) {
  const cl = clamp ? ` class="w-clamp" style="-webkit-line-clamp:${clamp}"` : '';
  if (b.t === 'h') return `<h4 class="w-mdh w-mdh${Math.min(b.lvl, 3)}">${inline(b.text)}</h4>`;
  if (b.t === 'p') return `<p${cl}>${inline(b.text)}</p>`;
  if (b.t === 'q') return `<blockquote${cl}>${inline(b.text)}</blockquote>`;
  if (b.t === 'ul' || b.t === 'ol') return `<${b.t}>${(take ? b.items.slice(0, take) : b.items).map(x => `<li>${inline(x)}</li>`).join('')}</${b.t}>`;
  if (b.t === 'code') return mode === 'bubble'
    ? `<div class="w-codecard"><pre>${esc(b.lines.slice(0, 3).join('\n'))}</pre>${b.lines.length > 3 ? `<a class="w-morerow" href="${href}?at=code">${ic('code')}<span>Show code<small>${b.lines.length} lines</small></span>${ic('next', 'w-chev')}</a>` : ''}</div>`
    : `<pre class="w-pre" data-at="code">${esc(b.lines.join('\n'))}</pre>`;
  return mode === 'bubble'
    ? `<a class="w-tablecard" href="${href}?at=table">${ic('table')}<span>Table · ${b.rows.length} rows<small>${esc(b.head.join(', '))}</small></span>${ic('next', 'w-chev')}</a>`
    : !DESK ? `<div class="w-tcards" data-at="table">${b.rows.map(r => `<div class="w-tcard">${r.map((x, i) => `<div><small>${esc(b.head[i] || '')}</small><span>${inline(x)}</span></div>`).join('')}</div>`).join('')}</div>`
    : `<div class="w-tscroll" data-at="table"><table><thead><tr>${b.head.map(h => `<th>${inline(h)}</th>`).join('')}</tr></thead><tbody>${b.rows.map(r => `<tr>${r.map(x => `<td>${inline(x)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}
function parseDigest(text) {
  const L = text.split('\n'), total = +(L[0].match(/(\d+) tickets/) || [0, 0])[1];
  const items = L.slice(1).filter(l => l.startsWith('- ')).map(l => {
    const m = l.slice(2).match(/^([A-Z]+-\d+) (.*?): (Pull requests? #[\d, #]+ merged.*|The security review of .*|The Reviewer's second look.*)$/);
    if (!m) return { key: '', title: l.slice(2), res: '', g: 'other' };
    const g = m[3].startsWith('Pull') ? 'merged' : m[3].startsWith('The security') ? 'sec' : 'look';
    const res = g === 'merged' ? m[3].replace(/ and nothing else is open\.?$/, '') : m[3].replace(/^.*?found nothing for you: /, '');
    return { key: m[1], title: m[2].replace(/^Security review: /, ''), res, g };
  });
  return { head: L[0], total, items };
}
const isDigest = t => /^Accepted for you since/.test(t);
const GROUPS = [['merged', 'Merged, nothing else is open'], ['sec', 'Security review found nothing for you'], ['look', 'Second look found nothing for you'], ['other', 'Other']];
function readLabel(text) {
  const bl = mdBlocks(text), words = plain(text).split(/\s+/).length, files = new Set((text.match(/(?:~|\.)?\/[\w.\-]+(?:\/[\w.\-]+)*\/[\w.\-]+\.[A-Za-z]{1,5}/g) || [])).size;
  return [`${Math.max(1, Math.round(words / 180))} min read`, bl.some(x => x.t === 'code') ? 'code' : '', bl.some(x => x.t === 'table') ? 'a table' : '', files ? (files === 1 ? '1 file' : files + ' files') : ''].filter(Boolean).join(' · ');
}
const inside = m => isDigest(m.text) ? `${parseDigest(m.text).total} tickets` : readLabel(m.text);
const TAGS = { digest: 'Digest', result: 'Result' };
function mdBubble(c, m) {
  if (DESK) return deskMD(c, m);
  const href = `#/read/${c.id}/${m.id}`;
  const row = (label, small) => `<a class="w-morerow" href="${href}"><span>${label}<small>${small}</small></span>${ic('next', 'w-chev')}</a>`;
  if (m.summary) {
    /* the helper wrote a summary: it shows; details and attachments sit behind and under it */
    const tag = TAGS[m.type] ? `<span class="w-qtag w-tag-${m.type}">${TAGS[m.type]}</span>` : '';
    const atts = m.att ? `<div class="w-atts">${m.att.map(id => { const it = IT[id]; return it.t === 'img' ? `<a class="w-attthumb" href="#/open/${id}" aria-label="Open picture ${esc(it.name)}"><span class="w-ph w-ph${it.ph}"></span></a>` : `<a class="w-attchip" href="#/open/${id}"><span class="w-docic">${it.badge || 'PDF'}</span><span class="w-doct"><b>${esc(it.name)}</b><small>${it.meta}</small></span></a>`; }).join('')}</div>` : '';
    const keymark = (m.summary.match(/\]\(([^)]+)\)/g) || []).some(x => wholeLink(x.slice(2, -1))) ? `<div class="w-keymark"><span class="w-kchip" title="Only your own phones get the whole link">${ic('key')}Opens without sign-in</span></div>` : '';
    return `${tag}<div class="w-md"><p>${inline(m.summary)}</p></div>${keymark}${atts}${m.text ? row('Details', inside(m)) : ''}`;
  }
  /* today's style, no summary: the app shows the first line and folds the rest; code and tables only in the reader */
  if (isDigest(m.text)) { const d = parseDigest(m.text); return `<div class="w-md"><p>${esc(d.head)}</p></div>${row('Details', inside(m))}`; }
  const bl = mdBlocks(m.text).filter(b => b.t !== 'code' && b.t !== 'table'), lead = bl[0] && bl[0].t === 'h' && bl[1] ? 2 : 1;
  let html = '';
  bl.slice(0, lead).forEach(b => { html += blockHTML(b, 'bubble', href, b.t !== 'h' && est(b) > 4 ? 4 : 0); });
  return `<div class="w-md">${html}</div>${row('Details', inside(m))}`;
}
function digestReader(text, counts, noTop) {
  const d = parseDigest(text);
  const groups = GROUPS.map(([g, label]) => {
    const list = d.items.filter(x => x.g === g), n = counts && counts[g] || list.length;
    return list.length ? `<h3 class="w-dgh">${label}<span>${n}</span></h3><div class="w-card w-flat w-dg">${list.map(x => `<div class="w-dgrow" data-act="rowopen"><div><a class="w-kchip" data-act="key" data-key="${x.key}">${x.key}</a><b>${inline(x.title)}</b></div><p>${inline(x.res)}</p></div>`).join('')}${n > list.length ? `<p class="w-dgrest">and ${n - list.length} more</p>` : ''}</div>` : '';
  }).join('');
  return `${noTop ? '' : `<div class="w-dgtop"><b>${d.total}</b><span>tickets accepted for you since yesterday</span></div>`}${groups}`;
}
function readParts(c, m) {
  const o = who(m.from), q = m.k === 'q' ? QS[m.q] : null, a = q && state.ans[m.q];
  const blocks = (t, known) => { let bl = mdBlocks(t); if (known && bl[0] && bl[0].t === 'h') bl = bl.slice(1); return bl.map(b => blockHTML(b, 'reader')).join(''); };
  let body, foot = '', sub = c.title + ' · ' + c.key;
  if (m.k === 'cmd') {
    sub = m.title;
    body = `<div class="w-md w-reader">${blocks(m.text, true)}</div>`;
    foot = `<footer class="w-readfoot">${state.cmd[m.id] ? `<div class="w-qdone">${ic('check')}<span>${esc(cmdResult(m))}</span></div>` : cmdButtons(m)}</footer>`;
  } else if (q) {
    sub = q.title;
    body = `<div class="w-md w-reader">${blocks(q.text, true)}</div>`;
    foot = `<footer class="w-readfoot">${a ? `<div class="w-qdone">${ic('check')}<span>You answered: <b>${esc(a.text)}</b></span></div>` : qButtons(m.q)}</footer>`;
  } else body = isDigest(m.text) ? digestReader(m.text, m.counts, !!m.summary) : `<div class="w-md w-reader">${blocks(m.text, !!m.summary)}</div>`;
  return { body, foot, meta: `<div class="w-readmeta">${av(o, 'sm')}<span><b>${o.ext ? 'From ' : ''}${esc(o.name)}</b><small>${m.time} · ${esc(sub)}</small></span></div>` };
}
function scrRead(cid, mid) {
  const c = chat(cid), m = c.msgs.find(x => x.id === mid && (x.k === 'md' || x.k === 'q' || x.k === 'cmd'));
  if (!m) throw new Error('unknown message');
  state.lastChat = c.id;
  const p = readParts(c, m);
  return `<div class="w-scr w-info w-read"><header class="w-cb w-plainbar">${backLink('#/chat/' + c.id, 'Back to chat')}<span class="w-vsp"></span></header>
  ${p.meta}<div class="w-body">${p.body}</div>${p.foot}${sheetWrap(c)}</div>`;
}
function deskReadPane(c) {
  const m = c.msgs.find(x => x.id === state.deskRead);
  if (!m) return deskInfo(c);
  const p = readParts(c, m);
  return `<header class="w-dih"><b>Details</b><button class="w-dswitch" data-act="deskreadclose">Chat info</button></header>${p.meta}<div class="w-dscroll w-dreadbody">${p.body}</div>${p.foot}`;
}
function scrLock() {
  const n = (w, title, text, when, href, opts = '') => `<div class="w-notif"><a href="${href}">${av(w, 'sm')}<span><b>${esc(w.name)}<time>${when}</time></b><em>${title}</em><span>${text}</span></span></a>${opts}</div>`;
  // ORCH-5927: a question with two or three short options is answered here, after Face ID; a tap takes it back
  const day = state.noted ? `<div class="w-notif"><button data-act="takeback">${av(ws('orch'), 'sm')}<span><b>Answered: ${esc(state.noted)}<time>now</time></b><span>Tap to take it back.</span></span></button></div>`
    : n(ws('orch'), esc(chat('orch-2301').title), esc(QS.q2.text), 'now', '#/chat/orch-2301?at=open', `<div class="w-notopts">${QS.q2.opts.map(q => q.l).map(o => `<button data-act="noteans" data-o="${o}">${o}</button>`).join('')}<a href="#/chat/orch-2301?at=open">Open the ticket</a></div>`);
  return `<div class="w-scr w-lock"><div class="w-locktime"><small>Sunday, 29 November</small><b>9:41</b></div><div class="w-notes">${day}${n(ws('fern'), 'Winter routes on the map', 'Fernscout wants to start a ticket here: Map tiles for winter routes', 'now', '#/chat/fern-25')}${n(ws('orch'), 'Daily reports', 'Nothing needs you. 37 tickets were accepted for you since yesterday.', '2 h ago', '#/chat/orch-rule?at=top')}</div><p class="w-lockhint">Hold a notification to see its answers. Face ID asks before one is sent.</p></div>`;
}
function scrOutside() {
  const card = (where, who2, text) => `<h3 class="w-glabel">What ${where} receives</h3><div class="w-card w-outcard"><b>${who2}</b><p>${text}</p><span class="w-outlink">${ic('link', 'w-pi')}Open in orch</span></div>`;
  return `<div class="w-scr w-info"><header class="w-cb w-plainbar">${backLink('#/chat/orch-2533')}<b class="w-ctitle">What leaves a chat</b><span class="w-vsp"></span></header>
  <div class="w-body">${card('Slack', 'orch · ORCH Development', 'Nothing needs you. 37 tickets were accepted for you since yesterday.')}${card('GitHub', 'orch · ORCH Development, on pull request #3524', 'I am looking at the two red checks. Nothing needs you yet.')}
  <p class="w-lead">Only the summary and a link go out. Details and files stay in the chat.</p><p class="w-foot">${ic('lock', 'w-pi')}Only people in this chat can open this.</p></div></div>`;
}
function ctxMenu(c) {
  const m = c.msgs[state.menu];
  if (!m) return '';
  const t = plain(msgText(m));
  return `<div class="w-scrim w-ctx" data-act="closemenu"><div class="w-ctxin"><div class="w-ctxpeek">${esc(t.slice(0, 150))}${t.length > 150 ? '…' : ''}</div><div class="w-card w-ctxmenu"><button class="w-cell" data-act="replymsg"><span>Reply</span>${ic('reply')}</button><button class="w-cell" data-act="copytext"><span>Copy text</span>${ic('copy')}</button><button class="w-cell" data-act="sharetext"><span>Share</span>${ic('share')}</button></div></div></div>`;
}


/* ---------- round 5: things that want to DO something (allowed or not), and a sender from outside ---------- */
PEOPLE.github = { id: 'github', name: 'GitHub', ini: 'GH', hue: 'c', ext: true };
P.dots = '<circle cx="6" cy="12" r="1.400" fill="currentColor"/><circle cx="12" cy="12" r="1.400" fill="currentColor"/><circle cx="18" cy="12" r="1.400" fill="currentColor"/>';
P.reply = '<path d="M10 7L5 12l5 5"/><path d="M5 12h9a5 5 0 0 1 5 5v1"/>';
P.bolt = '<path d="M13 3L5 13.5h6L10 21l8-10.500h-6z"/>';
const DOES = { start: 'start tickets', chat: 'open chats', make: 'make tickets' };
const WANTS = { tell: 'wants to send Fernscout a message', start: 'wants to start a ticket here', chat: 'wants to open a new chat here', make: 'wants to make a ticket here' };
state.cmd = { c0: 'once' };
CHATS.push(
  { id: 'fern-25', ws: 'fern', key: 'FERN-25', title: 'Winter routes on the map', status: 'ask', unread: 0, time: '11:12', hue: 'c', members: ['fern', 'orch', 'me'], msgs: [
    { k: 'day', text: 'Today' },
    { k: 'cmd', id: 'c0', from: 'orch', what: 'chat', title: 'Scan refuses the Fernscout app', summary: 'ORCH Development needs the list of refused lines from Fernscout.', text: '', done: 'chat opened', time: '10:40' },
    { k: 'text', from: 'me', text: 'Die Winterrouten sollen auch auf der Karte in der App sein.', time: '11:02', tick: 'read' },
    { k: 'md', id: 'u1', from: 'fern', summary: 'The winter routes are in the data. The map pictures for winter are still missing.', text: '', time: '11:08' },
    { k: 'mycmd', from: 'me', title: 'Winter routes: check the data', time: '11:09', tick: 'read', result: { ok: true, text: 'Fernscout allowed it · ticket FERN-24 started' } },
    { k: 'cmd', id: 'c1', from: 'fern', what: 'start', title: 'Map tiles for winter routes', summary: 'About two hours of work. It makes new map pictures for the Alpstein in winter. Nothing changes in the App Store.', text: ['### What the ticket does', '1. Makes map pictures for the 14 winter routes, for use without network.', '2. Checks them on a small and a large iPhone.', '3. Puts them into the test version only.', '### What it does not do', '- It does not release anything.', '- It does not touch the summer maps.', '> If you say Always, Fernscout may start tickets in this chat without asking again. You can take that back in the chat info.'].join('\n'), done: 'ticket FERN-26 started', time: '11:12' }
  ] },
  { id: 'orch-2533', ws: 'orch', key: 'ORCH-2533', title: 'Checks on develop', status: 'work', unread: 0, time: '13:21', hue: 'f', members: ['orch', 'me'], msgs: [
    { k: 'day', text: 'Today' },
    { k: 'md', id: 'gh1', from: 'github', summary: 'Checks failed on develop: 2 of 14 are red.', text: ['### Red', '- `windows (winvm)`: one timing test', '- `dashboard click-through`: the Add-ons tab shows no rows', '### Green', '12 other checks passed.', 'Pull request #3524 was the last change before the run.'].join('\n'), time: '13:18' },
    { k: 'md', id: 'gh2', from: 'orch', summary: 'I am looking at the two red checks. Nothing needs you yet.', text: '', time: '13:21' },
    { k: 'md', id: 'gh3', from: 'orch', summary: 'The check report is ready: [check-report](https://pub.example/f/AbCd#k=Kk0123abcd). The board app is live: [board](https://pub.example/a/board/?token=apv_example)', text: '', time: '13:22' },
    { k: 'working', text: 'Helper is working: reading the failed checks' }
  ] }
);
chat('mgmt-19').msgs.push({ k: 'day', text: 'Today' }, { k: 'mycmd', from: 'me', title: 'Server costs December', time: '08:50', tick: 'read', result: { ok: false, text: 'Management does not let this phone start tickets.' } });
chat('mgmt-19').status = 'refused';
function extraSheet(c) {
  const s = state.sheet || '';
  if (s.startsWith('more:')) {
    const m = c.msgs.find(x => x.id === s.slice(5));
    if (!m) return '';
    return `<div class="w-sheet" role="dialog" aria-label="More answers"><h3>${esc(m.title)}</h3><div class="w-card w-sheetlist"><button class="w-cell" data-act="cmd" data-id="${m.id}" data-v="always">${ic('check')}<span class="w-stack"><b>Always let ${esc(who(m.from).name)} ${DOES[m.what]} in this chat</b><small>It stops asking here. You can take it back in the chat info.</small></span></button></div><button class="w-sheetcancel" data-act="closesheet">Cancel</button></div>`;
  }
  if (s.startsWith('may:')) {
    const x = s.slice(4), o = c.members.includes(x) && who(x);
    if (!o) return '';
    const mode = mayMode(c, x), opt = (v, t, sub) => `<button class="w-cell" data-act="setmay" data-k="${c.id}:${x}" data-v="${v}"><span class="w-stack"><b>${t}</b><small>${sub}</small></span>${mode === v ? ic('check', 'w-sel') : ''}</button>`;
    return `<div class="w-sheet" role="dialog" aria-label="${esc(o.name)} in this chat"><h3>${esc(o.name)} in this chat</h3><div class="w-card w-sheetlist">${opt('ask', 'Ask me', o.person ? 'Workspaces ask you before they start what this person tags' : 'It asks you before it starts something')}${opt('always', 'Always', o.person ? 'May give the workspaces tasks here without asking you' : 'May start tickets in this chat without asking')}${opt('never', 'Never', o.person ? 'May write here, but not give tasks' : 'May only send messages here')}</div><button class="w-sheetcancel" data-act="closesheet">Cancel</button></div>`;
  }
  return '';
}
const sheetWrap = c => { const h = extraSheet(c); return h ? `<div class="${DESK ? 'w-dlight' : 'w-scrim'}" data-act="closesheet">${h}</div>` : ''; };
const sheetParam = r => { const v = r.q.get('sheet') || ''; return ['attach', 'helper'].includes(v) || /^(more|may):[a-z0-9-]+$/.test(v) ? v : null; };
function replyBarHTML(c) {
  const r = state.reply;
  if (!r || r.chat !== c.id) return '';
  const t = r.q ? (QS[r.q].title || QS[r.q].text) : plain(msgText(c.msgs[r.msg])).slice(0, 90);
  return `<div class="w-reply"><div class="w-quote"><span><b>${r.q ? 'Answering:' : 'Replying to:'}</b> ${esc(t)}</span></div><button data-act="noreply" aria-label="Cancel">${ic('x')}</button></div>`;
}
function cmdResult(m) {
  const v = state.cmd[m.id], n = who(m.from).name;
  return v === 'once' ? `You allowed it once · ${m.done}` : v === 'always' ? `You allowed it. ${n} may always ${DOES[m.what] || 'do this'} in this chat · ${m.done}` : 'You said no · nothing was started';
}
const cmdButtons = m => `<div class="w-qopts w-two"><button class="w-qb w-prim" data-act="cmd" data-id="${m.id}" data-v="once">Allow once</button><button class="w-qb w-qno" data-act="cmd" data-id="${m.id}" data-v="no">No</button>${m.noAlways ? '' : `<button class="w-qb w-qmore" data-act="more" data-id="${m.id}">More</button>`}</div>`;
function cmdHTML(c, m) {
  if (state.cmd[m.id]) return `<div class="w-day w-sys"><span>${esc(cmdResult(m))}</span></div>`;
  const o = who(m.from);
  return `<div class="w-m in tail" data-i="${c.msgs.indexOf(m)}">${grpAv(c, m)}<div class="w-bb w-q w-cmd"><span class="w-qtag w-tag-cmd">${ic('bolt')}${esc(o.name)} ${m.ask ? 'asks you' : WANTS[m.what]}</span>${m.ask ? `<p class="w-cmdask">${mtext('@Severin')} may I start this?</p>` : ''}<p><b>${esc(m.title)}</b></p><p class="w-cmdsum">${esc(m.summary)}</p><span class="w-mt">${m.time}</span>${m.text ? `<a class="w-morerow w-qdetails" href="#/read/${c.id}/${m.id}"><span>${DESK && state.open[m.id] ? 'Show less' : 'Details'}<small>${inside(m)}</small></span>${ic('next', 'w-chev')}</a>${DESK && state.open[m.id] ? `<div class="w-md w-qfull">${mdBlocks(m.text).map(b => blockHTML(b, 'reader')).join('')}</div>` : ''}` : ''}${cmdButtons(m)}</div></div>`;
}
function myCmdHTML(c, m) {
  const i = c.msgs.indexOf(m), bad = m.result && !m.result.ok;
  return `<div class="w-m out tail" data-i="${i}"><div class="w-bb"><span class="w-qtag w-tag-cmd">${ic('bolt')}You asked to start a ticket</span><p>${esc(m.title)}</p><span class="w-mt">${m.time}${tick(m.tick)}</span></div></div>${m.result ? `<div class="w-day w-sys ${bad ? 'w-refused' : ''}"><span>${esc(m.result.text)}</span></div>` : ''}${bad ? `<div class="w-refact"><button class="w-qb w-prim" data-act="allowphone" data-i="${i}">Allow this phone</button><button class="w-qb" data-act="askws">Ask ${esc(ws(c.ws).name)}</button></div>` : ''}`;
}
function ticketResult(w, key) {
  if (w.id === 'mgmt' && !state.phoneOk.mgmt) return { ok: false, text: `${w.name} does not let this phone start tickets.` };
  if (w.offline) return { ok: true, text: 'Waiting to send · the computer is not reachable' };
  return { ok: true, text: `${w.name} allowed it · ticket ${key} started` };
}
/* ORCH-3550: a typed password or token (the app's KeyHints.swift, a few of its shapes): the sheet asks before Send */
const KEY_HINTS = [[/(?<![A-Za-z0-9])(?:sk|pk|rk)[-_](?:live|test|proj|ant)?[-_]?[A-Za-z0-9_-]{16,}/, 'api-key'], [/(?<![A-Za-z0-9])(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}/, 'github-token'], [/(?<![A-Za-z0-9])glpat-[A-Za-z0-9_-]{16,}/, 'gitlab-token'], [/(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}/, 'aws-key']];
function keyHint(t) { for (const [rx, name] of KEY_HINTS) { const m = t.match(rx); if (m) return { value: m[0], name: /shop/i.test(t) ? 'shop-' + name : name }; } return null; }
function keySheet(c) {
  const k = state.keyask, w = ws(c.ws), forTicket = c.key ? "Only this ticket's helper may use it." : 'A helper may use it when a ticket needs it.';
  return `<div class="w-sheet" role="dialog" aria-label="This message holds a key"><h3>This message holds a key</h3><p>Keep it safe on ${esc(w.name)} as a key. ${forTicket} The chat shows only its name.</p><div class="w-card w-sheetlist"><label class="w-cell"><span class="w-stack"><small>Name</small><input id="keyname" value="${esc(k.name)}" aria-label="Key name" autocapitalize="off"></span></label><button class="w-cell" data-act="keykeep">${ic('key')}<span><b>Keep it as a key and send</b></span></button><button class="w-cell" data-act="keyremove">${ic('x')}<span>Remove it and send</span></button></div><button class="w-sheetcancel" data-act="closesheet">Cancel</button></div>`;
}
function plusSheet(c) {
  const w = ws(c.ws);
  return `<div class="w-sheet" role="dialog" aria-label="Share or start"><h3>Share in this chat</h3><div class="w-grid3"><button data-act="closesheet"><span class="w-hue-b">${ic('image')}</span>Photo</button><button data-act="closesheet"><span class="w-hue-c">${ic('camera')}</span>Camera</button><button data-act="closesheet"><span class="w-hue-e">${ic('file')}</span>File</button></div>
  <div class="w-card w-sheetlist w-sheetdo"><a class="w-cell" href="#/new/${w.id}/talk">${ic('compose')}<span class="w-stack"><b>New chat</b><small>in ${esc(w.name)}</small></span></a><button class="w-cell" data-act="startticket">${ic('bolt')}<span class="w-stack"><b>Start a ticket</b><small>${esc(w.name)} decides if this phone may</small></span></button></div>
  <p>${ic('lock', 'w-pi')}Only people in this chat can open what you share here.</p><button class="w-sheetcancel" data-act="closesheet">Cancel</button></div>`;
}
function wsSheet(w) {
  return `<div class="w-scrim" data-act="closesheet"><div class="w-sheet" role="dialog" aria-label="New in ${esc(w.name)}"><h3>${esc(w.name)}</h3><div class="w-card w-sheetlist"><a class="w-cell" href="#/new/${w.id}/talk">${ic('compose')}<span class="w-stack"><b>New chat</b><small>Say or type what you need</small></span></a><a class="w-cell" href="#/new/${w.id}/type?ticket=1">${ic('bolt')}<span class="w-stack"><b>Start a ticket</b><small>${esc(w.name)} decides if this phone may</small></span></a></div><button class="w-sheetcancel" data-act="closesheet">Cancel</button></div></div>`;
}

/* ---------- round 6: @mentions in group chats, passing work on, who may do what ---------- */
state.allow = { 'mgmt-24:mgmt': { mode: 'always', when: '29 Nov' } };
state.phoneOk = {};
const mayMode = (c, x) => (state.allow[c.id + ':' + x] || { mode: 'ask' }).mode;
const MENTION = () => [...WS.map(w => [w.name, w]), ['Anna Keller', PEOPLE.anna], ['Anna', PEOPLE.anna], ['Severin', PEOPLE.me]].sort((a, b) => b[0].length - a[0].length);
function mtext(t) {
  const names = MENTION(), rx = new RegExp('@(' + names.map(n => n[0].replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')(?![\\w])', 'g');
  let out = '', last = 0, m;
  while ((m = rx.exec(t))) { out += esc(t.slice(last, m.index)); last = rx.lastIndex; const o = names.find(n => n[0] === m[1])[1]; out += `<span class="w-mention w-hue-${o.hue}">@${esc(m[1])}</span>`; }
  return out + esc(t.slice(last));
}
CHATS.push({ id: 'mgmt-24', ws: 'mgmt', key: 'MGMT-24', title: 'Second server: order and test', status: 'ask', unread: 0, time: '10:21', hue: 'b', members: ['mgmt', 'orch', 'me', 'anna'], msgs: [
  { k: 'day', text: 'Today' },
  { k: 'text', from: 'me', text: '@Management please order the second server.', time: '10:02', tick: 'read' },
  { k: 'text', from: 'mgmt', text: 'On it.', time: '10:02' },
  { k: 'md', id: 'srv', from: 'mgmt', summary: 'The second server is ordered: CHF 6 per month, ready in about one hour.', text: '', time: '10:14' },
  { k: 'text', from: 'mgmt', text: '@ORCH Development please test the switch-over on Friday.', time: '10:15' },
  { k: 'cmd', id: 'c2', from: 'orch', ask: true, what: 'start', title: 'Test the switch-over on Friday', summary: 'Passed on by Management. The first server is off for about ten minutes, Friday 22:00.', text: ['### What the test does', '1. Switches the first server off for ten minutes.', '2. Watches that every chat still arrives through the second one.', '3. Switches the first server on again and writes what happened here.', '> During the ten minutes shared links may open a little slower.'].join('\n'), done: 'ORCH Development started: Test the switch-over on Friday', time: '10:16' },
  { k: 'text', from: 'anna', text: '@ORCH Development danke. Bitte kurz melden, wenn der Test fertig ist.', time: '10:21' }
] });
function mayRows(c) {
  return c.members.filter(x => x !== 'me').map(x => {
    const o = who(x), a = state.allow[c.id + ':' + x], mode = mayMode(c, x);
    const line = o.person
      ? { ask: 'may tag workspaces here. They ask you first.', always: `may give the workspaces tasks here · Always · given by you on ${a && a.when}`, never: 'may write here, but not give tasks' }[mode]
      : { ask: 'asks you before it starts something here', always: `may start tickets here · Always · given by you on ${a && a.when}`, never: 'may only send messages here' }[mode];
    return `<div class="w-may" data-act="mayopen" data-m="${x}" role="button" tabindex="0">${av(o, 'xs')}<span><b>${esc(o.name)}</b> ${line}</span>${mode === 'always' ? `<button data-act="takeback" data-k="${c.id}:${x}">Take back</button>` : ic('next', 'w-chev')}</div>`;
  }).join('');
}
const maySection = c => `<h3 class="w-glabel">Who may do what here</h3><div class="w-card w-maycard">${mayRows(c)}</div>`;
function updatePicker() {
  const inp = $('#msg'), old = $('#picker');
  if (old) old.remove();
  if (!inp) return;
  const c = chat(DESK ? state.lastChat : parse().seg[1]), m = /(^|\s)@([\w ]*)$/.exec(inp.value);
  if (!c || !m || !multi(c)) return;
  const list = c.members.filter(x => x !== 'me').map(who).filter(o => o.name.toLowerCase().startsWith(m[2].toLowerCase()));
  if (!list.length) return;
  const el = document.createElement('div');
  el.id = 'picker'; el.className = 'w-pick'; el.setAttribute('role', 'listbox'); el.setAttribute('aria-label', 'People and workspaces in this chat');
  el.innerHTML = '<p class="w-pickhint">Tagging a workspace gives it a task</p>' + list.map(o => `<button data-pick="${esc(o.name)}" role="option">${av(o, 'xs')}<b>${esc(o.name)}</b><small>${o.person ? 'Person' : 'Workspace'}</small></button>`).join('');
  inp.closest('footer').before(el);
}
function afterMention(c, text) {
  const hit = MENTION().find(n => text.includes('@' + n[0]) && !n[1].person && c.members.includes(n[1].id));
  if (!hit || !multi(c)) return;
  const o = hit[1], task = text.replace('@' + hit[0], '').replace(/^[\s,:]*(please|bitte)?\s*/i, '').replace(/\.$/, '');
  setTimeout(() => {
    const mode = mayMode(c, o.id);
    if (mode === 'always') c.msgs.push({ k: 'text', from: o.id, text: 'On it.', time: now() });
    else if (mode === 'never') c.msgs.push({ k: 'text', from: o.id, text: 'I may not start anything in this chat. You can change that in the chat info.', time: now() });
    else { const id = 'cx' + c.msgs.length; c.msgs.push({ k: 'cmd', id, from: o.id, ask: true, what: 'start', title: task.charAt(0).toUpperCase() + task.slice(1), summary: 'You asked for this in the chat.', text: '', done: `${o.name} started: ${task}`, time: now() }); }
    if ((DESK ? state.lastChat : parse().seg[1]) === c.id) { render(true); const t = $('#thread'); if (t) t.scrollTop = t.scrollHeight; }
  }, 900);
}

/* ---------- the same chat in the workspace (workspace.html, 1280 and wider) ---------- */
function deskMD(c, m) {
  const open = !!state.open[m.id], dig = isDigest(m.text);
  const tag = TAGS[m.type] ? `<span class="w-qtag w-tag-${m.type}">${TAGS[m.type]}</span>` : '';
  const atts = m.att ? `<div class="w-atts">${m.att.map(id => { const it = IT[id]; return it.t === 'img' ? `<a class="w-attthumb" href="#/open/${id}" aria-label="Open picture ${esc(it.name)}"><span class="w-ph w-ph${it.ph}"></span></a>` : `<a class="w-attchip" href="#/open/${id}"><span class="w-docic">${it.badge || 'PDF'}</span><span class="w-doct"><b>${esc(it.name)}</b><small>${it.meta}</small></span></a>`; }).join('')}</div>` : '';
  const sum = m.summary ? `${tag}<div class="w-md w-dsum"><p>${inline(m.summary)}</p></div>${atts}` : '';
  if (!m.text) return sum;
  let body = '', cut = false;
  if (dig) {
    const d = parseDigest(m.text);
    body = open ? digestReader(m.text, m.counts)
      : `${m.summary ? '' : `<div class="w-md"><p>${esc(d.head)}</p></div>`}<div class="w-dgpeek">${d.items.slice(0, 5).map(x => `<div class="w-dgrow"><div><a class="w-kchip" data-act="key" data-key="${x.key}">${x.key}</a><b>${inline(x.title)}</b></div><p>${inline(x.res)}</p></div>`).join('')}</div>`;
    cut = true;
  } else {
    const bl = mdBlocks(m.text), B = 12;
    let used = 0, html = '';
    for (const b of bl) {
      if (open) { html += blockHTML(b, 'reader'); continue; }
      if (cut) continue;
      if (!m.summary && (b.t === 'code' || b.t === 'table')) { cut = true; continue; }
      const e = Math.ceil(est(b) / 2), left = B - used;
      if (used + e <= B) { html += blockHTML(b, 'reader'); used += e; continue; }
      if (left >= 2 && (b.t === 'p' || b.t === 'q')) html += blockHTML(b, 'reader', '', left);
      cut = true;
    }
    body = `<div class="w-md w-dprev">${html}</div>`;
  }
  const more = cut || open ? `<a class="w-morerow" href="#/read/${c.id}/${m.id}"><span>${open ? 'Show less' : 'Details'}<small>${inside(m)}</small></span>${ic('next', 'w-chev')}</a>` : '';
  return `${sum}${m.summary && body ? '<div class="w-dsep"></div>' : ''}${body}${more}`;
}
function deskInfo(c) {
  const w = ws(c.ws), all = itemsOf(c.id), tab = state.deskTab, muted = !!state.mute[c.id];
  const list = itemsOf(c.id, { media: 'img', files: 'pdf', links: 'link' }[tab]);
  let shared;
  if (!list.length) shared = `<p class="w-none">No ${tab} in this chat yet.</p>`;
  else if (tab === 'media') shared = `<div class="w-mgrid">${list.map(([k, it]) => `<a href="#/open/${k}" aria-label="${esc(it.name)}"><span class="w-ph w-ph${it.ph}"></span></a>`).join('')}</div>`;
  else shared = `<div class="w-card w-flat">${list.map(([k, it]) => `<a class="w-frow ${it.ended ? 'gone' : ''}" href="#/open/${k}">${tab === 'files' ? `<span class="w-docic">${it.badge || 'PDF'}</span>` : `<span class="w-ph w-sq w-ph${it.ph}"></span>`}<span class="w-doct"><b>${esc(it.name)}</b><small>${tab === 'files' ? it.meta : esc(it.desc)}</small>${life(it)}</span></a>`).join('')}</div>`;
  return `<header class="w-dih"><b>Chat info</b></header><div class="w-dscroll">
  <div class="w-hero1">${chatAv(c, 'xl')}<h2>${esc(c.title)}</h2><p>${c.key} · ${esc(w.name)}</p><p class="w-st w-st-${c.status}">${STATUS[c.status]}</p></div>
  <h3 class="w-glabel">Media, links and files · ${all.length}</h3>
  <div class="w-seg w-dseg">${['media', 'files', 'links'].map(t => `<a href="#" data-act="desktab" data-tab="${t}" class="${t === tab ? 'on' : ''}">${t[0].toUpperCase() + t.slice(1)}</a>`).join('')}</div>${shared}
  <div class="w-card"><div class="w-cell"><span class="w-celli w-hue-e">${ic('belloff')}</span><span>Mute this chat</span>${toggle(muted, 'mute" data-id="' + c.id, 'Mute this chat')}</div></div>
  <h3 class="w-glabel">${c.members.length} in this chat</h3>
  <div class="w-card"><a class="w-cell w-addrow" href="#/add/${c.id}"><span class="w-celli w-hue-a">${ic('plus')}</span><span>Add workspace or person</span></a>${memberRows(c)}</div>
  ${maySection(c)}<p class="w-foot">${ic('lock', 'w-pi')}Only people in this chat can open what is shared here.</p></div>`;
}
function renderDesk(keep) {
  const r = parse(), root = $('#desk');
  const c = r.seg[0] === 'chat' && chat(r.seg[1]) || chat('orch-rule'), w = ws(c.ws);
  const oldTop = keep && $('#thread') ? $('#thread').scrollTop : null, draft = keep && $('#msg') ? $('#msg').value : '';
  const leftTop = keep && $('.w-dleft .w-dscroll') ? $('.w-dleft .w-dscroll').scrollTop : null;
  if (!keep) { state.sheet = sheetParam(r); state.deskRead = /^[a-z0-9]+$/.test(r.q.get('read') || '') ? r.q.get('read') : null; const o = r.q.get('open') || ''; state.open = /^[a-z0-9]+$/.test(o) ? { [o]: true } : {}; const t = r.q.get('tab'); state.deskTab = ['media', 'files', 'links'].includes(t) ? t : 'media'; state.deskView = r.q.get('view') === 'outside' ? '#/outside' : null; }
  c.unread = 0; state.lastChat = c.id;
  const left = WS.map(x => `<section class="w-dws"><h3>${av(x, 'xs' + (x.offline ? ' w-off' : ''))}<span>${esc(x.name)}</span>${x.offline ? '<em class="w-warn">not reachable</em>' : ''}</h3>${chatsOf(x.id).map(k => `<a class="w-dchat ${k.id === c.id ? 'on' : ''}" href="#/chat/${k.id}"><span class="w-r1"><b>${esc(k.title)}</b><time>${k.time}</time></span><span class="w-r15"><span class="w-key">${k.key}</span><span class="w-st w-st-${k.status}">${STATUS[k.status]}</span></span><span class="w-r2"><span class="w-pv one">${preview(k, true)}</span>${k.unread ? `<span class="w-ub">${k.unread}</span>` : ''}</span></a>`).join('') || '<p class="w-dnone">No chats yet</p>'}</section>`).join('');
  const thread = c.msgs.map((m, i) => { const n = c.msgs[i + 1], p = c.msgs[i - 1]; return msgHTML(c, m, !n || n.from !== m.from || m.tick === 'fail' ? 'tail' : '', !p || p.from !== m.from); }).join('');
  const rq = state.reply && state.reply.chat === c.id && state.reply.q;
  const replyBar = replyBarHTML(c);
  const banner = w.offline ? `<div class="w-banner">${ic('offline')}<span><b>Computer not reachable</b> since ${w.offline}. Your messages wait here and send by themselves when it is back.</span></div>` : '';
  const sub = `${c.key} · ${multi(c) ? c.members.map(x => x === 'me' ? 'You' : who(x).name).join(', ') : esc(w.name)}`;
  const v = state.deskView, light = v ? `<div class="w-dlight"><div class="w-dlightin">${v.startsWith('#/open/') ? scrOpen(v.slice(7)) : v === '#/outside' ? scrOutside() : scrAdd(v.slice(6))}</div></div>` : '';
  root.innerHTML = `<aside class="w-dleft"><header class="w-dih"><b>Chats</b><a href="index.html" class="w-dswitch">Phone view</a></header><div class="w-dscroll">${left}</div></aside>
  <main class="w-dmid"><header class="w-dhead">${chatAv(c, 'sm')}<span><b>${esc(c.title)}</b><small>${sub}</small></span><em class="w-st w-st-${c.status}">${STATUS[c.status]}</em></header>${banner}
  <div class="w-body w-dthread" id="thread"><div class="w-dcol">${thread}</div></div>${replyBar}
  <footer class="w-cp"><div class="w-dcol w-dcp"><button class="w-cpb" data-act="attach" aria-label="Share or start something">${ic('plus')}</button><label class="w-cpf"><input id="msg" type="text" placeholder="${rq ? 'Type your answer' : 'Message'}" aria-label="Message" autocomplete="off"></label><button class="w-cpb w-cpsend" id="sendbtn" data-act="send" aria-label="Voice message">${ic('mic')}</button></div></footer></main>
  <aside class="w-dright ${state.deskRead ? 'w-dreading' : ''}">${state.deskRead ? deskReadPane(c) : deskInfo(c)}</aside>${light}${sheetWrap(c)}${state.sheet === 'attach' ? `<div class="w-dlight" data-act="closesheet">${plusSheet(c)}</div>` : ''}`;
  root.classList.toggle('w-dwide', !!state.deskRead);
  const lst = $('.w-dleft .w-dscroll'), sel = $('.w-dchat.on');
  if (leftTop !== null) lst.scrollTop = leftTop; else if (sel) lst.scrollTop = Math.max(0, sel.offsetTop - lst.offsetTop - 160);
  const body = $('#thread'), at = /^[a-z]+$/.test(r.q.get('at') || '') ? r.q.get('at') : '';
  if (oldTop !== null) body.scrollTop = oldTop;
  else if (at && at !== 'top' && $(`[data-at="${at}"]`, body)) body.scrollTop = $(`[data-at="${at}"]`, body).offsetTop - body.offsetTop - 12;
  else if (at !== 'top' && !Object.keys(state.open).length) body.scrollTop = body.scrollHeight;
  if (draft) { $('#msg').value = draft; syncSend(); }
  else if (!keep && r.q.get('pick')) $('#msg').value = '@';
  updatePicker();
  if (rq) $('#msg').focus({ preventScroll: true });
  if ($('#loading')) setTimeout(() => { const l = $('#loading'); if (l) l.classList.add('gone'); }, 450);
}

/* ---------- screen index (outside the phone) ---------- */
const INDEX = [
  ['1 · Workspaces', [['Workspaces list', '#/'], ['Offline workspace', '#/ws/huber'], ['Swiped left: Read all, Hide', '#/?swipe=fern&hidden='], ['Long press: the same two', '#/?hold=fern&hidden='], ['Hidden on this phone: the line at the end', '#/?hidden=huber,pers'], ['The line opened', '#/?hidden=huber,pers&open=1'], ['All hidden: the way back is open', '#/?hidden=all']]],
  ['2 · Search', [['Tickets tab: pinned, then by day, with New ticket', '#/tickets'], ['Tickets tab, searching', '#/tickets?q=release'], ['Search, hits highlighted; older tickets from the computers', '#/search?q=release'], ['Search, still asking the computers', '#/search?q=release&ask=1'], ['Search, nothing found', '#/search?q=zebra'], ['Search, before typing', '#/search']]],
  ['3 · Chats of a workspace', [['Fernscout chats', '#/ws/fern'], ['ORCH Development chats', '#/ws/orch']]],
  ['3b · Spaces', [['On top of their workspace', '#/ws/fern'], ['Chat', '#/space/winter'], ['Needs you', '#/space/winter/needs'], ['Answer in your own words', '#/space/winter?reply=s1'], ['Nothing said yet', '#/space/camp'], ['Nothing needs you here', '#/space/camp/needs'], ['Computer not reachable', '#/space/wengen']]],
  ['4 · Conversation', [['Messages and ticks', '#/chat/fern-20?at=top'], ['Steps progress', '#/chat/fern-20?at=voice'], ['Helper is working', '#/chat/fern-20'], ['Keyboard open in a chat', '#/chat/fern-20?kb=1']]],
  ['5 · Questions in the chat', [['Answered + Undo', '#/chat/orch-2516?at=top'], ['Yes / No, A / B / C, free answer', '#/chat/orch-2516'], ['Free answer in the normal field', '#/chat/orch-2516?reply=q4']]],
  ['6 · Shared file, picture, link', [['In the chat', '#/chat/fern-20?at=files'], ['File opens in the app', '#/open/notes'], ['Picture opens in the app', '#/open/shot1'], ['Link opens with its key', '#/open/test'], ['This link ended', '#/open/price26'], ['Save to Files / Open in Safari', '#/open/test?sheet=share'], ['Share a photo or file', '#/chat/fern-20?sheet=attach']]],
  ['7 · Finished work', [['Looks good / Ask for changes', '#/chat/fern-18']]],
  ['8 · Several workspaces and people', [['Chat with four', '#/chat/mgmt-22'], ['+ Add workspace or person', '#/add/mgmt-22']]],
  ['0 · Needs you', [['Questions and results from every workspace', '#/needs'], ['A result with one picture: Accept there', '#/needs?one'], ['Nothing needs you: what is going on', '#/needs?nothing'], ['Pinned pages on their workspace', '#/ws/fern']]],
  ['9 · Chat info', [['Chat info', '#/info/fern-20'], ['Files and links, all kinds', '#/media/fern-20/all'], ['Media', '#/media/fern-20/media'], ['Files', '#/media/fern-20/files'], ['Links', '#/media/fern-20/links'], ['Chat info, four members', '#/info/mgmt-22']]],
  ['10 · New chat', [['Pick workspace', '#/new'], ['Talk, before', '#/new/fern/talk'], ['Talk, screen stays on', '#/new/fern/talk?rec=1'], ['Talk, after Stop: nothing sent yet', '#/new/fern/talk?rec=done'], ['Type, field on keyboard', '#/new/fern/type']]],
  ['11 · Voice message', [['Voice message with its words', '#/chat/fern-20?at=voice']]],
  ['12 · Offline', [['Computer not reachable; message and photo waiting to send', '#/chat/bh-4'], ['Not sent: a refused message, Try again', '#/chat/fern-21']]],
  ['13 · Empty', [['Workspace without chats', '#/ws/pers'], ['Search without hits', '#/search?q=zebra']]],
  ['14 · Settings', [['Settings', '#/settings'], ['The workspaces behind their line', '#/settings/workspaces'], ['Security', '#/settings/security'], ['Add workspace (invite link)', '#/settings/add'], ['Voice language', '#/settings/language']]],
  ['15 · Long messages', [["Today's style (no summary, folded by the app)", '#/chat/orch-2301?at=top'], ['With a summary', '#/chat/orch-rule?at=top'],
    ["Today's style: first line, rest folded", '#/chat/orch-2301?at=long'], ["Today's style in the reader", '#/read/orch-2301/report'], ['With a summary: real cards for the asks', '#/chat/orch-rule?at=cards'],
    ['Digest details: one row per ticket', '#/read/orch-rule/digest'], ["Today's style: digest opened", '#/read/orch-2301/digest'],
    ['Result: files under the summary', '#/chat/orch-rule?at=result'], ['Result details: markdown', '#/read/orch-rule/scan'],
    ["Today's style: code and table only behind Details", '#/chat/orch-2512?at=top'], ['Table as cards in the reader', '#/read/orch-2512/md2?at=table'], ['Markdown in the reader', '#/read/orch-2512/md1'], ['Code in the reader', '#/read/orch-2512/md2?at=code'], ['Table in the reader', '#/read/orch-2512/md2?at=table'],
    ['Long question: Details + buttons', '#/chat/orch-rule'], ['Long question in the reader', '#/read/orch-2301/q7'], ['Long press: Reply, Copy text, Share', '#/chat/orch-2301?menu=3'], ['Pull request chip opens its page', '#/open/pr-3538']]],
  ['17 · Wants to do something: you allow it or not', [['Fernscout wants to start a ticket', '#/chat/fern-25'], ['Its details, buttons stay', '#/read/fern-25/c1'], ['More: Always, with what it covers', '#/chat/fern-25?sheet=more:c1'], ['After the answer: one quiet line', '#/chat/fern-25?at=top'], ['+ in a chat: New chat, Start a ticket', '#/chat/fern-18?sheet=attach'], ['+ in a workspace', '#/ws/fern?sheet=wsplus'], ['Start a ticket from the phone', '#/new/fern/type?ticket=1'], ['Refused: Allow this phone / Ask Management', '#/chat/mgmt-19'], ['Refused chat in the list: Not allowed', '#/ws/mgmt']]],
  ['18 · A sender from outside', [['From GitHub: same summary + Details', '#/chat/orch-2533'], ['From GitHub: details', '#/read/orch-2533/gh1']]],
  ['19 · Group chat: @ a workspace or person', [['Mentions, On it, may I start this?', '#/chat/mgmt-24'], ['Typing @ opens the members', '#/chat/mgmt-24?kb=1&pick=1'], ['Passing work on: details', '#/read/mgmt-24/c2'], ['Who may do what here, Take back', '#/info/mgmt-24?at=may'], ['Change a row: Ask me / Always / Never', '#/info/mgmt-24?at=may&sheet=may:orch']]],
  ['21 · Stop a working helper', [['Working, top right', '#/chat/orch-2467'], ['The sheet with Stop', '#/chat/orch-2467?sheet=helper'], ['Stopping…', '#/chat/orch-2467?sheet=helper&helper=stopping'], ['Stopped, Continue', '#/chat/orch-2467?sheet=helper&helper=stopped'], ['Computer is off', '#/chat/orch-2467?sheet=helper&helper=waiting']]],
  ['20 · Outside the app', [['Lock screen: answer on the notification', '#/lock'], ['Lock screen: answered, tap to take it back', '#/lock?noted=Yes'], ['What GitHub or Slack receives', '#/outside']]]
];
function drawIndex() {
  if (DESK) return;
  const cur = location.hash || '#/';
  $('#ix').innerHTML = `<p class="w-ixk">PHONE APP · MOCKUP</p><h2>orch iPhone app</h2><p class="w-ixp">Workspaces are the chat list. Tap one to see its chats, tap a chat to talk. Demo data, everything clickable.</p><h3>16 · Same chat in the workspace</h3><div><a href="workspace.html#/chat/orch-rule?at=top">With a summary (wide)</a><a href="workspace.html#/chat/orch-2301?at=top">Today, no summary (wide)</a><a href="workspace.html#/chat/orch-2512?at=top">Markdown (wide)</a><a href="workspace.html#/chat/fern-25">Wants to start a ticket (wide)</a><a href="workspace.html#/chat/orch-2533">From GitHub (wide)</a><a href="workspace.html#/chat/mgmt-24">Group chat with @ (wide)</a></div>` +
    INDEX.map(g => `<h3>${g[0]}</h3><div>${g[1].map(s => `<a href="${s[1]}" data-ix class="${s[1] === cur ? 'on' : ''}">${s[0]}</a>`).join('')}</div>`).join('');
}

/* ---------- router ---------- */
function parse() {
  const h = location.hash.replace(/^#\/?/, '');
  const i = h.indexOf('?');
  return { seg: (i < 0 ? h : h.slice(0, i)).split('/').filter(Boolean).map(decodeURIComponent), q: new URLSearchParams(i < 0 ? '' : h.slice(i + 1)) };
}
function stopTimers() { timers.forEach(clearInterval); timers = []; }
function render(keep, quiet) {
  if (DESK) return renderDesk(keep);
  const app = $('#app'), r = parse(), s = r.seg;
  const oldTop = keep && $('.w-body', app) ? $('.w-body', app).scrollTop : null;
  const draft = keep && $('#msg') ? $('#msg').value : '';
  let html;
  try {
    switch (s[0] || 'home') {
      case 'home':
        if (!keep) { state.swipe = r.q.get('swipe'); state.wsMenu = r.q.get('hold'); if (r.q.has('hidden')) { state.hidden = {}; for (const id of r.q.get('hidden') === 'all' ? WS.map(w => w.id) : r.q.get('hidden').split(',')) state.hidden[id] = true; state.hiddenOpen = r.q.has('open'); } }
        html = scrHome(); break;
      case 'needs': if (!keep) { state.oneLook = r.q.has('one'); state.nothing = r.q.has('nothing'); } html = scrNeeds(); break;
      case 'tickets': html = scrTickets(r.q.get('q') || ''); break;
      case 'ws': if (!keep) state.sheet = r.q.get('sheet') === 'wsplus' ? 'wsplus' : null; html = scrWs(s[1]); break;
      case 'search': html = scrSearch(r.q.get('q') || ''); break;
      case 'chat':
        if (!keep && r.q.get('reply')) { const qm = chat(s[1]).msgs.find(m => m.q === r.q.get('reply')); if (qm) state.reply = { chat: s[1], q: qm.q, from: qm.from }; }
        if (!keep && r.q.get('helper')) state.helper[s[1]] = r.q.get('helper');
        if (!keep) { state.sheet = sheetParam(r); state.kb = !!r.q.get('kb'); state.menu = /^\d+$/.test(r.q.get('menu') || '') ? +r.q.get('menu') : null; }
        html = scrChat(s[1], r.q); break;
      case 'space':
        if (!keep && QS[r.q.get('reply')]) state.reply = { chat: s[1], q: r.q.get('reply'), from: chat(s[1]).ws };
        if (!keep) { state.sheet = null; state.menu = null; }
        html = scrSpace(s[1], s[2]); break;
      case 'open': if (!keep) state.sheet = r.q.get('sheet') === 'share' ? 'share' : null; html = scrOpen(s[1]); break;
      case 'read': if (!keep) state.sheet = sheetParam(r); html = scrRead(s[1], s[2]); break;
      case 'info': if (!keep) state.sheet = sheetParam(r); html = scrInfo(s[1]); break;
      case 'lock': if (!keep) state.noted = r.q.get('noted'); html = scrLock(); break;
      case 'outside': html = scrOutside(); break;
      case 'media': html = scrMedia(s[1], s[2] || 'media'); break;
      case 'add': html = scrAdd(s[1]); break;
      case 'new':
        if (!s[1]) html = scrNewPick();
        else if (s[2] === 'type') html = scrType(s[1], !!r.q.get('ticket'));
        else { if (!keep) { stopTimers(); state.rec = r.q.get('rec') === 'done' ? { on: false, n: SAY.length, sec: 9 } : r.q.get('rec') ? { on: true, n: 9, sec: 6 } : null; if (state.rec && state.rec.on) runRec(); } html = scrTalk(s[1]); }
        break;
      case 'settings': html = s[1] === 'add' ? scrAddWs() : s[1] === 'language' ? scrLang() : s[1] === 'workspaces' ? scrSetWorkspaces() : s[1] === 'security' ? scrSetSecurity() : scrSettings(); break;
      default: html = scrHome();
    }
  } catch (e) { html = scrHome(); console.error(e); }
  app.innerHTML = html;
  const body = $('.w-body', app);
  if (!keep && !quiet) app.firstElementChild.classList.add(goingBackAnim ? 'w-pop' : 'w-push');
  const at = /^[a-z]+$/.test(r.q.get('at') || '') ? r.q.get('at') : '';
  if ((s[0] === 'chat' || s[0] === 'space' && !s[2]) && body) {
    if (oldTop !== null) body.scrollTop = oldTop;
    else if (at === 'top') body.scrollTop = 0;
    else if (at && $(`[data-at="${at}"]`, body)) body.scrollTop = $(`[data-at="${at}"]`, body).offsetTop - body.offsetTop - 8;
    else body.scrollTop = body.scrollHeight;
    if (draft) { $('#msg').value = draft; syncSend(); }
    else if (!keep && r.q.get('pick')) $('#msg').value = '@';
    updatePicker();
    if (state.kb || state.reply && state.reply.chat === s[1]) $('#msg').focus({ preventScroll: true });
  } else if (oldTop !== null && body) body.scrollTop = oldTop;
  else if (s[0] === 'info' && body && at === 'may') body.scrollTop = body.scrollHeight;
  else if (s[0] === 'read' && body && at && $(`[data-at="${at}"]`, body)) body.scrollTop = $(`[data-at="${at}"]`, body).offsetTop - body.offsetTop - 12;
  if (s[0] === 'search' && !keep) { const q = $('#q'); q.focus(); q.setSelectionRange(q.value.length, q.value.length); }
  if (s[0] === 'new' && s[2] === 'type') { const f = $('#first'); f.focus({ preventScroll: true }); f.setSelectionRange(f.value.length, f.value.length); }
  if (s[0] === 'open' && $('#loading')) setTimeout(() => { const l = $('#loading'); if (l) l.classList.add('gone'); }, 450);
  drawIndex();
}
let goingBackAnim = false;
function syncSend() {
  const b = $('#sendbtn'), v = $('#msg');
  if (!b || !v) return;
  const on = v.value.trim().length > 0;
  b.classList.toggle('on', on);
  b.innerHTML = ic(on ? 'send' : 'mic');
  b.setAttribute('aria-label', on ? 'Send' : 'Voice message');
}
// undo: what the toast's Undo does; that toast stays longer
function toast(msg, undo) {
  let t = $('#w-toast');
  if (!t) { t = document.createElement('div'); t.id = 'w-toast'; t.className = 'w-toast'; t.setAttribute('role', 'status'); ($('#phone') || document.body).appendChild(t); }
  t.textContent = msg; t.classList.add('on'); toast.undo = undo || null; t.classList.toggle('w-withundo', !!undo);
  if (undo) t.insertAdjacentHTML('beforeend', '<button data-act="toastundo">Undo</button>');
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove('on'), undo ? 6000 : 2200);
}
function deliver(c, m) {
  if (ws(c.ws).offline) return;
  setTimeout(() => { m.tick = 'deliv'; if (parse().seg[1] === c.id) render(true); }, 700);
  setTimeout(() => { m.tick = 'read'; if (parse().seg[1] === c.id) render(true); }, 1700);
}
function sendMsg(c, text, quote) {
  const m = { k: 'text', from: 'me', text, quote, time: now(), tick: ws(c.ws).offline ? 'wait' : 'sent' };
  const i = c.msgs.findIndex(x => x.k === 'working');
  if (i >= 0) c.msgs.splice(i, 0, m); else c.msgs.push(m);
  c.time = now();
  deliver(c, m);
  afterMention(c, text);
}
function createChat(wid, text, ticket) {
  const w = ws(wid), key = `${w.pre}-${w.next++}`, id = key.toLowerCase();
  const title = text.length > 34 ? text.slice(0, 32).replace(/\s+\S*$/, '') + '…' : text;
  const c = { id, ws: wid, key, title, status: w.offline ? 'held' : 'work', unread: 0, time: now(), hue: 'a', members: [wid, 'me'], msgs: [{ k: 'day', text: 'Today' }, { k: 'text', from: 'me', text, time: now(), tick: w.offline ? 'wait' : 'sent' }] };
  if (ticket) { const res = ticketResult(w, key); c.msgs[1] = { k: 'mycmd', from: 'me', title: text, time: now(), tick: w.offline ? 'wait' : 'read', result: res }; if (!res.ok) c.status = 'refused'; else if (!w.offline) c.msgs.push({ k: 'working', text: 'Helper is working: reading the ticket' }); }
  else if (!w.offline) { c.msgs.push({ k: 'working', text: 'Helper is working: reading your message' }); deliver(c, c.msgs[1]); }
  CHATS.unshift(c);
  fromIndex = true;
  location.replace('#/chat/' + id);
}
function runRec() {
  stopTimers();
  timers.push(setInterval(() => { if (!state.rec || !state.rec.on) return; if (state.rec.n < SAY.length) state.rec.n++; render(true); }, 420));
  timers.push(setInterval(() => { if (state.rec && state.rec.on) { state.rec.sec++; } }, 1000));
}

/* ---------- events ---------- */
// a drag to the left on a workspace shows its two buttons; a drag back or a tap elsewhere closes them
let dragX = null;
document.addEventListener('pointerdown', e => { const a = e.target.closest('[data-wsrow]'); dragX = a ? { id: a.dataset.wsrow, x: e.clientX, y: e.clientY } : null; });
document.addEventListener('dragstart', e => { if (e.target.closest('[data-wsrow]')) e.preventDefault(); });
document.addEventListener('pointerup', e => {
  if (!dragX) return;
  const dx = e.clientX - dragX.x, far = Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(e.clientY - dragX.y);
  if (far) { state.swipe = dx < 0 ? dragX.id : null; dragX.done = true; render(true); }
});
document.addEventListener('click', e => {
  if (dragX && dragX.done) { dragX = null; e.preventDefault(); return; }
  if ((state.swipe || state.wsMenu) && !e.target.closest('.w-swacts,.w-wsmenu')) { state.swipe = state.wsMenu = null; e.preventDefault(); render(true); return; }
  if (pressT === 'done') { pressT = null; e.preventDefault(); return; }
  if (DESK) {
    if (state.deskView && (e.target.closest('[data-back]') || e.target.classList.contains('w-dlight'))) { e.preventDefault(); state.deskView = null; state.sheet = null; render(true); return; }
    const a = e.target.closest('a[href^="#/"]');
    if (a && !a.dataset.act) {
      const h = a.getAttribute('href');
      if (h.startsWith('#/read/')) { e.preventDefault(); const id = h.split('/')[3].split('?')[0]; if (innerWidth >= 1600) state.deskRead = state.deskRead === id ? null : id; else state.open[id] = !state.open[id]; render(true); return; }
      if (h.startsWith('#/open/') || h.startsWith('#/add/')) { e.preventDefault(); state.deskView = h.split('?')[0]; render(true); return; }
      if (h.startsWith('#/new/')) { e.preventDefault(); state.sheet = null; render(true); toast('Opens a new chat here, the same as on the phone'); return; }
      if (!h.startsWith('#/chat/')) { e.preventDefault(); return; }
    }
  }
  const ix = e.target.closest('[data-ix]');
  if (ix) { fromIndex = true; return; }
  const a = e.target.closest('[data-back]');
  if (a && depth > 0) { e.preventDefault(); goingBack = true; depth--; history.back(); return; }
  const rep = e.target.closest('[data-replace]');
  if (rep) { e.preventDefault(); replacing = true; location.replace(rep.getAttribute('href')); return; }
  const k = e.target.closest('[data-key]');
  if (k) { const f = $('#first') || $('#msg'); if (f) { f.value = k.dataset.key === 'del' ? f.value.slice(0, -1) : f.value + k.dataset.key; f.focus(); syncSend(); updatePicker(); } return; }
  const pk = e.target.closest('[data-pick]');
  if (pk) { const f = $('#msg'); f.value = f.value.replace(/@[\w ]*$/, '@' + pk.dataset.pick + ' '); updatePicker(); f.focus(); syncSend(); return; }
  const b = e.target.closest('[data-act]');
  if (!b) { if (state.kb && e.target.closest('#thread') && !e.target.closest('a,button')) { state.kb = false; render(true); } return; }
  const act = b.dataset.act, r = parse(), c = DESK ? chat(state.lastChat) : ['chat', 'read', 'info', 'space'].includes(r.seg[0]) ? chat(r.seg[1]) : null, inRead = r.seg[0] === 'read';
  switch (act) {
    case 'acceptone': { const id = b.dataset.q; state.ans[id] = { opt: 0, text: QS[id].opts[0].l, time: now() }; render(true); toast('Accepted', () => { delete state.ans[id]; render(true); }); break; }
    case 'walkend': state.walk = null; render(true); break;
    case 'ans': { const q = QS[b.dataset.q], i = +b.dataset.i; state.walk = c ? c.id : null; state.ans[b.dataset.q] = { opt: i, text: q.opts[i].l, time: now() }; if (c && c.status === 'ask') c.status = q.type === 'done' ? 'done' : 'work'; if (inRead) { fromIndex = true; location.hash = '#/chat/' + c.id; } else render(true); break; }
    case 'discard': state.ans[b.dataset.q] = { text: 'Discarded', discard: true, time: now() }; if (c && c.status === 'ask') c.status = 'work'; if (inRead) { fromIndex = true; location.hash = '#/chat/' + c.id; } else render(true); toast('Discarded · the helper is told'); break;
    case 'undo': delete state.ans[b.dataset.q]; if (c) c.status = 'ask'; render(true); toast('Answer taken back'); break;
    case 'reply': { const m = c.msgs.find(x => x.q === b.dataset.q); if (inRead) { fromIndex = true; location.hash = '#/chat/' + c.id + '?reply=' + m.q; break; } state.reply = { chat: c.id, q: m.q, from: m.from }; render(true); break; }
    case 'noreply': state.reply = null; render(true); break;
    case 'send': {
      const v = $('#msg').value.trim();
      if (!v) { toast('Tap or hold to record a voice message'); break; }
      const hint = !(state.reply && state.reply.chat === c.id && state.reply.q) && keyHint(v);
      if (hint) { state.keyask = { text: v, ...hint }; state.sheet = 'keyask'; render(true); $('#msg').value = v; break; }
      $('#msg').value = '';
      if (state.reply && state.reply.chat === c.id && state.reply.q) { state.ans[state.reply.q] = { text: v, time: now() }; state.reply = null; if (c.status === 'ask') c.status = 'work'; }
      else { const rp = state.reply && state.reply.chat === c.id ? c.msgs[state.reply.msg] : null; state.reply = null; sendMsg(c, v, rp ? { name: rp.from === 'me' ? 'You' : who(rp.from).name, text: plain(msgText(rp)).slice(0, 90) } : null); }
      render(true); $('#thread').scrollTop = $('#thread').scrollHeight; break;
    }
    case 'retry': { const m = c.msgs.find(x => x.id === b.dataset.id); if (ws(c.ws).offline) { m.tick = 'wait'; toast('It sends when the computer is back'); } else { m.tick = 'sent'; delete m.why; deliver(c, m); } render(true); break; }
    case 'attach': state.sheet = 'attach'; render(true); break;
    case 'keykeep': case 'keyremove': {
      const k = state.keyask, name = (($('#keyname') || {}).value || k.name).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 24) || k.name;
      sendMsg(c, k.text.split(k.value).join(act === 'keykeep' ? `[key ${name}]` : '[removed]'));
      state.keyask = null; state.sheet = null; state.kb = false; render(true); if ($('#msg')) $('#msg').value = '';
      if (act === 'keykeep') toast(`Kept as key ${name} on ${ws(c.ws).name}`);
      $('#thread').scrollTop = $('#thread').scrollHeight; break;
    }
    case 'sharesheet': state.sheet = 'share'; render(true); break;
    case 'saved': state.sheet = null; render(true); toast('Saved to Files'); break;
    case 'safari': state.sheet = null; render(true); toast('Opens in Safari with your access key'); break;
    case 'helper': state.sheet = 'helper'; render(true); break;
    case 'stophelper': {
      state.helper[c.id] = ws(c.ws).offline ? 'waiting' : 'stopping'; render(true);
      if (!ws(c.ws).offline) setTimeout(() => { if (state.helper[c.id] === 'stopping') { state.helper[c.id] = 'stopped'; render(true); } }, 1200);
      break;
    }
    case 'gohelper': delete state.helper[c.id]; state.sheet = null; render(true); break;
    case 'noteans': state.noted = b.dataset.o; state.ans.q2 = { opt: 0, text: b.dataset.o, time: now() }; render(true); break;
    case 'takeback': state.noted = null; delete state.ans.q2; render(true); break;
    case 'closesheet': if (e.target.closest('.w-sheet') && !e.target.closest('button')) break; state.sheet = null; render(true); break;
    case 'play': {
      const id = b.dataset.id;
      stopTimers();
      if (state.play === id) { state.play = null; render(true); break; }
      state.play = id; state.playId = id; state.playPos = 0; render(true);
      timers.push(setInterval(() => { state.playPos += 2; if (state.playPos >= 34) { state.play = null; state.playPos = 0; stopTimers(); } render(true); }, 380));
      break;
    }
    case 'mute': state.mute[b.dataset.id] = !state.mute[b.dataset.id]; render(true); break;
    case 'muteall': state.muteAll = !state.muteAll; render(true); break;
    case 'lang': state.lang = b.dataset.v; render(true); break;
    case 'addmember': { const cc = chat(b.dataset.chat), o = who(b.dataset.id) || { name: 'Jonas Huber' }; if (!who(b.dataset.id)) PEOPLE[b.dataset.id] = { id: b.dataset.id, name: 'Jonas Huber', ini: 'JH', hue: 'd', person: true }; cc.members.push(b.dataset.id); cc.msgs.push({ k: 'sys', text: 'You added ' + o.name }); render(true); toast(o.name + ' is in the chat'); break; }
    case 'asklink': { const it = IT[b.dataset.id], cc = chat(it.chat); sendMsg(cc, `Please share ${it.name} again.`); fromIndex = true; location.hash = '#/chat/' + cc.id; break; }
    case 'readall': {
      const w = ws(b.dataset.id), was = chatsOf(w.id).map(x => [x, x.unread]);
      was.forEach(([x]) => { x.unread = 0; }); state.swipe = state.wsMenu = null; render(true);
      toast(`Everything in ${w.name} is read.`, () => { was.forEach(([x, n]) => { x.unread = n; }); render(true); }); break;
    }
    case 'wshide': { const w = ws(b.dataset.id); state.hidden[w.id] = true; state.swipe = state.wsMenu = null; render(true); toast(`${w.name} is hidden on this phone only. No notifications here, nothing deleted.`, () => { delete state.hidden[w.id]; render(true); }); break; }
    case 'wsshow': delete state.hidden[b.dataset.id]; render(true); break;
    case 'hidline': state.hiddenOpen = !state.hiddenOpen; render(true); break;
    case 'toastundo': { const f = toast.undo; toast.undo = null; $('#w-toast').classList.remove('on'); if (f) f(); break; }
    case 'toast': toast(b.dataset.msg); break;
    case 'takeback': delete state.allow[b.dataset.k]; render(true); toast('Taken back. It asks you again from now on.'); break;
    case 'mayopen': state.sheet = 'may:' + b.dataset.m; render(true); break;
    case 'setmay': if (b.dataset.v === 'ask') delete state.allow[b.dataset.k]; else state.allow[b.dataset.k] = { mode: b.dataset.v, when: 'today' }; state.sheet = null; render(true); break;
    case 'more': state.sheet = 'more:' + b.dataset.id; render(true); break;
    case 'allowphone': { const pm = c.msgs[+b.dataset.i]; state.phoneOk[c.ws] = true; pm.result = { ok: true, text: `You allowed this phone · ticket ${c.key} started` }; c.status = 'work'; render(true); break; }
    case 'askws': sendMsg(c, 'Please let this phone start tickets.'); render(true); break;
    case 'replymsg': state.reply = { chat: c.id, msg: state.menu }; state.menu = null; render(true); $('#msg').focus({ preventScroll: true }); break;
    case 'deskreadclose': state.deskRead = null; render(true); break;
    case 'cmd': if (b.dataset.v === 'always') { const cm = c.msgs.find(x => x.id === b.dataset.id); state.allow[c.id + ':' + cm.from] = { mode: 'always', when: 'today' }; }
      state.sheet = null;
      state.cmd[b.dataset.id] = b.dataset.v; if (c && c.status === 'ask') c.status = 'work'; if (inRead) { fromIndex = true; location.hash = '#/chat/' + c.id; } else render(true); break;
    case 'wsplus': state.sheet = 'wsplus'; render(true); break;
    case 'startticket': { state.sheet = null; const w2 = ws(c.ws), m2 = { k: 'mycmd', from: 'me', title: c.title, time: now(), tick: w2.offline ? 'wait' : 'read', result: ticketResult(w2, c.key) }; const wi = c.msgs.findIndex(x => x.k === 'working'); if (wi >= 0) c.msgs.splice(wi, 0, m2); else c.msgs.push(m2); render(true); const t = $('#thread'); t.scrollTop = t.scrollHeight; break; }
    case 'desktab': e.preventDefault(); state.deskTab = b.dataset.tab; render(true); break;
    case 'key': { e.preventDefault(); const k = CHATS.find(x => x.key === b.dataset.key && x.id !== 'orch-rule'); if (k && (!c || k.id !== c.id)) location.hash = '#/chat/' + k.id; else toast(k ? 'You are in this chat' : 'Opens the chat ' + b.dataset.key); break; }
    case 'rowopen': b.classList.toggle('open'); break;
    case 'closemenu': if (e.target.closest('.w-ctxmenu')) break; state.menu = null; render(true); break;
    case 'copytext': state.menu = null; render(true); toast('Text copied'); break;
    case 'sharetext': state.menu = null; render(true); toast('Opens the iPhone share sheet with the text'); break;
    case 'rec':
      if (state.rec && state.rec.on) { state.rec.on = false; stopTimers(); }
      else { state.rec = state.rec || { n: 0, sec: 0 }; state.rec.on = true; runRec(); }
      render(true); break;
    case 'recagain': state.rec = { on: true, n: 0, sec: 0 }; runRec(); render(true); break;
    case 'recsend': createChat(b.dataset.ws, SAY.slice(0, state.rec.n).join(' ')); break;
    case 'typesend': { const v = $('#first').value.trim(); if (v) createChat(b.dataset.ws, v, !!b.dataset.ticket); break; }
    case 'paste': state.pasted = true; render(true); break;
    case 'unpaste': state.pasted = false; render(true); break;
    case 'addws': if (!state.added) { WS.push({ id: 'atelier', name: 'Atelier Keller', ini: 'AK', hue: 'f', pre: 'AK', next: 1 }); state.added = true; } render(true); break;
  }
});
document.addEventListener('input', e => {
  if (e.target.id === 'q') { $('#results').innerHTML = results(e.target.value); history.replaceState(null, '', '#/search' + (e.target.value ? '?q=' + encodeURIComponent(e.target.value) : '')); drawIndex(); }
  if (e.target.id === 'msg') { syncSend(); updatePicker(); }
  if (e.target.id === 'invite' && e.target.value.trim().length > 8) { state.pasted = true; render(true); }
});
let pressT = null;
const openMenu = el => { const w = el.closest('[data-i]'); if (DESK || !w || parse().seg[0] !== 'chat') return; state.menu = +w.dataset.i; render(true); };
document.addEventListener('pointerdown', e => { const bb = e.target.closest('.w-bb'); clearTimeout(pressT); if (bb && !e.target.closest('button')) pressT = setTimeout(() => { pressT = 'done'; openMenu(bb); }, 550); });
['pointerup', 'pointermove', 'pointercancel'].forEach(ev => document.addEventListener(ev, () => { if (pressT !== 'done') clearTimeout(pressT); }));
document.addEventListener('contextmenu', e => { const bb = e.target.closest('.w-bb'); if (bb) { e.preventDefault(); openMenu(bb); } });
document.addEventListener('focusin', e => {
  if (DESK || e.target.id !== 'msg' || state.kb) return;
  state.kb = true; render(true);
  const t = $('#thread'); t.scrollTop = t.scrollHeight;
  $('#msg').focus({ preventScroll: true });
});
document.addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  if (e.target.id === 'msg') $('#sendbtn').click();
  if (e.target.id === 'first') $('[data-act="typesend"]').click();
});
window.addEventListener('hashchange', () => {
  stopTimers(); state.play = null; state.reply = null; state.kb = false; state.menu = null;
  goingBackAnim = goingBack;
  const quiet = replacing;
  if (goingBack) goingBack = false; else if (replacing) replacing = false; else if (fromIndex) { depth = 0; fromIndex = false; } else depth++;
  render(false, quiet);
});

if (new URLSearchParams(location.search).has('phone')) document.body.classList.add('phone-only');
render(false);
})();
