// f-stay-at-end.cjs at a phone's width (ORCH-6874): a file of its own, so each stays well inside the time limit.
const wide = require('./f-stay-at-end.cjs');
module.exports = {
  ...wide,
  name: 'On a phone too, chats and terminals open at the newest line and stay there, unless the person scrolled up',
  run: tools => wide.run(tools, [[390, 844]]),
};
