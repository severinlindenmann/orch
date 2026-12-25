/* Live mockup state "Run here" (ORCH-4307, built from draft A of ORCH-4303): one ticket session of the Live page in Chat
   view, with the commands its helper suggests and what each prints when it runs. Nothing runs: the lines are played
   back. The chat shows each command exactly as it runs (a helper's "!" is never shown). */
window.RUNHERE = {
  ticket: {key: 'PER-41', title: 'Install the Codex helper', folder: '/Users/severin/Personal', clock: '11:42'},
  /* what each command does: lines (played one by one), exit, password (it asks for one), ms between two lines */
  commands: {
    status: {cmd: 'codex login status', lines: ['Not logged in.'], exit: 1, ms: 500},
    unblock: {cmd: 'xattr -d com.apple.quarantine /opt/homebrew/Caskroom/codex/0.178.0/bin/codex', lines: [], exit: 0, ms: 700},
    sudo: {cmd: 'sudo xattr -d com.apple.quarantine /opt/homebrew/Caskroom/codex/0.178.0/bin/codex', lines: [], exit: 0, ms: 700, password: true},
    /* several commands in a row (ORCH-5216): one Run here, stops at the first that fails */
    row: {cmd: 'brew upgrade --cask codex && codex --version', rows: ['brew upgrade --cask codex', 'codex --version'], exit: 0, ms: 650, lines: [
      '==> Upgrading 1 outdated package:',
      'codex 0.178.0 -> 0.179.0',
      'codex was successfully upgraded!',
      'codex-cli 0.179.0']},
    rowfail: {cmd: 'brew upgrade --cask codex && codex --version', rows: ['brew upgrade --cask codex', 'codex --version'], exit: 1, ms: 650, lines: [
      'Error: No available cask with the name codex.']}
  },
  /* the chat, oldest first. w: y = you, h = helper, e = a ticket event. parts: words or a command (its key) */
  chat: [
    {w: 'y', t: '11:31', parts: ['Install the Codex helper so I can ask it for a second opinion.']},
    {w: 'h', t: '11:33', parts: ['Codex is installed, but I cannot tell whether it is signed in. You can check it yourself:', {c: 'status'}]},
    {w: 'e', t: '11:34', text: 'Finished: Find out why Codex does not start'},
    {w: 'h', t: '11:36', parts: ['To unblock it: click Open if macOS shows a Codex dialog, or type this here:', {c: 'unblock'},
      'This turns off a macOS security check for Codex, which is why I asked rather than doing it myself.']},
    {w: 'h', t: '11:38', parts: ['If macOS answers "Permission denied", this one does the same with your Mac password:', {c: 'sudo', fallback: true}]},
    {w: 'y', t: '11:40', parts: ['Ok. What comes after that?']},
    {w: 'h', t: '11:41', parts: ['Then bring Codex up to date and check that it starts. It takes about a minute:', {c: 'row'},
      'When both ran, I go on with the second opinion.']}
  ]
};
