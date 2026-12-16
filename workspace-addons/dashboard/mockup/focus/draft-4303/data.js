/* ORCH-4303 drafts: one ticket session of the Live page in Chat view, with the commands its helper suggests and what
   each one prints when it runs. Nothing runs for real: the lines below are played back. */
window.D4303 = {
  drafts: [
    ['A', 'a-terminal.html', 'Terminal in the message'],
    ['B', 'b-one-click.html', 'One click, output in the chat'],
    ['C', 'c-steps.html', 'Steps above the message box']
  ],
  ticket: {key: 'PER-41', title: 'Install the Codex helper', folder: '/Users/severin/Personal', clock: '11:42'},
  /* what each command does when it runs: lines (played one by one), exit, password (it asks for one),
     changes (one plain line when it changes the computer), ms (time between two lines) */
  commands: {
    status: {cmd: 'codex login status', lines: ['Not logged in.', 'Run "codex login" first, then try again.'], exit: 1, ms: 500},
    unblock: {cmd: '! xattr -d com.apple.quarantine /opt/homebrew/Caskroom/codex/0.178.0/bin/codex', lines: [], exit: 0, ms: 700,
      changes: 'Changes this computer: it takes the macOS download check off Codex.'},
    sudo: {cmd: 'sudo xattr -d com.apple.quarantine /opt/homebrew/Caskroom/codex/0.178.0/bin/codex', lines: [], exit: 0, ms: 700, password: true,
      changes: 'Changes this computer and asks for your Mac password: it takes the macOS download check off Codex.'},
    upgrade: {cmd: 'brew upgrade --cask codex', exit: 0, ms: 650, lines: [
      '==> Upgrading 1 outdated package:',
      'codex 0.178.0 -> 0.179.0',
      '==> Downloading codex-aarch64-apple-darwin.tar.gz',
      'Downloaded 38.2 MB (100%)',
      '==> Backing up the old version of codex',
      '==> Installing codex',
      "==> Linking 'codex' to '/opt/homebrew/bin/codex'",
      'codex was successfully upgraded!']},
    version: {cmd: 'codex --version', lines: ['codex-cli 0.179.0'], exit: 0, ms: 500}
  },
  /* the chat, oldest first. w: y = you, h = helper. parts: plain words or a command (its key in commands) */
  chat: [
    {w: 'y', t: '11:31', parts: ['Install the Codex helper so I can ask it for a second opinion.']},
    {w: 'h', t: '11:33', parts: ['Codex is installed, but I cannot tell whether it is signed in. You can check it yourself:', {c: 'status'}]},
    {w: 'e', t: '11:34', text: 'Finished: Find out why Codex does not start'},
    {w: 'h', t: '11:36', parts: ['To unblock it: click Open if macOS shows a Codex dialog, or type this here:', {c: 'unblock'},
      'This turns off a macOS security check for Codex, which is why I asked rather than doing it myself. If you\'d rather skip Codex, I can cut the second opinion and go on without it.']},
    {w: 'h', t: '11:38', parts: ['If macOS answers "Permission denied", this one does the same with your Mac password:', {c: 'sudo'}]},
    {w: 'y', t: '11:40', parts: ['Ok. What comes after that?']},
    {w: 'h', t: '11:41', latest: true, parts: ['Then bring Codex up to date and check that it starts. Run these two, one after the other:', {c: 'upgrade'}, {c: 'version'},
      'The first one takes about a minute. When both ran, I go on with the second opinion.']}
  ]
};
