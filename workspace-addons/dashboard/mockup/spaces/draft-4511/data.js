/* ORCH-4511 drafts: the mock data of one Space, shared by the three drafts. Nothing is saved or sent.
   "now" is fixed so the ages in the pictures never move. `min` is minutes before now. */
(function (root) {
  'use strict';
  var NOW = new Date(2026, 11, 18, 15, 40).getTime();   // Friday 18 Dec 2026, 15:40

  var tickets = {
    'VIK-14': { key: 'VIK-14', title: 'Jobs für Mama Edit: Plan und erste Job-Liste (Deutsch/Ungarisch)' },
    'VIK-16': { key: 'VIK-16', title: 'Lebenslauf und Motivationsschreiben pro Job fertig machen' },
    'VIK-19': { key: 'VIK-19', title: 'Grössere Job-Liste für Mama: nur normaler Lohn, kompakt' },
    'VIK-21': { key: 'VIK-21', title: 'Bewerbungen abschicken und Antworten im Blick behalten' },
    'VIK-23': { key: 'VIK-23', title: 'Vorstellungsgespräch üben: Fragen und Antworten auf Deutsch' },
    'todo-1': { key: '', todo: true, title: 'Zeugnisse von Mama einscannen' }
  };

  var H = 60, D = 24 * 60;
  function f(name, bytes, ticket, min, pic) { return { name: name, bytes: bytes, ticket: ticket, min: min, pic: pic || '' }; }
  var files = [
    f('jobliste-kompakt-390.png', 184320, 'VIK-19', 20, 'phone'),
    f('jobliste-kompakt-1280.png', 421888, 'VIK-19', 21, 'list'),
    f('jobliste/index.html', 15360, 'VIK-19', 22),
    f('build-liste.py', 12288, 'VIK-19', 25),
    f('gmail-anhaenge-laden.js', 1024, 'VIK-19', 40),
    f('bewerbungen-stand-2026-12-18.md', 2048, 'VIK-21', 50),
    f('jobs-recherche-2026-12-18.json', 11264, 'VIK-19', 1 * H + 5),
    f('profil-edit-2026-12-18.md', 1024, 'VIK-19', 2 * H + 10),
    f('motivationsschreiben-altersheim-rueti.pdf', 89088, 'VIK-16', 3 * H + 5),
    f('antworten-uebersicht.csv', 1024, 'VIK-21', 3 * H + 30),
    f('antwort-spital-uster.png', 225280, 'VIK-21', 1 * D - 2 * H, 'mail'),
    f('motivationsschreiben-migros-wetzikon.pdf', 88064, 'VIK-16', 1 * D + 1 * H),
    f('motivationsschreiben-migros-wetzikon.docx', 23552, 'VIK-16', 1 * D + 1 * H + 4),
    f('motivationsschreiben-spital-uster.pdf', 90112, 'VIK-16', 1 * D + 2 * H),
    f('motivationsschreiben-spital-uster.docx', 24576, 'VIK-16', 1 * D + 2 * H + 6),
    f('lebenslauf-edit-nemeth.pdf', 145408, 'VIK-16', 1 * D + 4 * H),
    f('lebenslauf-edit-nemeth.docx', 38912, 'VIK-16', 1 * D + 4 * H + 3),
    f('fragen-und-antworten-deutsch.md', 4096, 'VIK-23', 3 * D + 1 * H),
    f('fragen-ungarisch-deutsch.pdf', 65536, 'VIK-23', 3 * D + 1 * H + 20),
    f('bewerbungsfoto-edit.png', 1258291, 'VIK-16', 5 * D + 2 * H, 'photo'),
    f('arbeitszeugnis-reinigung-2022.pdf', 985088, 'todo-1', 6 * D),
    f('arbeitszeugnis-hotel-2019.pdf', 1153434, 'todo-1', 6 * D + 5),
    f('jobliste-deutsch-ungarisch.pdf', 98304, 'VIK-14', 7 * D + 3 * H),
    f('jobs-ch-suche-reinigung.png', 364544, 'VIK-14', 8 * D, 'list'),
    f('jobs-erste-liste-2026-12-10.json', 6144, 'VIK-14', 8 * D + 1 * H),
    f('plan-jobsuche-2026-12-10.md', 3072, 'VIK-14', 8 * D + 2 * H)
  ];

  /* A link: one address, shown once. `on` lists every place orch found it: the ticket, where it came from
     (link = a link on the ticket, proof = proof of a finished step, note = written in the ticket's note),
     the step's words for a proof, when (minutes ago) and who (Helper / Severin). */
  function on(ticket, from, min, who, step) { return { ticket: ticket, from: from, min: min, who: who, step: step || '' }; }
  function l(url, title, places, state) { return { url: url, title: title || '', on: places, state: state || '' }; }
  var links = [
    l('https://publish.severin.io/p/k7Qm2xVd9a/jobliste-kompakt', 'Job-Liste für Mama (kompakt)',
      [on('VIK-19', 'proof', 18, 'Helper', 'Die Liste als Seite teilen'), on('VIK-21', 'note', 55, 'Severin')]),
    l('https://github.com/severinlindenmann/jobliste-mama/pull/3', 'Job-Liste: nur Jobs mit normalem Lohn zeigen',
      [on('VIK-19', 'link', 30, 'Helper')], 'merged'),
    l('https://www.jobs.ch/de/stellenangebote/detail/8f3a21c4-raumpflegerin-teilzeit-wetzikon/', 'Raumpflegerin Teilzeit 50–70 %, Wetzikon',
      [on('VIK-19', 'link', 1 * H + 10, 'Helper')]),
    l('https://ch.indeed.com/viewjob?jk=4be19d07c2a5f6e1', 'Mitarbeiterin Wäscherei 60 %, Hinwil',
      [on('VIK-19', 'link', 1 * H + 12, 'Helper')]),
    l('https://www.jobup.ch/de/jobs/detail/2c71e0b9-betriebsmitarbeiterin-produktion-uster/', '',
      [on('VIK-19', 'link', 1 * H + 15, 'Helper')]),
    l('https://www.jobs.ch/de/stellenangebote/detail/b20d7e55-mitarbeiterin-reinigung-schulhaus-uster/', 'Mitarbeiterin Reinigung Schulhaus, Stadt Uster',
      [on('VIK-19', 'link', 1 * H + 20, 'Helper')]),
    l('https://www.lohnrechner.bfs.admin.ch/', 'Salarium: Lohnrechner des Bundes',
      [on('VIK-19', 'note', 2 * H + 30, 'Severin')]),
    l('https://docs.google.com/spreadsheets/d/1Bw9xT4kLmQ7/edit', 'Bewerbungen Übersicht',
      [on('VIK-21', 'link', 3 * H + 20, 'Severin')]),
    l('https://www.spitaluster.ch/jobs-karriere/offene-stellen', 'Offene Stellen, Spital Uster',
      [on('VIK-21', 'note', 3 * H + 40, 'Severin')]),
    l('https://www.jobs.ch/de/stellenangebote/detail/5d1c9a70-mitarbeiterin-hauswirtschaft-alterszentrum-rueti/', 'Mitarbeiterin Hauswirtschaft 80 %, Alterszentrum Rüti',
      [on('VIK-16', 'link', 4 * H, 'Helper'), on('VIK-14', 'link', 8 * D + 1 * H, 'Helper')]),
    l('https://docs.google.com/document/d/1Kp3vZr8NnYc2/edit', 'Motivationsschreiben Vorlage',
      [on('VIK-16', 'link', 1 * D + 1 * H, 'Helper')]),
    l('https://ch.indeed.com/viewjob?jk=91c0e7aa35d2b4f8', 'Küchenhilfe 50 %, Migros Restaurant Wetzikon',
      [on('VIK-16', 'note', 1 * D + 1 * H + 30, 'Severin')]),
    l('https://www.jobs.ch/de/stellenangebote/detail/e94b6f12-reinigungsmitarbeiterin-spital-uster/', 'Reinigungsmitarbeiterin 60–80 %, Spital Uster',
      [on('VIK-16', 'note', 1 * D + 2 * H, 'Severin'), on('VIK-14', 'link', 8 * D + 1 * H, 'Helper')]),
    l('https://docs.google.com/document/d/1Hs6qWc0PpLd9/edit', 'Lebenslauf Edit Nemeth (Entwurf)',
      [on('VIK-16', 'link', 1 * D + 4 * H, 'Helper')]),
    l('https://www.youtube.com/watch?v=Zk4n8sQw1uE', 'Vorstellungsgespräch auf Deutsch üben (A2 bis B1)',
      [on('VIK-23', 'note', 3 * D + 30, 'Severin')]),
    l('https://www.arbeit.swiss/secoalv/de/home/menue/stellensuchende/bewerbung.html', 'Bewerbung: Tipps für Stellensuchende',
      [on('VIK-23', 'link', 3 * D + 1 * H, 'Helper')]),
    l('https://www.jobup.ch/de/jobs/detail/77a0c3d8-mitarbeiterin-cafeteria-rapperswil/', 'Mitarbeiterin Cafeteria 40 %, Rapperswil',
      [on('VIK-14', 'link', 7 * D + 2 * H, 'Helper')]),
    l('https://publish.severin.io/p/Tn4c8LwB2e/erste-jobliste', 'Erste Job-Liste (Deutsch/Ungarisch)',
      [on('VIK-14', 'proof', 7 * D + 3 * H, 'Helper', 'Die erste Liste für Mama teilen')]),
    l('https://www.jobup.ch/de/jobs/detail/0be5d914-zimmermaedchen-hotel-rapperswil/', 'Zimmermädchen, Hotel am See Rapperswil',
      [on('VIK-14', 'link', 8 * D + 1 * H, 'Helper')]),
    l('https://ch.indeed.com/viewjob?jk=c3f7a1d20e96b85a', '',
      [on('VIK-14', 'link', 8 * D + 1 * H + 2, 'Helper')]),
    l('https://migros-gruppe.jobs/de/unsere-jobs/gastronomie', 'Jobs in der Gastronomie, Migros-Gruppe',
      [on('VIK-14', 'note', 8 * D + 2 * H, 'Severin')])
  ];

  root.D4511 = { now: NOW, tickets: tickets, files: files, links: links };
})(typeof window !== 'undefined' ? window : globalThis);
