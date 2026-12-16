/* ORCH-3975 drafts A, B, C: the made-up data every draft shows (sessions, chat lines, terminal output).
   Nothing here is read from orch and nothing is sent. Terminal lines are [look, text]: '' plain, dim, ok, warn,
   you (what the person typed), tool (a step the helper ran). */
window.D3975 = {
  drafts: [['A', 'a-menu.html', 'One New menu'], ['B', 'b-askbox.html', 'Ask box first'], ['C', 'c-tabs.html', 'Tabs']],

  /* what a helper runs on: the word "helper" comes first, these names sit one level lower (ORCH-3743) */
  tools: [
    {name: 'Claude', cost: 'Uses your Claude plan', models: [['Sonnet', 'usual'], ['Opus', 'stronger, uses more'], ['Haiku', 'faster, uses less']]},
    {name: 'Codex', off: 'Not signed in'},
  ],
  usual: {tool: 'Claude', model: 'Sonnet'},

  kinds: {
    chat: {title: 'Chat with a helper', what: 'Ask anything, no ticket', icon: 'chat'},
    empty: {title: 'Helper with no task', what: 'No ticket and no task yet', icon: 'user'},
    terminal: {title: 'Terminal', what: 'An empty terminal in this workspace', cost: 'No cost', icon: 'terminal'},
    manager: {title: 'Manager', what: 'Looks after all helpers', cost: 'Uses your Claude plan while it runs', icon: 'users'},
  },

  /* ticket helpers that already run: kept short, the drafts are about the start and the chat */
  tickets: [
    {key: 'ORCH-96', title: 'Planning map stage 3: picks boards as options, answers both ways', short: 'Planning map stage 3', s: 'needs-you', word: 'Needs you',
      now: 'Waits for your answer.', model: 'Opus', open: 'open 4 h 50 min', steps: [4, 9],
      chat: [
        ['h', '14:21', 'Stage 3 is built: the map shows each board as an option and takes the answer from the map or from the list.'],
        ['h', '14:38', 'One thing I cannot decide for you: when a board is picked on the map, should the list jump to it, or stay where it is?'],
      ],
      term: [
        ['dim', '✻ Claude Code · Opus · ~/work/demo'], ['', ''],
        ['tool', '⏺ Bash(cd travel-budget && python3 -m unittest tests.test_map)'],
        ['dim', '  ⎿  Ran 14 tests in 0.412s'], ['ok', '     OK'], ['', ''],
        ['tool', '⏺ Update(planning/map.js)'],
        ['dim', '  ⎿  Updated planning/map.js with 12 additions and 3 removals'], ['', ''],
        ['', '⏺ Stage 3 is built. One question is open: should the list'],
        ['', '  jump to the picked board, or stay where it is?'], ['', ''],
        ['warn', '◆ Waiting for your answer'],
      ]},
    {key: 'ORCH-135', title: 'proton-mcp: one mail server between helpers and Proton Mail', short: 'proton-mcp mail server', s: 'working', word: 'Working',
      now: 'Reads the example settings.', model: 'Opus', open: 'open 38 min', steps: [11, 18],
      chat: [
        ['h', '15:02', 'I am reading the example settings before I write the start-up file.'],
        ['h', '15:31', 'Step 11 of 18 done: the server starts and answers a test mail.'],
      ],
      term: [
        ['dim', '✻ Claude Code · Opus · ~/work/demo'], ['', ''],
        ['tool', '⏺ Read(proton-mcp/deploy/config.example.toml)'],
        ['dim', '  ⎿  Read 86 lines'], ['', ''],
        ['tool', '⏺ Bash(uv run pytest -q tests/test_bridge.py)'],
        ['dim', '  ⎿  ......................                      [100%]'], ['ok', '     22 passed in 3.41s'], ['', ''],
        ['', '✢ Writing the start-up file… (42s · esc to interrupt)'],
      ]},
    {key: 'ORCH-136', title: 'Agent mail: handle new mail in the helper label', short: 'Agent mail', s: 'working', word: 'Working',
      now: 'Waits for the next new mail.', model: 'Sonnet', open: 'open 5 h 11 min', steps: [1, 1],
      chat: [['h', '10:36', 'Nothing new since 10:36. I look again when the next mail arrives.']],
      term: [
        ['dim', '✻ Claude Code · Sonnet · ~/work/demo'], ['', ''],
        ['', '⏺ ORCH-136 is waiting for the next new-mail call.'],
        ['dim', '✻ Brewed for 42s · done 10:36'],
      ]},
  ],

  /* a plain terminal: the shell prompt, what Terminal 1 already shows, and what a few commands print */
  shell: {
    prompt: 'severin@demo demo %',
    start: [
      ['dim', 'Last login: Wed Dec 16 15:41:07 on ttys004'],
      ['you', 'severin@demo demo % git status'],
      ['', 'On branch main'], ['', 'Your branch is up to date with \'origin/main\'.'], ['', ''],
      ['', 'nothing to commit, working tree clean'],
    ],
    fresh: [['dim', 'Last login: Wed Dec 16 15:47:22 on ttys005']],
    commands: {
      'ls': [['', 'README.md      newsletter     prices.csv'], ['', 'planning       proton-mcp     travel-budget']],
      'git status': [['', 'On branch main'], ['', 'Your branch is up to date with \'origin/main\'.'], ['', ''], ['', 'nothing to commit, working tree clean']],
      'git log --oneline -3': [['', 'a41c9e2 Planning map: stage 2, answers from the list'], ['', '7d03b15 Price page: yearly and monthly side by side'], ['', '19fe6a0 Newsletter: December draft']],
      'orch ticket list': [['', 'ORCH-96   Needs you   Planning map stage 3'], ['', 'ORCH-135  Working     proton-mcp mail server'], ['', 'ORCH-136  Working     Agent mail'], ['dim', '3 open tickets']],
      'pwd': [['', '/Users/severin/work/demo']],
      'date': [['', 'Wed Dec 16 15:47:31 CET 2026']],
    },
    tries: ['git status', 'ls', 'orch ticket list'],
  },

  /* a helper without a ticket: what it says first, what the box offers, and its answers (name = what the chat is called after that first question) (the first that fits, else
     the next of "other" in turn). term = what the same answer looks like in the helper's terminal. */
  chat: {
    tries: ['Which tickets are waiting for me?', 'What did the helpers finish today?', 'Draft a reply to the school offer'],
    firstEmpty: 'This helper has no task yet. Tell it what to do.',
    thanks: {text: 'Thank you. I go on with that and tell you when the next step is done.', term: [['dim', '  ⎿  Got your answer']]},
    firstManager: 'I look after all helpers. Right now 1 needs you and 2 are working. Tell me what should come first.',
    answers: [
      {when: /wait|need|open/i, name: 'Waiting tickets',
        text: 'One ticket waits for you.\n\nORCH-96 Planning map stage 3 asks: when a board is picked on the map, should the list jump to it, or stay where it is?\n\nTwo more are working and need nothing: ORCH-135 and ORCH-136.',
        term: [['tool', '⏺ Bash(orch ticket list)'], ['dim', '  ⎿  ORCH-96   Needs you   Planning map stage 3'], ['dim', '     ORCH-135  Working     proton-mcp mail server'], ['dim', '     ORCH-136  Working     Agent mail']]},
      {when: /finish|today|done|yesterday/i, name: 'Finished today',
        text: 'Today the helpers finished 3 tasks.\n\nORCH-96: stage 3 of the planning map is built and its 14 tests pass.\nORCH-135: the mail server starts and answers a test mail.\nORCH-136: all new mail up to 10:36 is handled.',
        term: [['tool', '⏺ Bash(orch ticket list --json)'], ['dim', '  ⎿  3 tickets, 3 tasks done today']]},
      {when: /draft|reply|write|mail|offer/i, name: 'Reply to the school',
        text: 'Here is a first draft.\n\n"Thank you for your offer. The yearly price works for us. Could you add the discount for classes of more than 20 to the offer, so we can confirm this week?"\n\nShall I make it shorter, or put it in a ticket so it is kept?',
        term: [['tool', '⏺ Read(newsletter/offer-school.md)'], ['dim', '  ⎿  Read 31 lines']]},
    ],
    other: [
      {text: 'I can do that. I read the files in this workspace first and come back with a short plan before I change anything.',
        term: [['tool', '⏺ Search(pattern: "**/*.md")'], ['dim', '  ⎿  Found 12 files']]},
      {text: 'Here is the plan in three steps: read what is there, change the smallest part that answers you, then show you the result.\n\nSay "go" and I start, or make it a ticket so it is tracked.',
        term: [['tool', '⏺ Read(README.md)'], ['dim', '  ⎿  Read 48 lines']]},
    ],
  },
};
