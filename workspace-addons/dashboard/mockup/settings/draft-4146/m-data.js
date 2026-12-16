/* ORCH-4149 layout M (owner pick on ORCH-4146 q2): A's first screen and add-on cards, C's rules table as the page
   "What helpers may do", 3-4 of B's jobs as shortcuts on top. M shows ONLY the settings that exist today: everything
   marked New (N) or terminal-only (C) in data.js is left out here (those come with ORCH-4150).
   Loaded after data.js and before draft.js on m-layout.html; it narrows the shared data for M. */
(() => {
  const D = window.S4146;
  if (!D || document.body.dataset.draft !== 'M') return;
  const today = id => D.S[id] && !/[NC]/.test(D.S[id].f || '');
  for (const id of Object.keys(D.S)) if (!today(id)) delete D.S[id];
  D.A.forEach(a => { a.set = a.set.filter(today); });
  const area = id => D.A.find(a => a.id === id);
  // The places of M: Your helper keeps its limit (Helpers at once); "Finishing and review" lives in the rules page.
  area('helpers').set = ['tool', 'toolown', 'needs', 'prepare', 'atonce'];
  area('helpers').line = 'Which program does the work and what it needs.';
  area('profile').set = ['name', 'desc', 'tags', 'icon', 'suggest', 'folder', 'private'];
  area('profile').name = 'This workspace';
  area('profile').line = 'Name, description, tags, icon and folder.';
  D.A.push({ id: 'rules', name: 'What helpers may do', line: 'What a helper does without asking, and when it asks you first.', kind: 'core', state: '', set: [] });
  D.A = D.A.filter(a => !['freedom', 'review', 'limits', 'safety', 'notify', 'folder'].includes(a.id));
  // A's groups, with only the places that exist today
  D.groupsA = [
    ['Your helper', 'Who does the work and what it gets.', ['skills', 'lessons', 'browse'], ['helpers', 'rules']],
    ['Work on tickets', 'What you and your helpers use every day.', ['focus', 'files', 'automation', 'factory', 'sheets'], ['copies']],
    ['Work with others and share', 'Phones, other workspaces, links, code.', ['relay', 'publish', 'pull-requests'], ['people']],
    ['Keep safe', 'Copies, money, sign-in.', ['sync', 'usage'], ['signin']],
    ['This computer', 'What runs here and how much.', ['monitor', 'insights', 'services', 'personal'], ['problems']],
    ['This workspace', 'Rarely changed.', [], ['profile', 'about']]
  ];
  // "Never here": only what is true in every workspace today
  D.never = [
    'A helper never gives itself more rights. It can only make its rules stricter.',
    'A helper never accepts a draft or design, or picks between drafts.',
    'A helper never adds people or changes sign-in, logins, keys or spending limits. It may propose.',
    'Secrets are never backed up or shared.'
  ];
  // B's jobs as shortcuts: four, each one opens the place where it is set up
  D.jobsM = [
    { id: 'away', title: 'Let helpers work while I’m away', line: 'Finished work is checked and open questions get the suggested answer.', href: '#rules', done: v => v.autorev && v.away },
    { id: 'phone', title: 'Get questions on my phone', line: 'Answer a helper from anywhere; results arrive as a message.', href: '#f/relay', addon: 'relay' },
    { id: 'share', title: 'Share a result by link', line: 'Send someone a file, a report or a small app as a private link.', href: '#f/publish', addon: 'publish' },
    { id: 'backup', title: 'Back up my tickets', line: 'Keep a copy of tickets and their files. Never secrets.', href: '#f/sync', addon: 'sync' }
  ];
  // C's rules, only the choices orch has today. One choice ("What a helper may do") sets the first three together.
  const one = r => { const ch = (r.ch || []).slice(); return ch.length === 1 ? Object.assign(r, { lock: ch[0], p: [r.cur, r.cur, r.cur] }) : r; };
  D.rows = D.rows.filter(r => !['more', 'merge'].includes(r.id)).map(r => {
    r = Object.assign({}, r); delete r.nw;
    if (r.g === 'In this folder') { r.note = 'One choice sets these three together.'; delete r.noteNew; }
    return r.id ? one(r) : r;
  });
  D.inRows = ['maydo', 'finish', 'autorev', 'away', 'revmode', 'relmerge'];
  D.rulesMore = ['allowed', 'revaccept', 'revkinds'];
})();
