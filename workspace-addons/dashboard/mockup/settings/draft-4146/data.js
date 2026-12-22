/* ORCH-4146 Settings drafts A, B, C: one shared set of realistic data.
   Source: settings-inventory-2026-12-14.md (every setting today, where it lives, helper vs person, gaps)
   and the add-on manifests (orch-addon.toml) for names and one-liners. Nothing here is sent anywhere. */
(() => {
  /* ---------- where each setting lives TODAY ---------- */
  const today = {
    g1: 'General › Workspace profile',
    g2: 'General › Private card',
    g3: 'General › Workspace › Folder',
    g4: 'General › Everyday settings (shortcuts)',
    g5: 'General › Sharing and finished work › Let helpers finish tickets',
    g6: 'General › Sharing and finished work › Auto Reviewer',
    g7: 'General › Sharing and finished work › Accept small finished work for me (shows with Pull requests on)',
    g9: 'General › Sharing and finished work › Tell teammates about orch',
    g10: 'General › Working copies',
    g11: 'General › Report a problem',
    si: 'Sign-in',
    pe: 'People',
    h1: 'Helper › Helper tool',
    h2: 'Helper › What helpers need',
    h3: 'Helper › What a helper may do',
    h4: 'Helper › Allowed without asking',
    h5: 'Helper › New tickets › Prepare tickets when I save',
    h6: 'Helper › Limits › Helpers at once',
    re: 'Relay (phone)',
    ad: 'Add-ons › list, and one page per add-on (on/off, Remove)',
    ab: 'About & updates',
    cli: 'Terminal or file only (no place on the page today)',
    ap: 'On the add-on’s own page',
    nw: 'Nowhere (missing today)'
  };

  /* ---------- every setting ----------
     c: sw switch · pick choices · num number choice · text value + Edit · act button · link opens another page · list · info
     who (only where the inventory says so; '' = it does not say): you = only you · lower = a helper may only make it stricter
          or turn it off · helper = helpers may change it · propose = a helper may only propose, you apply
     f: N = new (does not exist today) · C = terminal or file only today · P = on the add-on's own page today
     pre: may be chosen before the add-on is turned on */
  const S = {};
  const s = (id, t, n, d, c, v, who, x) => { S[id] = Object.assign({ id, t, n, d, c, v, who }, x || {}); };

  // Workspace profile and folder
  s('name', 'g1', 'Name', '', 'text', 'Pilatus', 'helper');
  s('desc', 'g1', 'Description', 'One line about what this workspace is for.', 'text', 'Not set', 'helper');
  s('tags', 'g1', 'Tags', 'Two to four short words about this workspace.', 'text', 'None', 'helper');
  s('icon', 'g1', 'Icon and colour', 'Nobody has picked an icon yet. A helper can pick one for you.', 'text', 'First letter · Automatic colour', 'helper', { btn: 'Change' });
  s('suggest', 'g1', 'Suggest', 'Fills in name, description, tags and icon from what this workspace is about. Nothing is saved until you press Save.', 'act', 'Suggest', 'helper');
  s('sharedname', 'g1', 'Shared pages show name and icon', 'People who open a page you shared see “Pilatus” and its icon at the top.', 'sw', true, 'you');
  s('code', 'cli', 'Ticket key', 'The letters in front of every ticket number, like PIL-12.', 'text', 'PIL', '', { f: 'C', key: 'workspace.code' });
  s('private', 'g2', 'Private workspace', 'Move this workspace to private, or allow it on this computer. Shows only when it is needed.', 'act', 'Move to private', '', { v2: 'Not needed here' });
  s('folder', 'g3', 'Folder', '/Users/severin/work/Pilatus', 'act', 'Copy path', '', { v2: 'Pilatus' });
  s('share', 'g9', 'Tell teammates about orch', 'Adds a short note to your project’s guide file so your teammates’ helpers know orch is used here.', 'sw', false, '', { key: 'orch share' });

  // Sign-in
  s('si_link', 'si', 'Open on another device', 'Make a one-time sign-in link for your other computer or phone.', 'act', 'Create sign-in link', 'you');
  s('si_stay', 'si', 'Stay signed in', 'Sign-in lasts 30 days and renews on use. After 180 days each device signs in once more.', 'info', '', 'you');
  s('si_dev', 'si', 'Signed-in devices', 'Chrome on Mac · This device · signed in with a sign-in link · in use now · until Jan 13, 2027.', 'act', 'Sign out everywhere', 'you', { v2: '1 device' });
  s('si_pw', 'si', 'Passwords, recovery codes and authenticator', 'Shows once a person signs in with a password.', 'act', 'Manage', 'you', { v2: 'Not used' });

  // People
  s('pe_on', 'pe', 'People', 'Only you work here. Turn on People to add the people who work with you and choose what each one may do. You stay the owner.', 'sw', false, 'you');
  s('pe_add', 'pe', 'Add a person', 'Rights: Write (change tickets), Decide (answer questions and reviews), Start (start helpers).', 'act', 'Add person', 'you', { v2: 'Only you so far' });
  s('pe_dev', 'pe', 'Their phones and browsers', 'See and remove the devices of each person; messages not accepted; people removed.', 'info', 'None', 'you');
  s('pe_term', 'pe', 'Plain terminal', 'People with the Start right may type into a helper’s session.', 'sw', false, 'you');

  // Helpers
  s('tool', 'h1', 'Helper tool', 'Pick the helper tool to use. It is saved right away. All four were found on this computer.', 'pick', 'Claude', '', { o: ['Claude', 'Codex', 'Copilot', 'Your own helper'], btn: 'Test' });
  s('toolown', 'h1', 'Add your own helper', 'Any program that can be started from a command.', 'act', '+ Add your own helper', '');
  s('needs', 'h2', 'What helpers need', 'Claude login: not signed in yet · Codex login: works. Checked just now.', 'act', 'Sign in', 'you', { v2: '2 logins, 1 needs you' });
  s('atonce', 'h6', 'Helpers at once', 'Any number of helpers can work at the same time. Pick a number if your computer gets slow with many helpers.', 'num', 'No limit', '', { o: ['No limit', '2', '3', '4', '5', '6', '7', '8', '9', '10'] });
  s('prepare', 'h5', 'Prepare tickets when I save', 'When you save a ticket without starting it, a helper writes the title, description, done-when, estimate and first steps. It does no work until you press Start. At most 30 tickets a day. Each one costs about $0.50.', 'sw', true, 'lower', { key: 'workflow.prepare_on_save' });
  s('model_kind', 'nw', 'Model for each kind of work', 'Small bug: small model · New feature: big model · Design or security: biggest. Today orch guesses from the ticket text and you can only change it ticket by ticket.', 'list', ['Small bug · Sonnet', 'Bug · Sonnet', 'New feature · Opus', 'Draft or design · Fable', 'Reviews · Sonnet'], 'you', { f: 'N', btn: 'Change' });
  s('model_ticket', 'cli', 'Model of one ticket', 'You pick it when you start a ticket in Live. A helper may only move its own ticket up one step, with a reason.', 'link', 'Open Live', 'you', { f: 'C', key: 'orch ticket model' });

  // What a helper may do
  s('maydo', 'h3', 'What a helper may do', 'One choice for changing files, running commands and risky things.', 'pick', 'Asks for risky things', 'lower', { o: ['Asks first', 'Asks for risky things', 'Never asks'], od: ['Before it changes anything. Example: it asks before editing a file.', 'It works on its own and asks only when something is risky. Example: it asks before deleting.', 'It changes things without asking. Example: it deletes a file straight away. Only use this if you trust it.'] });
  s('allowed', 'h4', 'Allowed without asking', 'Runs without asking; it has your account’s rights. For a script, orch checks that file’s content only, not what it calls.', 'list', [], 'you', { btn: 'Edit', empty: 'None yet. After you Run once a script from a helper’s card, its line in the chat offers Allow without asking next time.' });
  s('askwhen', 'nw', 'When helpers ask you', 'The list helpers read before they ask. Today it is a hand-written file with no view.', 'list', ['Anything that costs money', 'Anything people outside can see', 'Deleting what cannot be brought back', 'Real customer data', 'New words or a new look'], 'you', { f: 'N', key: '.orch/ask-when.md', btn: 'Edit' });

  // Finishing and review
  s('finish', 'g5', 'Let helpers finish tickets', 'A helper may mark its own ticket Done. When this is off it asks you to review first.', 'sw', false, 'you', { key: 'workflow.agents_may_finish' });
  s('autorev', 'g6', 'Check finished work', 'When a ticket is finished, a helper checks the work against its Done when and accepts it or sends it back with the reason. Tickets with “I review the result” on wait for you.', 'sw', false, 'lower', { key: 'workflow.auto_reviewer' });
  s('away', 'g6', 'Away for the night', 'Also answers open questions with the suggested answer. Anything about money, wording, sending or sharing with others, deleting, or logins and keys always waits for you.', 'sw', false, 'lower', { key: 'workflow.away' });
  s('revmode', 'g6', 'Nothing closes by itself', 'The Reviewer only proposes: finished work it checked waits under Checked by the Reviewer, and you accept or send it back with one click.', 'sw', false, 'lower', { key: 'workflow.reviewer_mode' });
  s('revaccept', 'g7', 'Accept small finished work for me', 'Merged work where all tests passed and no change to looks, words or rules is marked Done for you. You see it on Review and can send any back.', 'sw', false, 'lower', { key: 'workflow.reviewer', needs: 'pull-requests' });
  s('revkinds', 'g7', 'Which kinds of tickets', 'Drafts, mockups and designs always wait for you.', 'list', ['Bug', 'Small bug'], 'lower', { key: 'workflow.reviewer_kinds', btn: 'Change' });
  s('revanswers', 'cli', 'Reviewer answers routine questions', 'Questions with one clear suggested answer are answered for you.', 'sw', false, 'lower', { f: 'C', key: 'workflow.reviewer_answers' });
  s('revlook', 'cli', 'Second look on bigger work', 'A second helper reads bigger changes before they reach you.', 'sw', true, 'lower', { f: 'C', key: 'workflow.reviewer_look' });
  s('decfirst', 'cli', 'Review cards start with the decision', 'The question and the buttons come first, the details below.', 'sw', true, '', { f: 'C', key: 'workflow.decision_first' });
  s('sort', 'cli', 'Sort incoming items to a ticket', 'A small model guesses which ticket a new message or file belongs to.', 'sw', false, 'you', { f: 'C', key: 'workflow.sort' });
  s('relmerge', 'ad', 'Put new versions live without my click', 'A release where all tests passed goes live by itself with your GitHub login. You get the short highlights afterwards. Off: you decide on the card.', 'sw', false, 'lower', { key: 'workflow.release_merge', needs: 'pull-requests' });

  // Working copies
  s('copies', 'g10', 'Several helpers at once', 'Each helper works in its own copy of your folder, so two helpers never change the same file. Example: one helper writes the newsletter while another fixes the website.', 'sw', true, '', { key: 'workflow.copies' });
  s('copies_when', 'g10', 'When', '', 'pick', 'When helpers work at the same time', '', { o: ['When helpers work at the same time', 'Every time, even for one helper'] });
  s('copies_max', 'g10', 'Most copies at the same time', 'When this many exist, the next helper works in your own folder.', 'num', '3', '', { o: ['1', '2', '3', '4', '5', '8', '10', '20'] });
  s('copies_clean', 'g10', 'Copies on this computer', 'None right now. A copy is removed by itself when its ticket is done.', 'act', 'Clean up now', '');
  s('copies_setup', 'g10', 'Get each working copy ready with', 'Runs once in each new copy, for example to install what the project needs.', 'text', 'Nothing', '');

  // Limits (gathered)
  s('budget', 'nw', 'Budget for this workspace', 'One number for a week of helper work, across every account. Today the limits sit in four places.', 'text', '$120 a week · $41 used', 'propose', { f: 'N' });
  s('prepare_cap', 'cli', 'Tickets prepared per day', 'Stops “Prepare tickets when I save” after this many in one day.', 'num', '30', 'lower', { f: 'C', key: 'workflow.prepare_daily_limit', o: ['10', '20', '30', '50'] });
  s('auto_max', 'cli', 'Helpers orch starts by itself', 'How many helpers may run from a repeat or from arriving work at once.', 'num', '2', '', { f: 'C', key: 'workspace.auto_max', o: ['0', '1', '2', '3', '5'] });
  s('background', 'cli', 'Background tasks', 'How many small background tasks run at once, and they pause when this computer is busy.', 'num', '2', '', { f: 'C', key: 'workspace.background_max', o: ['1', '2', '3', '4'] });
  s('dispatcher', 'cli', 'Start waiting tickets by budget', 'orch starts tickets from the line by itself, paced so the week’s budget lasts.', 'sw', false, 'lower', { f: 'C', key: 'workflow.dispatcher' });
  s('idle', 'cli', 'Close a quiet live session after', 'Minutes without anything happening before a live session closes.', 'num', '30 min', '', { f: 'C', key: 'workspace.live_idle_minutes', o: ['10 min', '30 min', '60 min'] });
  s('gh_caps', 'cli', 'Writes to GitHub per hour', 'Comments, pull requests and merges helpers may make in an hour.', 'num', '60', 'lower', { f: 'C', key: 'github.*_per_hour', o: ['20', '40', '60', '120'], needs: 'pull-requests' });

  // Safety
  s('protected', 'cli', 'Protected machines', 'Computers and servers a helper must never reach.', 'list', ['shop.pilatus.example (live shop)', 'books.pilatus.example (bookkeeping)'], 'you', { f: 'CN', key: 'workspace.protected_machines', btn: 'Edit' });
  s('ios', 'cli', 'iPhone app builds', 'Where iPhone apps are built. “Build server only” keeps this computer free; helpers cannot change it.', 'pick', 'Build server only', 'you', { f: 'CN', key: 'workspace.ios_builds', o: ['Build server only', 'On this computer too'] });

  // Notifications (new)
  s('notif_what', 'nw', 'Tell me about', 'Today every alert goes to a paired phone and you can only mute on the phone.', 'list', ['Questions that wait for me', 'Work ready for review', 'A helper stopped', 'Budget nearly used'], 'you', { f: 'N', btn: 'Change' });
  s('notif_quiet', 'nw', 'Quiet hours', 'No alerts in this time. Questions wait on Home.', 'text', '22:00 to 07:00', 'you', { f: 'N' });
  s('notif_where', 'nw', 'Where', 'This browser, and your phone once the Relay is on.', 'pick', 'This browser', 'you', { f: 'N', o: ['This browser', 'Phone', 'Both'] });

  // Problem reports
  s('diag', 'g11', 'Problem log', 'orch notes steps, errors and timings in the background, so a helper can find out what went wrong. It stays on this computer. On by default. Keeps the last 7 days. Off stops new notes.', 'sw', true, '', { key: 'diag.enabled' });
  s('diag_saved', 'g11', 'Saved reports', 'Deletes the saved problem reports on this computer. Your tickets and files stay.', 'act', 'Delete all', '', { v2: '0 reports' });
  s('diag_tickets', 'cli', 'Problem reports become tickets', 'A new problem report opens a ticket so a helper looks into it.', 'sw', false, '', { f: 'C', key: 'diag.report_tickets' });

  // About and updates
  s('version', 'ab', 'Installed', 'The newest changes, not yet tested as a release.', 'info', 'orch · Test version', 'you');
  s('update', 'ab', 'Newest', 'When a newer version is out, it shows here with what changed and one Update button.', 'info', 'You have the newest version.', 'you');
  s('channel', 'ab', 'Release or test version', 'Switch to release installs the newest release and restarts. Your helpers keep their work.', 'pick', 'Test version', 'you', { o: ['Release', 'Test version'] });
  s('autoupdate', 'ab', 'Update automatically when a new release is out', 'orch installs it by itself at a quiet moment, never while a helper is working, and shows on Home what changed.', 'sw', false, 'you');
  s('restart', 'ab', 'Dashboard', 'Restart it when a page does not load or shows old things. Your helpers keep their work; people on this dashboard are away for a few seconds.', 'act', 'Restart dashboard', 'you', { v2: 'Running since today 19:08' });
  s('tools', 'ab', 'Tools', 'Claude Code: version unknown · Codex: version unknown. Could not check for a newer version right now.', 'act', 'Check now', 'you', { v2: 'Checked just now' });
  s('companion', 'ab', 'orch Companion', 'Records your calls and adds them to Meetings. Mac only for now.', 'act', 'Download for Mac', '', { v2: 'Version 0.1.1' });
  s('styleguide', 'ab', 'Style guide', 'Every button, card and colour orch uses.', 'link', 'Open the style guide', '');

  // Add-on settings
  s('focus_typing', 'ad', 'Let me type into the helper’s screen', 'When on, you can click the helper’s live screen and type into it.', 'sw', true, '');
  s('ins_keep', 'ap', 'Keep counts for', 'How long Insights keeps what helpers used, and how much room it may take.', 'num', '30 days', '', { f: 'P', o: ['7 days', '30 days', '90 days'] });
  s('ins_share', 'ap', 'Share counts with the admin', 'Counts only, or counts with the names of skills and connections.', 'pick', 'Nothing', '', { f: 'P', o: ['Nothing', 'Counts', 'Counts and names'] });
  s('mon_rules', 'ap', 'Rules', 'Example: more than 2 Simulators for 10 minutes: stop the oldest.', 'link', 'Open Monitor', 'you', { f: 'P', v2: '3 rules' });
  s('per_allow', 'ap', 'Notes and ways in helpers may use', 'Which of your notes, and which of your own scripts for calendar, mail and messages.', 'link', 'Open Personal', 'you', { f: 'P', v2: 'Not added yet' });
  s('pr_queue', 'cli', 'Merge queue', 'Which branches, which checks, and how pull requests are grouped. Today you edit a file by hand.', 'list', ['Into: develop', 'Checks: all', 'Group: up to 6'], 'you', { f: 'C', key: '[pull_requests] in config.toml', btn: 'Edit' });
  s('skills_off', 'ap', 'Skills, instructions and logins', 'Turn one off, remove it or bring it back. Every change lands in a history.', 'link', 'Open Skills', 'you', { f: 'P', v2: '14 on · 2 off' });
  s('sync_where', 'ad', 'Where to keep a copy', '', 'pick', 'On this computer only', 'you', { pre: true, o: ['On this computer only', 'Another computer or your own storage'], od: ['Saves earlier versions in the workspace folder every 5 minutes. Nothing is sent to another device.', 'A copy in a private place you own, such as a GitHub repository. You give its address next.'] });
  s('sync_often', 'ad', 'How often', 'For a copy on another computer or your own storage.', 'num', 'Every hour', 'you', { o: ['Every 15 min', 'Every hour', 'Once a day'] });
  s('sync_now', 'ad', 'Back up now', 'Last copy: never.', 'act', 'Back up now', '');
  s('usage_limits', 'ap', 'Limits, period and order of accounts', 'Claude subscription 62 % of the week · API credit $18 of $50.', 'link', 'Open Usage', 'propose', { f: 'P', v2: '2 accounts' });
  s('usage_models', 'ap', 'Which models an account may use', 'Per account, on the Usage page.', 'link', 'Open Usage', 'you', { f: 'P' });
  s('relay_connect', 're', 'Connect to a relay', 'Paste the connect text you got from the relay’s admin. Nothing is sent until you connect.', 'act', 'Connect', 'you', { v2: 'Not connected' });
  s('relay_phones', 're', 'Phones', 'Phones are added and removed on the relay admin page only.', 'link', 'Open the relay admin page', 'you', { v2: 'None' });
  s('relay_ws', 're', 'Workspaces that may write to this one', 'Trust and what each may do are set on the Relay page.', 'link', 'Open Relay', 'you', { v2: 'None' });
  s('phone_q', 'g4', 'Phone questions', 'Questions go to your phone while you are away from this computer. Switches off by itself after 12 hours.', 'sw', false, '', { needs: 'relay' });
  s('phone_mute', 'ap', 'Mute alerts', 'Today only on the phone itself.', 'info', 'On the phone', '', { f: 'P' });
  s('pub_look', 'ad', 'How a shared page looks', 'Colours and the line at the top of a page you share.', 'act', 'Change', 'you', { v2: 'orch look' });
  s('pub_apps', 'ap', 'Small apps you put online', 'Forms, trackers and previews; each one listed with Stop and Delete.', 'link', 'Open Publish', '', { f: 'P', v2: 'None' });

  /* ---------- the 17 add-ons (names and one-liners from their manifests) ----------
     state: on | helpers (on and helpers use it) | off | none (not added)
     In the product pictures Pilatus has ten add-ons: Automation, Browser, Factory, Live, Insights, Lessons, Publish,
     Pull requests, Relay, Backup. Their on/off follows the pictures (Backup and Factory as in the first set, where they are off).
     EXAMPLE states, said once on the overview page: Files, Monitor, Skills and Usage are shown as added and on.
     turnOn: 'you' = only the person turns it on (inventory section 4); everything else a helper may turn on itself.
     can: what the workspace can do while it is on · until: what is missing while it is off or not added
     needs: what it needs before it works · first: the first step after Turn on [button, words] */
  const A = [];
  const a = (id, name, line, kind, state, set, x) => A.push(Object.assign({ id, name, line, kind, state, set }, x || {}));

  a('automation', 'Automation', 'Starts helper runs at a set time, on a repeat, and when the phone or another workspace sends work.', 'addon', 'helpers', [],
    { can: 'Start helpers at a set time or on a repeat', until: 'No helper starts by itself', needs: 'Nothing. Times and repeats are set on each ticket.', first: ['Open Automation', 'On a ticket, choose Repeat or a time to start.'],
      touch: ['Starts helpers without you', 'Uses your accounts while you are away'], note: 'Repeats and times are part of each ticket, so there is nothing to set here.' });
  a('browse', 'Browser', 'Helpers read allowed web pages in a private browser per ticket; it downloads a browser program (.exe on Windows).', 'addon', 'helpers', [],
    { can: 'Let helpers read the web pages you allowed', until: 'Helpers read no web pages', needs: 'Downloads a browser program once (.exe on Windows).', first: ['Open Browser', 'Add the sites your helpers may read.'],
      touch: ['Opens public web pages on your list', 'Downloads a browser program once'], not: ['No sign-in, sending, upload or download.', 'A site that is not on the list stays closed until you add it.'] });
  a('factory', 'Factory', 'Turn an idea into finished work: your helper proposes the run, you press Start.', 'addon', 'off', [],
    { can: 'Turn an idea into a run of tickets', until: 'No runs from an idea', needs: 'Nothing.', first: ['Open Factory', 'Tell your helper an idea. It proposes the run; you press Start.'],
      touch: ['Makes many tickets from one idea', 'Starts several helpers once you press Start'], not: ['A helper never starts a run itself.'] });
  a('files', 'Files', 'Browse every file here, by folder and by ticket; find any file by name or by what is written in it.', 'addon', 'helpers', [],
    { can: 'Find any file by name or by what is written in it', until: 'No file search', needs: 'Nothing.', first: ['Open Files', 'Type a word to find a file.'],
      touch: ['Reads every file in this folder', 'Keeps a search list on this computer'] });
  a('focus', 'Live', 'Every helper session live: watch them work, answer their questions, send them a message.', 'addon', 'on', ['focus_typing', 'idle', 'model_ticket'],
    { can: 'Watch helpers work live and answer them', until: 'No live view of helpers', needs: 'Nothing.', first: ['Open Live', 'Pick a helper to watch.'],
      touch: ['Shows what each helper types and sees', 'Lets you type into a session'] });
  a('insights', 'Insights', 'See what your helpers used in the last 30 days.', 'addon', 'on', ['ins_keep', 'ins_share'],
    { can: 'See what your helpers used in the last 30 days', until: 'No counts of what helpers used', needs: 'Nothing. Counting starts when you turn it on.', first: ['Open Insights', 'Counts show after the next helper run.'],
      touch: ['Counts which skills, connections and keys were used', 'Shares with the admin only what you choose'] });
  a('lessons', 'Lessons', 'Helpers remember what they learned here; you see, edit or delete it in one list.', 'addon', 'helpers', [],
    { can: 'Helpers remember what they learned here', until: 'Helpers start without earlier lessons', needs: 'Nothing.', first: ['Open Lessons', 'Read, edit or delete what helpers noted.'],
      touch: ['Helpers add one-line notes', 'Every new helper reads them'] });
  a('monitor', 'Monitor', 'Watches this computer’s processor, memory and disks and the programs helpers start; rules act inside guard rails.', 'addon', 'helpers', ['mon_rules'],
    { can: 'Watch this computer and stop programs that run away', until: 'Nothing watches this computer', needs: 'Nothing.', first: ['Open Monitor', 'Add a rule, for example “more than 2 Simulators: stop the oldest”.'],
      touch: ['Reads how busy this computer is', 'May stop programs a helper started, by your rules'], not: ['Never stops programs you started yourself.'] });
  a('personal', 'Personal', 'Your notes (and next your meetings, calendar, messages and mail) in one place; helpers use only what you allow.', 'addon', 'none', ['per_allow'],
    { can: 'Let helpers use the notes you allow', until: 'Helpers cannot use your notes', needs: 'Your notes, and your choice of what helpers may read.', first: ['Open Personal', 'Choose which notes helpers may read.'],
      touch: ['Reads the notes you allow', 'Writes notes; mail and chat replies only as drafts'], not: ['Never sends mail or messages.', 'Helpers never change its rules.'] });
  a('pull-requests', 'Pull requests', 'Open pull requests with their checks, live on each ticket; merge when green and the merge queue.', 'addon', 'helpers', ['relmerge', 'pr_queue', 'gh_caps'],
    { can: 'See pull requests and their checks on each ticket', until: 'No pull requests on tickets', needs: 'A GitHub login (Your helper, What helpers need).', first: ['Open Pull requests', 'Link a pull request to a ticket.'],
      touch: ['Reads and writes on GitHub with your GitHub login', 'Merges code when every check is green'] });
  a('services', 'Services', 'Keep this workspace’s background services running and see their state and log.', 'addon', 'none', [],
    { can: 'Keep background services running', until: 'No background services kept running', needs: 'Nothing.', first: ['Open Services', 'Add a service, or ask a helper to.'],
      touch: ['Starts and stops background jobs of this workspace', 'Shares a folder by link when you ask'], not: ['Changes a job orch did not make only after you choose “Manage with orch”.'] });
  a('sheets', 'Sheets', 'Excel files you and the helpers work on together: see every sheet, type into cells, see who changed what.', 'addon', 'none', [],
    { can: 'Work on Excel sheets together with helpers', until: 'No shared Excel sheets', needs: 'Excel files in the sheets folder.', first: ['Open Sheets', 'Put an Excel file in the sheets folder.'],
      touch: ['Reads and changes the Excel files in the sheets folder'], tag: 'Preview' });
  a('skills', 'Skills', 'Everything your helpers get here: skills, instructions, connected services and logins, and what is turned off.', 'addon', 'on', ['skills_off'],
    { can: 'See what your helpers get, and turn any of it off', until: 'No list of what helpers get', needs: 'Nothing.', first: ['Open Skills', 'See what your helpers get; turn off what they should not use.'],
      touch: ['Lists what helpers get', 'Only you turn one off or on'] });
  a('sync', 'Backup', 'Keeps a copy of tickets and files on this computer, another computer or your own storage. Never secrets.', 'addon', 'off', ['sync_where', 'sync_often', 'sync_now'],
    { can: 'Keep a copy of your tickets and their files', until: 'No copy of your tickets is kept', needs: 'A place to keep the copy: this computer, or a private place you own.', first: ['Back up now', 'The first copy is made now; after that by itself.'],
      touch: ['Copies tickets and their files', 'Sends them only where you say'], not: ['Never copies secrets or private files.', 'Choices it asks for (take theirs, send mine) are always yours.'] });
  a('usage', 'Usage', 'Every account the helpers spend on, its limits, its order and a history of every change.', 'addon', 'on', ['usage_limits', 'usage_models'],
    { can: 'See what each account spent, and set its limits', until: 'No limits on what helpers spend', needs: 'The accounts your helpers spend on.', first: ['Open Usage', 'Set a limit for each account.'], turnOn: 'you',
      touch: ['Reads how far each account is used', 'Switches to the next account when one is full'], not: ['Only you turn it on and raise a limit. A helper may only propose a change as one card; you apply it.'] });
  a('relay', 'Relay', 'Messages, answers and tasks between workspaces and phones.', 'addon', 'off', ['relay_connect', 'relay_phones', 'relay_ws', 'phone_q', 'phone_mute'],
    { can: 'Get questions on your phone and messages from other workspaces', until: 'No questions on your phone, no messages from other workspaces', needs: 'A phone, and the connect text from the relay’s admin.', first: ['Open the relay admin page', 'Add your phone there. Phones are never added here.'],
      touch: ['Sends questions and results to your phone', 'Receives messages from workspaces you allowed'], not: ['Phones are added on the relay admin page only, never here.', 'A helper never allows another workspace by itself.'], fixed: true });
  a('publish', 'Publish', 'Shares files and small apps by private link.', 'addon', 'off', ['pub_look', 'sharedname', 'pub_apps'],
    { can: 'Share a file or a small app by private link', until: 'No sharing by link', needs: 'Nothing. People need the link to open what you share.', first: ['Open Publish', 'Choose a file to share, or ask a helper to share one.'],
      touch: ['Puts the files you chose behind a private link', 'People with the link can open them'], not: ['Never shares secrets.', 'Helpers share only what you asked for.'], fixed: true });

  /* ---------- settings groups: not add-ons, never counted as add-ons ---------- */
  a('helpers', 'Your helper', 'Which program does the work, what it needs, and which model it uses.', 'core', '', ['tool', 'toolown', 'needs', 'model_kind', 'prepare']);
  a('freedom', 'What helpers may do', 'What a helper does without asking, and when it asks you first.', 'core', '', ['maydo', 'allowed', 'askwhen']);
  a('review', 'Finishing and review', 'Who marks work Done: you, the Reviewer, or the helper itself.', 'core', '', ['finish', 'autorev', 'away', 'revmode', 'revaccept', 'revkinds', 'revanswers', 'revlook', 'decfirst', 'sort']);
  a('copies', 'Working copies', 'Several helpers at once, each in its own copy of your folder.', 'core', '', ['copies', 'copies_when', 'copies_max', 'copies_clean', 'copies_setup']);
  a('limits', 'Limits', 'Every cap in one place: money, helpers at once, tickets per day.', 'new', '', ['budget', 'atonce', 'prepare_cap', 'auto_max', 'background', 'dispatcher']);
  a('safety', 'Safety rules', 'What no helper may ever touch, whatever else you allow.', 'new', '', ['protected', 'ios']);
  a('notify', 'Notifications', 'What orch tells you about, where, and when it stays quiet.', 'new', '', ['notif_what', 'notif_where', 'notif_quiet']);
  a('problems', 'Report a problem', 'A log that helps a helper find out what went wrong.', 'core', '', ['diag', 'diag_saved', 'diag_tickets']);
  a('profile', 'Workspace profile', 'Name, description, tags, icon.', 'core', '', ['name', 'desc', 'tags', 'icon', 'suggest', 'code']);
  a('folder', 'Folder', 'Where this workspace lives on this computer.', 'core', '', ['folder', 'private']);
  a('signin', 'Sign-in', 'How you open this dashboard from other devices.', 'core', '', ['si_link', 'si_stay', 'si_dev', 'si_pw']);
  a('people', 'People', 'Who works here and what each one may do. Only you can change this.', 'core', '', ['pe_on', 'pe_add', 'pe_dev', 'pe_term', 'share']);
  a('about', 'About & updates', 'Version, updates, tools.', 'core', '', ['version', 'update', 'channel', 'autoupdate', 'restart', 'tools', 'companion', 'styleguide']);

  /* ---------- what this workspace can never do (the "until you turn it on" half is worked out from the add-on states) ---------- */
  const never = [
    'Build iPhone apps on this computer: they are built on the build server only.',
    'A helper never gives itself more rights. It can only make its rules stricter.',
    'A helper never accepts a draft or design, picks between drafts, or merges for you.',
    'A helper never adds people or changes sign-in, logins, keys or spending limits. It may propose.',
    'Helpers never reach the 2 protected machines.',
    'Secrets are never backed up or shared.'
  ];
  const canCore = ['Helpers change files and run commands on their own, and ask for risky things', 'Several helpers at once, each in its own copy'];
  const explain = 'Off: it is added but does nothing until you turn it on. Not added: it is not here yet; Add brings it. Remove takes an add-on away again; your tickets stay.';
  /* left out of the drafts on purpose, named in the review details */
  const leftOut = 'Release keeper and merge unblocker (github.accounts, release_*, unblock*, 18 keys): stay terminal-only, in no draft.';

  /* ---------- Draft A: groups by what a person wants: [name, line, add-ons, settings pages] ---------- */
  const groupsA = [
    ['Your helper', 'Who does the work and what it gets.', ['skills', 'lessons', 'browse'], ['helpers', 'freedom']],
    ['Work on tickets', 'What you and your helpers use every day.', ['focus', 'files', 'automation', 'factory', 'sheets'], ['review', 'copies']],
    ['Work with others and share', 'Phones, other workspaces, links, code.', ['relay', 'publish', 'pull-requests'], ['people', 'notify']],
    ['Keep safe', 'Copies, money, rules.', ['sync', 'usage'], ['limits', 'safety', 'signin']],
    ['This computer', 'What runs here and how much.', ['monitor', 'insights', 'services', 'personal'], ['problems']],
    ['This workspace', 'Rarely changed.', [], ['profile', 'folder', 'about']]
  ];

  /* ---------- Draft B: jobs ----------
     step: [kind, ref, words, target]
     addon = the add-on is turned on · set = a switch gets this value · pick = you choose it right in the step (nothing is changed for you)
     opt = a switch offered in the step, off unless you move it · you = only you can do it (a button) · keep = no change, shown for the picture
     Everything "Set this up" changes is an addon or set step, and each one is listed under What changes. */
  const jobs = [
    { id: 'away', title: 'Let helpers work while I’m away', line: 'Finished work is checked and open questions get the suggested answer.',
      steps: [['addon', 'automation', 'Automation starts helpers at a set time or when work arrives'], ['set', 'autorev', 'A helper checks finished work against its Done when', true], ['set', 'away', 'Open questions get the suggested answer', true], ['set', 'revmode', 'Nothing closes by itself: you still accept with one click', true]],
      notes: ['Anything about money, wording, sending or sharing, deleting, logins and keys still waits for you.', 'Nothing is marked Done without your click.'],
      tune: ['revaccept', 'revkinds', 'revanswers', 'revlook', 'auto_max', 'dispatcher'], also: 'phone' },
    { id: 'phone', title: 'Get questions on my phone', line: 'Answer a helper from anywhere; results arrive as a message.',
      steps: [['addon', 'relay', 'Relay sends messages between this workspace and phones'], ['you', 'relay_connect', 'Connect this workspace with the connect text from the relay’s admin'], ['you', 'relay_phones', 'Add your phone on the relay admin page'], ['set', 'phone_q', 'Questions go to your phone, for 12 hours at a time', true]],
      notes: ['Relay shows in the sidebar.', 'Nothing is sent until you connect and add a phone. Those two steps are yours.'],
      tune: ['relay_ws', 'notif_what', 'notif_where', 'notif_quiet'] },
    { id: 'share', title: 'Share a result by link', line: 'Send someone a file, a report or a small app as a private link.',
      steps: [['addon', 'publish', 'Publish shares files and small apps by private link'], ['opt', 'sharedname', 'Shared pages show “Pilatus” and its icon'], ['you', 'pub_apps', 'First use: open Publish and choose what to share']],
      notes: ['Publish shows in the sidebar.', 'You and your helpers can make a private link for a file you chose. Only people with the link can open it.', 'Secrets are never shared.'],
      tune: ['pub_look'] },
    { id: 'spend', title: 'Keep spending in check', line: 'A limit for each account, a cap on helpers, a cap on prepared tickets.',
      steps: [['addon', 'usage', 'Usage counts every account your helpers spend on'], ['you', 'usage_limits', 'Set a limit for each account on the Usage page'], ['pick', 'atonce', 'How many helpers may work at once'], ['pick', 'prepare_cap', 'How many tickets are prepared a day (about $0.50 each)']],
      notes: ['A helper can make these limits stricter, never looser.'],
      tune: ['prepare', 'budget', 'model_kind', 'usage_models', 'gh_caps'] },
    { id: 'backup', title: 'Back up my tickets', line: 'Keep a copy of tickets and their files. Never secrets.',
      steps: [['pick', 'sync_where', 'Choose where the copy goes'], ['addon', 'sync', 'Backup keeps the copy there']],
      notes: ['Backup shows in the sidebar.', 'Secrets and private files are never copied.'],
      tune: ['sync_often', 'sync_now'] },
    { id: 'team', title: 'Let teammates in', line: 'Give people their own name, their rights and a way to sign in.',
      steps: [['set', 'pe_on', 'People is turned on; you stay the owner', true], ['you', 'pe_add', 'Add each person and choose Write, Decide, Start'], ['you', 'si_link', 'Give them a one-time sign-in link'], ['opt', 'share', 'Tell their helpers that orch is used here']],
      notes: ['Nobody gets in until you add them and give them a link. Those steps are yours.'],
      tune: ['pe_dev', 'pe_term', 'si_stay', 'si_dev', 'si_pw'] },
    { id: 'freedom', title: 'Choose what helpers may do alone', line: 'What a helper does without asking, when it asks, and what is never allowed.',
      steps: [['pick', 'maydo', 'What a helper may do without asking'], ['opt', 'finish', 'Let helpers finish their own tickets'], ['keep', 'protected', '2 protected machines stay out of reach']],
      notes: [],
      tune: ['allowed', 'askwhen', 'ios', 'skills_off'] },
    { id: 'computer', title: 'Keep this computer fast', line: 'How much may run here at once, and what is stopped when it gets busy.',
      steps: [['addon', 'monitor', 'Monitor watches processor, memory and disks'], ['opt', 'copies', 'Each helper works in its own copy of your folder'], ['pick', 'copies_max', 'Most copies at the same time'], ['pick', 'background', 'Background tasks at once']],
      notes: [],
      tune: ['mon_rules', 'copies_when', 'copies_clean', 'copies_setup', 'idle'] },
    { id: 'update', title: 'Keep orch up to date', line: 'The test version of orch is installed. You have the newest version.',
      steps: [['keep', 'update', 'You have the newest version'], ['opt', 'autoupdate', 'Update by itself when a new release is out']],
      notes: [],
      tune: ['version', 'channel', 'restart', 'tools'] }
  ];
  const basicsB = ['profile', 'folder'];

  /* ---------- Draft C: what may a helper do alone ----------
     ch: the answers that exist today · nw: answers that would be new · lock: fixed answer, no choice
     cur: Pilatus today (the real rule) · p: [Careful, Balanced, Hands-off], only used to preview a change */
  const rows = [
    { g: 'In this folder', note: 'Today one choice sets these three together (Asks first, Asks for risky things, Never asks). Setting them one by one would be new.', noteNew: true },
    { id: 'files', n: 'Change files', by: 'maydo', ch: ['ask', 'alone'], p: ['ask', 'alone', 'alone'], cur: 'alone',
      say: { ask: 'A helper asks before it changes a file.', alone: 'Helpers change files in this folder without asking.' } },
    { id: 'cmd', n: 'Run commands', by: 'maydo', ch: ['ask', 'alone'], p: ['ask', 'alone', 'alone'], cur: 'alone',
      say: { ask: 'A helper asks before each command, except the ones you allowed.', alone: 'Helpers run commands without asking.' } },
    { id: 'risky', n: 'Do risky things', sub: 'delete, install, send', by: 'maydo', ch: ['ask', 'alone'], p: ['ask', 'ask', 'alone'], cur: 'ask',
      say: { ask: 'A helper asks before it deletes, installs or sends something.', alone: 'Helpers never ask. Only use this if you trust them.' } },
    { g: 'Outside this folder' },
    { id: 'web', n: 'Read web pages', needs: 'browse', ch: ['ask'], nw: ['alone'], p: ['ask', 'ask', 'alone'], cur: 'ask',
      say: { ask: 'Helpers read the sites on your list; a new site needs your yes.', alone: 'Helpers open any public site.' } },
    { id: 'share', n: 'Share by link', needs: 'publish', ch: ['alone'], nw: ['ask'], p: ['ask', 'ask', 'alone'], cur: 'alone',
      say: { ask: 'A helper asks before each new link.', alone: 'Helpers share what you asked for, without another question.' } },
    { id: 'message', n: 'Message other workspaces or your phone', needs: 'relay', ch: ['alone'], nw: ['ask'], p: ['ask', 'alone', 'alone'], cur: 'alone',
      say: { ask: 'A helper asks before each message to another workspace.', alone: 'Helpers send questions and results to your phone and to workspaces you allowed.' } },
    { g: 'Add-ons, helpers and money' },
    { id: 'features', n: 'Turn on add-ons', ch: ['alone'], nw: ['never', 'ask'], p: ['never', 'ask', 'alone'], cur: 'alone',
      say: { never: 'Only you turn add-ons on.', ask: 'A helper asks before it turns an add-on on.', alone: 'A helper turns on an add-on it needs. Usage stays yours.' } },
    { id: 'more', n: 'Start more helpers', by: 'auto_max', ch: ['never', 'alone'], p: ['never', 'alone', 'alone'], cur: 'alone',
      say: { never: 'Only you start helpers.', alone: 'orch starts up to 2 helpers by itself, from repeats and arriving work.' } },
    { id: 'model', n: 'Move its ticket to a bigger model', ch: ['alone'], nw: ['never', 'ask'], p: ['ask', 'alone', 'alone'], cur: 'alone',
      say: { never: 'Only you pick the model.', ask: 'A helper asks before it moves up.', alone: 'A helper may move its own ticket up one step, with a reason.' } },
    { id: 'spend', n: 'Change limits, accounts or keys', lock: 'ask', p: ['ask', 'ask', 'ask'], cur: 'ask',
      say: { ask: 'A helper may only propose one card; you apply it.' } },
    { g: 'Finished work' },
    { id: 'finish', n: 'Finish its own tickets', by: 'finish', ch: ['ask', 'alone'], p: ['ask', 'ask', 'alone'], cur: 'ask',
      say: { ask: 'A helper asks you to review before a ticket is Done.', alone: 'A helper marks its own ticket Done.' } },
    { id: 'accept', n: 'Accept finished work for you', by: 'autorev', ch: ['never', 'ask', 'alone'], p: ['never', 'ask', 'alone'], cur: 'never',
      say: { never: 'You check every finished ticket yourself.', ask: 'The Reviewer checks and proposes; you accept with one click.', alone: 'The Reviewer accepts work that meets its Done when.' } },
    { id: 'answers', n: 'Answer open questions for you', by: 'away', ch: ['never', 'alone'], p: ['never', 'never', 'alone'], cur: 'never',
      say: { never: 'Questions wait for you.', alone: 'Questions get the suggested answer. Money, wording, sending, deleting and keys still wait.' } },
    { id: 'merge', n: 'Merge finished code', needs: 'pull-requests', ch: ['ask', 'alone'], p: ['ask', 'ask', 'alone'], cur: 'ask',
      say: { ask: 'Finished code waits for your Merge click.', alone: 'Code merges by itself when every check is green.' } },
    { id: 'deploy', n: 'Put new versions live', needs: 'pull-requests', by: 'relmerge', ch: ['ask', 'alone'], p: ['ask', 'ask', 'alone'], cur: 'ask',
      say: { ask: 'A new version waits for your click.', alone: 'A new version goes live when every check is green.' } }
  ];
  /* the settings that the rows above already hold: not shown a second time on that page */
  const inRows = ['maydo', 'finish', 'autorev', 'away', 'revmode'];
  const presets = [
    ['Careful', 'Helpers ask before every change and before anything leaves this computer.'],
    ['Balanced', 'Helpers work on their own and ask for risky or outside-visible things.'],
    ['Hands-off', 'Helpers ask almost nothing. Only use this if you trust them.']
  ];
  const tabsC = [
    ['freedom', 'What helpers may do', ['freedom', 'review']],
    ['addons', 'Add-ons', []],
    ['helpers', 'Helpers and limits', ['helpers', 'limits', 'copies']],
    ['alerts', 'Notifications', ['notify']],
    ['safety', 'Safety', ['safety', 'signin', 'problems']],
    ['workspace', 'This workspace', ['profile', 'folder', 'people', 'about']]
  ];

  window.S4146 = { ws: 'Pilatus', today, S, A, never, canCore, explain, leftOut, groupsA, jobs, basicsB, rows, inRows, presets, tabsC };
})();
