// Somebody who scrolled up in a chat keeps the line they read (ORCH-6874): when a message comes, when the long history
// arrives after they scrolled, when the panel is drawn again, and at the very top. The chat itself: f-stay-at-end.cjs.
const chat = require('./f-stay-at-end.cjs');
module.exports = {
  name: 'Scrolled up in a chat, the line you read stays where it is while the chat loads and changes',
  covers: ['page:home'],
  run: tools => chat.run(tools, [[1280, 800], [390, 844]], 'place'),
};
