/* ORCH-3575 Marketplace drafts A, B, C: one shared set of realistic data.
   Source: marketplace/CONCEPT.md (tiers and reasons of section 1, the add card of section 3, the new places of
   section 4, the workspace's own add-ons of section 6). Nothing here is sent anywhere. */
(() => {
  /* tier: builtin = ships inside orch · orch = official, checked · source = from one of your sources, not checked ·
           own = made in this workspace
     state: on · off (added, turned off) · none (not added) · ready (made here, waits for Turn on)
     adds:  what the person gets, in plain words (commands, page, home, panel, flow, skill)
     perms: what it does outside its own folder (net = internet addresses, keys, programs, reads = folders) */
  const A = [];
  const a = (id, name, tier, state, goal, line, why, x) => A.push(Object.assign({ id, name, tier, state, goal, line, why, adds: {}, perms: {} }, x || {}));

  // Built in
  a('focus', 'Live', 'builtin', 'on', 'steer', 'Watch helpers work, answer their questions, send them a message.',
    'Watching and answering helpers is the main loop of orch.', { adds: { page: 'Live', commands: ['orch focus open'] } });
  a('automation', 'Automation', 'builtin', 'on', 'alone', 'Starts helpers at a set time, on a repeat, or when work arrives.',
    'Waking and repeating tickets is part of how tickets move.', { adds: { page: 'Automation', commands: ['orch wait', 'orch automation repeat'], panel: 'When this ticket starts next' } });
  a('lessons', 'Lessons', 'builtin', 'on', 'know', 'Helpers remember what they learned here. You can edit the list.',
    'Small, and part of how helpers work in a workspace.', { adds: { page: 'Lessons', commands: ['orch lessons add'] } });
  a('monitor', 'Monitor', 'builtin', 'on', 'safe', 'Keeps this computer safe: no new helper starts when it is full.',
    'Keeps the computer safe for every helper.', { adds: { page: 'Monitor', commands: ['orch monitor rule add'], home: 'This computer: processor, memory, disk' } });
  a('usage', 'Usage', 'builtin', 'on', 'steer', 'Your subscriptions and credits, their limits, and which one helpers use.',
    'Every helper start asks it which account to use. It keeps the budget safe.', { adds: { page: 'Usage', commands: ['orch usage list'] } });
  a('skills', 'Skills', 'builtin', 'on', 'steer', 'Everything helpers get here, with a switch for each.',
    'The place where you see and limit what helpers are given.', { adds: { page: 'Skills', commands: ['orch skills list'] } });
  a('relay', 'Phone and other workspaces', 'builtin', 'off', 'reach', 'Answer from your phone and send work between workspaces.',
    'Already inside orch. It stays out of sight until you turn it on.', { adds: { page: 'Inbox', commands: ['orch relay send', 'orch relay inbox'] }, perms: { net: ['Your relay address'] } });
  a('publish', 'Share by link', 'builtin', 'off', 'reach', 'Share files and small apps by private link.',
    'Already inside orch. It stays out of sight until you turn it on.', { adds: { page: 'Shared', commands: ['orch publish'] }, perms: { net: ['Your sharing address'] } });

  // From orch
  a('factory', 'Factory', 'orch', 'none', 'alone', 'Turn an idea into finished work: your helper proposes the run, you press Start.',
    'Big runs from one idea. Not every workspace needs it.', { adds: { page: 'Factory', commands: ['orch factory idea', 'orch factory propose'] } });
  a('pull-requests', 'Pull requests', 'orch', 'on', 'code', 'Pull requests with their checks on each ticket. Merges when they pass.',
    'Only for teams that use GitHub pull requests.', { adds: { page: 'Pull requests', commands: ['orch pull-requests queue add'], panel: 'Checks and merge state of the linked pull request' }, perms: { net: ['github.com'], programs: ['gh', 'git'] } });
  a('personal', 'Personal', 'orch', 'none', 'know', 'Your own notes, mail and calendar for helpers, by your rules.',
    'Private sources. Sensitive, so only when you ask for it.', { adds: { page: 'Personal', commands: ['orch personal today', 'orch personal notes find'] }, perms: { reads: ['The sources you pick (notes, mail, calendar)'] } });
  a('browse', 'Browser', 'orch', 'none', 'know', 'Helpers read allowed web pages in a private browser.',
    'It downloads a browser program, so it is only added when you need web reading.', { adds: { page: 'Browser', commands: ['orch browse open', 'orch browse read'] }, perms: { net: ['Only the sites on your list'], programs: ['A browser program (about 180 MB, downloaded once)'] } });
  a('sync', 'Backup', 'orch', 'on', 'safe', 'Keeps a copy of tickets and files. Never secrets.',
    'It needs a place to copy to. Suggested when you set up a workspace.', { tag: 'Suggested', adds: { commands: ['orch sync status', 'orch sync now'] }, perms: { net: ['The place you copy to'], programs: ['git'] } });
  a('services', 'Services', 'orch', 'none', 'alone', 'Keeps previews and other background jobs running.',
    'For people who run their own programs.', { adds: { page: 'Services', commands: ['orch services add', 'orch services list'], panel: 'Running previews of this ticket' } });
  a('insights', 'Insights', 'orch', 'off', 'steer', 'What your helpers used in the last 30 days.',
    'Read-only counts. Nice to have.', { adds: { page: 'Insights', commands: ['orch insights open'] } });
  a('files', 'Files', 'orch', 'none', 'know', 'Find any file in this workspace by its name or by what is in it.',
    'Not finished yet.', { tag: 'Preview', adds: { page: 'Files', commands: ['orch files search'] } });
  a('context', 'Context', 'orch', 'none', 'know', 'What a helper should read before it starts a ticket.',
    'Not finished yet.', { tag: 'Preview', adds: { page: 'Context' } });

  // From your sources: acme
  a('printer', 'Printer', 'source', 'on', 'office', 'See the office printer and print from a ticket.', '', {
    source: 'acme', version: '1.2', commit: '4f2a9c1', added: 'Added 2 December by Severin',
    adds: {
      commands: ['orch printer status', 'orch printer jobs', 'orch printer levels', 'orch printer print'],
      home: 'Printer state, ink levels and the last 5 printed documents',
      panel: 'What was printed for this ticket, with a Print again button',
      flow: ['Printing', 'Posted'], skill: 'Helpers learn to check the printer and print a file'
    },
    perms: { net: ['printer.local'], programs: ['lpstat', 'ipptool'], reads: ['~/Library/Printers'] }
  });
  a('rooms', 'Room booking', 'source', 'none', 'office', 'See today’s meeting rooms and book one from a ticket.', '', {
    source: 'acme', version: '0.9', commit: '4f2a9c1',
    adds: {
      commands: ['orch rooms today', 'orch rooms free', 'orch rooms book'],
      home: 'Rooms today: free and booked',
      panel: 'The room booked for this ticket',
      skill: 'Helpers learn to find a free room and book it'
    },
    perms: { net: ['rooms.acme.example'], keys: ['rooms-login'] }
  });

  // Made in this workspace
  a('jetkvm', 'JetKVM', 'own', 'on', 'office', 'See and control the test computer in the lab: its screen and its power.', '', {
    ticket: 'ORCH-18', added: 'Made 9 December on ORCH-18',
    adds: {
      commands: ['orch jetkvm status', 'orch jetkvm screenshot', 'orch jetkvm power'],
      home: 'Lab computer: on or off, last screen picture',
      skill: 'Helpers learn to look at the lab computer and restart it'
    },
    perms: { net: ['jetkvm.local'], keys: ['jetkvm'] }
  });

  /* the add-on a helper makes in the "Make your own" flow (shown once the flow reaches Ready) */
  const made = {
    id: 'inkwatch', name: 'Ink watch', tier: 'own', state: 'ready', goal: 'office', ticket: 'ORCH-31',
    line: 'Tells you on Home when a printer colour runs low, and what was printed last.', why: '',
    added: 'Made today on ORCH-31',
    adds: {
      commands: ['orch inkwatch status', 'orch inkwatch levels', 'orch inkwatch jobs'],
      home: 'Printer state, ink levels and the last 5 printed documents',
      skill: 'Helpers learn to check the ink before a big print job'
    },
    perms: { net: ['printer.local'], programs: ['lpstat', 'ipptool'] }
  };

  window.M3575 = {
    addons: A, made,
    tiers: [
      { id: 'builtin', name: 'Built in', short: 'Built in', line: 'Part of orch. They update with orch. You can turn one off, but not remove it.' },
      { id: 'orch', name: 'From orch', short: 'From orch', line: 'Made and checked by orch. Added with one click.' },
      { id: 'source', name: 'From your sources', short: 'Your sources', line: 'From a place you added. orch reads them before they run, but does not check them.' },
      { id: 'own', name: 'Made here', short: 'Made here', line: 'Made in this workspace by a helper. Your team gets them with the workspace.' }
    ],
    goals: [
      { id: 'steer', name: 'See and steer my helpers', words: 'watch live helpers usage budget skills counts insights' },
      { id: 'alone', name: 'Let work run by itself', words: 'schedule repeat automatic night factory background preview' },
      { id: 'code', name: 'Work with code', words: 'github pull request merge checks code' },
      { id: 'know', name: 'Give helpers what I know', words: 'notes mail calendar web pages files remember search read' },
      { id: 'safe', name: 'Keep it safe and backed up', words: 'backup copy safe computer disk memory' },
      { id: 'reach', name: 'Reach my phone and other people', words: 'phone share link send workspace mobile' },
      { id: 'office', name: 'Use things in the office', words: 'printer print ink room meeting device lab computer' }
    ],
    sources: [
      { id: 'orch', title: 'orch', where: 'Official list', checked: true, n: 9 },
      { id: 'acme', title: 'Acme office add-ons', where: 'github.com/acme/orch-addons', checked: false, n: 2, added: 'Added 2 December' }
    ],
    link: {
      examples: ['https://github.com/acme/orch-addons', 'git@git.pilatus.example:office/addons.git'],
      found: { title: 'Acme office add-ons', where: 'github.com/acme/orch-addons', commit: '4f2a9c1', ids: ['printer', 'rooms'] }
    },
    update: {
      id: 'printer', from: '1.2', to: '1.3', commit: '9be07d3', when: 'New since yesterday',
      changes: ['Shows the paper level next to the ink levels.', 'Can order ink when a colour is under 10%. It asks you first.'],
      newPerms: { net: ['supplies.acme.example'] }, newWhy: 'To order ink at the Acme supplies shop.'
    },
    own: {
      example: 'We have a printer skill. Make me an add-on that shows the last documents printed, the printer’s state and its ink levels.',
      ticket: { key: 'ORCH-31', title: 'Make an add-on: Ink watch' },
      steps: ['Read the printer skill', 'Write the commands and the Home card', 'Write a skill so helpers can use it', 'Check it and try every command', 'Put a card here to turn it on']
    },
    /* what Printer shows on Home and on a ticket */
    printer: {
      model: 'HP OfficeJet Pro 9010', state: 'Ready', waiting: '1 document waiting',
      ink: [['Black', 62], ['Cyan', 18], ['Magenta', 44], ['Yellow', 71]],
      jobs: [
        ['flyer-fr-v3.pdf', 'ORCH-21 Translate the flyer', '20 copies', '14:02'],
        ['price-list-december.pdf', 'ORCH-14 Update the price list', '6 pages', '11:40'],
        ['newsletter-proof.pdf', 'ORCH-12 Plan the autumn newsletter', '2 pages', '09:15'],
        ['delivery-note-4471.pdf', 'Anna', '1 page', 'Yesterday'],
        ['shop-poster-a3.pdf', 'ORCH-9 Winter window poster', '3 copies', 'Monday']
      ],
      ticket: { key: 'ORCH-21', title: 'Translate the flyer', step: 'Printing', printed: [['flyer-fr-v3.pdf', '20 copies · 14:02 today'], ['flyer-fr-v2.pdf', '1 copy · proof · yesterday']] }
    },
    icons: {
      focus: '<path d="M8 3H3v5m13-5h5v5M3 16v5h5m8 0h5v-5"/><circle cx="12" cy="12" r="3"/>',
      automation: '<path d="m13 2-8 12h6l-1 8 9-13h-7z"/>',
      lessons: '<path d="M12 6c-2-1.5-5-2-8-2v14c3 0 6 .5 8 2 2-1.5 5-2 8-2V4c-3 0-6 .5-8 2zM12 6v14"/>',
      monitor: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
      usage: '<path d="M4 18a8 8 0 1 1 16 0"/><path d="m12 18 4-6"/>',
      skills: '<path d="M12 3 3 8l9 5 9-5zM3 13l9 5 9-5"/>',
      relay: '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
      publish: '<path d="M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1m2 4a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1"/>',
      factory: '<path d="M3 21V9l6 4V9l6 4V4h6v17z"/>',
      'pull-requests': '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="19" r="2"/><path d="M6 7v10m12 0V9a2 2 0 0 0-2-2h-4"/>',
      personal: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
      browse: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18 14 14 0 0 1 0-18"/>',
      sync: '<path d="M4 7a8 8 0 0 1 14-2l2 2m0 10a8 8 0 0 1-14 2l-2-2M20 3v4h-4M4 21v-4h4"/>',
      services: '<rect x="3" y="4" width="18" height="6" rx="1"/><rect x="3" y="14" width="18" height="6" rx="1"/><path d="M7 7h.01M7 17h.01"/>',
      insights: '<path d="M4 3v17h17M8 16v-4m5 4V7m5 9v-6"/>',
      files: '<path d="M3 6h7l2 2h9v11H3z"/>',
      context: '<path d="M5 3h10l4 4v14H5zM9 9h6m-6 4h6m-6 4h3"/>',
      printer: '<path d="M7 8V3h10v5M7 17H4V9h16v8h-3"/><rect x="7" y="14" width="10" height="7"/>',
      rooms: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4m8-4v4"/>',
      jetkvm: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8m-4-4v4"/>',
      inkwatch: '<path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.500 6-11 6-11z"/>',
      link: '<path d="M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1m2 4a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1"/>',
      make: '<path d="m12 3 2 6 7 3-7 2-2 7-2-7-7-2 7-3z"/>',
      eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
      cmd: '<path d="m5 8 4 4-4 4m7 0h7"/>',
      page: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/>',
      home: '<path d="m3 10 9-7 9 7v10H3z"/>',
      panel: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M14 4v16"/>',
      flow: '<circle cx="5" cy="12" r="2"/><circle cx="19" cy="12" r="2"/><path d="M7 12h10m-3-3 3 3-3 3"/>',
      skill: '<path d="M12 3 3 8l9 5 9-5zM3 13l9 5 9-5"/>',
      net: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18 14 14 0 0 1 0-18"/>',
      keys: '<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9m-4 4 3 3"/>',
      programs: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m7 10 3 3-3 3m6 0h4"/>',
      reads: '<path d="M3 6h7l2 2h9v11H3z"/>',
      shield: '<path d="M12 3 4 6v6c0 5 3.500 8 8 9 4.500-1 8-4 8-9V6z"/>',
      check: '<path d="m5 12 5 5 9-10"/>',
      back: '<path d="M19 12H5m6-6-6 6 6 6"/>',
      search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>'
    }
  };
})();
