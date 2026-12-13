// Chat Send (ORCH-3929): the box empties the moment a person presses Send and the message lands in the thread at
// once, dimmed with "Sending", while the server still works on it; then the real message takes its place. The send
// is held back here so the in-between state can be seen (and pictured for the review).
module.exports = {
  name: 'Chat: Send empties the box at once, the message shows Sending in the thread',
  covers: ['chat.say'],
  async run({ page, open, reload, must, text, shot }) {
    await open('#chat');
    await page.locator('.chat-page').waitFor();
    let release;
    const held = new Promise(r => { release = r; });
    await page.route('**/api/act', async route => {
      if (/"chat\.say"/.test(route.request().postData() || '')) await held;
      await route.continue();
    });
    const words = 'Please check the Friday lunch order';
    const field = page.locator('.chat-page textarea[data-thread]');
    await field.fill(words);
    await page.locator('.chat-page [data-key="send"]').click();
    await page.locator('.chat-page .msg-pending').waitFor({ timeout: 3000 });
    must((await field.inputValue()) === '', 'the message box still holds the words while it sends');
    must((await page.locator('.chat-page .msg-pending').innerText()).includes(words), 'the message on its way is not in the thread');
    must((await page.locator('.chat-page .msg-pending').innerText()).includes('Sending'), 'the message on its way does not say Sending');
    await shot('sending', page.locator('.chat-page .msg-pending'));
    release();
    await page.locator('.chat-page .msg-pending').waitFor({ state: 'detached', timeout: 15000 });
    await page.unroute('**/api/act');
    await reload();
    must((await text()).includes(words), 'the sent message is gone after a reload');
  },
};
