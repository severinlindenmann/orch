/* fernscout-mini reader: map, trip sheet, days, weather, budget, trips, sign-in, comments, hearts and (in mini preview)
   the sync bar. Built from the round-7 mockup with the owner's choices; data from the server (api.js, docs/api.md). */
(async function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const I = (n, s = 18, w = 1.75) => Icon.svg(n, s, w);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  /* no emoji anywhere: strip them from every piece of content text */
  const EMO = /[\p{Extended_Pictographic}\u{1F1E6}-\u{1F1FF}️‍]/gu;
  const plain = s => String(s == null ? '' : s).replace(EMO, '').replace(/[ \t]{2,}/g, ' ').trim();
  const clean = s => esc(plain(s));
  const TODAY = new Date().toLocaleDateString('en-CA'); /* YYYY-MM-DD, local */
  /* LIVE: the trip the family is on now, else the newest one (set at boot from the trip list). DELAY_H: how old the
     position shown is (live.delayHours on the server). */
  let LIVE = null, DELAY_H = 6;
  const desktop = () => matchMedia('(min-width:900px)').matches;
  const reduced = () => matchMedia('(prefers-reduced-motion:reduce)').matches;
  const hash = s => [...String(s)].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7);
  const isFlight = m => m === 'flight' || m === 'plane';
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const AC = () => Mini.accent();
  const cssv = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const FI = ' class="fi" onload="this.classList.add(\'ld\')" onerror="this.classList.add(\'ld\')"';

  /* Americas shifted by 360 degrees so the 2027 plan crosses the Pacific */
  const shL = lon => lon < 0 ? lon + 360 : lon;

  /* ---------- state ---------- */
  /* kept in this browser: language, theme, text size, hints, which days were seen. Who is signed in comes from the
     server (api/me), the preview state from api/preview. */
  const KEY = 'fernscout-mini';
  const defaults = () => ({ guest: null, known: null, lang: 'de', local: false, as: 'guest', synced: false, hint: false, seen: {}, lastVisit: null, theme: null, fs: 'l' }); /* text size Gross by default (owner, 29 Nov) */
  let S = defaults();
  try { S = { ...defaults(), ...JSON.parse(localStorage.getItem(KEY) || '{}') }; } catch (e) {}
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (e) {} };
  const q = new URLSearchParams(location.search);
  S.guest = null; S.local = false; /* never trusted from storage: set at boot by the server */
  /* guest-only by default: somebody who is not signed in sees the landing page */
  const stranger = () => S.local ? S.as === 'stranger' : !S.guest;
  const myName = () => (S.guest && S.guest.name) || '';
  /* days newer than the last visit get a 'neu' dot */
  const LAST_VISIT = S.lastVisit || TODAY;
  if (S.lastVisit !== TODAY) { S.lastVisit = TODAY; save(); }

  /* ---------- UI text: de / en / hu (entry text comes from the data) ---------- */
  const pl = (n, one, many) => n === 1 ? one : many;
  const T = {
    de: {
      tagline: 'Unser Reisetagebuch, für Familie und Freunde.', code: 'Familiencode', next: 'Weiter', codeBad: 'Der Code stimmt nicht.', codeEmpty: 'Bitte Code eingeben.',
      linkHint: 'Mit dem Link von uns geht es direkt.', days: 'Tage', weather: 'Wetter', budget: 'Budget', trips: 'Reisen',
      nDays: n => `${n} ${pl(n, 'Tag', 'Tage')}`, dayOf: (i, n) => `Tag ${i}/${n}`, dayN: i => `Tag ${i}`, plan: 'Weltreise 2027',
      planSub: n => `ab 1. März 2027, in ${n} ${pl(n, 'Tag', 'Tagen')}`, planShort: n => `ab 1. März, in ${n} ${pl(n, 'Tag', 'Tagen')}`, now: 'Jetzt', newDot: 'Neu seit deinem letzten Besuch',
      ago: { m: n => `vor ${n} Min.`, h: n => `vor ${n} Std.`, d: n => `vor ${n} ${pl(n, 'Tag', 'Tagen')}` }, clock: 'Uhr',
      nPhotos: n => `${n} ${pl(n, 'Foto', 'Fotos')}`, photo: 'Foto', video: 'Video', openIt: 'öffnen',
      sun: (a, b) => `Sonnenaufgang ${a}, Sonnenuntergang ${b}`, fromTo: (a, b) => `${a} nach ${b}`, co2: n => `ca. ${n} kg CO₂ pro Person`, co2low: 'unter 1 kg CO₂ pro Person', cash: 'Bargeld',
      like: 'Gefällt mir', cph: 'Kommentar schreiben', send: 'Senden', untr: 'nicht übersetzt', hintDay: 'Tippe auf einen Tag, die Karte zeigt den Ort.', hintX: 'Hinweis schliessen',
      overview: 'Übersicht', again: 'Nochmals', againLong: 'Nochmals abspielen', replayEnd: 'Rückblick beendet', rbk: (i, n) => `Rückblick · Tag ${i} von ${n}`, close2: 'Beenden', prevDay: 'Vorheriger Tag', nextDay: 'Nächster Tag', fromHome: 'aus Zürich', nowIn: c => `Gerade in ${c}`,
      planLeft: n => `Noch ${n} ${pl(n, 'Tag', 'Tage')}`, backTo: s => `Zurück zu ${s}`, stages: 'Etappen', planOn: 'Wir schreiben hier, sobald es losgeht.', planSoon: 'Route folgt', moreP: 'Weitere Orte', fit: 'Ganze Route', play: 'Route abspielen', pause: 'Anhalten', today: 'Heute', nextH: 'Nächste Stunden', nextD: 'Nächste Tage', feels: n => `gefühlt ${n}`, todayHL: (a, b) => `heute ${a} / ${b}`,
      wxNote: h => `Aktualisiert mit dem Standort, ${h} Std. verzögert`, offline: 'Keine Verbindung, das Wetter stammt vom letzten Eintrag.', sofar: 'Bisher auf der Reise', wxTrip: 'Wetter auf der Reise',
      wxAvg: 'Höchsttemperatur im Schnitt', wxRain: r => pl(r, 'Regentag', 'Regentage'),
      wxSum: (a, r, mm) => `Höchsttemperatur im Schnitt ${a}, ${r} ${pl(r, 'Regentag', 'Regentage')}, ${mm} mm`, wxCond: ['klar', 'heiter', 'bedeckt', 'Nebel', 'Niesel', 'Regen', 'Schnee', 'Schauer', 'Gewitter'],
      of: 'von', used: (p, a, b) => `${p} % verbraucht, pro Tag ${a}, Plan ${b}`, course: 'Verlauf', perDay: 'Pro Tag', cats: 'Kategorien', places: 'Länder und Orte', colDays: 'Tage',
      cat: { flights: 'Flüge', accommodation: 'Unterkunft', food: 'Essen', activities: 'Aktivitäten', transport: 'Transport', other: 'Sonstiges' },
      welcome: 'Willkommen', first: 'Vorname', needName: 'Bitte Vornamen eingeben.', done: 'Fertig', guestIn: 'Als Gast angemeldet', out: 'Abmelden', close: 'Schliessen', lang: 'Sprache',
      lbPrev: 'Zurück', lbNext: 'Weiter', menu: 'Konto und Sprache', by: 'Ein Projekt von severin.io', theme: 'Darstellung', dark: 'Dunkel', light: 'Hell',
      mode: { flight: 'Flug', plane: 'Flug', car: 'Auto', taxi: 'Taxi', bus: 'Bus', train: 'Zug', boat: 'Boot', ferry: 'Fähre', walk: 'zu Fuss', on_foot: 'zu Fuss', bike: 'Velo', motorbike: 'Töff' },
    },
    en: {
      tagline: 'Our travel diary, for family and friends.', code: 'Family code', next: 'Continue', codeBad: 'That code is not right.', codeEmpty: 'Please enter the code.',
      linkHint: 'With our link you go straight in.', days: 'Days', weather: 'Weather', budget: 'Budget', trips: 'Trips',
      nDays: n => `${n} ${pl(n, 'day', 'days')}`, dayOf: (i, n) => `Day ${i}/${n}`, dayN: i => `Day ${i}`, plan: 'World trip 2027',
      planSub: n => `from 1 March 2027, in ${n} ${pl(n, 'day', 'days')}`, planShort: n => `from 1 March, in ${n} ${pl(n, 'day', 'days')}`, now: 'Now', newDot: 'New since your last visit',
      ago: { m: n => `${n} min ago`, h: n => `${n} h ago`, d: n => `${n} ${pl(n, 'day', 'days')} ago` }, clock: '',
      nPhotos: n => `${n} ${pl(n, 'photo', 'photos')}`, photo: 'Photo', video: 'Video', openIt: 'open',
      sun: (a, b) => `Sunrise ${a}, sunset ${b}`, fromTo: (a, b) => `${a} to ${b}`, co2: n => `about ${n} kg CO₂ per person`, co2low: 'under 1 kg CO₂ per person', cash: 'Cash',
      like: 'Like', cph: 'Write a comment', send: 'Send', untr: 'not translated', hintDay: 'Tap a day and the map shows the place.', hintX: 'Dismiss hint',
      overview: 'Overview', again: 'Again', againLong: 'Play again', replayEnd: 'Replay finished', rbk: (i, n) => `Replay · day ${i} of ${n}`, close2: 'Finish', prevDay: 'Previous day', nextDay: 'Next day', fromHome: 'from Zurich', nowIn: c => `Currently in ${c}`,
      planLeft: n => `${n} ${pl(n, 'day', 'days')} to go`, backTo: s => `Back to ${s}`, stages: 'Stages', planOn: 'We will write here once we are on our way.', planSoon: 'Route to follow', moreP: 'Other places', fit: 'Whole route', play: 'Play route', pause: 'Pause', today: 'Today', nextH: 'Next hours', nextD: 'Next days', feels: n => `feels like ${n}`, todayHL: (a, b) => `today ${a} / ${b}`,
      wxNote: h => `Updated with the location, ${h} h delayed`, offline: 'No connection, the weather is from the latest entry.', sofar: 'So far on the trip', wxTrip: 'Weather on the trip',
      wxAvg: 'Average high', wxRain: r => pl(r, 'rainy day', 'rainy days'),
      wxSum: (a, r, mm) => `Average high ${a}, ${r} rainy ${pl(r, 'day', 'days')}, ${mm} mm`, wxCond: ['clear', 'mostly clear', 'overcast', 'fog', 'drizzle', 'rain', 'snow', 'showers', 'thunderstorm'],
      of: 'of', used: (p, a, b) => `${p} % used, per day ${a}, plan ${b}`, course: 'Over time', perDay: 'Per day', cats: 'Categories', places: 'Countries and places', colDays: 'Days',
      cat: { flights: 'Flights', accommodation: 'Accommodation', food: 'Food', activities: 'Activities', transport: 'Transport', other: 'Other' },
      welcome: 'Welcome', first: 'First name', needName: 'Please enter your first name.', done: 'Done', guestIn: 'Signed in as guest', out: 'Sign out', close: 'Close', lang: 'Language',
      lbPrev: 'Previous', lbNext: 'Next', menu: 'Account and language', by: 'A project by severin.io', theme: 'Appearance', dark: 'Dark', light: 'Light',
      mode: { flight: 'Flight', plane: 'Flight', car: 'Car', taxi: 'Taxi', bus: 'Bus', train: 'Train', boat: 'Boat', ferry: 'Ferry', walk: 'On foot', on_foot: 'On foot', bike: 'Bike', motorbike: 'Motorbike' },
    },
    hu: {
      tagline: 'Utazási naplónk családnak és barátoknak.', code: 'Családi kód', next: 'Tovább', codeBad: 'Ez a kód nem jó.', codeEmpty: 'Kérjük, add meg a kódot.',
      linkHint: 'A tőlünk kapott linkkel azonnal belépsz.', days: 'Napok', weather: 'Időjárás', budget: 'Költségek', trips: 'Utak',
      nDays: n => `${n} nap`, dayOf: (i, n) => `${i}/${n}. nap`, dayN: i => `${i}. nap`, plan: 'Világkörüli út 2027',
      planSub: n => `2027. március 1-jétől, ${n} nap múlva`, planShort: n => `március 1-jétől, ${n} nap múlva`, now: 'Most', newDot: 'Új a legutóbbi látogatásod óta',
      ago: { m: n => `${n} perce`, h: n => `${n} órája`, d: n => `${n} napja` }, clock: '',
      nPhotos: n => `${n} fotó`, photo: 'Fotó', video: 'Videó', openIt: 'megnyitása',
      sun: (a, b) => `Napkelte ${a}, napnyugta ${b}`, fromTo: (a, b) => `${a} – ${b}`, co2: n => `kb. ${n} kg CO₂ fejenként`, co2low: 'kevesebb mint 1 kg CO₂ fejenként', cash: 'Készpénz',
      like: 'Tetszik', cph: 'Írj megjegyzést', send: 'Küldés', untr: 'nincs lefordítva', hintDay: 'Koppints egy napra, a térkép megmutatja a helyet.', hintX: 'Tipp bezárása',
      overview: 'Áttekintés', again: 'Újra', againLong: 'Lejátszás újra', replayEnd: 'Visszatekintés vége', rbk: (i, n) => `Visszatekintés · ${i}/${n}. nap`, close2: 'Vége', prevDay: 'Előző nap', nextDay: 'Következő nap', fromHome: 'Zürichből', nowIn: c => `Most itt: ${c}`,
      planLeft: n => `Még ${n} nap`, backTo: s => `Vissza: ${s}`, stages: 'Szakaszok', planOn: 'Itt írunk majd, amint elindulunk.', planSoon: 'Útvonal hamarosan', moreP: 'További helyek', fit: 'Teljes útvonal', play: 'Útvonal lejátszása', pause: 'Szünet', today: 'Ma', nextH: 'Következő órák', nextD: 'Következő napok', feels: n => `hőérzet ${n}`, todayHL: (a, b) => `ma ${a} / ${b}`,
      wxNote: h => `A helyzettel frissítve, ${h} óra késéssel`, offline: 'Nincs kapcsolat, az időjárás az utolsó bejegyzésből való.', sofar: 'Eddig az úton', wxTrip: 'Időjárás az úton',
      wxAvg: 'Átlagos legmagasabb hőmérséklet', wxRain: r => 'esős nap',
      wxSum: (a, r, mm) => `Átlagos legmagasabb hőmérséklet ${a}, ${r} esős nap, ${mm} mm`, wxCond: ['derült', 'enyhén felhős', 'borult', 'köd', 'szitálás', 'eső', 'hó', 'zápor', 'zivatar'],
      of: '/', used: (p, a, b) => `${p} % elköltve, naponta ${a}, terv ${b}`, course: 'Alakulás', perDay: 'Naponta', cats: 'Kategóriák', places: 'Országok és helyek', colDays: 'Nap',
      cat: { flights: 'Repülők', accommodation: 'Szállás', food: 'Étel', activities: 'Programok', transport: 'Közlekedés', other: 'Egyéb' },
      welcome: 'Üdv', first: 'Keresztnév', needName: 'Kérjük, add meg a keresztneved.', done: 'Kész', guestIn: 'Vendégként bejelentkezve', out: 'Kijelentkezés', close: 'Bezárás', lang: 'Nyelv',
      lbPrev: 'Előző', lbNext: 'Következő', menu: 'Fiók és nyelv', by: 'A severin.io projektje', theme: 'Megjelenés', dark: 'Sötét', light: 'Világos',
      mode: { flight: 'Repülő', plane: 'Repülő', car: 'Autó', taxi: 'Taxi', bus: 'Busz', train: 'Vonat', boat: 'Hajó', ferry: 'Komp', walk: 'gyalog', on_foot: 'gyalog', bike: 'Kerékpár', motorbike: 'Motor' },
    },
  };
  /* ==================== UI COPY: landing, sign-in, live line, comments and more; de and en, other languages fall back to de ==================== */
  const T2 = {
    de: {
      by_lc: 'ein Projekt von severin.io', info: 'Über dieses Projekt', hintHelp: 'Den Code haben wir euch geschickt. Mit unserem Link braucht ihr ihn nicht.', codePh: 'Code aus unserer Nachricht', askUs: 'Keinen Code? Schreib uns',
      codeBad2: 'Der Code stimmt nicht. Bitte prüfe ihn noch einmal.', codeBad3: 'Der Code stimmt nicht. Öffne den Link aus unserer Nachricht.', forgot: 'Code vergessen?', askHelp: 'Frag Sevi oder Viki nach dem Code oder dem Link.',
      nameWhy: 'Damit wir sehen, wer kommentiert.', namePh: 'z. B. Grosi', go: 'Los geht\'s', goLong: 'Weiter zur Reise', later: 'Später',
      guestSub: 'Gastzugang zu dieser Reise', leaveGuest: 'Gastzugang verlassen', settings: 'Einstellungen', yourName: n => `Dein Name: ${n}`, change: 'Ändern', watchAs: n => `Du schaust als: ${n}`, roleGuest: 'Rolle: Gast',
      lastIn: (c, a) => `Zuletzt in ${c} · ${a}`, localTime: (tm, w) => `Ortszeit ${tm}${w ? ' · ' + w : ''}`, backSince: d => `Zurück seit ${d}`, nDaysS: n => `${n} Tage`, nowHome: 'Jetzt wieder in Zürich',
      tapDay: 'Tippe auf einen Tag', seeAll: 'Alle ansehen', chipAll: n => `1 / ${n} · Alle Fotos`, sunS: 'Sonne', details: 'Details', lSun: 'Sonne', lWay: 'Weg', lSpend: 'Ausgaben', lCo2: 'CO₂', onMap: 'Auf der Karte',
      commentBtn: 'Kommentieren', comments: 'Kommentare', you: 'du', and: 'und', others: n => `${n} andere`, newest: 'Neuester Tag', auto: 'Automatisch', neu: 'neu', hide: 'Schliessen',
      tooMany: 'Zu viele Versuche. Bitte warte eine Stunde und versuch es dann nochmals.', linkOld: 'Dieser Link ist abgelaufen oder wurde schon benutzt. Lass dir einen neuen schicken.',
      codeWrong: 'Der Code stimmt nicht oder ist abgelaufen.', offline: 'Keine Verbindung. Bitte versuch es nochmals.', mailBad: 'Diese E-Mail-Adresse sieht nicht vollständig aus.',
      sendFail: 'Das hat nicht geklappt. Bitte versuch es nochmals.', heartsN: n => `${n} ${n === 1 ? 'Herz' : 'Herzen'}`,
      lang_de: 'Deutsch', lang_en: 'English', lang_hu: 'Magyar', ln: { de: { de: 'Deutsch', en: 'Englisch', hu: 'Ungarisch' }, en: { de: 'German', en: 'English', hu: 'Hungarian' }, hu: { de: 'Német', en: 'Angol', hu: 'Magyar' } },
    },
    en: {
      by_lc: 'a project by severin.io', info: 'About this project', hintHelp: 'We sent you the code. With our link you do not need it.', codePh: 'Code from our message', askUs: 'No code? Write to us',
      codeBad2: 'That code is not right. Please check it once more.', codeBad3: 'That code is not right. Open the link from our message.', forgot: 'Forgot the code?', askHelp: 'Ask Sevi or Viki for the code or the link.',
      nameWhy: 'So we can see who comments.', namePh: 'e.g. Grosi', go: 'Let\'s go', goLong: 'Continue to the trip', later: 'Later',
      guestSub: 'Guest access to this trip', leaveGuest: 'Leave guest access', settings: 'Settings', yourName: n => `Your name: ${n}`, change: 'Change', watchAs: n => `You are viewing as: ${n}`, roleGuest: 'Role: guest',
      lastIn: (c, a) => `Last seen in ${c} · ${a}`, localTime: (tm, w) => `Local time ${tm}${w ? ' · ' + w : ''}`, backSince: d => `Back since ${d}`, nDaysS: n => `${n} days`, nowHome: 'Now back in Zurich',
      tapDay: 'Tap a day', seeAll: 'See all', chipAll: n => `1 / ${n} · All photos`, sunS: 'Sun', details: 'Details', lSun: 'Sun', lWay: 'Route', lSpend: 'Spending', lCo2: 'CO₂', onMap: 'On the map',
      commentBtn: 'Comment', comments: 'Comments', you: 'you', and: 'and', others: n => `${n} others`, newest: 'Latest day', auto: 'Automatic', neu: 'new', hide: 'Close',
      tooMany: 'Too many tries. Please wait an hour and try again.', linkOld: 'This link has expired or was already used. Ask for a new one.',
      codeWrong: 'That code is wrong or has expired.', offline: 'No connection. Please try again.', mailBad: 'This e-mail address does not look complete.',
      sendFail: 'That did not work. Please try again.', heartsN: n => `${n} ${n === 1 ? 'heart' : 'hearts'}`,
    },
  };
  const uiT = (k, ...a) => { const v = T2[S.lang] && T2[S.lang][k] != null ? T2[S.lang][k] : T2.de[k]; return typeof v === 'function' ? v(...a) : v; };
  const t = (k, ...a) => {
    if (k === 'by') return uiT('by_lc');
    if (k === 'codeBad') return T[S.lang].codeBad;
    const v = T[S.lang][k] != null ? T[S.lang][k] : T.de[k];return typeof v === 'function' ? v(...a) : v;
  };
  const applyStatic = () => {
    document.documentElement.lang = S.lang === 'de' ? 'de-CH' : S.lang;
    if (INDEX && INDEX.title) { document.title = plain(INDEX.title); $('#landing h1').textContent = plain(INDEX.title); }
    $$('[data-i]').forEach(el => { if (!el.classList.contains('bad')) el.textContent = t(el.dataset.i); });
    $$('[data-ip]').forEach(el => { el.placeholder = t(el.dataset.ip); el.setAttribute('aria-label', t(el.dataset.ip)); });
    { const li = $('#lInfo'); if (li) { li.innerHTML = I('info', 22); li.setAttribute('aria-label', uiT('info')); } }
  };

  /* ---------- formatting ---------- */
  const loc = () => S.lang === 'en' ? 'en-GB' : S.lang === 'hu' ? 'hu-HU' : 'de-CH';
  const fd = (d, o) => new Date(d + 'T12:00:00').toLocaleDateString(loc(), o || { day: 'numeric', month: 'short' });
  const ap = s => s.replace(/'/g, '’');
  const nf = (n, o) => ap(n.toLocaleString('de-CH', o));
  const chf = n => 'CHF ' + nf(Math.round(n));
  const chf2 = n => 'CHF ' + nf(n, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const num = n => nf(Math.round(n));
  const deg = v => (Math.round(v) < 0 ? '−' : '') + Math.abs(Math.round(v)) + '°';
  const dayDiff = (a, b) => Math.round((new Date(b + 'T12:00:00') - new Date(a + 'T12:00:00')) / 864e5);
  const nDays = (a, b) => dayDiff(a, b) + 1;
  /* f12: ranges through Intl formatRange: '8.–10. Sept. 2023', the long form only when month or year differ */
  const rangeTxt = (a, b) => {
    const A = new Date(a + 'T12:00:00'), B = new Date(b + 'T12:00:00');
    try { return new Intl.DateTimeFormat(loc(), { day: 'numeric', month: 'short', year: 'numeric' }).formatRange(A, B).replace(/[\u2009\u202f\u00a0]/g, ' ').replace(/(\d\.?) – (\d)/, '$1–$2'); }
    catch (e) { return `${fd(a)} – ${fd(b, { day: 'numeric', month: 'short', year: 'numeric' })}`; }
  };
  const wxText = c => c == null ? '' : t('wxCond')[c === 0 ? 0 : c <= 2 ? 1 : c === 3 ? 2 : c <= 48 ? 3 : c <= 57 ? 4 : c <= 67 ? 5 : c <= 77 ? 6 : c <= 82 ? 7 : 8];
  const title = e => clean(S.lang === 'en' && e.title_en ? e.title_en : e.title);
  /* f22: the sample entry of the last day read «heimreise am mrogen.» then an empty paragraph */
  const fixText = s => String(s || '').replace('«heimreise am mrogen.»\n\n', '«Heireis am Morge.»\n').replace('«heimreise am mrogen.»', '«Heireis am Morge.»');
  const body = e => clean(fixText(S.lang === 'en' && e.text_en ? e.text_en : e.text));
  const placeShort = e => clean((e.place || '').split(',')[0]);
  /* town for the "Jetzt" line: the place name from the geocoder can be a terminal or a park */
  const CITIES = [['Bangkok', 13.75, 100.5], ['Phuket', 7.9, 98.4], ['Zürich', 47.37, 8.54], ['Budapest', 47.5, 19.04], ['Hanoi', 21.03, 105.85], ['Ho-Chi-Minh-Stadt', 10.78, 106.7], ['Tokyo', 35.68, 139.69], ['Lima', -12.05, -77.04]];
  const town = e => { const c = e.ll && CITIES.map(([n, la, lo]) => [n, Mini.dist(e.ll, [la, lo])]).sort((a, b) => a[1] - b[1])[0]; return c && c[1] < 80 ? c[0] : plain((e.place || '').split(',')[0]); };
  const daysTo = d => Math.round((new Date(d + 'T12:00:00') - new Date("2026-11-28T12:00:00")) / 864e5);
  /* local clock of a place (UTC offset from the longitude; the weather service gives the real one where it is needed) */
  const placeNow = (lon, shiftH = 0) => {
    const d = new Date(Date.now() + (Math.round(lon / 15) - shiftH) * 36e5);
    return { hm: d.toISOString().slice(11, 16), day: d.toLocaleDateString(loc(), { timeZone: 'UTC', day: 'numeric', month: 'short' }) };
  };
  /* relative time that shows the exact time when tapped */
  const agoBtn = (rel, exact) => `<button class="ago" data-rel="${esc(rel)}" data-exact="${esc(exact)}">${esc(rel)}</button>`;
  document.addEventListener('click', e => {
    const b = e.target.closest('.ago'); if (!b) return;
    b.textContent = b.textContent === b.dataset.rel ? b.dataset.exact : b.dataset.rel;
  });
  const relAgo = tm => { const m = Math.max(1, Math.round((Date.now() - tm) / 6e4)), A = t('ago'); return m < 60 ? A.m(m) : m < 1440 ? A.h(Math.round(m / 60)) : A.d(Math.round(m / 1440)); };
  const exactAt = tm => new Date(tm).toLocaleString(loc(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) + (t('clock') ? ' ' + t('clock') : '');

  /* ---------- sun (NOAA) ---------- */
  function sunTimes(lat, lon, dateStr, tz) {
    const r = Math.PI / 180, [y, m, d] = dateStr.split('-').map(Number);
    const jd = Date.UTC(y, m - 1, d, 12) / 864e5 + 2440587.5, jc = (jd - 2451545) / 36525;
    const L0 = (280.46646 + jc * (36000.76983 + jc * 0.0003032)) % 360;
    const Mn = 357.52911 + jc * (35999.05029 - 0.0001537 * jc);
    const ec = 0.016708634 - jc * (0.000042037 + 0.0000001267 * jc);
    const C = Math.sin(Mn * r) * (1.914602 - jc * (0.004817 + 0.000014 * jc)) + Math.sin(2 * Mn * r) * (0.019993 - 0.000101 * jc) + Math.sin(3 * Mn * r) * 0.000289;
    const om = 125.04 - 1934.136 * jc, app = L0 + C - 0.00569 - 0.00478 * Math.sin(om * r);
    const ob = 23 + (26 + (21.448 - jc * (46.815 + jc * (0.00059 - jc * 0.001813))) / 60) / 60 + 0.00256 * Math.cos(om * r);
    const decl = Math.asin(Math.sin(ob * r) * Math.sin(app * r)) / r;
    const yy = Math.tan(ob * r / 2) ** 2;
    const eq = 4 * (yy * Math.sin(2 * L0 * r) - 2 * ec * Math.sin(Mn * r) + 4 * ec * yy * Math.sin(Mn * r) * Math.cos(2 * L0 * r) - 0.5 * yy * yy * Math.sin(4 * L0 * r) - 1.25 * ec * ec * Math.sin(2 * Mn * r)) / r;
    const cosH = Math.cos(90.833 * r) / (Math.cos(lat * r) * Math.cos(decl * r)) - Math.tan(lat * r) * Math.tan(decl * r);
    if (Math.abs(cosH) > 1) return null;
    const ha = Math.acos(cosH) / r, noon = 720 - 4 * lon - eq, base = Date.UTC(y, m - 1, d);
    const f = min => new Date(base + min * 6e4).toLocaleTimeString('de-CH', { hour: '2-digit', minute: '2-digit', timeZone: tz || 'UTC' });
    return { rise: f(noon - ha * 4), set: f(noon + ha * 4) };
  }
  const CO2 = { flight: 150, plane: 150, car: 90, taxi: 120, bus: 30, train: 15, boat: 120, ferry: 120, motorbike: 70, bike: 0, walk: 0, on_foot: 0 };

  /* ---------- show / hide with a short transition ---------- */
  function showEl(el) { clearTimeout(el._t); el.hidden = false; void el.offsetWidth; el.classList.add('open'); }
  function hideEl(el, done) { el.classList.remove('open'); clearTimeout(el._t); el._t = setTimeout(() => { el.hidden = true; done && done(); }, reduced() ? 0 : 230); }

  /* ---------- history layers: sheets and the gallery close with Back / Escape ---------- */
  const layers = [];
  /* r7.1 a11y: every layer (sheet, lightbox) is a modal dialog: the rest of the page is inert while it is open,
     focus goes to its heading or first control and back to the opener when it closes */
  const BG = ['#panel', '#map', '#ctl', '#owner', '#ourtime', '#landing', '#scrub', '#rdock', '#rstep'];
  const modalOf = () => { const lb = document.getElementById('lb'), sh = document.getElementById('sheet'); return lb && !lb.hidden ? lb : sh && !sh.hidden ? sh : null; };
  function modalOn(rec) {
    const m = modalOf(); if (!m) return; rec.m = m; rec.opener = document.activeElement;
    BG.forEach(q => { const el = document.querySelector(q); if (el && !el.contains(m)) el.inert = true; });
    m.setAttribute('role', 'dialog'); m.setAttribute('aria-modal', 'true');
    const h = m.querySelector('h2,h1'); if (h) { if (!h.id) h.id = m.id + '-h'; m.setAttribute('aria-labelledby', h.id); m.removeAttribute('aria-label'); }
    else if (m.id === 'lb') m.setAttribute('aria-label', 'Fotos');
    requestAnimationFrame(() => { if (m.contains(document.activeElement)) return; const f = h || m.querySelector('button,input,[tabindex]'); if (f) { if (f === h) h.tabIndex = -1; f.focus({ preventScroll: true }); } });
  }
  function modalOff(rec) {
    if (layers.length) { const r = layers[layers.length - 1]; if (r.m && !r.m.hidden) { modalOn(r); return; } }
    BG.forEach(q => { const el = document.querySelector(q); if (el) el.inert = false; });
    if (stranger()) { const pn = document.getElementById('panel'); if (pn) pn.inert = true; }
    if (rec && rec.opener && rec.opener.isConnected && !rec.opener.closest('[inert]')) rec.opener.focus({ preventScroll: true });
  }
  const pushLayer = close => { const rec = { close }; layers.push(rec); history.pushState({ layer: layers.length }, ''); setTimeout(() => modalOn(rec), 0); };
  const popLayer = () => { if (layers.length) history.back(); };
  addEventListener('popstate', () => { const r = layers.pop(); if (r) { r.close(); setTimeout(() => modalOff(r), 260); } });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') popLayer(); });

  /* ---------- map ---------- */
  const mapEl = $('#map'), panel = $('#panel');
  const map = await Mini.map(mapEl, {});
  map.createPane('pins').style.zIndex = 590;/* the head marker (marker pane 600) stays on top of the pins */
  /* the live trip as the family sees it: trailing days at home are dropped */
  function asLive(tr) {
    if (tr.id !== LIVE) return tr;
    const e = tr.entries.slice();
    if (e.some(x => x.cc && x.cc !== 'CH')) while (e.length > 1 && e[e.length - 1].cc === 'CH') e.pop();
    return { ...tr, entries: e, track: null, to: e[e.length - 1].date };
  }
  let OPTS = [], pastLayer = null, TRIP = null, LIVET = null, thread = null, dots = null, planLayer = null, pinLayer = null, haloLayer = null;
  let PV = null, NOWPOS = null, buildTicks = () => {};
  let replaying = false, replayRaf = 0, started = false, justSignedIn = false, ended = false;
  let mapMode = 'trip'; // trip | plan
  let curIdx = 0, tab = 'days', openIdx = -1, rowEls = [];
  let ignoreUntil = 0, INDEX = null, PLAN = null, ROUTES = null, focusT = 0;

  /* ---------- bottom sheet: three snap points, transform only ---------- */
  let snap = 'mid', sheetTop = 0;
  /* the map controls (and the replay dock) ride on top of the sheet through one CSS variable */
  const setCtlY = v => document.documentElement.style.setProperty('--ctlY', v === '' ? '0px' : v + 'px');
  /* f20: full is capped at header + content + 32 px, never below half the viewport; base = where the panel sits in CSS (translate 0) */
  const snaps = () => {
    const H = innerHeight, base = panel.offsetTop, pb = $('#pbody');
    const need = $('#phead').offsetHeight + (pb.scrollHeight - (parseFloat(pb.style.paddingBottom) || 0)) + 32;
    const full = Math.max(base, Math.round(H - Math.max(need, H * 0.5)));
    return { base, full, mid: Math.max(Math.round(H * 0.46), full), peek: H - peekH() };
  };
  /* how much of the sheet shows at peek: 120 + safe area */
  const safeB = () => { const d = document.createElement('div'); d.style.cssText = 'position:fixed;visibility:hidden;padding-bottom:env(safe-area-inset-bottom)'; document.body.appendChild(d); const v = parseFloat(getComputedStyle(d).paddingBottom) || 0; d.remove(); return v; };
  const peekH = () => { const x = "b"; return ({ b: 120, c: 196, d: 72 }[x] || 120) + safeB(); };
  const sheetH = () => Math.max(0, Math.round(mapEl.getBoundingClientRect().bottom - (sheetTop || panel.getBoundingClientRect().top)));
  function setSnap(name, o = {}) {
    snap = name; document.body.dataset.snap = desktop() ? '' : name;
    if (desktop()) { panel.style.transform = ''; setCtlY(''); $('#pbody').style.paddingBottom = ''; return; }
    const s = snaps(), top = s[name]; sheetTop = top;
    document.body.classList.remove('drag');
    panel.style.transform = `translateY(${top - s.base}px)`;
    setCtlY(top - innerHeight);
    /* room below the last row so that the newest row can sit right under the tabs */
    const room = 0;
    $('#pbody').style.paddingBottom = (top - s.base + 24 + room) + 'px'; /* f06: at most 24 px below the last row */
    if (o.refocus !== false && mapMode === 'trip' && thread && !replaying) {
      if (map.getZoom() >= 11) { clearTimeout(focusT); focusT = setTimeout(() => focusDay(curIdx), 120); }
      else if (openIdx < 0 && started) snapReframe(name);
    }
  }
  const collapse = () => setSnap('mid');
  /* r7 (owner E): when someone pans or pinches the map by hand on a phone, the sheet steps out of the way (down to peek) */
  (function () {
    const out = () => { if (desktop() || snap === 'peek' || !started || stranger()) return; setSnap('peek', { refocus: false }); };
    map.on('dragstart', () => { if (!replaying) out(); });
    map.getContainer().addEventListener('touchstart', e => { if (e.touches.length >= 2) out(); }, { passive: true });
  })();
  /* what the map does when the sheet moves: re-fit on every snap */
  function snapReframe(name) {
    const q = "b";
    { const fr = overviewFrame(); fitB(fr.b, { pads: fr.pads, maxZoom: fr.maxZoom, dur: 0.35 }); }
  }
  (function () {
    const ph = $('#phead');
    let on = false, moved = false, y0 = 0, ty0 = 0, hist = [], from = null;
    const begin = (y, src) => { on = true; moved = false; y0 = y; ty0 = sheetTop - snaps().base; hist = [[y, performance.now()]]; from = src; };
    const drag = y => {
      const dy = y - y0; if (!moved && Math.abs(dy) < 5) return; moved = true;
      const s = snaps(), v = clamp(ty0 + dy, s.full - s.base, s.peek - s.base); document.body.classList.add('drag');
      panel.style.transform = `translateY(${v}px)`; setCtlY(s.base + v - innerHeight);
      hist.push([y, performance.now()]); if (hist.length > 6) hist.shift();
    };
    const end = () => {
      if (!on) return; on = false; document.body.classList.remove('drag');
      const s = snaps(), names = ['full', 'mid', 'peek'];
      if (!moved) { setSnap(from === 'grab' ? (snap === 'mid' ? 'full' : 'mid') : (snap)); return; }
      const last = hist[hist.length - 1], a = hist[0], cur = s.base + clamp(ty0 + (last[0] - y0), s.full - s.base, s.peek - s.base);
      const v = last[1] > a[1] ? (last[0] - a[0]) / (last[1] - a[1]) : 0; /* px per ms, down = positive */
      const goal = cur + v * 220;
      let target = names.reduce((best, n) => Math.abs(s[n] - goal) < Math.abs(s[best] - goal) ? n : best, 'mid');
      const i0 = names.indexOf(snap);
      if (Math.abs(v) > 0.5 && target === snap) target = names[clamp(i0 + (v > 0 ? 1 : -1), 0, 2)];
      setSnap(target);
    };
    ph.addEventListener('pointerdown', e => { if (desktop() || e.target.closest('#tabs,#now,#hint,#acc,#title,button,a')) return; begin(e.clientY, e.target.closest('#grab') ? 'grab' : 'head'); try { ph.setPointerCapture(e.pointerId); } catch (x) {} });
    ph.addEventListener('pointermove', e => { if (on) drag(e.clientY); });
    ph.addEventListener('pointerup', end); ph.addEventListener('pointercancel', end);
    /* from the list: pull down when it is at the top */
    const pb = $('#pbody'); let y1 = 0, pulling = false;
    pb.addEventListener('touchstart', e => { y1 = e.touches[0].clientY; pulling = false; }, { passive: true });
    pb.addEventListener('touchmove', e => {
      if (desktop()) return; const y = e.touches[0].clientY;
      if (!pulling && pb.scrollTop <= 0 && y - y1 > 8) { pulling = true; begin(y1, 'body'); }
      if (pulling) { e.preventDefault(); drag(y); }
    }, { passive: false });
    const endPull = () => { if (pulling) { pulling = false; end(); } };
    pb.addEventListener('touchend', endPull, { passive: true }); pb.addEventListener('touchcancel', endPull, { passive: true });
  })();

  /* ==================== MAP FRAMING (r5): pads, fit, focus, overview frame, day zoom, home leg ==================== */
  function pads() {
    const mr = mapEl.getBoundingClientRect(), pr = panel.getBoundingClientRect();
    if (stranger()) return desktop() ? { tl: [560, 40], br: [40, 40] } : { tl: [20, 40], br: [20, 330] };
    /* f25: the trip is fitted into the part of the map the reader sees (left of the panel), 64 px around, bottom above the timeline control */
    if (desktop()) return { tl: [64, 100], br: [Math.round(mr.right - pr.left) + 64, 104] };
    return { tl: [28, 100], br: [28, Math.max(30, Math.round(mr.bottom - (sheetTop || pr.top)) + 56)] };
  }
  function fitB(b, o = {}) {
    if (!b) return; const p = o.pads || pads();
    const opt = { paddingTopLeft: p.tl, paddingBottomRight: p.br, maxZoom: o.maxZoom || 9 };
    if (o.fly && !reduced()) map.flyToBounds(b, { ...opt, duration: o.duration || 1 });
    else if (o.dur && !reduced()) map.fitBounds(b, { ...opt, animate: true, duration: o.dur, easeLinearity: 0.1 });
    else map.fitBounds(b, { ...opt, animate: false });
  }
  /* move so that ll lands in the middle of the visible part of the map (the panel covers the rest).
     Near targets glide with setView (pan), far ones or big zoom changes use flyTo, never longer than 1 s. */
  function focusLL(ll, z, o = {}) {
    const p = o.pads || pads(), sz = map.getSize();
    const cx = (p.tl[0] + sz.x - p.br[0]) / 2, cy = (p.tl[1] + sz.y - p.br[1]) / 2;
    const c = map.unproject(map.project(ll, z).subtract([cx - sz.x / 2, cy - sz.y / 2]), z);
    if (reduced() || o.instant) { map.setView(c, z, { animate: false }); return; }
    const cur = map.getZoom(), px = map.project(map.getCenter(), cur).distanceTo(map.project(c, cur));
    if (Math.abs(cur - z) < 0.01 && px < 4) return;
    if (Math.abs(cur - z) < 1 && px < Math.max(sz.x, sz.y) * 1.1) map.setView(c, z, { animate: true, duration: o.near || o.duration || 0.8, easeLinearity: 0.2, noMoveStart: true });
    else map.flyTo(c, z, { duration: o.duration || 0.95, easeLinearity: 0.3 });
  }
  const STREET = () => +13.5;
  /* the home end of a leg that runs off the trip frame (flight from Zurich) */
  function homeLL() {
    if (!thread) return null; const reg = Mini.region(TRIP); if (!reg) return null; const cc = reg.getCenter(), c = [cc.lat, cc.lng];
    const f = thread.info.find(x => x.far); if (!f) return null;
    const a = f.s.pts[0], b = f.s.pts[f.s.pts.length - 1];
    return Mini.dist(a, c) > Mini.dist(b, c) ? a : b;
  }
  /* how the trip overview is framed: stops with sheet padding
     adds the home point to any of them. */
  function overviewFrame() {
    const reg = Mini.region(TRIP), P = pads(), wantHome = false;
    if (!reg) return { b: null, pads: P, maxZoom: 9 };
    let b = reg;
    {
      const stops = TRIP.entries.filter(e => e.ll).map(e => e.ll), area = reg.pad(0.5), near = stops.filter(p => area.contains(p));
      let pts = near.length ? near : stops;
      b = L.latLngBounds(pts);
    }
    const diag = Mini.dist(b.getSouthWest(), b.getNorthEast());
    return { b, pads: desktop() ? P : { tl: [24, 108], br: [24, sheetH() + 16] }, maxZoom: diag < 150 ? 11 : 7 };
  }
  /* how close the map goes when a day opens: same, max 14 */
  function dayPts(i) {
    const e = TRIP.entries[i], pts = []; if (!e) return pts;
    thread.info.forEach(x => { if (x.s.day === e.date && x.s.pts.length > 6 && !isFlight(x.s.mode)) pts.push(...x.s.pts); });
    if (e.ll) pts.push(e.ll); return pts;
  }
  function focusDay(i) {
    const e = TRIP.entries[i];if (!(e && e.ll && mapMode === 'trip')) return;
    const q = "c";
    const b = L.latLngBounds(dayPts(i));
    const p = desktop() ? pads() : { tl: [32, 72], br: [32, sheetH() + 24] };
    const z = map.getBoundsZoom(b, false, L.point(p.tl[0] + p.br[0], p.tl[1] + p.br[1]));
    if (z < 11) focusLL(e.ll, 11, { pads: p, duration: 0.6 }); else focusLL(b.getCenter(), Math.min(z, 14), { pads: p, duration: 0.6 });
  }
  const clearOverlays = () => {
    [planLayer, pinLayer, haloLayer, pastLayer, planMark].forEach(l => l && l.remove()); planMark = null; planLayer = pinLayer = haloLayer = pastLayer = null;
    if (thread) { thread.destroy(); thread = null; } if (dots) { dots.remove(); dots = null; }
    clearExtras(); map.setWrap(false);
  };
  /* small overlays that depend on the open day / the trip: home-leg pill, place label, plan notes */
  let homePill = null, dayLabel = null, planNote = null;
  const clearExtras = () => { [homePill, dayLabel, planNote].forEach(m => m && m.remove()); homePill = dayLabel = planNote = null; };

  /* plan: 'a' draws nothing (visited countries only), b = dashed brick route + hollow dots + first/last label, c = dots with country names, d = countries only (+ pill) */
  const cName = cc => { try { return new Intl.DisplayNames([loc()], { type: 'region' }).of(cc); } catch (e) { return cc; } };
  function drawPlan(strong) {
    const g = L.layerGroup().addTo(map), pts = PLAN.map(s => [s.lat, shL(s.lon)]), bg = cssv('--sv-bg');
    const lab = (ll, txt, dx = 8) => L.marker(ll, { interactive: false, icon: L.divIcon({ className: 'plab', html: `<span>${esc(txt)}</span>`, iconSize: [0, 0], iconAnchor: [-dx, 9] }) }).addTo(g);
    const dotsAt = () => pts.forEach(p => L.circleMarker(p, { radius: 3, weight: 1.5, color: AC(), fillColor: bg, fillOpacity: 1, interactive: false }).addTo(g));
    const lines = (st) => { for (let i = 1; i < pts.length; i++) { const far = Mini.dist(pts[i - 1], pts[i]) > 400; L.polyline(far ? Mini.arc(pts[i - 1], pts[i], 0.12, 30) : [pts[i - 1], pts[i]], { color: AC(), interactive: false, ...st }).addTo(g); } };
    if (strong) {
      const q = "b";
      {
        lines({ weight: 2, opacity: 0.9, dashArray: '4 6' }); dotsAt();
        /* r7: one name per country (its first stop) plus the last stop; names that would overlap hide (declutter on zoom) */
        let last = ''; PLAN.forEach((s2, i) => { if (s2.c !== last || i === PLAN.length - 1) { lab(pts[i], s2.n); last = s2.c; } });
        /* r7 (owner): the optional places from the old severin.io plan: dashed rings in the warn colour, name with '(offen)' */
        const wc = cssv('--sv-warn');
        OPTS.forEach(o => { const ll = [o.lat, shL(o.lon)];
          L.circleMarker(ll, { radius: 6, weight: 1.5, color: wc, dashArray: '3 2', fillColor: bg, fillOpacity: 1, interactive: true }).on('click', () => planGo(ll, o.n)).addTo(g);
          L.marker(ll, { interactive: false, icon: L.divIcon({ className: 'plab opt', html: `<span>${esc(o.n)}</span>`, iconSize: [0, 0], iconAnchor: [-10, 9] }) }).addTo(g); });
        setTimeout(declutter, 50);
      }
      return g;
    }
    /* other trips / the plan seen from the live trip */
    const q = "e";
    const st = { weight: 1.3, opacity: 0.45, dashArray: '3 7' };
    lines(st);return g;
  }
  /* r7: hide plan names that overlap an earlier (more important) one; options yield to fixed stops */
  function declutter() {
    if (mapMode !== 'plan') return; const els = [...document.querySelectorAll('.plab span')], keep = [];
    els.sort((a, b) => (a.parentNode.classList.contains('opt') ? 1 : 0) - (b.parentNode.classList.contains('opt') ? 1 : 0));
    els.forEach(el => { el.style.visibility = ''; const r = el.getBoundingClientRect(); const hit = keep.some(k => !(r.right + 4 < k.left || r.left - 4 > k.right || r.bottom + 2 < k.top || r.top - 2 > k.bottom)); if (hit) el.style.visibility = 'hidden'; else keep.push(r); });
  }
  map.on('zoomend moveend', () => { if (mapMode === 'plan') declutter(); });
  /* r7 (owner): tapping a stop in the plan list (or a ring on the map) flies there and marks it for a moment */
  let planMark = null;
  function planGo(ll, name) {
    if (planMark) planMark.remove();
    planMark = L.marker(ll, { interactive: false, zIndexOffset: 1000, icon: L.divIcon({ className: 'pmark', html: `<i></i><span>${esc(name)}</span>`, iconSize: [0, 0] }) }).addTo(map);
    if (!desktop() && snap !== 'peek') setSnap('mid', { refocus: false });
    focusLL(ll, 6, { duration: 1 });
  }
  const planVis = () => {
    return;const on = map.getZoom() < 4;if (on && !map.hasLayer(planLayer)) planLayer.addTo(map);if (!on && map.hasLayer(planLayer)) map.removeLayer(planLayer);
  };
  map.on('zoomend', () => { if (!cam.on) planVis(); });

  /* visited countries: this trip (stronger) and every trip in the index (softer); decides which countries count */
  const tripCC = tr => { const l = [...new Set(tr.entries.map(e => e.cc).filter(Boolean))], f = l.filter(c => c !== 'CH'); return f.length ? f : l; };
  const allCC = () => { const a = new Set(); (INDEX ? INDEX.trips : []).forEach(t => (t.countries || []).forEach(c => a.add(c))); return [...a]; };
  function applyVisited() {
    const q = "b", cur = tripCC(TRIP);
    map.setVisited(cur, cur);
  }
  async function showTrip(o = {}) {
    clearOverlays();mapMode = 'trip';ended = false;
    if (socialFor !== TRIP.id) loadSocial();
    map.setMinZoom(1.5);
    applyVisited();
    const n = TRIP.entries.length, play = o.play && !reduced();
    thread = Mini.thread(map, TRIP, { start: o.keep ? curIdx : play ? 0 : n - 1 });
    if (openIdx >= 0 && thread) thread.focus(TRIP.entries[openIdx].date);
    if (!o.keep) { const fr = overviewFrame(); fitB(fr.b, { fly: o.fly, pads: fr.pads, maxZoom: fr.maxZoom, duration: o.duration }); }
    if (TRIP.id === LIVE && PLAN) { planLayer = drawPlan(false); planVis(); }
    /* trips already done are solid quiet lines, only the planned trip stays dotted */
    if (ROUTES) { pastLayer = L.layerGroup().addTo(map); INDEX.trips.filter(tr => tr.id !== TRIP.id && ROUTES[tr.id] && ROUTES[tr.id].length > 1 && tr.from <= TODAY).forEach(tr => L.polyline(nearPts(ROUTES[tr.id]), { weight: 1.5, color: cssv('--sv-line-strong'), opacity: 0.9, interactive: false, lineCap: 'round', lineJoin: 'round' }).addTo(pastLayer)); pastLayer.eachLayer(l => l.bringToBack()); }
    homePillUpdate();
    pinSig = '';renderPins();
    setPlayIcon(false);
    if (o.keep) return;
    if (play) { updateDayUI(0, true); if (o.fly) setTimeout(() => { if (started && thread && mapMode === 'trip' && !replaying) replay(); }, 1150); else replay(); }
    else updateDayUI(n - 1, true);
  }
  function showPlan(o = {}) {
    clearOverlays(); mapMode = 'plan';
    map.setMinZoom(1);
    const ccs = [...new Set(PLAN.map(s => s.c))];
    map.setVisited(ccs, allCC(), null); map.setWrap(true);
    planLayer = drawPlan(true);
    /* f01: the plan is framed on its stops (sheet padding, max zoom 3); with no stops the world at zoom 1.5 */
    if (!o.keep) {
      const pts = PLAN.map(s => [s.lat, shL(s.lon)]);
      if (pts.length) fitB(L.latLngBounds(pts), { maxZoom: 3, fly: o.fly, pads: desktop() ? pads() : { tl: [24, 72], br: [24, sheetH() + 16] } });
      else map.setView([20, 10], 1.5, { animate: false });
    }
    $('#planPill').hidden = true;
    renderPins();
  }

  /* ==================== PHOTO PINS (r5): overview pins, pin and head, pin shape ==================== */
  const isVid = m => m.type === 'video' || /\.(mp4|mov|m4v|webm)$/i.test(m.src || '');
  const flatMedia = us => us.flatMap(u => (u.e.media || []).map(m => ({ src: m.src, caption: us.length > 1 ? `${fd(u.e.date)}, ${m.caption || ''}` : m.caption, vid: isVid(m) })));
  /* pins: none at country zoom, small ones in between, full size when the street map shows.
     Rebuilt only when the clusters change (not on every zoom step). */
  let pinSig = '';
  function pinLook(small) {
    let sz = small ? 30 : 46, shape = 'round', badge = true;
    sz = 40;
    sz = small ? 30 : 36;shape = 'sq';
    return { sz, shape, badge };
  }
  function renderPins() {
    const drop = () => { if (pinLayer) { pinLayer.remove(); pinLayer = null; } pinSig = ''; if (thread) thread.hideHead(false); };
    const z = map.getZoom();
    const pinMin = +7;
    if (mapMode !== 'trip' || !TRIP || !thread || !started || stranger() || z < pinMin) return drop();
    const small = z < 10.5, street = z >= 12, look = pinLook(small), sz = look.sz, hl = thread.headLatLng();
    const us = TRIP.entries.map((e, i) => ({ e, i, ll: e.ll })).filter(u => u.ll && (u.e.media || []).length);
    const gap = look.shape === 'chip' ? 36 : 56, cl = [];
    us.forEach(u => {
      const pt = map.latLngToContainerPoint(u.ll);
      const hit = gap ? cl.find(c => c.pt.distanceTo(pt) < gap) : null;
      if (hit) hit.us.push(u); else cl.push({ pt, us: [u], true: pt });
    });
    const hp = map.latLngToContainerPoint(hl);
    const mergeIdx = cl.findIndex(c => c.us.some(u => Mini.dist(u.ll, [hl.lat, hl.lng]) < 0.05));
    const sig = cl.map(c => c.us.map(u => u.i).join('.')).join('|') + (small ? 's' : street ? 'L' + Math.round(z) : 'm') + '/' + mergeIdx + ('');
    if (sig === pinSig && pinLayer) return;
    drop();pinSig = sig;pinLayer = L.layerGroup().addTo(map);
    const leader = (a, b) => L.polyline([map.containerPointToLatLng(a), map.containerPointToLatLng(b)], { pane: 'pins', color: cssv('--line2'), weight: 1, opacity: 1, interactive: false }).addTo(pinLayer);
    cl.forEach((c, ci) => {
      /* street zoom: days at the same place fan out instead of stacking */
      const parts = [c.us];
      const rad = Math.max(48, 62 / (2 * Math.sin(Math.PI / Math.max(2, parts.length))));
      parts.forEach((us2, k) => {
        let pt = c.pt;
        if (parts.length > 1) { const a = 2 * Math.PI * k / parts.length - Math.PI / 2; pt = c.pt.add([Math.cos(a) * rad, Math.sin(a) * rad]); }
        let merged = false;
        if (ci === mergeIdx) { merged = true; pt = hp; }
        else if (c.lead) leader(c.true, pt);
        const media = flatMedia(us2), best = us2.reduce((m, u) => likeCount(u.e) > likeCount(m.e) ? u : m, us2[0]), m0 = best.e.media.find(x => !isVid(x)) || best.e.media[0];
        const psz = merged ? 48 : sz, cnt = media.length, cur = us2.some(u => u.i === curIdx);
        const badge = look.badge && cnt > 1 ? `<b>${cnt}</b>` : '';
        const html = look.shape === 'chip' ? `<span class="pin chip${cur ? ' cur' : ''}" data-d="${us2.map(u => u.i).join(',')}">${I('camera', 14, 1.9)}<em>${cnt}</em></span>`
          : `<span class="pin${look.shape === 'sq' ? ' sq' : ''}${small ? ' sm' : ''}${cur ? ' cur' : ''}${merged ? ' merged' : ''}" style="--ps:${psz}px" data-d="${us2.map(u => u.i).join(',')}"><img${FI} width="${psz}" height="${psz}" decoding="async" alt="" src="${Mini.img(m0.src, 160)}">${badge}${isVid(m0) ? `<i>${I('play', 12, 2.4)}</i>` : ''}</span>`;
        const icon = look.shape === 'chip' ? L.divIcon({ className: 'pinw', html, iconSize: [48, 28], iconAnchor: [24, 52] })
          : L.divIcon({ className: 'pinw', html, iconSize: [psz, psz], iconAnchor: merged ? [psz / 2, psz / 2] : [psz / 2, psz + 24] });
        L.marker(map.containerPointToLatLng(pt), { pane: 'pins', icon, bubblingMouseEvents: false, keyboard: false })
          .addTo(pinLayer).on('click', ev => { const el = ev.target.getElement(); lightbox(media, 0, el && (el.querySelector('.pin') || el)); });
      });
    });
    thread.hideHead(mergeIdx >= 0);
  }
  map.on('zoomend', () => { if (!replaying) renderPins(); });

  /* ==================== REPLAY (r5): constant time per day; progress and control, ending; f21 one active day ==================== */
  const rUI = { x: 0, session: false };
  const rdNo = x => { const n = TRIP.entries.length, i = clamp(Math.round(x), 0, n - 1); return { i: i + 1, n }; };
  function renderReplayBtn() {
    const b = $('#replay'), againOn = ended && !replaying;
    b.classList.toggle('again', againOn && false);
    b.innerHTML = I(replaying ? 'pause' : 'play', 20, 2);b.setAttribute('aria-label', replaying ? t('pause') : t('play'));
    $('#again').hidden = !(againOn);$('#again').innerHTML = I('rotate-ccw', 20, 2);$('#again').setAttribute('aria-label', t('againLong'));$('#again').title = t('againLong');
  }
  function setPlayIcon(on) { replaying = on; renderReplayBtn(); }
  /* dock with seek */
  function rSession(on) {
    rUI.session = on; document.body.dataset.rs = on ? "c" : ''; if (!on && typeof rCardShow === 'function') rCardShow(false); /* r7.2: the card and the small sheet last as long as the replay controls */
    if (on) rUpdate(rUI.x);
  }
  function rUpdate(x) {
    if (!rUI.session || !TRIP) return;const q = "c", n = TRIP.entries.length, r = rdNo(x), e = TRIP.entries[r.i - 1];
    { const f = n > 1 ? x / (n - 1) : 1; $('#rdFill').style.width = f * 100 + '%'; $('#rdHandle').style.left = f * 100 + '%'; $('#rdNo').textContent = `Tag ${r.i} von ${n}`; { const tr = $('#rdTrack'); tr.setAttribute('aria-valuemin', 1); tr.setAttribute('aria-valuemax', n); tr.setAttribute('aria-valuenow', r.i); tr.setAttribute('aria-valuetext', `Tag ${r.i} von ${n}, ${fd(e.date)}, ${town(e)}`); } }
    const pb = $('#rdPause');if (pb) pb.innerHTML = I(replaying ? 'pause' : 'play', 20, 2);
    const sp = $('#rsPause');if (sp) sp.innerHTML = I(replaying ? 'pause' : 'play', 20, 2);
  }
  function stopReplay() {
    cancelAnimationFrame(replayRaf);clearTimeout(replayRaf);if (cam.on) map.fire('moveend');cam.on = false;document.body.classList.remove('replaying');
    if (replaying) { setPlayIcon(false); renderPins(); }
    rUpdate(rUI.x);
  }
  /* f21: the active day is Math.round(x) for the date, the title and the scroll position alike; its row ends up fully below the tabs with 8 px clearance */
  function followList(x, instant) {
    if (tab !== 'days') return;
    const n = TRIP.entries.length, i = clamp(Math.round(x), 0, n - 1), r = rowEls[i]; if (!r) return;
    const pb = $('#pbody'), goal = r.offsetTop - 8;
    if (!instant && followList.i === i) return; followList.i = i;
    ignoreUntil = performance.now() + 900;
    if (instant || reduced()) pb.scrollTop = goal; else pb.scrollTo({ top: goal, behavior: 'smooth' });
  }
  /* the camera eases towards the head (time based, no jumps) once it leaves the middle of the visible map */
  let lastCam = 0;
  function followCamera(ll, bounds, now) {
    const dt = Math.min(64, now - (lastCam || now)); lastCam = now;
    if (!bounds.contains(ll)) return;
    const p = pads(), sz = map.getSize(), pt = map.latLngToContainerPoint(ll);
    const x0 = p.tl[0], y0 = p.tl[1], x1 = sz.x - p.br[0], y1 = sz.y - p.br[1];
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2, bw = (x1 - x0) * 0.25, bh = (y1 - y0) * 0.25;
    const dx = Math.abs(pt.x - cx) > bw ? pt.x - cx - Math.sign(pt.x - cx) * bw : 0;
    const dy = Math.abs(pt.y - cy) > bh ? pt.y - cy - Math.sign(pt.y - cy) * bh : 0;
    const k = 1 - Math.exp(-dt / 260);
    if (dx || dy) map.panBy([dx * k, dy * k], { animate: false });
  }
  function closeOpenRow() { if (openIdx >= 0) { closeRow(openIdx); openIdx = -1; renderDayHd(); if (thread) thread.focus(null); renderDayLabel(); } }
  /* r7 (owner: "too fast, flickers through the days"): every day gets the same calm beat. The head travels in the first
     62 % of the beat (eased in and out), then rests at the stop so the day can be read. ~1.5 s per day, flights 1.9 s
     (the camera zooms out for them), whole trip capped at 60 s. */
  const rModel = () => { const E = TRIP.entries, n = E.length, raw = E.slice(1).map(e => isFlight(e.transport && e.transport.mode) ? 1900 : 1500), sum = raw.reduce((a, b) => a + b, 0), f = Math.min(1, 60000 / sum), d = raw.map(x => x * f); return { n, d, T0: d.reduce((a, b) => a + b, 0) }; };
  const ease = u => u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2;
  const elToX = (el, m) => { let acc = 0; for (let k = 0; k < m.d.length; k++) { if (el < acc + m.d[k]) { const u = Math.min(1, (el - acc) / (m.d[k] * 0.62)); return k + ease(u); } acc += m.d[k]; } return m.n - 1; };
  const xToEl = (x, m) => { let acc = 0; const k0 = Math.floor(x); for (let k = 0; k < k0 && k < m.d.length; k++) acc += m.d[k]; return acc; };
  /* r7.1 camera (owner: "yanky, not matching the map, jumping around"). One clock drives the line and the camera:
     every frame the camera aims at the head and at a zoom that fits the current leg, both smoothed with a critically
     damped follow (the "lerp" camera of cinematic route animations), applied with setView without animation. No
     flyTo during the replay, no per-day jumps; long legs zoom out on their own because the leg needs more room. */
  const llNear = (i, dir) => { const E = TRIP.entries; for (let j = i; j >= 0 && j < E.length; j += dir) if (E[j].ll) return E[j].ll; return null; };
  function legZooms(fr) {
    const E = TRIP.entries, sz = map.getSize(), p = fr.pads || pads(), room = L.point(p.tl[0] + p.br[0] + 60, p.tl[1] + p.br[1] + 60), zs = [];
    const zMax = 11, zMin = 2.5; /* closer during the replay so streets and towns stay visible (owner, 29 Nov) */
    for (let k = 0; k < E.length - 1; k++) { const a = llNear(k, -1), b = llNear(k + 1, 1); let z = zMax; if (a && b && (a[0] !== b[0] || a[1] !== b[1])) z = map.getBoundsZoom(L.latLngBounds([a, b]), false, room); zs.push(isFinite(z) ? clamp(z, zMin, zMax) : zMax); }
    void sz; return zs;
  }
  /* r7.2 camera (owner: "zittert a bit"). Leaflet rounds every view change to whole pixels, so a damped camera that
     moves less than a pixel per frame steps 0-1-0-1 px and trembles. While the replay runs the map pane is moved with
     sub-pixel CSS transforms instead (same as Leaflet's own drag), the tiles and the route canvas refresh every 350 ms,
     and zoom changes only once per leg as one Leaflet zoom animation (no per-frame zoom). */
  const cam = { on: false, zoomAt: 0, refreshAt: 0, vx: 0, vy: 0 };
  const okLL = ll => ll && isFinite(ll.lat !== undefined ? ll.lat : ll[0]) && isFinite(ll.lng !== undefined ? ll.lng : ll[1]);
  function camTarget(head, z) {
    const p = pads(), off = L.point((p.tl[0] - p.br[0]) / 2, (p.tl[1] - p.br[1]) / 2);
    return map.unproject(map.project(head, z).subtract(off), z);
  }
  function camStep(head, zt, dt, now) {
    if (!okLL(head) || !isFinite(zt)) return; /* a day without a place: hold */
    if (map._animatingZoom) return;
    dt = clamp(dt, 0, 64);
    if (Math.abs(zt - map.getZoom()) > 0.35 && now - cam.zoomAt > 900) { /* one smooth zoom per leg */
      cam.zoomAt = now; cam.vx = cam.vy = 0; map.setView(camTarget(head, zt), zt, { animate: true, duration: 0.8, easeLinearity: 0.2 }); return;
    }
    const p = pads(), sz = map.getSize(), cx = (p.tl[0] + sz.x - p.br[0]) / 2, cy = (p.tl[1] + sz.y - p.br[1]) / 2;
    const pt = map.latLngToContainerPoint(head), dx = pt.x - cx, dy = pt.y - cy;
    /* spring towards the head: smooth start and stop, no overshoot (critically damped, 0.45 s) */
    const w = 4.444444444444445, k = dt / 1000;
    cam.vx += (19.75308641975309 * dx - 8.88888888888889 * cam.vx) * k; cam.vy += (19.75308641975309 * dy - 8.88888888888889 * cam.vy) * k;
    const mx = cam.vx * k, my = cam.vy * k; if (Math.abs(mx) < 0.01 && Math.abs(my) < 0.01) return;
    const pane = map.getPane('mapPane'), pos = L.DomUtil.getPosition(pane);
    L.DomUtil.setPosition(pane, L.point(pos.x - mx, pos.y - my)); map.fire('move');
    if (now - cam.refreshAt > 350) { cam.refreshAt = now; map.fire('moveend'); }
  }
  /* r7.2 (owner): while the replay plays, the sheet steps down to its small size and one calm card above the
     controls shows the day: date and day number, title, place and the day's first photo. Day changes slide the card
     (new day in from the right, 260 ms). Stopping brings the sheet back to where it was. */
  let rcLast = -1, rcSnap = null;
  function rCardShow(on) {
    let el = document.getElementById('rcard');
    if (!el) { el = document.createElement('div'); el.id = 'rcard'; el.setAttribute('aria-live', 'polite'); document.body.appendChild(el); }
    if (on) {
      if (!el.hidden && el.classList.contains('on')) return; rcLast = -1; if (!desktop()) { rcSnap = snap; setSnap('peek', { refocus: false }); }
      const dk = [...document.querySelectorAll('#rdock,#scrub,#rstep')].find(d => d.offsetParent !== null);
      const top = dk ? dk.getBoundingClientRect().top : innerHeight - 200; el.style.bottom = (innerHeight - top + 10) + 'px';
      if (desktop()) { const pr = document.getElementById('panel').getBoundingClientRect(); el.style.right = (innerWidth - pr.left + 24) + 'px'; el.style.left = 'auto'; }
      el.hidden = false; requestAnimationFrame(() => el.classList.add('on'));
      setTimeout(() => { const d2 = [...document.querySelectorAll('#rdock,#scrub,#rstep')].find(d => d.offsetParent !== null); if (d2) el.style.bottom = (innerHeight - d2.getBoundingClientRect().top + 10) + 'px'; }, 360);
    } else {
      el.classList.remove('on'); setTimeout(() => { if (!el.classList.contains('on')) el.hidden = true; }, 260);
      if (rcSnap && !desktop()) { setSnap(rcSnap, { refocus: false }); } rcSnap = null;
    }
  }
  function rCard(x) {
    const el = document.getElementById('rcard'); if (!el || el.hidden) return;
    const n = TRIP.entries.length, i = clamp(Math.round(x), 0, n - 1); if (i === rcLast) return;
    const dir = i > rcLast ? 1 : -1; rcLast = i; const e = TRIP.entries[i], m = (e.media || []).find(x => !isVid(x));
    const html = `<div class="rc">${m ? `<img alt="" decoding="async" src="${Mini.img(m.src, 160)}">` : `<span class="rc-ph">${I('map-pin', 20)}</span>`}<div class="rc-t"><small>Tag ${i + 1} von ${n} · ${esc(fd(e.date))}</small><b>${title(e)}</b><span>${esc(placeShort(e) || town(e) || '')}</span></div></div>`;
    const old = el.firstElementChild, nw = document.createElement('div'); nw.innerHTML = html; const card = nw.firstElementChild; el.appendChild(card);
    if (old && !reduced()) {
      old.animate([{ opacity: 1, transform: 'none' }, { opacity: 0, transform: `translateX(${-24 * dir}px)` }], { duration: 220, easing: EASE, fill: 'forwards' }).onfinish = () => old.remove();
      card.animate([{ opacity: 0, transform: `translateX(${24 * dir}px)` }, { opacity: 1, transform: 'none' }], { duration: 260, easing: EASE });
    } else if (old) old.remove();
  }
  function replay(from = 0) {
    if (!thread || mapMode !== 'trip' || reduced()) return;
    if (replaying) { stopReplay(); return; }
    const E = TRIP.entries, n = E.length; if (n < 2) return;
    if (from >= n - 1) from = 0;
    closeOpenRow(); ended = false;
    setPlayIcon(true); rSession(true); renderNow();
    if (pinLayer) { pinLayer.remove(); pinLayer = null; }
    const fr = overviewFrame(), m = rModel(), zs = legZooms(fr); rCardShow(true);
    const far = map.getZoom() > 9.5, fresh = from === 0;
    thread.setDay(from); updateDayUI(from, true); followList(from, true);


    const go = () => {
      const t0 = performance.now() - xToEl(from, m); let last = performance.now(); cam.on = true; cam.vx = cam.vy = 0; cam.zoomAt = 0; document.body.classList.add('replaying');
      const step = now => {
        const el = now - t0, x = el < m.T0 ? elToX(el, m) : n - 1, k = Math.min(n - 2, Math.floor(x)), f = x - k;
        const zt = zs[k]; void f; /* each leg has one zoom; the damping makes the change between legs soft */
        thread.setDay(x); camStep(thread.headLatLng(), zt, now - last, now); last = now;
        updateDayUI(x, false); rCard(x); rUI.x = x;
        if (el < m.T0) replayRaf = requestAnimationFrame(step); else finishReplay();
      };
      replayRaf = requestAnimationFrame(step);
    };
    go();
  }
  /* what happens at the end: fit over 700 ms + 'Nochmals abspielen' button beside the fit button,
     c = the play control becomes an outlined 'Nochmals' button and the map stays, d = 'Rueckblick beendet' for 3 s and a replay arrow */
  function finishReplay() {
    cam.on = false;document.body.classList.remove('replaying');map.fire('moveend');
    const n = TRIP.entries.length;ended = true;
    setPlayIcon(false);updateDayUI(n - 1, true);followList(n - 1, true);rSession(false);renderNow();
    const fr = overviewFrame();
    fitB(fr.b, { pads: fr.pads, maxZoom: fr.maxZoom, fly: true, duration: 0.7 });
    pulseNewest();
    replayRaf = setTimeout(renderPins, 1200);
  }
  function endMsg() {
    const el = $('#rmsg'); el.textContent = t('replayEnd'); el.hidden = false; void el.offsetWidth; el.classList.add('show');
    clearTimeout(el._t); el._t = setTimeout(() => { el.classList.remove('show'); el._t = setTimeout(() => { el.hidden = true; }, 220); }, 3000);
  }
  $('#replay').onclick = () => { if (ended && !replaying) { replay(0); return; } replay(rUI.x > 0 && rUI.x < TRIP.entries.length - 1 && rUI.session ? rUI.x : 0); };
  $('#again').onclick = () => replay(0);
  document.addEventListener('pointerdown', e => { if (replaying && !e.target.closest('#replay,.rctl')) stopReplay(); }, true);
  /* r7: 'Jetzt' goes to where the travellers are now (the latest known position, the same place the live line and the weather use) */
  $('#here').onclick = () => {
    stopReplay(); const go = () => {
      const e = LIVET && LIVET.entries.filter(x => x.ll).slice(-1)[0];
      /* on a running trip the phone's position (api/now) is newer than the last day */
      const ll = NOWPOS && LIVET && LIVET.to >= TODAY ? NOWPOS : e && e.ll; if (!ll) return;
      if (openIdx >= 0) closeOpenRow(); setSnap('peek'); setTimeout(() => focusLL(ll, 12, { duration: 1.1 }), 60);
    };
    if (TRIP.id !== LIVE || mapMode !== 'trip') { openTrip(LIVE); setTimeout(go, 1300); } else go();
  };
  /* fit button: the whole route */
  $('#fit').onclick = () => {
    if (mapMode !== 'trip') return; stopReplay();
    const pts = thread.info.flatMap(x => x.s.pts).concat(TRIP.entries.filter(e => e.ll).map(e => e.ll));
    fitB(L.latLngBounds(pts), { maxZoom: 8, fly: true });
  };
  /* controls */
  (function () {
    const exit = () => { stopReplay(); rSession(false); ended = false; renderReplayBtn(); renderNow(); const fr = overviewFrame(); fitB(fr.b, { pads: fr.pads, maxZoom: fr.maxZoom, fly: true }); };
    const toggle = () => { if (replaying) stopReplay(); else replay(rUI.x); };
    const seek = x => { if (!thread) return; if (replaying) stopReplay(); const n = TRIP.entries.length; x = clamp(x, 0, n - 1); rUI.x = x; thread.setDay(x); updateDayUI(x, false); followList(x, true); const ll = thread.headLatLng(), p = pads(), sz = map.getSize(), pt = map.latLngToContainerPoint(ll); if (pt.x < p.tl[0] || pt.x > sz.x - p.br[0] || pt.y < p.tl[1] || pt.y > sz.y - p.br[1]) map.panTo(ll, { animate: false }); };
    $('#rdPause').onclick = toggle; $('#rsPause').onclick = toggle; $('#rdClose').onclick = exit; $('#rend').onclick = exit;
    $('#rsPrev').onclick = () => { const i = clamp(Math.round(rUI.x) - 1, 0, TRIP.entries.length - 1); stopReplay(); thread.to(i, 450); updateDayUI(i, true); followList(i, true); const e = TRIP.entries[i]; if (e.ll) focusLL(e.ll, map.getZoom()); };
    $('#rsNext').onclick = () => { const i = clamp(Math.round(rUI.x) + 1, 0, TRIP.entries.length - 1); stopReplay(); thread.to(i, 450); updateDayUI(i, true); followList(i, true); const e = TRIP.entries[i]; if (e.ll) focusLL(e.ll, map.getZoom()); };
    const tr = $('#rdTrack'); let drag = false;
    tr.setAttribute('role', 'slider'); tr.tabIndex = 0; tr.setAttribute('aria-label', 'Rückblick');
    tr.addEventListener('keydown', e => { const d = e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -1 : 0; if (!d) return; e.preventDefault(); seek(Math.round(rUI.x) + d); }); const at = e => { const r = tr.getBoundingClientRect(); return clamp((e.clientX - r.left) / r.width, 0, 1) * (TRIP.entries.length - 1); };
    tr.addEventListener('pointerdown', e => { drag = true; tr.setPointerCapture(e.pointerId); seek(at(e)); });
    tr.addEventListener('pointermove', e => { if (drag) seek(at(e)); });
    tr.addEventListener('pointerup', () => { drag = false; });
  })();

  /* ---------- selecting a day (scroll = time) ---------- */
  const dayNo = e => nDays(TRIP.from, e.date);
  function updateDayUI(x, immediate) {
    const n = TRIP.entries.length, i = clamp(Math.round(x), 0, n - 1);
    rUI.x = x;
    if (i !== curIdx || immediate) {
      curIdx = i;
      rowEls.forEach(r => { const on = +r.dataset.i === i, h = r.querySelector('.rowhead'); r.classList.toggle('cur', on); if (h) { if (on) h.setAttribute('aria-current', 'date'); else h.removeAttribute('aria-current'); } });
      $$('.pin,.pdot').forEach(p => p.classList.toggle('cur', p.dataset.d.split(',').includes(String(i))));
      setDayNo(TRIP.entries[i]);
    }
    const f = n > 1 ? x / (n - 1) : 1;
    $('#scrubFill').style.width = f * 100 + '%'; $('#scrubHandle').style.left = f * 100 + '%';
    if (rUI.session) {
      rUpdate(x);
    }
  }
  const rbkHTML = r => `<b>${esc(t('rbk', r.i, r.n))}</b>`;
  function selectDay(i, scrollList) {
    if (!thread) return;
    stopReplay(); dismissHint();
    thread.to(i, clamp(260 + 150 * Math.abs(i - thread.day), 380, 900), () => {
      pinSig = '';renderPins();
    }); updateDayUI(i, true); focusDay(i); renderDayLabel();
    if (scrollList) { ignoreUntil = performance.now() + 800; setTab('days'); const r = rowEls[i]; if (r) $('#pbody').scrollTo({ top: r.offsetTop, behavior: reduced() ? 'auto' : 'smooth' }); }
  }
  function dismissHint() { if (S.hint) { S.hint = false; save(); } $('#hint').hidden = true; $$('.hbub').forEach(x => x.remove()); }
  /* no text, the newest row's date pulses once (600 ms) after the replay; */
  function pulseNewest() {
    return;const b = $('.rd b', rowEls[rowEls.length - 1]);if (!b) return;
    b.classList.remove('pulse1');void b.offsetWidth;b.classList.add('pulse1');
    setTimeout(() => b.classList.remove('pulse1'), 700);
  }
  /* swipe the open day sideways to go to the previous or next day */
  (function () {
    const pb = $('#pbody');let x0 = 0, y0 = 0, ok = false;
    pb.addEventListener('touchstart', e => { ok = openIdx >= 0 && !e.target.closest('.strip,.hrs,input'); x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; }, { passive: true });
    pb.addEventListener('touchend', e => { if (!ok) return; ok = false; const c = e.changedTouches[0], dx = c.clientX - x0, dy = c.clientY - y0;
      if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 1.5) { const j = openIdx + (dx < 0 ? 1 : -1); if (j >= 0 && j < TRIP.entries.length) toggleRow(j); } }, { passive: true });
  })();
  /* the day's place name as one label next to the head */
  function renderDayLabel() {
    if (dayLabel) { dayLabel.remove(); dayLabel = null; }
    if (openIdx < 0 || mapMode !== 'trip' || !TRIP.entries[openIdx]) return;
    const e = TRIP.entries[openIdx]; if (!e.ll) return;
    dayLabel = L.marker(e.ll, { interactive: false, zIndexOffset: 900, icon: L.divIcon({ className: 'dlabw', html: `<span class="dlab">${placeShort(e)}</span>`, iconSize: [0, 0], iconAnchor: [-24, 14] }) }).addTo(map);
  }
  /* a leg that runs off the trip frame ends in an edge pill 'aus Zuerich'; tap fits both ends */
  function homePillUpdate() {
    if (homePill) { homePill.remove(); homePill = null; }
    if (!thread || mapMode !== 'trip' || stranger()) return;
    const f = thread.farLegs()[0]; if (!f) return;
    const sz = map.getSize(), pts = f.s.pts, inView = p => { const c = map.latLngToContainerPoint(p); return c.x >= 0 && c.x <= sz.x && c.y >= 0 && c.y <= sz.y; };
    /* walk from the end that is inside the frame towards home until the leg leaves the map; the pill sits there */
    const a = pts[0], b = pts[pts.length - 1], from = inView(a) && !inView(b) ? pts.slice() : pts.slice().reverse();
    let hit = null;
    for (let i = 1; i < from.length && !hit; i++) {
      const p0 = map.latLngToContainerPoint(from[i - 1]), p1 = map.latLngToContainerPoint(from[i]);
      if (p1.x < 18 || p1.x > sz.x - 18 || p1.y < 18 || p1.y > sz.y - 18) { for (let k = 0; k <= 20; k++) { const q = p0.add(p1.subtract(p0).multiplyBy(k / 20)); if (q.x < 18 || q.x > sz.x - 18 || q.y < 18 || q.y > sz.y - 18) { hit = q; break; } } }
    }
    if (!hit) return;
    let x = clamp(hit.x, 18, sz.x - 18), y = clamp(hit.y, 18, sz.y - 18), left = x < sz.x / 2;
    { const ot = $('#ourtime'), r = ot && !ot.hidden && ot.getBoundingClientRect(), mr = map.getContainer().getBoundingClientRect(); if (r && r.width && y < r.bottom - mr.top + 10 && x + (left ? 130 : 0) > r.left - mr.left - 10) { x = r.left - mr.left - 10; left = false; } } /* r7.1: never under the clock: it stays at the edge, left of the clock */
    homePill = L.marker(map.containerPointToLatLng(L.point(x, y)), { zIndexOffset: 800, icon: L.divIcon({ className: 'hpw', html: `<button class="hpill" aria-label="${esc(t('fromHome'))}">${I('arrow-left', 14, 2)}<span>${esc(t('fromHome'))}</span></button>`, iconSize: [0, 0], iconAnchor: [left ? -6 : 0, 14] }) }).addTo(map);
    const el = homePill.getElement(); if (el && !left) el.classList.add('r');
    homePill.on('click', () => { const h = homeLL(); const fr = overviewFrame(); if (h) fitB(L.latLngBounds(fr.b.getSouthWest(), fr.b.getNorthEast()).extend(h), { pads: fr.pads, maxZoom: fr.maxZoom, fly: true }); });
  }
  map.on('moveend', () => {
    if (cam.on) return;homePillUpdate();fitVis();
  });
  /* the fit button shows only after the reader zoomed, panned or opened a day, and not while the whole trip is in view */
  let userMoved = false;
  map.on('dragstart zoomstart', () => { if (started && !replaying) userMoved = true; });
  function fitVis() {
    const b = $('#fit');b.classList.remove('gone');return;
    let gone = true;
    if (thread && mapMode === 'trip' && started && !stranger()) {
      const fr = overviewFrame(), view = map.getBounds(), all = fr.b && view.contains(fr.b);
      gone = !((userMoved || openIdx >= 0) && !all);
    }
    b.classList.toggle('gone', gone);
  }

  /* ---------- header ---------- */
  const hasBudget = () => !!(TRIP && TRIP.budget);
  function renderHead() {
    document.body.dataset.mode = mapMode;
    const plan = mapMode === 'plan', planTabs = plan && false;
    $('#title').textContent = plan ? t('plan') : TRIP.title;
    if (plan) $('#range').textContent = t('planSub', daysTo('2027-03-01')); else $('#range').innerHTML = `<span class="r1">${esc(rangeTxt(TRIP.from, TRIP.to))}</span><span class="r2"> · ${esc(t('nDays', nDays(TRIP.from, TRIP.to)))}</span>`;
    $('#dayno').style.display = plan ? 'none' : '';
    if (!plan && TRIP.entries[curIdx]) setDayNo(TRIP.entries[curIdx]);
    $$('#tabs button').forEach(b => {
      const on = b.dataset.t === tab; b.classList.toggle('on', on); b.setAttribute('aria-selected', on);
      b.textContent = planTabs && b.dataset.t === 'days' ? t('stages') : t(b.dataset.t);
      b.hidden = b.dataset.t === 'budget' ? (!hasBudget() || planTabs) : (planTabs && b.dataset.t === 'weather');
    });
    placeTabInd();
    { const cv = INDEX && INDEX.trips.find(x => x.id === TRIP.id), tc = $('#tcover'); tc.hidden = !(cv && cv.cover && !plan); if (!tc.hidden) tc.src = Mini.img(cv.cover, 160); }
    $('#acc').innerHTML = `${I('circle-user', 18)}<span>${esc(S.guest ? S.guest.name : myName())}</span>`; $('#acc').title = t('menu'); $('#acc').setAttribute('aria-label', t('menu'));
    $('#hint').hidden = !(S.hint && tab === 'days' && mapMode === 'trip') || false || false; $('#hintT').textContent = t('hintDay'); $('#hintX').innerHTML = I('x', 16, 2); $('#hintX').setAttribute('aria-label', t('hintX'));
    const fl = t('overview');
    $('#fit').innerHTML = I('globe', 18) + fl; $('#fit').title = t('fit'); $('#fit').setAttribute('aria-label', t('fit'));
    { const h = $('#here'); h.innerHTML = I('locate-fixed', 16, 2) + '<span>Jetzt</span>'; h.setAttribute('aria-label', 'Zum aktuellen Ort'); h.title = 'Zum aktuellen Ort'; h.hidden = mapMode !== 'trip' && mapMode !== 'plan'; }
    $('#planPill').textContent = t('planSoon'); $('#rend').textContent = t('close2'); $('#rmsg').textContent = t('replayEnd');
    $('#rdClose').innerHTML = I('x', 20, 2); $('#rdClose').setAttribute('aria-label', t('close2')); $('#rsPrev').innerHTML = I('skip-back', 20, 2); $('#rsNext').innerHTML = I('skip-forward', 20, 2);
    $('#rsPrev').setAttribute('aria-label', t('prevDay')); $('#rsNext').setAttribute('aria-label', t('nextDay'));
    renderReplayBtn(); renderNow(); fitVis();
    /* header options: map button, chevron, jump row, day header */
    $('#hmap').innerHTML = I('map', 22); $('#hmap').setAttribute('aria-label', t('overview')); $('#pkc').innerHTML = I('chevron-up', 20, 2);
    { const jn = $('#jumpNew'), E = TRIP.entries, last = E[E.length - 1]; if (jn && last && !plan) { jn.innerHTML = `<span><b>${esc(uiT('newest'))}</b> · ${esc(fd(last.date))} · ${title(last)}</span>${I('chevron-down', 18, 2)}`; jn.onclick = () => selectDay(E.length - 1, true); } }
    renderDayHd(); placeHup(); if (!replaying) requestAnimationFrame(snapRows); /* the head changed height: realign the rows */
    dataHead();
  }
  /* "Tag 22/22" (the right side of the date line); show '22 Tage' instead, through CSS on the second span */
  function setDayNo(e) { $('#dayno').innerHTML = `<span class="d1">${esc(t('dayOf', dayNo(e), nDays(TRIP.from, TRIP.to)))}</span><span class="d2">${esc(t('nDays', nDays(TRIP.from, TRIP.to)))}</span>`; }
  /* the opened day gets its own header (B, D) or a bar under a one-line trip header (C); the other rows step aside */
  function renderDayHd() {
    const el = $('#dayhd'); if (!el) return;
    const on = openIdx >= 0 && tab === 'days' && mapMode === 'trip' && !!TRIP.entries[openIdx];
    document.body.classList.toggle('dayopen', on); if (!on) { el.innerHTML = ''; return; }
    const e = TRIP.entries[openIdx], n = TRIP.entries.length, arrow = (id, ic, lab, dis) => `<button type="button" class="dnav" id="${id}" aria-label="${esc(lab)}"${dis ? ' disabled' : ''}>${I(ic, 22, 2)}</button>`;
    el.innerHTML = `<button type="button" class="dback txt" id="dBack" aria-label="Zurück zu allen Tagen">${I('arrow-left', 18, 2)}<span>Alle Tage</span></button>` +
      (`<h2 class="dt"><b>${esc(fd(e.date))}</b><span>${title(e)}</span></h2>`) +
      `<button type="button" class="dnav" id="dShare" aria-label="Diesen Tag teilen">${I('share-2', 20, 2)}</button>` +
      arrow('dPrev', 'chevron-left', t('prevDay'), openIdx <= 0) + arrow('dNext', 'chevron-right', t('nextDay'), openIdx >= n - 1);
    /* r7.1: share one day (the link opens that day; readers still sign in) */
    $('#dShare').onclick = async () => { const url = location.origin + location.pathname + '#' + TRIP.id + '/' + e.date, tt = `${fd(e.date)} · ${plain(e.title || '')}`;
      try { if (navigator.share) { await navigator.share({ title: tt, url }); return; } await navigator.clipboard.writeText(url); shareNote('Link kopiert'); } catch (x) { /* cancelled */ } };
    $('#dBack').onclick = () => toggleRow(openIdx); $('#dPrev').onclick = () => toggleRow(openIdx - 1); $('#dNext').onclick = () => toggleRow(openIdx + 1);
  }
  /* title, dates and live line live at the top of the list and scroll away with it; only the tabs stay */
  let hup = null;
  function placeHup() {
    const pb = $('#pbody'), ph = $('#phead');
    return;
    if (!hup) { hup = document.createElement('div'); hup.id = 'hup'; ['.trow', '.sub', '#now'].forEach(s => hup.appendChild($(s, ph))); }
    if (hup.parentNode !== pb || pb.firstChild !== hup) pb.prepend(hup);
  }
  /* after 48 px of scrolling the header collapses to a 48 px bar; hysteresis so that the height change cannot flip it back */
  (function () {
    const pb = $('#pbody');
    pb.addEventListener('scroll', () => {
      const on = document.body.classList.contains('hcol'), st = pb.scrollTop, room = pb.scrollHeight - pb.clientHeight;
      if (!on && st > 48 && room > 220) document.body.classList.add('hcol'); else if (on && st < 8) document.body.classList.remove('hcol');
    }, { passive: true });
    $('#hmap').onclick = () => setSnap('peek');
  })();
  /* "Jetzt": town, local time, weather (same source as the Wetter tab), how old the position is */
  let nowChip = null;
  async function renderNow() {
    const el = $('#now');
    if (nowChip) { nowChip.remove(); nowChip = null; }
    /* a trip that is over: 'Zurück seit 14. Sept.' */
    if (mapMode === 'trip') {
      el.style.display = ''; el.innerHTML = `<span class="mut">${esc(uiT('backSince', fd(TRIP.to)))}</span>`; return;
    }
    if (mapMode !== 'trip' || TRIP.id !== LIVE) { el.innerHTML = ''; el.style.display = 'none'; return; }
    el.style.display = '';
    const e = lastPlaced(TRIP); if (!e) { el.innerHTML = ''; el.style.display = 'none'; return; }
    const tm = placeNow(e.ll[1]), ex = placeNow(e.ll[1], DELAY_H);
    const exact = `${ex.hm}${t('clock') ? ' ' + t('clock') : ''}, ${ex.day}`;
    /* two honest lines */
    const line = (c, tp) => {
      el.innerHTML = `<span class="l1"><span class="dot"></span>${esc(uiT('lastIn', town(e), '\u0000')).replace('\u0000', agoBtn(t('ago').h(DELAY_H), exact))}</span><span class="l2">${esc(uiT('localTime', tm.hm, c != null ? deg(tp) + ' ' + wxText(c) : ''))}</span>`;return;
      el.innerHTML = `<span class="dot"></span><b>${t('now')}</b> ${esc(town(e))}, ${tm.hm}` +
      (c != null ? ` <span class="w">${I(Mini.wxIcon(c), 15)}${deg(tp)} ${esc(wxText(c))}</span>` : '') + ` <span class="mut">${agoBtn(t('ago').h(DELAY_H), exact)}</span>`;
    };
    const w = e.weather, have = WX[e.ll.join(',')];
    if (have && have.current) line(have.current.weather_code, have.current.temperature_2m);
    else { line(w && w.code, w && w.tempMax); if (have === undefined) { const d = await fetchWx(e.ll); if (d && d.current && $('#now') === el && TRIP.id === LIVE && mapMode === 'trip') line(d.current.weather_code, d.current.temperature_2m); } }
  }

  /* ==================== MOTION (r5): tab switch, trip open (day switch: CSS + toggleRow, welcome, lightbox and sheets below) ====================
     The variants run on the Web Animations API or CSS transitions. */
  const EASE = 'cubic-bezier(.16,1,.3,1)';
  const fade = (el, kf, ms) => el.animate(kf, { duration: reduced() ? 1 : ms, easing: EASE });
  const TABS = ['days', 'weather', 'budget', 'trips'], scrollMem = {};
  /* run a DOM update with the transition of the current option. kind 'tab' or 'trip'; src = the tapped trip row */
  function swap(update, dir = 1, kind = 'tab', src = null) {
    const pb = $('#pbody'), q = kind === 'trip' ? "b" : "b", mode = "vt";
    if (reduced() || !started) { update(); return; }
    if (kind === 'tab') {
      if (q === 'b') { update(); fade(pb, [{ opacity: 0, transform: `translateX(${dir * 24}px)` }, { opacity: 1, transform: 'none' }], 220); return; }
      if (q === 'c') { update(); fade(pb, [{ opacity: 0 }, { opacity: 1 }], 160); return; }
      if (q === 'd') { update(); return; }
    } else {
      if (q === 'c') { fade(pb, [{ opacity: 1 }, { opacity: 0 }], 150).finished.then(() => { update(); fade(pb, [{ opacity: 0 }, { opacity: 1 }], 150); }); return; }
      if (q === 'd') { update(); return; }
      if (q === 'b' && document.startViewTransition && src) {
        /* shared element: the row's thumbnail and title morph into the header (View Transition, 300 ms) */
        const th = src.querySelector('img'), ti = src.querySelector('b'); if (th) th.style.viewTransitionName = 'trip-thumb'; if (ti) ti.style.viewTransitionName = 'trip-title';
        const vt = document.startViewTransition(() => { if (th) th.style.viewTransitionName = ''; if (ti) ti.style.viewTransitionName = ''; update(); $('#title').style.viewTransitionName = 'trip-title'; $('#tcover').style.viewTransitionName = 'trip-thumb'; });
        vt.finished.finally(() => { $('#title').style.viewTransitionName = ''; $('#tcover').style.viewTransitionName = ''; }); return;
      }
    }
    if (document.startViewTransition) {
      document.documentElement.style.setProperty('--vtd', dir);
      try { document.startViewTransition(update); return; } catch (e) { /* fall through */ }
    }
    update();pb.classList.remove('in-l', 'in-r');void pb.offsetWidth;pb.classList.add(dir > 0 ? 'in-r' : 'in-l');
    setTimeout(() => pb.classList.remove('in-l', 'in-r'), 260);
  }
  /* one underline that slides from tab to tab */
  function placeTabInd() {
    $$('#tabs button').forEach(b => { const sel = b.classList.contains('on'); b.setAttribute('role', 'tab'); b.id = 'tab-' + b.dataset.t; b.setAttribute('aria-selected', sel); b.setAttribute('aria-controls', 'pbody'); b.tabIndex = sel ? 0 : -1; if (sel) { $('#pbody').setAttribute('role', 'tabpanel'); $('#pbody').setAttribute('aria-labelledby', b.id); } });
    const ind = $('#tabInd'), on = $('#tabs button.on'); if (!ind || !on || on.hidden) return;
    ind.style.transform = `translateX(${on.offsetLeft}px)`; ind.style.width = on.offsetWidth + 'px';
  }
  function setTab(tb) {
    if (tb === 'budget' && !hasBudget()) tb = 'days';
    if (tb === 'trips' && mapMode === 'trip') { openTripsSheet(); return; }
    const prev = tab; if (tb === prev && mapMode === 'trip') return; dataLeave = prev;
    if (started) scrollMem[prev] = $('#pbody').scrollTop;
    const dir = TABS.indexOf(tb) >= TABS.indexOf(prev) ? 1 : -1; tab = tb;
    const go = () => {
      renderHead();renderTab();
    };
    const planStay = mapMode === 'plan' && false && tb === 'days';
    if (tb !== 'trips' && mapMode !== 'trip' && !planStay) { showTrip().then(() => swap(go, dir)); return; }
    swap(go, dir);
  }
  $$('#tabs button').forEach(b => b.onclick = () => { setTab(b.dataset.t); b.blur(); });/* f11 */
  $('#tabs').addEventListener('keydown', e => { const bs = $$('#tabs button').filter(b => !b.hidden), i = bs.indexOf(document.activeElement); if (i < 0) return;
    const j = e.key === 'ArrowRight' ? (i + 1) % bs.length : e.key === 'ArrowLeft' ? (i - 1 + bs.length) % bs.length : e.key === 'Home' ? 0 : e.key === 'End' ? bs.length - 1 : -1;
    if (j < 0) return; e.preventDefault(); setTab(bs[j].dataset.t); setTimeout(() => { const b = $(`#tabs [data-t=${bs[j].dataset.t}]`); if (b) b.focus(); }, 30); });
  /* after the content changed: the full snap point follows the content height (f20) and a row starts exactly at the list top (f06) */
  function afterContent() { requestAnimationFrame(() => { if (snap === 'full' && !desktop()) setSnap('full', { refocus: false }); snapRows(); }); }
  function snapRows() {
    if (tab !== 'days' || openIdx >= 0 || !rowEls.length || mapMode !== 'trip') return;
    const pb = $('#pbody'), ord = rowsOrd(); let idx = 0;
    if (pb.scrollTop < ord[0].offsetTop - 1) return; /* the head block above the first row stays reachable */
    for (let i = 0; i < ord.length; i++) { if (ord[i].offsetTop <= pb.scrollTop + 1) idx = i; else break; }
    ignoreUntil = performance.now() + 300; pb.scrollTop = ord[idx].offsetTop;
  }
  function renderTab() {
    const pb = $('#pbody');
    if (mapMode === 'plan' && (tab === 'plan')) renderPlanBody();
    else if (tab === 'days') renderDays(); else if (tab === 'weather') renderWeather(); else if (tab === 'budget') renderBudget(); else renderTrips();
    if (tab !== 'days') pb.scrollTop = scrollMem[tab] || 0;
    pb.classList.toggle('snapy', tab === 'days' && openIdx < 0);
    afterContent(); dataMapTab();
  }

  /* ---------- days (logbook) ---------- */
  const isNew = e => TRIP.id === LIVE && e.date > LAST_VISIT && !S.seen[e.id] && !S.synced;/* f07: a finished sync clears every marker */
  /* ==================== r7.2 PERFORMANCE: cache and preload images ====================
     - sw.js keeps photos, figures and map tiles in a local cache (cache first) and data network-first.
     - pre(): a small queue (3 at a time, idle time first) that loads and decodes images before they are needed:
       the open day's photos at 480, the next and previous day's first photos, every day's first photo at 160 for
       the list, the day card and the replay; the lightbox decodes its neighbours.
     - saveData / slow connections only get the 160 px pictures. */
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
  const PRE = new Set(), preQ = [];let preRun = 0;
  const slowNet = () => { const c = navigator.connection; return !!(c && (c.saveData || /2g/.test(c.effectiveType || ''))); };
  function pre(urls, high) {
    const fresh = urls.filter(u => u && !PRE.has(u)); fresh.forEach(u => PRE.add(u));
    if (high) preQ.unshift(...fresh); else preQ.push(...fresh); /* high: in the given order, ahead of the rest */
    pump();
  }
  /* run fn when the browser is idle (at the latest after ms) */
  const idle = (fn, ms = 2000) => window.requestIdleCallback ? requestIdleCallback(() => fn(), { timeout: ms }) : setTimeout(fn, 0);
  function pump() {
    while (preRun < 2 && preQ.length) {
      const u = preQ.shift(); preRun++;
      const im = new Image(); im.decoding = 'async';
      const done = () => { preRun--; idle(pump); };
      im.onload = () => { (im.decode ? im.decode() : Promise.resolve()).catch(() => {}).then(done); }; im.onerror = done; im.src = u;
    }
  }
  const firstPics = (from, to, w) => TRIP.entries.slice(Math.max(0, from), Math.max(0, to)).map(e => (e.media || []).find(m => !isVid(m))).filter(Boolean).map(m => Mini.img(m.src, w));
  function preDay(i) {
    if (!TRIP || i < 0) return; const E = TRIP.entries, e = E[i]; if (!e) return; const w = slowNet() ? 160 : 480;
    /* order: this day's first photo, the neighbours' first photos (for prev/next and swipe), then the rest of this day */
    const mine = (e.media || []).filter(m => !isVid(m)).slice(0, 9).map(m => Mini.img(m.src, w));
    pre(mine.slice(0, 1).concat(firstPics(i + 1, i + 2, w), firstPics(i - 1, i, w), mine.slice(1)), true);
  }
  function preTrip() {
    if (!TRIP) return; pre(firstPics(0, TRIP.entries.length, 160));
    if (navigator.serviceWorker && navigator.serviceWorker.controller && !slowNet())
      idle(() => navigator.serviceWorker.controller && navigator.serviceWorker.controller.postMessage({ warm: firstPics(0, TRIP.entries.length, 480) }), 2000);
  }
  function renderDays(keepScroll) {
    setTimeout(() => idle(preTrip, 4000), 2500);
    const pb = $('#pbody'), st = pb.scrollTop, E = TRIP.entries;
    pb.innerHTML = E.map((e, i) => rowHTML(e, i)).join('');
    rowEls = $$('.row', pb);placeHup();
    $$('.rowhead', pb).forEach(h => h.onclick = () => toggleRow(+h.closest('.row').dataset.i));
    if (openIdx >= 0 && E[openIdx]) fillRow(openIdx, true);
    updateDayUI(curIdx, true);
    ignoreUntil = performance.now() + 300;
    if (keepScroll) pb.scrollTop = st; else pb.scrollTop = scrollMem.days != null ? scrollMem.days : 0;
    pb.classList.toggle('snapy', openIdx < 0);snapRows();
    /* a small bubble on the newest row; gone after the first tap or 6 s */
    clearTimeout(bubT);$$('.hbub', pb).forEach(x => x.remove());
  }
  let bubT = 0;
  /* ---- day list helpers: order, weather icons, quote line ---- */
  const rowsOrd = () => rowEls.slice().reverse();/* visual top to bottom */
  const wxIdx = c => c == null ? -1 : c === 0 ? 0 : c <= 2 ? 1 : c === 3 ? 2 : c <= 48 ? 3 : c <= 57 ? 4 : c <= 67 ? 5 : c <= 77 ? 6 : c <= 82 ? 7 : 8;
  let wxCommon = { id: '', k: -1 };
  const commonWx = () => {
    if (wxCommon.id !== TRIP.id) { const m = {}; TRIP.entries.forEach(e => { const k = e.weather ? wxIdx(e.weather.code) : -1; if (k >= 0) m[k] = (m[k] || 0) + 1; }); const b = Object.keys(m).sort((a, c) => m[c] - m[a])[0]; wxCommon = { id: TRIP.id, k: b == null ? -1 : +b }; }
    return wxCommon.k;
  };
  const splitQuote = e => { const raw = plain(fixText(S.lang === 'en' && e.text_en ? e.text_en : e.text)), m = /^«([^»]*)»\s*/.exec(raw); return m ? { q: m[1].trim(), rest: raw.slice(m[0].length) } : { q: '', rest: raw }; };
  const normT = s => String(s).toLowerCase().replace(/[^\p{L}\p{N} ]/gu, '').replace(/\s+/g, ' ').trim();
  const likeTitle = (q, ti) => { const a = normT(q), b = normT(ti); if (!a || !b || a === b || a.includes(b) || b.includes(a)) return true; const A = new Set(a.split(' ')), B = b.split(' '); return B.filter(x => A.has(x)).length / Math.max(A.size, B.length) >= 0.6; };
  const rawTitle = e => plain(S.lang === 'en' && e.title_en ? e.title_en : e.title);
  const sentence = s => s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
  /* the quote line is dropped when it repeats the title */
  const txtHTML = e => {
    const { q, rest } = splitQuote(e);if (!q) return body(e);
    return likeTitle(q, rawTitle(e)) ? esc(rest) : body(e);
    return esc(rest);
  };
  function rowHTML(e, i) {
    const w = Mini.weather(e.weather), tmode = e.transport && e.transport.mode, cost = Mini.dayCost(e), n = (e.media || []).length;
    const d = new Date(e.date + 'T12:00:00');
    let wxh = w ? I(Mini.wxIcon(e.weather.code), 16) + deg(e.weather.tempMax) : '';
    if (w) { /* temperature only, icon when the day differs from the trip's usual condition */
      const wc = e.weather, odd = wxIdx(wc.code) !== commonWx(), ext = wc.code >= 95 || wc.precipitation > 30 || wc.tempMax >= 35;
      wxh = (odd ? wxh : deg(wc.tempMax));
    }
    const nw = isNew(e) ? `<i class="new${' tag'}" title="${esc(t('newDot'))}" aria-label="${esc(t('newDot'))}">${esc(uiT('neu'))}</i>` : '';
    const qs = '', qsub = '';
    const rn = `<span class="rn rn-place"><span class="rp">${placeShort(e)}</span></span><span class="rn rn-meta"><span class="wx">${wxh}</span><span class="tr">${tmode ? I(Mini.modeIcon(tmode), 16) : ''}</span><span class="ch">${cost ? chf2(cost) : ''}</span><span class="ph"${n ? ` aria-label="${esc(t('nPhotos', n))}"` : ''}>${n ? I('camera', 14, 1.9) + n : ''}</span></span>`;
    return `<article class="row" id="d${i}" data-i="${i}" style="--i:${i}"><button class="rowhead" aria-expanded="false">
      <span class="rd"><b>${d.getDate()}</b><small>${esc(d.toLocaleDateString(loc(), { month: 'short' }).replace('.', ''))}</small></span>
      <span class="rm"><span class="rt"><span>${title(e)}</span>${nw}</span>${qsub}
      ${rn}</span>
    </button><div class="rowbody"><div class="in"><div class="pad"></div></div></div></article>`;
  }
  /* keeps the opened day just below the header while the rows above and below animate */
  let alignRaf = 0;
  function alignRow(r, ms) {
    cancelAnimationFrame(alignRaf); const pb = $('#pbody'), t0 = performance.now();
    ignoreUntil = t0 + ms + 150;
    if (reduced()) { pb.scrollTop = r.offsetTop; const again = () => { pb.scrollTop = r.offsetTop; }; requestAnimationFrame(() => requestAnimationFrame(() => { again(); setTimeout(again, 120); })); return; } /* the day body opens a frame later */
    let stop = false; const halt = () => { stop = true; }; pb.addEventListener('pointerdown', halt, { once: true }); pb.addEventListener('wheel', halt, { once: true, passive: true });
    const step = now => {
      if (stop) { ignoreUntil = 0; return; }
      const goal = r.offsetTop, d = goal - pb.scrollTop;
      pb.scrollTop += Math.abs(d) < 1 ? d : d * 0.22;
      if (now - t0 < ms || Math.abs(d) > 1) alignRaf = requestAnimationFrame(step);
    };
    alignRaf = requestAnimationFrame(step);
  }
  /* with a day open the track of that day is the focus; how the day view changes (CSS per option, map duration here) */
  function toggleRow(i) {
    const was = openIdx;if (was >= 0) closeRow(was);
    dismissHint();const pb = $('#pbody');pb.classList.remove('snapy');
    if (was === i) { openIdx = -1; renderDayHd(); if (thread) thread.focus(null); renderDayLabel(); pb.classList.add('snapy'); fitVis(); setTimeout(afterContent, 300); return; }
    openIdx = i;$('.pad', rowEls[i]).style.setProperty('--sx', (was >= 0 && i < was ? -32 : 32) + 'px');
    fillRow(i);renderDayHd();if (thread) thread.focus(TRIP.entries[i].date);selectDay(i, false);fitVis();
    const e = TRIP.entries[i];if (!S.seen[e.id]) { S.seen[e.id] = 1; save(); const dot = $('#d' + i + ' .new'); dot && dot.remove(); }
    const go = () => alignRow(rowEls[i], 340);
    go();
    setTimeout(() => { if (snap === 'full' && !desktop()) setSnap('full', { refocus: false }); }, 360);
  }
  function closeRow(i) {
    const r = rowEls[i]; if (!r) return; r.classList.remove('open'); $('.rowhead', r).setAttribute('aria-expanded', 'false');
    setTimeout(() => { if (!r.classList.contains('open')) $('.pad', r).innerHTML = ''; }, 300);
  }
  /* the media of a day for the lightbox: caption, meta line (date, time, place; the time is a stand-in, the data has none) and the entry's position */
  const mediaList = i => { const e = TRIP.entries[i]; return (e.media || []).map(m => ({ src: m.src, caption: m.caption, vid: isVid(m), meta: `${fd(e.date)}${e.time ? ', ' + e.time : ''} · ${placeShort(e)}`, ll: e.ll })); };
  function fillRow(i, instant) {
    preDay(i);
    const e = TRIP.entries[i], r = rowEls[i]; if (!r) return; const bd = $('.pad', r);
    $('.rowhead', r).setAttribute('aria-expanded', 'true');
    const media = mediaList(i);
    let h = '', after = '';
    /* hero photo + 3-column grid below the text */
    const pb1 = (m, k, w, hh, sz) => `<button data-k="${k}" aria-label="${m.vid ? t('video') : t('photo')} ${k + 1} ${t('openIt')}">${m.vid ? `<video class="fi ld" width="${w}" height="${hh}" preload="metadata" muted playsinline src="${esc(Api.video(m.src))}#t=0.1"></video>` : `<img${FI} width="${w}" height="${hh}" ${k === 0 ? 'fetchpriority="high"' : 'loading="lazy"'} decoding="async" srcset="${Mini.srcset(m.src)}" sizes="${sz}" src="${Mini.img(m.src, 480)}" alt="">`}${m.vid ? `<i class="vp">${I('play', 14, 2.4)}</i>` : ''}${''}</button>`;
    if (media.length) {
      h += `<div class="hero">${pb1(media[0], 0, 400, 300, '100vw')}</div>`;if (media.length > 1) after = `<div class="pgrid">${media.slice(1).map((m, k) => pb1(m, k + 1, 160, 160, '33vw')).join('')}</div>`;
    }
    h += `<div class="txt">${txtHTML(e)}</div>`;
    if (S.lang === 'hu') h += `<div class="note">${t('untr')}</div>`;
    h += after + details(e, i) + social(e);
    bd.innerHTML = h;
    if (instant) r.classList.add('open'); else if (!r.classList.contains('open')) requestAnimationFrame(() => requestAnimationFrame(() => r.classList.add('open')));
    $$('button[data-k]', bd).forEach(b => b.onclick = ev => { ev.stopPropagation(); lightbox(media, +b.dataset.k, b); });
    fillLike(bd, e);
    { const db = $('.detb', bd); if (db) db.onclick = () => { const x = db.closest('.detx'); x.classList.toggle('open'); db.setAttribute('aria-expanded', x.classList.contains('open')); }; }
    const f = $('form', bd);
    { const inp = f && $('input', f); if (inp) inp.addEventListener('input', () => f.classList.toggle('has', !!plain(inp.value))); /* send turns brick with text */
      const cb = $('.cbtn', bd); if (cb) cb.onclick = () => { f.classList.add('open'); cb.hidden = true; inp.focus(); }; }
    if (f) f.onsubmit = ev => {
      ev.preventDefault(); const inp = $('input', f), tx = plain(inp.value); if (!tx) return;
      if (f.dataset.busy) return; f.dataset.busy = '1';
      Api.comment(TRIP.id, e.id, inp.value.trim()).then(c => {
        (CM[e.id] = CM[e.id] || []).push(c);
        fillRow(i, true); requestAnimationFrame(() => revealBottom($('.cbtn', rowEls[i]) || $('form', rowEls[i]))); /* f26 */
      }, () => { delete f.dataset.busy; shareNote(uiT('sendFail')); });
    };
  }
  /* f19: the same button node in both states, only fill, colour and count change; the scroll position is kept */
  function fillLike(bd, e) {
    const lk = $('.like', bd); if (!lk) return;
    lk.onclick = async () => {
      const pb = $('#pbody'), st = pb.scrollTop, was = RX[e.id] || { heart: 0, mine: false };
      const show = () => {
        lk.classList.toggle('on', liked(e)); lk.setAttribute('aria-pressed', liked(e)); $('span', lk).textContent = likeCount(e);
        const lt = $('.likers', bd); if (lt) lt.textContent = likers(e);
      };
      RX[e.id] = { heart: Math.max(0, was.heart + (was.mine ? -1 : 1)), mine: !was.mine }; show(); /* at once, the server confirms */
      lk.classList.remove('pop'); void lk.offsetWidth; if (liked(e)) lk.classList.add('pop');
      pb.scrollTop = st; lk.blur();
      try { const r = await Api.react(TRIP.id, e.id); RX[e.id] = { heart: r.heart, mine: r.mine }; } catch (x) { RX[e.id] = was; }
      show();
    };
  }
  /* f26: scroll so that el (and 24 px below it) is inside the visible part of the list */
  function revealBottom(el) {
    if (!el) return; const pb = $('#pbody'), pr = pb.getBoundingClientRect(), er = el.getBoundingClientRect();
    const over = er.bottom - (Math.min(pr.bottom, innerHeight) - 24 - 8); if (over > 0) { ignoreUntil = performance.now() + 400; pb.scrollTop += over; }
  }
  function details(e, i) {
    let h = '', sunV = '', wayShort = '', wayLine = '', co2 = '', total = 0, cl = [];
    if (e.ll) {
      const s = sunTimes(e.ll[0], e.ll[1], e.date, e.tz);
      if (s) { sunV = `${s.rise}–${s.set}`; h += `<div>${I('sunrise', 16)}<span class="nw" title="${esc(t('sun', s.rise, s.set))}" aria-label="${esc(t('sun', s.rise, s.set))}">${s.rise}–${s.set}</span></div>`; } /* f14 */
    }
    const tr = e.transport;
    if (tr && tr.mode) {
      let prev = null; for (let k = i - 1; k >= 0; k--) if (TRIP.entries[k].ll) { prev = TRIP.entries[k].ll; break; }
      const km = prev && e.ll ? Mini.dist(prev, e.ll) : 0, kg = km * (CO2[tr.mode] || 0) / 1000;
      const route = tr.from && tr.to && plain(tr.from) !== plain(tr.to) ? t('fromTo', clean(tr.from), clean(tr.to)) : '';
      const dist = km >= 3 ? `${num(km)} km${kg > 0 ? ' · ' + (kg < 1 ? t('co2low') : t('co2', num(kg))) : ''}` : '';
      const md = t('mode')[tr.mode] || tr.mode;
      wayShort = [md, km >= 3 ? `${num(km)} km` : ''].filter(Boolean).join(' · ');
      wayLine = [md, tr.from && tr.to && plain(tr.from) !== plain(tr.to) ? `${clean(tr.from).replace(/\s*\([^)]*\)/g, '')} → ${clean(tr.to).replace(/\s*\([^)]*\)/g, '')}` : '', km >= 3 ? `${num(km)} km` : ''].filter(Boolean).join(' · ');
      co2 = kg > 0 ? (kg < 1 ? '< 1 kg' : `~ ${num(kg)} kg`) : '';
      h += `<div>${I(Mini.modeIcon(tr.mode), 16)}<span>${[md, route, dist].filter(Boolean).join(', ')}</span></div>`;
    }
    const cs = e.costs || [];
    if (cs.length) {
      const cash = cs.filter(c => /cash|bargeld|withdraw/i.test(c.label || '')), rest = cs.filter(c => !cash.includes(c));
      const lines = rest.map(c => [clean(c.label), c.amount]); if (cash.length) lines.push([t('cash'), cash.reduce((a, c) => a + c.amount, 0)]);
      cl = lines; total = lines.reduce((a, l) => a + l[1], 0);
      h += `<div>${I('wallet', 16)}<div class="costs">${lines.map(([l, a]) => `<div><span class="cl">${l}</span><span>${chf2(a)}</span></div>`).join('')}</div></div>`;
    }
    if (!h) return '';
    {
      const rows = [];if (sunV) rows.push(`${uiT('sunS')} ${sunV}`);if (wayLine) rows.push(wayLine);cl.forEach(([l, a]) => rows.push(`${l} · ${chf2(a)}`));return `<div class="det dlist">${rows.map(r => `<div class="dl"><span>${r}</span></div>`).join('')}</div>`;
    }
    return `<div class="det">${h}</div>`;
  }
  /* comments and hearts of the open trip, from the server (reader only). CM: entry id -> comments, RX: entry id -> {heart, mine} */
  let CM = {}, RX = {}, socialFor = null;
  async function loadSocial() {
    const id = TRIP && TRIP.id; CM = {}; RX = {}; socialFor = id;
    if (!id || stranger()) return;
    const [cs, rx] = await Promise.all([Api.comments(id).catch(() => []), Api.reactions(id).catch(() => ({}))]);
    if (socialFor !== id) return;
    for (const c of cs || []) (CM[c.day] = CM[c.day] || []).push(c);
    RX = rx || {};
    if (openIdx >= 0 && rowEls[openIdx] && $('.cm', rowEls[openIdx])) fillRow(openIdx, true);
  }
  const comments = e => (CM[e.id] || []).map(c => ({ id: c.id, who: c.name, text: c.text, at: c.ts * 1000, mine: !!c.mine }));
  const liked = e => !!(RX[e.id] && RX[e.id].mine);
  const likeCount = e => (RX[e.id] && RX[e.id].heart) || 0;
  const likeHTML = e => `<button class="like ${liked(e) ? 'on' : ''}" aria-pressed="${liked(e)}" aria-label="${t('like')}">${I('heart', 20, 1.9)}<span>${likeCount(e)}</span></button>`;
  /* who gave a heart, in words. The server sends the count and whether one is yours, not the names. */
  const likers = e => {
    const n = likeCount(e), me = liked(e); if (!n) return '';
    if (!me) return uiT('heartsN', n);
    return n === 1 ? sentence(uiT('you')) : `${sentence(uiT('you'))} ${uiT('and')} ${uiT('others', n - 1)}`;
  };
  function social(e) {
    const cs = comments(e), mine = c => c.mine;
    /* heading + initials */
    const item = c => {
      const ag = agoBtn(relAgo(c.at), exactAt(c.at));
      return `<div class="c cb"><span class="av" aria-hidden="true">${esc([...plain(c.who)][0] || '?')}</span><div class="cx"><div class="ch1"><b>${esc(c.who)}${mine(c) ? ' · ' + esc(uiT('you')) : ''}</b><small>${ag}</small></div><div class="ct">${clean(c.text)}</div></div></div>`;
      return `<div class="c"><b>${esc(c.who)}</b>${clean(c.text)} <small>${ag}</small></div>`;
    };
    const hl = `${uiT('comments')} (${cs.length})`;
    const head = `<div class="chd"><span>${esc(hl)}</span>${''}</div>`;
    /* ghost heart + names */
    const acts = `<div class="acts">${likeHTML(e)}<span class="likers">${esc(likers(e))}</span></div>`;
    /* arrow icon in the field */
    const inp = `<input type="text" placeholder="${t('cph')}" aria-label="${t('cph')}" maxlength="300">`;
    const form = `<form class="fb"><div class="fwrap">${inp}<button class="fsend" type="submit" aria-label="${t('send')}">${I('arrow-up', 18, 2.2)}</button></div></form>`;
    return `${acts}<div class="cm">${head}${cs.map(item).join('')}${form}</div>`;
  }

  /* scroll = time: the snake follows at once, the map flies when the scrolling settles */
  let raf = 0;
  $('#pbody').addEventListener('scroll', () => {
    if (performance.now() < ignoreUntil || tab !== 'days' || !thread || mapMode !== 'trip' || raf || replaying) return;
    raf = requestAnimationFrame(() => {
      raf = 0; const pb = $('#pbody'), st = pb.scrollTop + 70;
      const ord = rowsOrd(); let k = ord.length - 1;
      if (pb.scrollTop + pb.clientHeight < pb.scrollHeight - (parseFloat(pb.style.paddingBottom) || 0) - 6) {
        let lo = 0, hi = ord.length - 1; /* first row whose bottom is below the top edge */
        while (lo < hi) { const m = (lo + hi) >> 1; if (ord[m].offsetTop + ord[m].offsetHeight > st) hi = m; else lo = m + 1; }
        k = lo;
      }
      const idx = ord.length ? +ord[k].dataset.i : -1;
      if (idx === curIdx || idx < 0) return;
      thread.to(idx, 380); updateDayUI(idx, true);
      clearTimeout(focusT); focusT = setTimeout(() => focusDay(idx), 320);
    });
  }, { passive: true });

  /* ---------- weather ---------- */
  const WX = {};
  const dayName = (d, i) => i === 0 ? t('today') : new Date(d + 'T12:00:00').toLocaleDateString(loc(), { weekday: 'short' }).replace('.', '');
  async function fetchWx(ll) {
    const k = ll.join(',');
    if (WX[k] !== undefined) return WX[k];
    try {
      const ac = new AbortController(), to = setTimeout(() => ac.abort(), 6000);
      const u = `https://api.open-meteo.com/v1/forecast?latitude=${ll[0]}&longitude=${ll[1]}&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m,precipitation,is_day&hourly=temperature_2m,weather_code,precipitation_probability&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,sunrise,sunset&timezone=auto&forecast_days=6`;
      const r = await fetch(u, { signal: ac.signal }); clearTimeout(to);
      WX[k] = r.ok ? await r.json() : null;
    } catch (e) { WX[k] = null; }
    return WX[k];
  }
  /* ==================== WEATHER ==================== */
  Object.assign(Icon.paths, {
    upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" x2="12" y1="3" y2="15"/>',
    'chevron-down': '<path d="m6 9 6 6 6-6"/>', check: '<path d="M20 6 9 17l-5-5"/>', list: '<path d="M3 5h.01M3 12h.01M3 19h.01M8 5h13M8 12h13M8 19h13"/>',
  });
  let wxMode = null;/* 'trip' | 'now' */
  const isFinished = () => TRIP.to < TODAY;
  const cap1 = s => s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
  function renderWeather() {
    const pb = $('#pbody'), live = TRIP.id === LIVE, fin = live && isFinished();
    let mode = 'now';
    const seg = '';
    const dates = `<div class="wtrip-d muted">${esc(rangeTxt(TRIP.from, TRIP.to))}</div>`;
    const head = '';
    const h3 = undefined;
    const hist = historyWx(h3);
    pb.innerHTML = `<div class="wxp">${seg}${head}${''}${live ? '<div id="wxNow" class="wnow"><div class="wsk"></div></div>' : ''}${hist}${live ? planOutlook() : ''}</div>`;
    $$('.wseg button', pb).forEach(b => b.onclick = () => { wxMode = b.dataset.m; renderWeather(); });
    bindHistory(pb);
    if (live) liveWx();
  }
  async function liveWx() {
    const e = lastPlaced(TRIP), box = $('#wxNow'), my = tab;
    const d = e ? await fetchWx(e.ll) : null;
    if (!box || tab !== 'weather' || my !== tab || !$('#wxNow')) return;
    if (!e) { $('#wxNow').innerHTML = `<div class="wnote">${t('offline')}</div>`; return; }
    const place = esc(town(e));
    const note = `<div class="wnote">${t('wxNote', DELAY_H)}</div>`;
    const fin = isFinished();
    if (!d || !d.current) {
      const w = e.weather;
      $('#wxNow').innerHTML = `<div class="wplace">${place}</div><div class="wbig">${I(Mini.wxIcon(w && w.code), 44, 1.4)}<span>${w ? deg(w.tempMax) : '-'}</span></div>
        <div class="wcond">${w ? `${esc(wxText(w.code))}, ${deg(w.tempMax)} / ${deg(w.tempMin)}` : ''}</div>${note}<div class="wnote">${t('offline')}</div>`;
      return;
    }
    const c = d.current, da = d.daily, hr = d.hourly, clk = t('clock') ? ' ' + t('clock') : '';
    const lt = new Date(Date.now() + d.utc_offset_seconds * 1000).toISOString().slice(11, 16);
    const h0 = Math.max(0, hr.time.findIndex(x => x >= c.time.slice(0, 13) + ':00'));
    const hourCell = k => `<div class="hr"><span>${hr.time[h0 + k].slice(11, 13)}</span>${I(Mini.wxIcon(hr.weather_code[h0 + k]), 20, 1.6)}<b>${deg(hr.temperature_2m[h0 + k])}</b></div>`;
    let hours;
    hours = `<div class="hrs hg">${[0, 2, 4, 6, 8, 10, 12, 14].map(k => hourCell(k)).join('')}</div>`;
    /* daily rows */
    const lo = Math.min(...da.temperature_2m_min.slice(1)), hi = Math.max(...da.temperature_2m_max.slice(1));
    let days;
    {
      const idx = [0, 1, 2, 3, 4, 5], L0 = Math.min(...idx.map(i => da.temperature_2m_min[i])), H0 = Math.max(...idx.map(i => da.temperature_2m_max[i])), sp = H0 - L0 || 1;
      days = idx.map(i => {
        const a = da.temperature_2m_min[i], b = da.temperature_2m_max[i], mm = da.precipitation_sum[i], rain = mm >= 0.5, cd = da.weather_code[i];
        const ic = rain ? (mm >= 5 ? 'cloud-rain' : 'cloud-drizzle') : (cd >= 51 ? 'cloud' : Mini.wxIcon(cd)), l = (a - L0) / sp * 100, w = Math.max(5, (b - a) / sp * 100);
        const nm = `<span class="dn">${esc(dayName(da.time[i], i))}</span><span class="di">${I(ic, 20, 1.6)}</span>`;
        const mmc = `<span class="dr">${rain ? num(mm) + ' mm' : '–'}</span>`;
        let fill = '';{ const x30 = (30 - a) / (b - a || 1) * 100; fill = `left:${l}%;width:${w}%;` + (b <= 30 ? 'background:var(--sv-muted)' : a >= 30 ? 'background:var(--sv-accent)' : `background:linear-gradient(90deg,var(--sv-muted) ${x30}%,var(--sv-accent) ${x30}%)`); }
        const dot = '';
        return `<div class="dy2">${nm}${mmc}<span class="dt">${deg(a)}</span><span class="dbar"><i style="${fill}"></i>${dot}</span><span class="dt">${deg(b)}</span></div>`;
      }).join('');
    }
    const sr = da.sunrise[0].slice(11, 16), ss = da.sunset[0].slice(11, 16), wind = `${num(c.wind_speed_10m)} km/h`, rainNow = `${nf(+c.precipitation)} mm`;
    const F = [['wind', wind, 'Wind'], ['droplets', rainNow, 'Regen'], ['sunrise', sr, 'Aufgang'], ['sunset', ss, 'Untergang']];
    const facts = `<div class="wfacts wf-b">${F.map(([ic, v, l]) => `<span class="fc"><span class="fv">${I(ic, 16)}${v}</span><small>${l}</small></span>`).join('')}</div>`;
    /* place line */
    let ph;
    if (fin)
      ph = `<div class="wplace">${place} heute</div><div class="wdate">${esc(new Date("2026-11-28T12:00:00").toLocaleDateString(loc(), { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }))} · am letzten Reiseort</div>`;
    else
      ph = `<div class="wplace">${place}<span class="muted">, ${lt}${clk}</span></div>`;
    const cond = wxText(c.weather_code), ic0 = Mini.wxIcon(c.weather_code);
    const hero = `<div class="wbig">${I(ic0, 32, 1.3)}<span>${deg(c.temperature_2m)}</span></div><div class="wcond">${esc(cond)}, ${t('feels', deg(c.apparent_temperature))}, ${t('todayHL', deg(da.temperature_2m_max[0]), deg(da.temperature_2m_min[0]))}</div>`;
    const more = '';
    $('#wxNow').innerHTML = `${ph}${hero}${facts}${note}<h3>${t('nextH')}</h3>${hours}<h3>${t('nextD')}</h3><div class="dys">${days}</div>${more}`;
    renderNow();
  }
  /* + owner (r6): after 'Bangkok heute' and the trip's own weather, what the next places will bring (climate values of the plan stops) */
  function planOutlook() {
    if (!PLAN || !PLAN.length) return '';
    const yr = 2027, start = new Date("2027-" + PLAN[0].from + 'T12:00:00'), dd = Math.max(0, Math.round((start - new Date("2026-11-28T12:00:00")) / 864e5));
    const f = md => new Date("2027-" + md + 'T12:00:00').toLocaleDateString(loc(), { day: 'numeric', month: 'short' }).replace('.', '');
    const ic = s => s.rain >= 35 ? 'cloud-rain' : s.rain >= 20 ? 'cloud-sun' : 'sun';
    const rows = PLAN.slice(0, 8).map(s => `<div class="po"><span class="pn"><b>${esc(s.n)}</b><small>${esc(f(s.from))}${s.to !== s.from ? '–' + esc(f(s.to)) : ''}</small></span><span class="pi">${I(ic(s), 20, 1.6)}</span><span class="pt">${deg(s.tn)} / ${deg(s.tx)}</span><span class="pr">${num(s.rain)} %</span></div>`).join('');
    return `<section class="wout"><h3>Was uns erwartet</h3><p class="wnote">Übliches Wetter an den Orten der Weltreise 2027, ab ${esc(start.toLocaleDateString(loc(), { day: 'numeric', month: 'long' }))} · noch ${dd} Tage. Regen = Chance auf einen Regentag.</p><div class="pos">${rows}</div>${PLAN.length > 8 ? `<p class="wnote">und ${PLAN.length - 8} weitere Orte</p>` : ''}</section>`;
  }
  /* h3: undefined = the default title, null = none, string = that title. */
  function historyWx(h3) {
    const E = histE();if (E.length < 2) return '';
    const W = 340, H = 120, n = E.length;
    const title = h3 === null ? '' : `<h3>${h3 !== undefined ? esc(h3) : TRIP.id === LIVE ? t('sofar') : t('wxTrip')}</h3>`;
    const sumParts = wxSumTxt(E);
    sumParts[0] = 'Im Schnitt ' + sumParts[0].replace(/^.*\s(\S+°)$/, '$1');
    const sum = `<div class="muted" id="hsum" data-sep="${' · '}" style="font-size:0.8438rem;min-height:20px">${nwJoin(sumParts, ' · ')}</div>`;
    const pl_ = 28, pr = 30, pt = 14, pb = 6;
    const hiAll = E.map(e => e.weather.tempMax), loAll = E.map(e => e.weather.tempMin);
    /* f15: axis in round 10 degree steps derived from the data (20/30/40) */
    const mx = Math.ceil(Math.max(...hiAll) / 10) * 10, mn = Math.floor(Math.min(...loAll) / 10) * 10, ticks = [];for (let v = mn; v <= mx; v += 10) ticks.push(v);
    const X = i => pl_ + (i + 0.5) / n * (282), Y = v => pt + (1 - (v - mn) / (mx - mn || 1)) * (100);
    const top = E.map((e, i) => `${X(i)},${Y(e.weather.tempMax)}`), bot = E.map((e, i) => `${X(i)},${Y(e.weather.tempMin)}`).reverse();
    const vbH = 200;
    let s = `<svg class="ch" id="hch" viewBox="0 0 ${W} ${vbH}" role="img" aria-label="${esc(t('wxTrip'))}">`;
    ticks.forEach(v => { s += `<line x1="${pl_}" x2="${310}" y1="${Y(v)}" y2="${Y(v)}" class="gl"/><text class="ax" x="${22}" y="${Y(v) + 3.5}" text-anchor="end">${deg(v)}</text>`; });
    const bw = (282) / n;
    s += `<polygon points="${top.concat(bot).join(' ')}" class="band"/><polyline class="s1" points="${top.join(' ')}" fill="none" stroke-width="1.8" stroke-linejoin="round"/><polyline class="s2" points="${bot.slice().reverse().join(' ')}" fill="none" stroke-width="1.4" stroke-linejoin="round"/>`;
    s += `<text class="lab" x="${314}" y="${Y(E[n - 1].weather.tempMax) + 4}">Max</text><text class="lab m" x="${314}" y="${Y(E[n - 1].weather.tempMin) + 4}">Min</text>`;
    const pm = Math.max(...E.map(e => e.weather.precipitation || 0), 5), y0 = 182;
    const tall = E.map((e, i) => [e.weather.precipitation || 0, i]).sort((a, b) => b[0] - a[0]).slice(0, 2).map(a => a[1]);
    E.forEach((e, i) => { const v = e.weather.precipitation || 0; if (v > 0.1) { const h = Math.max(2, v / pm * 44); s += `<rect x="${X(i) - bw * 0.3}" y="${y0 - h}" width="${bw * 0.6}" height="${h}" rx="1" class="f2"/>`; if (tall.includes(i)) s += `<text class="lab" x="${X(i)}" y="${y0 - h - 4}" text-anchor="middle">${num(v)}</text>`; } });
    s += `<line x1="${pl_}" x2="${310}" y1="${y0}" y2="${y0}" class="gl"/><text class="ax" x="${22}" y="${180}" text-anchor="end">mm</text><rect id="hsel" class="f1" x="0" y="${pt}" width="${bw}" height="${168}" opacity="0" />`;
    s += `<text class="ax" x="${pl_}" y="${196}">${esc(fd(E[0].date))}</text><text class="ax" x="${310}" y="${196}" text-anchor="end">${esc(fd(E[n - 1].date))}</text></svg>`;
    return `${title}${sum}${s}`;
  }
  /* f15: the history ignores a first point that lies more than a day before the trip, has no value, or is the home day (a jump of over 8 degrees to the next day) */
  function histE() {
    let E = TRIP.entries.filter(e => e.weather && e.weather.tempMax != null && e.weather.tempMin != null);
    if (E.length > 2 && (dayDiff(TRIP.from, E[0].date) < -1 || Math.abs(E[0].weather.tempMax - E[1].weather.tempMax) > 8)) E = E.slice(1);
    return E;
  }
  /* each part of the summary stays on one line (no 'mm' alone on a line) */
  const nwJoin = (parts, sep) => parts.map(p => `<span class="nw">${esc(p)}</span>`).join(sep || ', ');
  function wxSumTxt(E) {
    const rainy = E.filter(e => e.weather.precipitation >= 1).length, tot = E.reduce((a, e) => a + (e.weather.precipitation || 0), 0);
    const avg = E.reduce((a, e) => a + e.weather.tempMax, 0) / E.length;
    return [`${t('wxAvg')} ${deg(avg)}`, `${rainy} ${t('wxRain', rainy)}`, `${num(tot)} mm`];
  }
  function bindHistory(pb) {
    const svg = $('#hch', pb);
    if (!svg) { const st = $('.dstrip', pb), sm = $('#hsum', pb); if (st) { const E0 = histE(), o0 = sm.innerHTML; $$('.dc', st).forEach(c => { const show = () => { const e = E0[+c.dataset.i], w = e.weather; $$('.dc.on', st).forEach(x => x.classList.remove('on')); c.classList.add('on'); sm.innerHTML = nwJoin([fd(e.date, { weekday: 'short', day: 'numeric', month: 'short' }), `${deg(w.tempMax)} / ${deg(w.tempMin)}`, wxText(w.code)].concat(w.precipitation >= 0.5 ? [num(w.precipitation) + ' mm'] : [])); }; c.onclick = show; c.onmouseenter = show; }); st.onmouseleave = () => { sm.innerHTML = o0; $$('.dc.on', st).forEach(x => x.classList.remove('on')); }; } return; }
    const E = histE(), n = E.length, sum = $('#hsum', pb), orig = sum.innerHTML, sel = $('#hsel', svg);
    const at = ev => { const r = svg.getBoundingClientRect(), x = (ev.clientX - r.left) / r.width * 340; const i = clamp(Math.floor((x - 28) / ((308) / n)), 0, n - 1); const e = E[i], w = e.weather;
      sum.innerHTML = nwJoin([fd(e.date, { weekday: 'short', day: 'numeric', month: 'short' }), `${deg(w.tempMax)} / ${deg(w.tempMin)}`, wxText(w.code)].concat(w.precipitation >= 0.5 ? [num(w.precipitation) + ' mm'] : []), sum.dataset.sep);
      sel.setAttribute('x', 28 + i * ((308) / n)); sel.setAttribute('opacity', .06); };
    svg.addEventListener('pointerdown', at); svg.addEventListener('pointermove', ev => { if (ev.buttons || ev.pointerType === 'mouse') at(ev); });
    /* a finger that lifts keeps the day; only the mouse resets on leave */
    svg.addEventListener('pointerleave', ev => { if (ev.pointerType !== 'mouse') return; sum.innerHTML = orig; sel.setAttribute('opacity', 0); });
  }

  /* ---------- budget (only trips that have one). : totals, category colour, order, places table ---------- */
  let budChart = 'cum';/* 'cum' | 'day' */
  function renderBudget() {
    const pb = $('#pbody');
    const E = TRIP.entries, tot = E.reduce((s, e) => s + Mini.dayCost(e), 0), plan = TRIP.budget && TRIP.budget.total, days = nDays(TRIP.from, TRIP.to);
    const per = E.map(Mini.dayCost), perPlan = plan ? plan / days : 0;/* f18: the same day count as the header */
    const cum = [];per.reduce((s, v, i) => (cum[i] = s + v), 0);
    const cats = {};E.forEach(e => (e.costs || []).forEach(c => cats[c.category] = (cats[c.category] || 0) + c.amount));
    let catRows = Object.entries(cats).sort((a, b) => b[1] - a[1]);
    catRows = catRows.filter(r => r[0] !== 'other').concat(catRows.filter(r => r[0] === 'other'));
    const catSum = catRows.reduce((s, r) => s + r[1], 0) || 1;
    /* totals */
    const over = plan && tot > plan, share = plan ? tot / plan : 0;
    const frac = share < .3 ? 'Weniger als ein Drittel' : share < .45 ? 'Gut ein Drittel' : share < .5 ? 'Knapp die Hälfte' : share < .55 ? 'Die Hälfte' : share < .7 ? 'Gut die Hälfte' : share < .95 ? 'Der grösste Teil' : share <= 1 ? 'Fast alles' : 'Mehr als geplant';
    let h = '<div class="bud">';
    h += `<div class="big">${chf(tot)}${plan ? `<small>${t('of')} ${chf(plan)}</small>` : ''}</div>`;
    if (plan) {
      h += `<div class="bar${over ? ' over' : ''}"><i style="width:${Math.min(100, tot / plan * 100)}%"></i></div>`;
      h += `<div class="stats"><div><small>Pro Tag</small><b>${chf(tot / days)}</b></div><div><small>Geplant pro Tag</small><b>${chf(perPlan)}</b></div></div>`;
    }
    /* categories */
    const catName = k => esc(t('cat')[k] || k);
    let catH;
    catH = catRows.map(([k, v]) => `<div class="cat" role="group" aria-label="${esc(catName(k))}: CHF ${num(v)}, ${Math.round(v / catSum * 100)} Prozent"><span aria-hidden="true">${catName(k)}</span><span class="b"><i style="width:${v / catRows[0][1] * 100}%"></i></span><span class="v">${num(v)}<small>${Math.round(v / catSum * 100)} %</small></span></div>`).join('');
    /* charts */
    const cumC = H => lineChart(cum, plan, E, H), dayC = (H, lab) => barChart(per, perPlan, E, H, lab);
    h += `<h3>${t('cats')}</h3>${catH}<h3>Ausgaben im Verlauf</h3>${cumC()}<details class="dis"><summary>Ausgaben pro Tag${I('chevron-down', 16)}</summary>${dayC()}</details>`;
    /* countries and places */
    const home = TRIP.entries.length ? (INDEX && INDEX.home) || 'CH' : 'CH';
    const byC = {};
    E.forEach(e => { const c = e.country || e.cc || '?', p = (town(e) || '?'); const o = byC[c] = byC[c] || { cc: e.cc, dates: new Set(), cost: 0, places: {} }; const cost = Mini.dayCost(e); o.dates.add(e.date); o.cost += cost; const pp = o.places[p] = o.places[p] || { dates: new Set(), cost: 0 }; pp.dates.add(e.date); pp.cost += cost; });
    const placeRows = o => {
      const ps = Object.entries(o.places).filter(([, p]) => p.cost > 0).sort((a, b) => b[1].cost - a[1].cost).slice(0, 4);
      let r = ps.map(([p, v]) => `<span class="p">${esc(p)}</span><span class="p n">${v.dates.size}</span><span class="p n">${num(v.cost)}</span>`).join('');
      /* f17: a last row with the real sums of the omitted places, so every country's rows add up to its total */
      const rd = o.dates.size - ps.reduce((a, [, v]) => a + v.dates.size, 0), rc = o.cost - ps.reduce((a, [, v]) => a + v.cost, 0);
      if (ps.length && (rd > 0 || rc >= 0.5)) r += `<span class="p">${t('moreP')}</span><span class="p n">${Math.max(0, rd)}</span><span class="p n">${num(Math.max(0, rc))}</span>`;
      return r;
    };
    {
      h += `<h3>${t('places')}</h3>`;
      let ent = Object.entries(byC).sort((a, b) => b[1].cost - a[1].cost);
      const multi = ent.length > 1;
      if (multi) ent = ent.filter(([, o]) => o.cc !== home).concat(ent.filter(([, o]) => o.cc === home));
      h += `<div class="tb"><span class="th"></span><span class="th n">${t('colDays')}</span><span class="th n">CHF</span>`;
      ent.forEach(([c, o]) => {
        if (multi && o.cc === home) { h += `<span class="c">Vor und nach der Reise</span><span class="c n">${o.dates.size}</span><span class="c n">${num(o.cost)}</span>`; return; }
        h += `<span class="c">${clean(c)}</span><span class="c n">${o.dates.size}</span><span class="c n">${num(o.cost)}</span>` + placeRows(o);
      });
      h += '</div>';
    }
    pb.innerHTML = h + '</div>';
    $$('.bseg button', pb).forEach(b => b.onclick = () => { budChart = b.dataset.c; $$('.bseg button', pb).forEach(x => x.classList.toggle('on', x === b)); $('#bchart', pb).innerHTML = budChart === 'cum' ? cumC(160) : dayC(160); });
    $$('.cxr', pb).forEach(b => b.onclick = () => { const o = b.parentNode.classList.toggle('open'); b.setAttribute('aria-expanded', o); });
  }
  function lineChart(cum, plan, E, H = 130) {
    const W = 340, pl_ = 34, pr = 6, pt = 8, pb = 18, max = Math.max(plan || 0, cum[cum.length - 1] || 1) * 1.04, n = cum.length;
    const X = i => pl_ + (n > 1 ? i / (n - 1) : 1) * (300), Y = v => pt + (1 - v / max) * (H - pt - pb);
    let s = `<svg class="ch" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(t('course'))}">`;
    [0, 0.5, 1].forEach(f => { const v = max * f; s += `<line x1="${pl_}" x2="${334}" y1="${Y(v)}" y2="${Y(v)}" class="gl"/><text class="ax" x="${28}" y="${Y(v) + 3.5}" text-anchor="end">${num(Math.round(v / 100) * 100)}</text>`; });
    if (plan) s += `<line class="s2" x1="${X(0)}" y1="${Y(0)}" x2="${X(n - 1)}" y2="${Y(plan)}" stroke-dasharray="4 4"/>`;
    s += `<polyline class="s1" fill="none" stroke-width="2" stroke-linejoin="round" points="${cum.map((v, i) => `${X(i)},${Y(v)}`).join(' ')}"/>`;
    s += `<text class="ax" x="${pl_}" y="${H - 3}">${esc(fd(E[0].date))}</text><text class="ax" x="${334}" y="${H - 3}" text-anchor="end">${esc(fd(E[n - 1].date))}</text></svg>`;
    return s;
  }
  function barChart(per, planDay, E, H = 110, lab) {
    const W = 340, pl_ = 34, pr = 6, pt = lab ? 22 : 8, pb = 18, max = Math.max(planDay * 1.1, ...per, 1), n = per.length, bw = (300) / n;
    const Y = v => pt + (1 - v / max) * (H - pt - pb);
    let s = `<svg class="ch" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(t('perDay'))}">`;
    s += `<line x1="${pl_}" x2="${334}" y1="${Y(0)}" y2="${Y(0)}" class="gl"/>`;
    per.forEach((v, i) => { if (v > 0) s += `<rect x="${pl_ + i * bw + bw * 0.18}" width="${bw * 0.64}" y="${Y(v)}" height="${Y(0) - Y(v)}" class="f1" rx="1"/>`; });
    if (planDay) s += `<line class="s2" x1="${pl_}" x2="${334}" y1="${Y(planDay)}" y2="${Y(planDay)}" stroke-dasharray="4 4"/><text class="ax" x="${28}" y="${Y(planDay) + 3.5}" text-anchor="end">${num(planDay)}</text>`;
    if (lab) { const mi = per.indexOf(Math.max(...per)), cx = pl_ + mi * bw + bw / 2, anch = cx > 260 ? 'end' : cx < 94 ? 'start' : 'middle'; s += `<text class="lab" x="${anch === 'end' ? cx + bw / 2 : anch === 'start' ? cx - bw / 2 : cx}" y="${Y(per[mi]) - 6}" text-anchor="${anch}">${chf(per[mi])} · ${esc(fd(E[mi].date))}</text>`; }
    return s + '</svg>';
  }
  /* ---------- trips: a list by year with a small route sketch (no map) ---------- */
  const med = a => { const s = [...a].sort((x, y) => x - y); return s[Math.floor(s.length / 2)]; };
  function nearPts(pts) {
    const c = [med(pts.map(p => p[0])), med(pts.map(p => p[1]))];
    const near = pts.filter(p => Mini.dist(p, c) < 1500);
    return near.length < pts.length * 0.7 ? pts : near;
  }
  function sketch(pts, dashed, w = 64, h = 40) {
    if (!pts || !pts.length) return `<svg class="sk" width="${w}" height="${h}" aria-hidden="true"></svg>`;
    const P = dashed ? pts : nearPts(pts), la = P.map(p => p[0]), lo = P.map(p => p[1]);
    const cos = Math.cos(med(la) * Math.PI / 180);
    const x0 = Math.min(...lo), y0 = Math.min(...la), dx = (Math.max(...lo) - x0) * cos, dy = Math.max(...la) - y0, m = 6;
    const sc = Math.min(dx > 0.02 ? (w - 12) / dx : 1e9, dy > 0.02 ? (h - 12) / dy : 1e9);
    const one = sc > 1e8, ox = one ? w / 2 : (w - dx * sc) / 2, oy = one ? h / 2 : (h - dy * sc) / 2;
    const xy = p => [ox + (p[1] - x0) * cos * (one ? 0 : sc), h - oy - (p[0] - y0) * (one ? 0 : sc)];
    const qq = P.map(xy), line = qq.length > 1 ? `<polyline points="${qq.map(a => a.map(v => v.toFixed(1)).join(',')).join(' ')}" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"${dashed ? ' stroke-dasharray="2 3.5" opacity=".7"' : ''}/>` : '';
    const ends = one ? [qq[0]] : [qq[0], qq[qq.length - 1]];
    return `<svg class="sk" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true">${line}${ends.map(a => `<circle cx="${a[0].toFixed(1)}" cy="${a[1].toFixed(1)}" r="2.4" class="sd" stroke="currentColor" stroke-width="1.4"/>`).join('')}</svg>`;
  }
  /* one sketch fitted to a w x h box. o = { pad, max (points), stroke } */
  function sketch2(pts, dashed, w, h, o = {}) {
    const pad = o.pad == null ? 6 : o.pad;
    if (!pts || !pts.length) return `<svg class="sk" width="${w}" height="${h}" aria-hidden="true"></svg>`;
    let P = dashed ? pts : nearPts(pts);
    if (o.max && P.length > o.max) P = P.filter((_, i) => i % Math.ceil(P.length / o.max) === 0 || i === P.length - 1);
    const la = P.map(p => p[0]), lo = P.map(p => p[1]), cos = Math.cos(med(la) * Math.PI / 180);
    const x0 = Math.min(...lo), y0 = Math.min(...la), dx = (Math.max(...lo) - x0) * cos, dy = Math.max(...la) - y0;
    const sc = Math.min(dx > 0.02 ? (w - 2 * pad) / dx : 1e9, dy > 0.02 ? (h - 2 * pad) / dy : 1e9), one = sc > 1e8;
    const ox = one ? w / 2 : (w - dx * sc) / 2, oy = one ? h / 2 : (h - dy * sc) / 2;
    const xy = p => [ox + (p[1] - x0) * cos * (one ? 0 : sc), h - oy - (p[0] - y0) * (one ? 0 : sc)], qq = P.map(xy), f = v => v.toFixed(1);
    if (one) return `<svg class="sk" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><circle cx="${f(qq[0][0])}" cy="${f(qq[0][1])}" r="3" fill="currentColor"/></svg>`;
    return `<svg class="sk" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${qq.map(a => a.map(f).join(',')).join(' ')}" fill="none" stroke="currentColor" stroke-width="${o.stroke || 1.5}" stroke-linejoin="round" stroke-linecap="round"${dashed ? ' stroke-dasharray="2 3.5"' : ''}/></svg>`;
  }
  /* ---------- trips: a list by year (no map list). ----------- */
  const monS = d => new Date(d + 'T12:00:00').toLocaleDateString(loc(), { month: 'short' });
  const shortRange = (a, b) => { const A = new Date(a + 'T12:00:00'), B = new Date(b + 'T12:00:00'); if (a === b) return `${A.getDate()}. ${monS(a)}`; return A.getMonth() === B.getMonth() && A.getFullYear() === B.getFullYear() ? `${A.getDate()}.–${B.getDate()}. ${monS(b)}` : `${A.getDate()}. ${monS(a)} – ${B.getDate()}. ${monS(b)}`; };
  const noYear = s => plain(s).replace(/\s+(19|20)\d\d$/, '');
  const tripsMeta = () => ({ n: INDEX.trips.length, y: Math.min(...INDEX.trips.map(x => +x.from.slice(0, 4))) });
  const lastPlaced = T => (T.entries.filter(x => x.ll).slice(-1)[0]) || null;
  function tripRow(tr, cur) {
    const to = tr.id === LIVE && LIVET ? LIVET.to : tr.to, nd = nDays(tr.from, to), live = tr.id === LIVE;
    const on = tr.id === cur && mapMode === 'trip', cls = `trip ${on ? 'on' : ''}${live ? ' live' : ''}`;
    const img = () => tr.cover ? `<img${FI} width="56" height="56" loading="${'lazy'}" decoding="async" alt="" src="${Mini.img(tr.cover, 160)}">` : `<span class="ph">${I('map-pin', 20)}</span>`;
    const ctry = (tr.countries || []).filter(c => c !== 'CH'), cn = (ctry.length ? ctry : (tr.countries || [])).map(cName).join(', ');
    const tdx = `<span class="tdx"><span>${esc(t('nDays', nd))}</span><small>${esc(cn)}</small></span>${I('chevron-right', 16)}`;
    let sk = '';
    if (ROUTES[tr.id]) sk = `<span class="skt${live ? ' cur' : ''}">${sketch2(ROUTES[tr.id], false, 72, 48, { pad: 8, stroke: 2 })}</span>`; /* no route line: no empty box */
    return `<button class="${cls} two" data-id="${tr.id}">${img()}<span class="m"><b>${clean(noYear(tr.title))}${live ? `<span class="atag">${LIVET && LIVET.to < TODAY ? 'Zuletzt' : 'Unterwegs'}</span>` : ''}</b><small><span class="nw">${esc(shortRange(tr.from, to))}</span> · <span class="nw">${esc(t('nDays', nd))}</span></small></span>${sk}</button>`;
    return `<button class="${cls}" data-id="${tr.id}">${img()}<span class="m"><b>${clean(tr.title)}</b><small>${esc(rangeTxt(tr.from, to))}</small><small>${t('nDays', nd)}</small></span>${sk}</button>`;
  }
  function planRow() {
    const left = daysTo('2027-03-01'), on = mapMode === 'plan' ? 'on' : '', pp = PLAN.map(s => [s.lat, shL(s.lon)]);
    const sk = `<span class="skt plan">${sketch2(pp, true, 72, 48, { pad: 8, stroke: 2 })}</span>`;
    return `<button class="trip next ${on}" data-plan="1"><span class="ph">${I('globe', 22)}</span><span class="m"><b>${t('plan')}<span class="ptag">Geplant</span></b><small>Start 1. März 2027 · noch ${left} ${pl(left, 'Tag', 'Tage')}</small></span>${sk}</button>`;
    return `<button class="trip next ${on}" data-plan="1"><span class="ph">${I('globe', 22)}</span><span class="m"><b>${t('plan')}</b><small>${t('planShort', left)}</small></span>${sk}</button>`;
  }
  function tripsHTML() {
    const cur = TRIP.id;
    let h = PLAN && PLAN.length ? planRow() : '';
    const gy = [];INDEX.trips.forEach(tr => { const y = tr.from.slice(0, 4); let g = gy[gy.length - 1]; if (!g || g.y !== y) gy.push(g = { y, l: [] }); g.l.push(tr); });
    gy.forEach((g, gi) => {
      const rows = g.l.map(tr => tripRow(tr, cur)).join(''), body = rows;
      h += `<section class="ysec" data-y="${g.y}"><h3 class="yr">${g.y}</h3>${body}</section>`;
    });
    return h;
  }
  function renderTrips() {
    const pb = $('#pbody');
    pb.innerHTML = ('') + tripsHTML();
    bindTrips(pb, (id, el) => {
      if (id === '__plan') { openPlan(); return; }openTrip(id, el);
    }, true);
  }
  /* wire the rows of a trips list (tab or sheet); open(id, el) opens a trip, id '__plan' the plan */
  function bindTrips(root, open, inTab) {
    $$('[data-id]', root).forEach(b => {
      b.onclick = () => { b.blur(); open(b.dataset.id, b); };
      if (inTab) { b.addEventListener('mouseenter', () => tripHover(b.dataset.id)); b.addEventListener('mouseleave', () => tripHover(null)); }
    });
    const pl0 = $('[data-plan]', root); if (pl0) pl0.onclick = () => { pl0.blur(); open('__plan', pl0); };
    const yb = $('#yrbar', root);
    if (yb) {
      const years = $$('.ysec', root).map(x => x.dataset.y), pb = $('#pbody');
      yb.onclick = () => { openSheet(`<div class="shead"><h2>Jahr</h2></div><div class="yrlist">${years.map(y => `<button class="btn line" data-y="${y}">${y}</button>`).join('')}</div>`, null, 'yrsheet');
        $$('#sheet [data-y]').forEach(b => b.onclick = () => { popLayer(); const sec = $(`.ysec[data-y="${b.dataset.y}"]`, root); if (sec) setTimeout(() => { pb.scrollTo({ top: sec.offsetTop - yb.offsetHeight, behavior: reduced() ? 'auto' : 'smooth' }); $('#yrnow').textContent = b.dataset.y; }, 120); }); };
      pb.onscroll = () => { const secs = $$('.ysec', root); let cur = secs[0]; secs.forEach(s => { if (s.offsetTop - yb.offsetHeight - 8 <= pb.scrollTop) cur = s; }); const n = $('#yrnow'); if (n && cur) n.textContent = cur.dataset.y; };
    }
  }
  const tripsOpen = (id, el) => { if (id === '__plan') { openPlan(); return; } openTrip(id, el); };
  /* the list of all trips as its own full-height sheet */
  function openTripsSheet() {
    const m = tripsMeta();
    openSheet(`<div class="shead tsh"><h2>Unsere Reisen</h2><span class="muted">${m.n} Reisen seit ${m.y}</span><button class="round tsx" id="tsx" aria-label="${esc(t('close'))}">${I('x', 20, 2)}</button></div><div class="tsbody" id="tsb">${tripsHTML()}</div>`, null, 'tripsheet');
    const root = $('#tsb'); bindTrips(root, (id, el) => { popLayer(); setTimeout(() => tripsOpen(id, el), 280); });
    $('#tsx').onclick = popLayer;
  }
  /* the plan: decides what the sheet shows (: plan view */
  function openPlan() {
    const q = "b"; tab = 'plan';
    showPlan({ fly: true }); swap(() => { renderHead(); renderTab(); }, 1); collapse();
  }
  function renderPlanBody() {
    const pb = $('#pbody'), q = "b", left = daysTo('2027-03-01');
    const mon = s => new Date('2027-' + s.from + 'T12:00:00').toLocaleDateString(loc(), { month: 'long' });
    const back = `<button class="ghostlink" id="planBack">${I('arrow-left', 16, 2)}<span>${esc(t('backTo', LIVET.title))}</span></button>`;
    const all = PLAN.map((s2, i) => ({ ...s2, k: 'p' + i })).concat(OPTS.map((o, i) => ({ ...o, k: 'o' + i, opt: true }))).sort((a, b) => a.from.localeCompare(b.from) || (a.opt ? 1 : 0) - (b.opt ? 1 : 0));
    const wxs = s2 => s2.tx != null ? `<small>${Math.round(s2.tn)}–${deg(s2.tx)}</small>` : '';
    const rows = all.map(s2 => `<li${s2.opt ? ' class="opt"' : ''}><button type="button" class="pgo" data-k="${s2.k}"><span class="pn">${esc(s2.n)}${s2.opt ? ' <em>offen</em>' : ''}<small>${esc(s2.opt ? s2.why || cName(s2.c) : cName(s2.c))}</small></span><span class="pm">${esc(mon(s2))}${wxs(s2)}</span></button></li>`).join('');
    pb.innerHTML = `<div class="planv"><div class="cd2"><b>${t('planLeft', left)}</b></div><ul class="stops">${rows}</ul>${back}</div>`;
    const bk = $('#planBack');if (bk) bk.onclick = () => openTrip(LIVE);
    $$('.pgo', pb).forEach(b => b.onclick = () => { const x = all.find(y => y.k === b.dataset.k); if (x) { planGo([x.lat, shL(x.lon)], x.n); $$('.pgo.on', pb).forEach(o => o.classList.remove('on')); b.classList.add('on'); } });
  }
  async function openTrip(id, src) {
    stopReplay(); userMoved = false;
    const tr = asLive(await Mini.trip(id));
    TRIP = tr; curIdx = tr.entries.length - 1; openIdx = -1; tab = 'days'; Object.keys(scrollMem).forEach(k => { scrollMem[k] = undefined; });
    /* the list crossfades while the map flies from the old trip to the new one (decides how) */
    swap(() => { renderHead(); renderDays(); buildTicks(); }, 1, 'trip', src);
    await showTrip({ fly: started }); renderHead();
    if (!desktop()) collapse();
  }

  /* ==================== HEADER, MAP PER TAB, DESKTOP ==================== */
  let tripsLayer = null, tripLines = {}, wxPill = null, mapKey = '', dataLeave = null, selTrip = null, hovT = 0;
  const worldTrips = () => INDEX.trips.filter(tr => ROUTES[tr.id] && ROUTES[tr.id].length > 1);
  function routeLine(id, style) {
    const pts = ROUTES[id], out = [pts[0]];
    for (let i = 1; i < pts.length; i++) { if (Mini.dist(pts[i - 1], pts[i]) > 400) out.push(...Mini.arc(pts[i - 1], pts[i], 0.12, 30).slice(1)); else out.push(pts[i]); }
    return L.polyline(out, { interactive: false, ...style });
  }
  function dataCleanup() {
    if (tripsLayer) { tripsLayer.remove(); tripsLayer = null; tripLines = {}; }
    if (wxPill) { wxPill.remove(); wxPill = null; }
    document.body.classList.remove('rz-cover', 'rz-map');
  }
  /* all trips at once, the current or hovered one in Brick */
  function tripsWorld() {
    tripsLayer = L.layerGroup().addTo(map); tripLines = {};
    worldTrips().forEach(tr => { const cur = tr.id === TRIP.id; tripLines[tr.id] = routeLine(tr.id, { weight: 2, color: cur ? AC() : cssv('--sv-line-strong'), opacity: 1 }).addTo(tripsLayer); });
    if (tripLines[TRIP.id]) tripLines[TRIP.id].bringToFront();
    map.setVisited(allCC(), allCC());
    const pts = worldTrips().flatMap(tr => ROUTES[tr.id]);
    fitB(L.latLngBounds(pts), { fly: true, duration: 1, maxZoom: 4 });
  }
  function tripHover(id) {
    const q = "b";
    { const hot = id || TRIP.id; Object.entries(tripLines).forEach(([k, l]) => l.setStyle({ color: k === hot ? AC() : cssv('--sv-line-strong') })); if (tripLines[hot]) tripLines[hot].bringToFront(); }
  }
  /* the map frames the selected trip; 'Reise öffnen' opens it */
  function tripPreviewBar() {
    const tr = INDEX.trips.find(x => x.id === selTrip); if (!tr) return '';
    const to = tr.id === LIVE && LIVET ? LIVET.to : tr.to;
    return `<div class="tprev" id="tprev"><span class="m"><b>${clean(tr.title)}</b><small>${esc(rangeTxt(tr.from, to))} · ${esc(t('nDays', nDays(tr.from, to)))}</small></span><button class="btn dark sm" id="tpOpen">Reise öffnen</button></div>`;
  }
  function tripPreview(id) {
    if (!INDEX.trips.find(x => x.id === id)) return;
    selTrip = id;
    if (tripsLayer) tripsLayer.remove(); tripsLayer = L.layerGroup().addTo(map);
    if (ROUTES[id] && ROUTES[id].length) { routeLine(id, { weight: 3, color: AC(), opacity: 1 }).addTo(tripsLayer); const P = nearPts(ROUTES[id]); fitB(L.latLngBounds(P), { fly: true, duration: .8, maxZoom: 11 }); }
    const pb = $('#pbody'); if (tab !== 'trips' || !pb) return;
    const old = $('#tprev', pb); if (old) { const tmp = document.createElement('div'); tmp.innerHTML = tripPreviewBar(); old.replaceWith(tmp.firstChild); bindPreview(pb); }
    $$('.trip.sel', pb).forEach(x => x.classList.remove('sel')); const row = $(`.trip[data-id="${id}"]`, pb); if (row) row.classList.add('sel');
  }
  function bindPreview(pb) { const b = $('#tpOpen', pb); if (b) b.onclick = () => openTrip(selTrip, $(`.trip[data-id="${selTrip}"]`, pb)); }
  /* what the map does on Wetter; on Reisen. Called after the tab content is built. */
  function dataMapTab() {
    document.body.dataset.tab = tab;
    const was = dataLeave; dataLeave = null;
    if (!started || mapMode !== 'trip' || !thread) return;
    const key = tab + TRIP.id;
    if (tab === 'weather' || tab === 'trips') { if (key === mapKey) return; mapKey = key; } else mapKey = '';
    dataCleanup();
    const restore = () => { applyVisited(); if (openIdx >= 0) focusDay(openIdx); else { const fr = overviewFrame(); fitB(fr.b, { fly: true, pads: fr.pads, maxZoom: fr.maxZoom }); } };
    if (tab === 'weather' && TRIP.id === LIVE && lastPlaced(TRIP)) {
      const e = lastPlaced(TRIP);
      focusLL(e.ll, 8, { duration: .6 });
      fetchWx(e.ll).then(d => {
        if (tab !== 'weather' || wxPill) return; const c = d && d.current, w = e.weather, code = c ? c.weather_code : w && w.code, tp = c ? c.temperature_2m : w && w.tempMax;
        wxPill = L.marker(e.ll, { interactive: false, zIndexOffset: 1200, icon: L.divIcon({ className: 'wxpw', html: `<span class="wxpill">${deg(tp)} ${esc(wxText(code))}</span>`, iconSize: [0, 0] }) }).addTo(map);
      });
    } else if (tab === 'trips') {
      tripsWorld();
    } else if ((was === 'trips') || (was === 'weather')) restore();
  }
  /* header: called at the end of renderHead */
  function dataHead() {
    document.body.dataset.tab = tab;
    const tt = $('#title'), trTab = $('#tabs [data-t=trips]');
    trTab.hidden = true;placeTabInd();
    tt.innerHTML = `<button type="button" class="ttb" aria-haspopup="dialog">${esc(tt.textContent)}${I('chevron-down', 16, 2)}</button>`;tt.removeAttribute('role');tt.removeAttribute('tabindex');tt.removeAttribute('aria-haspopup');
    tt.onclick = openTripsSheet;tt.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openTripsSheet(); } };
    if (tab !== 'trips' && (tripsLayer || document.body.classList.contains('rz-cover'))) { if (tripsLayer) { tripsLayer.remove(); tripsLayer = null; tripLines = {}; } document.body.classList.remove('rz-cover', 'rz-map'); }
    dockLabel();
  }
  /* ---------- desktop (timeline, panel) and the buttons the options add ---------- */
  function dockLabel() {
    const e = TRIP && TRIP.entries[curIdx]; if (!e) return;
    const no = t('dayOf', dayNo(e), nDays(TRIP.from, TRIP.to)), a = $('#sdNo'), b = $('#stLbl');
    if (a) a.textContent = `${fd(e.date)} · ${no}`; if (b) b.textContent = no;
  }
  function dataInit() {
    const mirror = () => { const h = $('#replay').innerHTML; ['#sdPlay', '#stPlay'].forEach(s => { const b = $(s); if (b) b.innerHTML = h; }); document.body.classList.toggle('rplay', replaying); };
    {
      const sc = $('#scrub'); sc.insertAdjacentHTML('afterbegin', `<button id="sdPlay" class="round" aria-label="${esc(t('play'))}"></button>`); sc.insertAdjacentHTML('beforeend', '<span id="sdNo"></span>');
      $('#sdPlay').onclick = () => $('#replay').click();
    }
    new MutationObserver(mirror).observe($('#replay'), { childList: true });mirror();new MutationObserver(dockLabel).observe($('#dayno'), { childList: true, characterData: true, subtree: true });
    dockLabel();
  }

  /* ---------- scrubber (desktop) ---------- */
  (function () {
    const tr = $('#scrubTrack'); let dragging = false;
    const build = () => { $$('.tick', tr).forEach(x => x.remove()); if (!TRIP) return; const n = TRIP.entries.length; for (let i = 0; i < n; i++) { const x = document.createElement('i'); x.className = 'tick'; x.style.left = (n > 1 ? i / (n - 1) : 0) * 100 + '%'; tr.appendChild(x); } };
    buildTicks = build;
    const at = e => { const r = tr.getBoundingClientRect(); return clamp((e.clientX - r.left) / r.width, 0, 1); };
    const apply = e => {
      if (!thread || mapMode !== 'trip') return; stopReplay();
      const n = TRIP.entries.length, x = at(e) * (n - 1); thread.setDay(x); updateDayUI(x, false);
      const i = Math.round(x), en = TRIP.entries[i]; const tip = $('#scrubTip'); tip.textContent = `${t('dayN', dayNo(en))}, ${fd(en.date)}`; tip.style.left = at(e) * 100 + '%'; tip.hidden = false;
      const row = rowEls[i]; if (row && tab === 'days') { ignoreUntil = performance.now() + 150; $('#pbody').scrollTop = row.offsetTop - 4; }
      const ll = thread.headLatLng(), p = pads(), sz = map.getSize(), pt = map.latLngToContainerPoint(ll);
      if (pt.x < p.tl[0] || pt.x > sz.x - p.br[0] || pt.y < p.tl[1] || pt.y > sz.y - p.br[1]) map.panTo(ll, { animate: false });
    };
    tr.addEventListener('pointerdown', e => { dragging = true; tr.setPointerCapture(e.pointerId); apply(e); });
    tr.addEventListener('pointermove', e => { if (dragging) apply(e); });
    tr.addEventListener('pointerup', () => { if (!dragging) return; dragging = false; selectDay(Math.round(thread.day), false); setTimeout(() => { $('#scrubTip').hidden = true; }, 700); });
    $('#scrubTip').hidden = true;
    $('#scrubHandle').addEventListener('keydown', e => { if (!/Arrow/.test(e.key)) return; e.preventDefault(); selectDay(clamp(curIdx + (e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : -1), 0, TRIP.entries.length - 1), true); });
  })();

  /* ---------- gallery: swipe, swipe down to close, double tap to zoom ---------- */
  function lightbox(media, k, origin) {
    const lb = $('#lb');let cur = k, z = 1, px = 0, py = 0;
    lb.style.background = '';
    /* caption + meta + 'Auf der Karte'
       neighbours peek */
    const capHTML = m => `<div class="cap"><div class="c1">${clean(m.caption)}</div>${m.meta ? `<div class="c2">${esc(m.meta)}</div>` : ''}${m.ll ? `<button type="button" class="onmap">${I('map-pin', 16, 2)}${esc(uiT('onMap'))}</button>` : ''}</div>`;
    const ovHTML = m => '';
    const dotsHTML = j => '';
    const navB = (id, side, ic, lab) => `<button class="lbn" id="${id}"${side ? ` style="${side}"` : ''} aria-label="${lab}">${I(ic, 24)}</button>`;
    lb.innerHTML = `<button id="lbClose" aria-label="${t('close')}">${I('x', 24, 1.8)}</button>${'<div id="lbCount"></div>'}
      ${navB('lbPrev', 'left:16px', 'chevron-left', t('lbPrev')) + navB('lbNext', 'right:16px', 'chevron-right', t('lbNext'))}
      <div id="lbTrack">${media.map((m, i) => `<div class="slide"><div class="ph">${m.vid ? `<video class="fi ld" controls playsinline preload="metadata" src="${esc(Api.video(m.src))}"></video>` : `<img${FI} ${i === k ? 'fetchpriority="high"' : Math.abs(i - k) < 2 ? '' : 'loading="lazy"'} decoding="async" src="${Mini.img(m.src)}" alt="" draggable="false">`}${ovHTML(m)}</div>${dotsHTML(i)}${capHTML(m)}</div>`).join('')}</div>
      ${''}${''}`;
    showEl(lb);
    const tr = $('#lbTrack'), ph = () => $$('.slide .ph', tr)[cur], step = () => $('.slide', tr).offsetWidth + 8;
    if (origin && !reduced()) growFrom(origin, ph());
    const setT = (el, anim) => { if (!el) return; el.style.transition = anim ? 'transform .22s cubic-bezier(.2,.8,.2,1)' : 'none'; el.style.transform = z > 1 ? `translate(${px}px,${py}px) scale(${z})` : (py ? `translateY(${py}px) scale(${1 - Math.min(py, 400) / 2400})` : ''); };
    const resetZoom = () => { if (z === 1 && !py) return; z = 1; px = py = 0; setT(ph(), true); tr.classList.remove('zoomed'); };
    const upd = () => { const c = clamp(Math.round(tr.scrollLeft / step()), 0, media.length - 1); if (c !== cur) { cur = c; z = 1; px = py = 0; $$('.slide .ph', tr).forEach(e => { e.style.transform = ''; }); tr.classList.remove('zoomed'); } $('#lbCount').textContent = `${cur + 1} / ${media.length}`; };
    tr.style.scrollBehavior = 'auto';tr.scrollLeft = k * step();upd();tr.style.scrollBehavior = '';
    tr.addEventListener('click', e => { /* tap the band to hide it; 'Auf der Karte' closes the gallery and pans to the photo */
      const ov = e.target.closest('.ov'); if (ov) { ov.classList.toggle('off'); return; }
      const b = e.target.closest('.onmap'); if (!b) return; const m = media[$$('.slide', tr).indexOf(b.closest('.slide'))]; if (!m || !m.ll) return;
      popLayer(); setTimeout(() => { setSnap('mid', { refocus: false }); focusLL(m.ll, 15); }, 120);
    });
    tr.addEventListener('scroll', upd, { passive: true });
    const go = d => { resetZoom(); tr.scrollTo({ left: clamp(cur + d, 0, media.length - 1) * step(), behavior: reduced() ? 'auto' : 'smooth' }); };
    $('#lbPrev').onclick = () => go(-1);$('#lbNext').onclick = () => go(1);
    const key = e => { if (e.key === 'ArrowLeft') go(-1); if (e.key === 'ArrowRight') go(1); };
    document.addEventListener('keydown', key);
    let pt = null, lastTap = null;
    const zoomAt = (x, y) => {
      const el = ph(); if (!el) return; const r = el.getBoundingClientRect();
      if (z > 1) { resetZoom(); return; }
      z = 2.6; const mxp = r.width * (z - 1) / 2, myp = r.height * (z - 1) / 2;
      px = clamp(-(x - (r.left + r.width / 2)) * (z - 1), -mxp, mxp); py = clamp(-(y - (r.top + r.height / 2)) * (z - 1), -myp, myp);
      tr.classList.add('zoomed'); setT(el, true);
    };
    tr.addEventListener('pointerdown', e => { if (e.target.closest('button') || !e.isPrimary) return; pt = { id: e.pointerId, x: e.clientX, y: e.clientY, t: performance.now(), mode: '', sx: px, sy: py, dy: 0, v: 0, ly: e.clientY, lt: performance.now() }; });
    tr.addEventListener('pointermove', e => {
      if (!pt || e.pointerId !== pt.id) return; const dx = e.clientX - pt.x, dy = e.clientY - pt.y;
      if (!pt.mode) { if (Math.hypot(dx, dy) < 8) return; pt.mode = z > 1 ? 'pan' : dy > 0 && Math.abs(dy) > Math.abs(dx) * 1.2 ? 'down' : 'x'; if (pt.mode === 'down') { try { tr.setPointerCapture(e.pointerId); } catch (x) {} } }
      if (pt.mode === 'pan') { const el = ph(), r = el.getBoundingClientRect(), mxp = r.width / z * (z - 1) / 2, myp = r.height / z * (z - 1) / 2; px = clamp(pt.sx + dx, -mxp, mxp); py = clamp(pt.sy + dy, -myp, myp); setT(el, false); }
      if (pt.mode === 'down') { pt.dy = dy; py = dy; const nw = performance.now(); pt.v = (e.clientY - pt.ly) / Math.max(1, nw - pt.lt); pt.ly = e.clientY; pt.lt = nw; setT(ph(), false); lb.style.background = `rgba(14,15,18,${1 - Math.min(1, dy / 420)})`; }
    });
    const up = e => {
      if (!pt || e.pointerId !== pt.id) return; const p = pt; pt = null;
      if (p.mode === 'down') { if (p.dy > 110 || p.v > 0.6) { popLayer(); } else { py = 0; setT(ph(), true); lb.style.background = ''; } return; }
      if (!p.mode && performance.now() - p.t < 300 && e.target.closest('.ph')) {
        const now = performance.now();
        if (lastTap && now - lastTap.t < 320 && Math.hypot(lastTap.x - e.clientX, lastTap.y - e.clientY) < 30) {
          lastTap = null;zoomAt(e.clientX, e.clientY);
        } else lastTap = { t: now, x: e.clientX, y: e.clientY };
      }
    };
    tr.addEventListener('pointerup', up);tr.addEventListener('pointercancel', e => { if (pt && e.pointerId === pt.id) { pt = null; py = 0; setT(ph(), true); lb.style.background = ''; } });
    pushLayer(() => { hideEl(lb, () => { lb.innerHTML = ''; lb.style.background = ''; }); document.removeEventListener('keydown', key); });
    $('#lbClose').onclick = popLayer;$('#lbClose').focus({ preventScroll: true });
  }

  /* ---------- sheets: name, account, sync ---------- */
  /* cls: extra class on the sheet (sync = fixed height), noVeil: no scrim (where only one panel is ever visible) */
  function openSheet(html, onClose, cls, noVeil) {
    const sh = $('#sheet'), fresh = sh.hidden || !sh.classList.contains('open');
    sh.className = cls || ''; sh.innerHTML = html; showEl(sh); if (!noVeil) showEl($('#veil'));
    if (fresh) pushLayer(() => { hideEl(sh, () => { sh.innerHTML = ''; sh.style.transitionDelay = ''; }); hideEl($('#veil')); onClose && onClose(); });
  }
  /* the photo grows from the tapped thumbnail (FLIP, 250 ms) */
  function growFrom(origin, ph) {
    const img = $('img', ph); if (!img) return;
    const go = () => { const a = origin.getBoundingClientRect(), b = ph.getBoundingClientRect(); if (!a.width || !b.width) return;
      ph.animate([{ transformOrigin: '0 0', transform: `translate(${a.left - b.left}px,${a.top - b.top}px) scale(${a.width / b.width},${a.height / b.height})` }, { transformOrigin: '0 0', transform: 'none' }], { duration: 250, easing: EASE }); };
    if (img.complete && img.naturalWidth) go(); else (img.decode ? img.decode() : Promise.resolve()).then(go, go);
  }
  $('#veil').onclick = popLayer;
  $('#pbody').addEventListener('focusin', e => { if (desktop() || !e.target.matches(':focus-visible')) return; const r = e.target.getBoundingClientRect(); if (r.bottom > innerHeight - 16 || r.top < (sheetTop || 0)) { if (snap !== 'full') setSnap('full', { refocus: false }); setTimeout(() => e.target.scrollIntoView({ block: 'nearest' }), 260); } });
  function accSheet() {
    /* how it closes, how the choices look, how languages are named, theme list, what a guest sees */
    const who = S.guest ? S.guest.name : myName(), nm = esc(who), rows = false;
    const own = { de: 'Deutsch', en: 'English', hu: 'Magyar' }, inUi = l => uiT('ln')[S.lang][l];
    const lname = l => own[l];
    const themes = ['auto', 'light', 'dark'];
    const thName = th => th === 'auto' ? uiT('auto') : th === 'dark' ? t('dark') : t('light');
    const opt = (attr, v, label, sub) => `<button ${attr}="${v}"${''}>${label}</button>`;
    const grp = (id, lab, inner) => `<label>${lab}</label><div class="${'seg'}" id="${id}" role="${'group'}" aria-label="${lab}">${inner}</div>`;
    const langHTML = grp('sLang', t('lang'), ['de', 'en', 'hu'].map(l => opt('data-l', l, lname(l), '')).join(''));
    const fsHTML = grp('sFs', 'Schriftgrösse', [['n', 'Normal'], ['l', 'Gross'], ['xl', 'Sehr gross']].map(([v, l]) => opt('data-fs', v, l)).join(''));
    const themeHTML = themes.length ? grp('sTheme', t('theme'), themes.map(th => opt('data-th', th, thName(th))).join('')) : '';
    const head = `<h2>${nm}</h2>` + (`<div class="muted">${esc(uiT('guestSub'))}</div>`);
    const mailLine = S.guest && S.guest.email ? `<div class="muted amail">${esc(S.guest.email)} · angemeldet bis ${esc(new Date(S.guest.until || Date.now() + 31536000000).toLocaleDateString(loc(), { day: 'numeric', month: 'long', year: 'numeric' }))}</div>` : '';
    const outT = 'Abmelden', canOut = !!S.guest && !S.local;
    const foot = (canOut ? `<button type="button" class="lout" id="lo">${outT}</button>` : '');
    const x = `<button type="button" class="sclose" id="sx2" aria-label="${t('close')}">${I('x', 24, 1.8)}</button>`;
    openSheet(`${x}${head.replace(/<div class="muted">[^<]*<\/div>/, '')}${mailLine}${langHTML}${fsHTML}${themeHTML}${foot}
      <div class="by"><img src="lib/brand/logo/mark.svg" width="16" height="16" alt=""><span>${t('by')}</span></div>`, null, 'acc');
    const selTh = S.theme || ('auto');
    $$('#sTheme button').forEach(b => { b.classList.toggle('on', b.dataset.th === selTh); b.onclick = () => { setTheme(b.dataset.th); $$('#sTheme button').forEach(x2 => x2.classList.toggle('on', x2 === b)); }; });
    $$('#sFs button').forEach(b => { b.classList.toggle('on', b.dataset.fs === (S.fs || 'l')); b.onclick = () => { S.fs = b.dataset.fs; save(); document.documentElement.dataset.fs = S.fs; $$('#sFs button').forEach(x2 => x2.classList.toggle('on', x2 === b)); placeTabInd(); }; });
    $$('#sLang button').forEach(b => { b.classList.toggle('on', b.dataset.l === S.lang); b.onclick = () => { S.lang = b.dataset.l; save(); refreshAll(); accSheet(); }; });
    $$('.rrow').forEach(b => b.setAttribute('role', 'radio'));$$('.rrow').forEach(b => b.setAttribute('aria-checked', b.classList.contains('on')));
    const lo = $('#lo');if (lo) lo.onclick = async () => {
      lo.disabled = true; try { await Api.signout(); } catch (e) { lo.disabled = false; return; }
      if (S.guest && S.guest.email) S.known = { name: S.guest.name, email: S.guest.email }; S.guest = null; S.until = 0; save(); popLayer();
      if (window.caches) caches.keys().then(ks => ks.forEach(k => caches.delete(k))).catch(() => {}); /* no guest-only photos or days left behind */
      await loadData(); applyAccess(); /* the landing comes back; guest-only data is dropped */
    };
    if ($('#lx')) $('#lx').onclick = popLayer;if ($('#sx2')) $('#sx2').onclick = popLayer;
    { /* drag the sheet down to close it */
      const sh = $('#sheet'); let y0 = null, dy = 0;
      sh.ontouchstart = e => { if (sh.scrollTop <= 0 && e.touches.length === 1) { y0 = e.touches[0].clientY; dy = 0; } };
      sh.ontouchmove = e => { if (y0 == null) return; dy = e.touches[0].clientY - y0; if (dy > 0 && !desktop()) { sh.style.transition = 'none'; sh.style.translate = `0 ${dy}px`; } };
      sh.ontouchend = () => { if (y0 == null) return; y0 = null; sh.style.transition = ''; if (dy > 90 && !desktop()) { sh.style.translate = '0 100%'; popLayer(); setTimeout(() => { sh.style.translate = ''; }, 400); } else sh.style.translate = ''; };
    }
  }
  $('#acc').onclick = accSheet;
  /* ---------- theme: dark by default, light on request; the map follows ---------- */
  const curTheme = () => document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
  function setTheme(th) {
    const d = document.documentElement; S.theme = th; save();
    d.classList.add('tw'); d.dataset.theme = th === 'auto' ? (matchMedia('(prefers-color-scheme:dark)').matches ? 'dark' : 'light') : th; setTimeout(() => d.classList.remove('tw'), 360);
    map.restyle();
    if (stranger()) teaser(); else if (mapMode === 'plan') showPlan({ keep: true }); else showTrip({ keep: true });
  }
  $('#hintX').onclick = () => dismissHint();
  $('#grab').addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSnap(snap === 'mid' ? 'full' : 'mid'); } });

  /* ---------- landing for strangers ---------- */
  /* the project line and the mark sit behind an info button on the landing */
  $('#lInfo').onclick = () => openSheet(`<h2>${esc(uiT('info'))}</h2><p class="muted">${esc(t('by'))}</p><div class="by big"><img src="lib/brand/logo/mark.svg" width="24" height="24" alt=""><span>severin.io</span></div><div class="acts2"><button class="btn line" id="lix">${t('close')}</button></div>`);
  /* ==================== r7 SIGN-IN (owner F): personal, by e-mail ====================
     1. first name + e-mail -> 'Code schicken'. 2. the mail holds a 6-digit code and a link; either signs in.
     Signed in for 365 days (the server's session cookie). Coming back after that: 'Willkommen zurück, Anna' and one
     button 'Neuen Link schicken'. api/auth/start, api/auth/verify; the mailed link comes back as ?signin= (whoAmI). */
  const EM = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
  const maskMail = m => { const [u, d] = m.split('@'); return (u.length <= 2 ? u[0] + '…' : u.slice(0, 2) + '…') + '@' + d; };
  let authStep = 'start', authTo = null, resendT = 0, authBusy = false;
  const authMsg = txt => { const m = $('#amsg'); if (!m) return; m.classList.add('bad'); m.innerHTML = I('circle-alert', 16, 2) + `<span>${esc(txt)}</span>`; };
  const authErr = e => e.status === 429 ? uiT('tooMany') : e.status === 0 ? uiT('offline') : uiT('sendFail');
  /* ask the server for a code; true when the mail is on its way */
  async function sendCode(name, email, btn, msg) {
    if (authBusy) return false; authBusy = true; if (btn) btn.disabled = true;
    try { await Api.start(name, email, S.lang); return true; }
    catch (e) { if (e.status === 400) msg(uiT('mailBad'), true, '#amail'); else msg(authErr(e), true); return false; }
    finally { authBusy = false; if (btn) btn.disabled = false; }
  }
  /* after a sign-in: load what a reader may see and open it */
  async function afterSignIn() { authStep = 'start'; stopReplay(); await loadData(); applyAccess(); }
  function authRender(dir) {
    const box = $('#auth'); if (!box) return; const k = S.known;
    let h = '';
    if (authStep === 'code') h = `<form id="af2" class="af" novalidate>
        <p class="alead">Wir haben einen Code an <b>${esc(maskMail(authTo.email))}</b> geschickt. Du kannst auch einfach auf den Link in der Mail tippen.</p>
        <label for="acode">Code aus der Mail</label>
        <div class="arow"><input id="acode" class="acode" inputmode="numeric" autocomplete="one-time-code" maxlength="6" pattern="[0-9]*" placeholder="123456"><button class="btn dark" type="submit">Anmelden</button></div>
        <div class="amsg" id="amsg" role="status"></div>
        <div class="alinks"><button type="button" class="tlink" id="aresend">Code nochmals schicken</button><button type="button" class="tlink" id="aback">Andere Adresse</button></div>
      </form>`;
    else if (authStep === 'back' && k) h = `<form id="af3" class="af" novalidate>
        <p class="alead">Willkommen zurück, <b>${esc(k.name)}</b>. Deine Anmeldung ist abgelaufen. Wir schicken dir einen neuen Link an ${esc(maskMail(k.email))}.</p>
        <div class="amsg" id="amsg" role="status"></div>
        <button class="btn dark full" type="submit">Neuen Link schicken</button>
        <div class="alinks"><button type="button" class="tlink" id="anot">Nicht ${esc(k.name)}?</button></div>
      </form>`;
    else h = `<form id="af1" class="af" novalidate>
        <label for="aname">Vorname</label><input id="aname" required type="text" autocomplete="given-name" maxlength="30" placeholder="z. B. Grosi" value="${esc(authTo ? authTo.name : '')}">
        <label for="amail">E-Mail</label><input id="amail" required type="email" inputmode="email" autocomplete="email" autocapitalize="none" spellcheck="false" placeholder="name@beispiel.ch" value="${esc(authTo ? authTo.email : '')}">
        <div class="amsg" id="amsg" role="status"></div>
        <button class="btn dark full" type="submit">Code schicken</button>
        <p class="afine">Du bekommst einen Code per Mail und bleibst danach ein Jahr angemeldet.</p>
      </form>`;
    const old = box.firstElementChild, ln = $('.ln'), h0 = ln.offsetHeight;
    box.innerHTML = h; const h1 = ln.offsetHeight;
    if (dir && !reduced()) { ln.animate([{ height: h0 + 'px' }, { height: h1 + 'px' }], { duration: 220, easing: EASE }); fade(box.firstElementChild, [{ opacity: 0, transform: `translateX(${dir * 16}px)` }, { opacity: 1, transform: 'none' }], 220); }
    void old;
    const msg = (txt, bad = true, field) => { const m = $('#amsg'); $$('#auth input').forEach(i => { i.removeAttribute('aria-invalid'); i.removeAttribute('aria-describedby'); }); if (txt && bad && field) { const f = $(field); f.setAttribute('aria-invalid', 'true'); f.setAttribute('aria-describedby', 'amsg'); } m.classList.toggle('bad', bad); m.innerHTML = txt ? (bad ? I('circle-alert', 16, 2) : I('check', 16, 2)) + `<span>${esc(txt)}</span>` : ''; };
    if (authStep === 'start') {
      $('#af1').onsubmit = async e => { e.preventDefault(); const n = plain($('#aname').value), m = $('#amail').value.trim();
        if (!n) { msg('Bitte gib deinen Vornamen ein.', true, '#aname'); $('#aname').focus(); return; }
        if (!EM.test(m)) { msg(uiT('mailBad'), true, '#amail'); $('#amail').focus(); return; }
        if (!await sendCode(n, m, $('#af1 button[type=submit]'), msg)) return;
        authTo = { name: n, email: m }; authStep = 'code'; authRender(1); setTimeout(() => $('#acode') && $('#acode').focus({ preventScroll: true }), 240); };
      $$('#af1 input').forEach(i => i.addEventListener('input', () => msg('')));
    } else if (authStep === 'code') {
      const ok = async () => {
        const v = $('#acode').value; if (authBusy || v.length !== 6) return; authBusy = true;
        try { signedIn(await Api.verify(authTo.email, v)); }
        catch (e) { authBusy = false; msg(e.status === 401 ? uiT('codeWrong') : authErr(e), true, '#acode'); $('#acode').select(); return; }
        authBusy = false; afterSignIn();
      };
      $('#acode').addEventListener('input', e => { e.target.value = e.target.value.replace(/\D/g, '').slice(0, 6); msg(''); if (e.target.value.length === 6) setTimeout(ok, 150); });
      $('#af2').onsubmit = e => { e.preventDefault(); const v = $('#acode').value; if (v.length !== 6) { msg('Der Code hat 6 Ziffern.', true, '#acode'); $('#acode').focus(); return; } ok(); };
      $('#aback').onclick = () => { authStep = 'start'; authRender(-1); };
      const rs = $('#aresend'); rs.onclick = async () => { if (!await sendCode(authTo.name, authTo.email, null, msg)) return; msg('Neuer Code ist unterwegs.', false); rs.disabled = true; let n = 30; clearInterval(resendT); resendT = setInterval(() => { n--; rs.textContent = n > 0 ? `Nochmals schicken (${n} s)` : 'Code nochmals schicken'; if (n <= 0) { clearInterval(resendT); rs.disabled = false; } }, 1000); };
    } else if (authStep === 'back') {
      $('#af3').onsubmit = async e => { e.preventDefault(); if (!await sendCode(S.known.name, S.known.email, $('#af3 button[type=submit]'), msg)) return; authTo = { ...S.known }; authStep = 'code'; authRender(1); };
      $('#anot').onclick = () => { S.known = null; save(); authTo = null; authStep = 'start'; authRender(-1); };
    }
  }
  function authInit() { authStep = S.known && !S.guest ? 'back' : 'start'; authTo = null; authRender(0); }
  /* a quiet teaser: the country, one soft halo, no exact position */
  function teaser() {
    const e = LIVET && LIVET.entries.filter(x => x.ll).slice(-1)[0];
    clearOverlays(); mapMode = 'trip';
    if (!e) { map.setVisited([], [], 'soft'); map.invalidateSize({ pan: false }); map.setView([25, 10], 1.5, { animate: false }); return; }
    const ll = e.ll;
    /* what strangers see coloured: current trip country only; no fill plus a label */
    const cur = tripCC(LIVET);
    map.setVisited(cur, cur, 'soft');
    /* what marks the travellers: the last 3 days of the real route ending in a dot */
    const at = ll;
    map.invalidateSize({ pan: false });focusLL(at, +4.5, { instant: true });
    haloLayer = L.layerGroup().addTo(map);
    {
      const pts = LIVET.entries.filter(x => x.ll).slice(-4).map(x => x.ll);
      if (pts.length > 1) L.polyline(pts, { color: AC(), weight: 3, opacity: 1, lineCap: 'round', lineJoin: 'round', interactive: false }).addTo(haloLayer);
      L.marker(ll, { interactive: false, icon: L.divIcon({ className: 'tmw', html: '<span class="tm-pulse"></span><span class="tm-dot big"></span>', iconSize: [10, 10], iconAnchor: [5, 5] }) }).addTo(haloLayer);
    }L.marker(ll, { interactive: false, icon: L.divIcon({ className: 'tlabw', html: `<span class="tlab">${esc(LIVET.to < TODAY ? 'Zuletzt in ' + cName(cur[0]) : t('nowIn', cName(cur[0])))}</span>`, iconSize: [0, 0], iconAnchor: [-16, -10] }) }).addTo(haloLayer);
  }
  function startView() {
    const run = INDEX.trips.find(tr => tr.from && tr.from <= TODAY && (tr.to || TODAY) >= TODAY);
    if (run) return run.id;
    if (PLAN) return 'plan';
    return LIVE;
  }
  /* r7.1 (owner B): "our time right now where we are". A calm clock on the map: their local time, the place and how
     far ahead or behind the reader is. Offset from the weather service for the latest position (timezone=auto),
     else a rough estimate from the longitude. Updates every 20 s. Only for signed-in readers. */
  let otOff = null, otPlace = '', otT = 0;
  async function ourTime() {
    const el = $('#ourtime'); if (!el) return;
    const e = LIVET && LIVET.entries.filter(x => x.ll).slice(-1)[0];
    if (!e || stranger() || !started) { el.hidden = true; return; }
    otPlace = town(e);
    if (otOff === null) { otOff = Math.round(e.ll[1] / 15) * 3600; const d = await fetchWx(e.ll); if (d && d.utc_offset_seconds != null) otOff = d.utc_offset_seconds; }
    const now = Date.now(), their = new Date(now + otOff * 1000), hh = their.getUTCHours(), mm = their.getUTCMinutes();
    const mine = -new Date().getTimezoneOffset() * 60, diffH = Math.round((otOff - mine) / 360) / 10;
    const day = hh >= 6 && hh < 20, dtxt = diffH === 0 ? 'gleiche Zeit wie bei dir' : `${Math.abs(diffH).toString().replace('.', ',')} Std. ${diffH > 0 ? 'weiter' : 'zurück'} als bei dir`;
    const wd = their.toLocaleDateString(loc(), { weekday: 'short', timeZone: 'UTC' }).replace('.', '');
    /* r7.2 (owner: "uses too much space"): one small line, e.g. [sun] 16:52 Bangkok +6 h */
    const dShort = diffH === 0 ? '' : `${diffH > 0 ? '+' : '−'}${Math.abs(diffH).toString().replace('.', ',')} h`;
    el.innerHTML = `${I(day ? 'sun' : 'moon', 14, 2)}<b class="ot-t">${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}</b><span class="ot-s">${esc(otPlace)}</span>${dShort ? `<span class="ot-d">${dShort}</span>` : ''}`;
    el.title = `Bei uns: ${wd}, ${dtxt}`;
    el.setAttribute('aria-label', `Bei uns in ${otPlace} ist es ${hh}:${String(mm).padStart(2, '0')}, ${dtxt}`);
    const first = el.hidden; el.hidden = false; if (first && mapMode === 'trip') homePillUpdate(); clearTimeout(otT); otT = setTimeout(ourTime, 20000);
  }
  function shareNote(txt) {
    let el = $('#snote'); if (!el) { el = document.createElement('div'); el.id = 'snote'; el.setAttribute('role', 'status'); document.body.appendChild(el); }
    el.textContent = txt; el.classList.add('show'); clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove('show'), 1800);
  }
  async function applyAccess() {
    const st = stranger(), lan = $('#landing'), was = document.body.classList.contains('stranger');
    ['#panel', '#ctl', '#ourtime'].forEach(q2 => { const el = document.querySelector(q2); if (el) el.inert = st; });
    mapEl.setAttribute('role', 'region'); mapEl.setAttribute('aria-roledescription', 'Karte'); mapEl.setAttribute('aria-label', st ? 'Karte' : `Karte: ${TRIP ? plain(TRIP.title) : ''}`);
    document.body.classList.toggle('stranger', st);
    clearTimeout(lan._t);
    if (st) { lan.classList.remove('leave'); lan.hidden = false; }
    else if (!lan.hidden) { lan.classList.add('leave'); lan._t = setTimeout(() => { lan.hidden = true; lan.classList.remove('leave'); }, reduced() ? 0 : 400); }
    ownerBar();
    if (st) { started = false; stopReplay(); teaser(); authInit(); ourTime(); return; }
    if (!started) {
      started = true; if (haloLayer) { haloLayer.remove(); haloLayer = null; }
      setSnap('mid', { refocus: false });
      renderHead(); renderTab(); buildTicks(); map.invalidateSize();
      const play = justSignedIn; justSignedIn = false;
      /* r7 (owner G): open what matters now: a running trip, else the planned trip, else the newest one */
      const sv = startView();
      if (sv === 'plan') { openPlan(); }
      else if (sv !== LIVE) { openTrip(sv); }
      else {
        await showTrip({ play, fly: was, duration: 0.8 });renderHead();
      }
    } else refreshAll();
    ourTime();
  }

  /* ==================== LOCAL PREVIEW + SYNC: only in mini preview (api/preview answers there and nowhere else) ====================
     The bar shows what a sync would send (api/preview/changes), "Ansehen als" switches the preview server between guest
     and stranger (api/preview/as), the sheet starts the sync (api/preview/sync) and follows its progress. */
  let PVC = null; /* the last answer of api/preview/changes: {plan: {upload, delete, counts, files, bytes}, text} or {error} */
  const sizeTxt = b => { const mb = b / 1048576; return (b < 1048576 ? Math.max(b ? 1 : 0, Math.ceil(b / 1024)) + ' KB' : mb < 10 ? mb.toFixed(1) + ' MB' : Math.round(mb) + ' MB').replace('.', S.lang === 'en' ? '.' : ','); };
  const filesTxt = n => S.lang === 'en' ? `${n} ${n === 1 ? 'file' : 'files'}` : `${n} ${n === 1 ? 'Datei' : 'Dateien'}`;
  const pendingN = () => PVC && PVC.plan ? (PVC.plan.files || 0) + (PVC.plan.delete || []).length : 0;
  async function loadChanges() {
    if (!S.local) return;
    try { PVC = await Api.changes(S.lang); }
    catch (e) { PVC = { error: e.status === 409 ? 'Noch nicht angemeldet: zuerst mini login.' : 'Änderungen konnten nicht gelesen werden.' }; }
    S.synced = !PVC.error && !pendingN(); ownerBar();
  }
  function ownerBar() {
    const on = S.local;document.body.classList.toggle('local', on);$('#owner').hidden = !on;
    if (!on) return;
    const sb = $('#syncBtn'), n = pendingN();
    $('#ownerText').textContent = PVC && PVC.error ? 'Vorschau · ' + PVC.error : S.synced || !PVC ? 'Vorschau · alles synchronisiert' : `Vorschau · ${(PVC.text && PVC.text[0]) || filesTxt(n)}`;
    $('#asSeg [data-as=guest]').textContent = 'Gast';$('#asSeg [data-as=stranger]').textContent = 'Fremd';{
      sb.style.opacity = ''; sb.hidden = false;
      const lab = (S.synced ? I('check', 16, 2) + 'Synchron' : I('upload', 16, 2) + `Hochladen (${n})`);
      sb.innerHTML = lab; sb.setAttribute('aria-label', 'Synchronisieren'); sb.title = 'Synchronisieren';
    }
    $$('#asSeg button').forEach(b => b.classList.toggle('on', b.dataset.as === S.as));
  }
  /* "Ansehen als": the preview server decides what the page gets, so the data is loaded again */
  async function viewAs(as) {
    if (as === S.as) return; S.as = as; save(); ownerBar();
    try { await Api.previewAs(as); } catch (e) { /* keep the local choice */ }
    stopReplay(); await loadData(); started = false; applyAccess();
  }
  $$('#asSeg button').forEach(b => b.onclick = () => viewAs(b.dataset.as));
  let syncPoll = 0, syncAto = 0;
  function toast(txt) {
    let el = $('#toast'); if (!el) { el = document.createElement('div'); el.id = 'toast'; el.setAttribute('role', 'status'); document.body.appendChild(el); }
    el.innerHTML = `${I('check', 16, 2)}<span>${esc(txt)}</span>`; void el.offsetWidth; el.classList.add('open'); clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove('open'), 3000);
  }
  /* the sync sheet in its three states: 'review', 'progress' (pr = the server's progress) and 'done' (res = its report) */
  function syncSet(st, pr = {}, res = null) {
    const sh = $('#sheet'); if (!sh || !sh.classList.contains('sync')) return;
    const sgo = $('#sgo');
    if (st === 'progress') {
      sh.dataset.st = 'progress'; sh.dataset.busy = '1';
      const ft = pr.filesTotal || pendingN() || 1, fd2 = Math.min(pr.filesDone || 0, ft), bt = pr.bytesTotal || 0, bd = Math.min(pr.bytesDone || 0, bt);
      const pp = bt ? Math.round(bd / bt * 100) : Math.round(fd2 / ft * 100);
      { const r = $('#sprow'); r.hidden = false; r.innerHTML = `<div class="pbar"><i style="width:${pp}%"></i></div><div class="ptxt">${fd2} von ${ft}${bt ? ` · ${sizeTxt(bd)} von ${sizeTxt(bt)}` : ''}</div><button class="btn ghost" id="sbg">Im Hintergrund weiter</button>`; $('#sbg').onclick = popLayer; }
      return;
    }
    if (st === 'done') {
      delete sh.dataset.busy; if ($('#sprow')) $('#sprow').hidden = true;
      const ok = res && res.ok !== false && !res.interrupted;
      if (ok) { S.synced = true; save(); $$('.new').forEach(x => x.remove()); }
      sh.dataset.st = 'done';
      const words = res && res.text && res.text.length ? res.text.join(' ') : '';
      sh.innerHTML = ok
        ? `<div class="ok"><span class="okc">${I('check', 24, 2)}</span><h2>Alles hochgeladen</h2><p class="muted">${esc(words)}</p><div class="acts2"><button class="btn dark" id="sfin">Fertig</button></div></div>`
        : `<div class="ok"><h2>Synchronisieren hat nicht geklappt</h2><p class="muted">${esc((res && res.error) || words || 'Bitte im Terminal nachsehen.')}</p><div class="acts2"><button class="btn dark" id="sfin">Schliessen</button></div></div>`;
      if (!reduced()) sh.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 200, easing: 'ease-out' });
      $('#sfin').onclick = popLayer; clearTimeout(syncAto);
      if (ok) syncAto = setTimeout(() => { const s2 = $('#sheet'); if (s2 && s2.classList.contains('open') && $('.ok', s2)) popLayer(); }, 3000);
      loadChanges();
      void sgo;
    }
  }
  /* follow a running sync until it reports */
  function followSync() {
    clearTimeout(syncPoll);
    const tick = async () => {
      let j = null; try { j = await Api.syncState(); } catch (e) { /* try again */ }
      if (j && !j.running && j.result) { syncSet('done', {}, j.result); ownerBar(); return; }
      if (j && j.progress) syncSet('progress', j.progress);
      syncPoll = setTimeout(tick, 400);
    };
    tick();
  }
  /* what the sheet lists: new and changed days with their titles, photos with a few thumbnails, settings, every file */
  function syncList() {
    const p = PVC.plan, c = p.counts || {}, up = p.upload || [], del = p.delete || [];
    const ent = up.filter(f => /^trips\/[^/]+\/entries\/[^/]+\.json$/.test(f.path));
    const pics = up.filter(f => /^trips\/[^/]+\/media\/.+\.(jpe?g|png|webp)$/i.test(f.path));
    const dayRow = f => { const [, tr, id] = f.path.match(/^trips\/([^/]+)\/entries\/(.+)\.json$/); const e = TRIP && TRIP.id === tr && TRIP.entries.find(x => x.id === id); return `<div>${e ? title(e) : esc(id)}<span class="muted"> · ${e ? esc(fd(e.date)) : esc(tr)}${f.new ? '' : ' · geändert'}</span></div>`; };
    const thumb = f => `media/${f.path.replace(/^trips\/([^/]+)\/media\//, '$1/')}?w=640`;
    const filesLi = up.map(f => `<li><span>${esc(f.path)}</span><span>${f.new ? 'neu' : 'geändert'}</span></li>`).join('') + del.map(f => `<li><span>${esc(f.path || f)}</span><span>gelöscht</span></li>`).join('');
    const nDays = (c.daysNew || 0) + (c.daysChanged || 0), nPics = (c.photos || 0) + (c.videos || 0);
    return `<ul class="sum">${nDays ? `<li><b>${c.daysNew ? `${c.daysNew} ${c.daysNew === 1 ? 'neuer Tag' : 'neue Tage'}` : ''}${c.daysNew && c.daysChanged ? ', ' : ''}${c.daysChanged ? `${c.daysChanged} ${c.daysChanged === 1 ? 'Tag geändert' : 'Tage geändert'}` : ''}</b><div class="sl">${ent.slice(0, 6).map(dayRow).join('')}</div></li>` : ''}
        ${nPics ? `<li><b>${nPics} ${nPics === 1 ? 'Foto' : 'Fotos'}</b><div class="thumbs">${pics.slice(0, 4).map(f => `<img src="${esc(thumb(f))}" alt="" width="48" height="48">`).join('')}${nPics > 4 ? `<span class="more">+${nPics - 4}</span>` : ''}</div></li>` : ''}
        ${c.settings ? '<li><b>Einstellungen geändert</b></li>' : ''}${c.guests ? '<li><b>Gästeliste geändert</b></li>' : ''}${del.length ? `<li><b>${del.length} gelöscht</b></li>` : ''}
        <li class="det"><button id="sdet" aria-expanded="false"><span>Details · ${esc(filesTxt(p.files || up.length))}</span>${I('chevron-down', 16)}</button><div class="detp"><div class="deti"><ul class="files mono">${filesLi}</ul></div></div></li></ul>`;
  }
  $('#syncBtn').onclick = async () => {
    clearTimeout(syncPoll); clearTimeout(syncAto);
    await loadChanges();
    if (PV && PV.syncing) { PV.syncing = false; }
    const p = PVC && PVC.plan, empty = !p || !pendingN();
    const list = PVC && PVC.error ? `<p class="muted">${esc(PVC.error)}</p>` : empty ? '<p class="muted">Nichts zu senden, alles ist auf dem Server.</p>' : syncList();
    /* f03: one height in all three states: fixed header and footer, scrolling file list, a reserved 64 px status region */
    openSheet(`<div class="shead"><h2>Synchronisieren</h2><div class="muted">${p ? `${esc(filesTxt(p.files || 0))}, ${esc(sizeTxt(p.bytes || 0))}` : ''}</div></div>
      <div class="sbody">${list}</div>
      <div class="sstat"><div class="prog" hidden><i></i></div><div id="sdone" class="muted" hidden></div></div>
      <div class="acts2 sfoot"><button class="btn dark" id="sgo"${PVC && PVC.error ? ' disabled' : ''}>${empty ? 'Nochmals hochladen' : 'Hochladen'}</button><button class="btn line" id="sx">Schliessen</button><div id="sprow" hidden></div></div>`, () => { clearTimeout(syncPoll); clearTimeout(syncAto); }, 'sync');
    const det = $('#sdet');if (det) det.onclick = () => { const o = det.parentNode.classList.toggle('open'); det.setAttribute('aria-expanded', o); };
    $('#sx').onclick = popLayer; /* a running sync goes on in the background; the bar shows when it is done */
    $('#sgo').onclick = async () => {
      const big = p && (p.delete || []).length > 10;
      if (big && !confirm(`${p.delete.length} Dateien werden auf dem Server gelöscht. Trotzdem synchronisieren?`)) return;
      $('#sgo').disabled = true; syncSet('progress', { filesDone: 0, filesTotal: pendingN() });
      try { await Api.sync(S.lang, big); } catch (e) { if (e.status !== 409) { syncSet('done', {}, { ok: false, error: e.message }); return; } }
      followSync();
    };
    if (PV && PV.syncing) followSync();
  };
  /* after a sync started elsewhere (mini sync in the terminal) the bar catches up when the page gets focus again */
  addEventListener('focus', () => { if (S.local) loadChanges(); });

  function refreshAll() {
    applyStatic(); ownerBar(); if (started) { renderHead(); if (tab === 'days') renderDays(true); else renderTab(); }
    map.invalidateSize();
  }
  let rz = 0;addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(() => { map.invalidateSize({ pan: !stranger() }); if (!stranger()) setSnap(snap, { refocus: false }); }, 100); });/* f05: no re-centring while the landing shows (keyboard, error line) */

  /* ---------- boot ---------- */
  /* who is looking: mini preview (api/preview, only on the laptop), a sign-in link (?signin=), or the session cookie */
  let linkMsg = '';
  async function whoAmI() {
    const pv = await Api.previewState().catch(() => null);
    if (pv && pv.local) { S.local = true; S.as = pv.as === 'stranger' ? 'stranger' : 'guest'; S.synced = !!(pv.lastSync && pv.lastSync.finished && !pv.syncing); PV = pv; }
    const tok = q.get('signin');
    if (tok) {
      history.replaceState(null, '', location.pathname);
      if (!S.local) {
        try { signedIn(await Api.link(tok)); } catch (e) { linkMsg = e.status === 429 ? uiT('tooMany') : uiT('linkOld'); }
      }
    }
    if (!S.guest) {
      try {
        const me = await Api.me();
        if (me.signedIn) S.guest = { name: me.name, email: me.email, until: S.until || 0 };
        else if (me.expired) S.known = { name: me.name, email: me.email };
      } catch (e) { /* offline: show what the browser has */ }
    }
    save();
  }
  /* a successful verify / link answer: {token, name, email, expires} */
  function signedIn(r) {
    S.guest = { name: r.name, email: r.email, until: (r.expires || 0) * 1000 }; S.until = S.guest.until;
    S.known = { name: r.name, email: r.email }; S.hint = true; justSignedIn = true; save();
  }
  /* the trip list, the plan and the trip that opens first; called again after sign-in (more trips become visible) */
  async function loadData() {
    Api.forget();
    INDEX = await Api.index();
    const plan = INDEX.plan ? await Api.plan().catch(() => null) : null; /* the trip list says when there is a plan */
    PLAN = plan ? (Array.isArray(plan) ? plan : plan.stops || null) : null; if (PLAN && !PLAN.length) PLAN = null;
    OPTS = (plan && plan.options) || [];
    const rs = INDEX.trips.filter(tr => tr.route && tr.route.length > 1);
    ROUTES = Object.fromEntries(rs.map(tr => [tr.id, tr.route])); /* {} when the server sends no route lines */
    LIVE = pickLive();
    TRIP = LIVE ? asLive(await Mini.trip(LIVE)) : null; LIVET = TRIP;
    curIdx = TRIP ? TRIP.entries.length - 1 : 0; tab = 'days';
    const now = S.guest || S.local ? await Api.now().catch(() => null) : null; if (now && now.delayHours) DELAY_H = now.delayHours;
    NOWPOS = now && now.enabled && now.lat != null ? [now.lat, now.lon] : null; /* delayed and coarse (api/now) */
  }
  /* the running trip, else the newest one that has started */
  function pickLive() {
    const trips = INDEX.trips.filter(tr => tr.from && tr.from <= TODAY);
    const run = trips.find(tr => (tr.to || TODAY) >= TODAY);
    if (run) return run.id;
    const nw = trips.slice().sort((a, b) => b.from.localeCompare(a.from))[0];
    return nw ? nw.id : (INDEX.trips[0] && INDEX.trips[0].id) || null;
  }
  await whoAmI();
  await loadData();
  loadChanges();
  applyStatic(); ownerBar(); setSnap('mid', { refocus: false });
  /* f02: the preview bar has the height of its content; --bar and the Synchronisieren button follow it */
  { const ob = $('#owner'); const up = () => { if (ob.hidden) { document.body.style.removeProperty('--bar'); return; } document.body.style.setProperty('--bar', ob.offsetHeight + 'px'); map.invalidateSize({ pan: false }); };
    if (window.ResizeObserver) new ResizeObserver(up).observe(ob); }
  addEventListener('resize', placeTabInd);
  if (!stranger() && TRIP) { renderHead(); renderDays(); buildTicks(); }
  else buildTicks();
  await applyAccess();
  dataInit();
  if (linkMsg) authMsg(linkMsg);
})();
