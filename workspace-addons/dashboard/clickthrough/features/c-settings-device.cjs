// ORCH-2512: exercise the new Settings action without putting a real sign-in token in failure pictures.
// The endpoint's authentication, one-time use and lifetime are covered by test_page_session.py.
// ORCH-3032: Settings > Sign-in lists the signed-in devices (this one marked) with Sign out per device; the session
// records themselves are covered by workspace/tests/test_signin_sessions.py and tests/test_signin_list.py.
module.exports = {
  name: 'Settings: sign-in, devices and open on another device',
  covers: ['page:settings/signin', 'session:list', 'session:end'],
  async run({page, open, must, shot}) {
    const now = Math.floor(Date.now() / 1000);
    const list = {idle_days:30, cap_days:180, sessions:[
      {sid:'aaaaaaaaaaaaaaaa', door:'link', device:'Safari on Mac', person:'Severin', last_used:now, until:now + 30 * 86400, this:true},
      {sid:'bbbbbbbbbbbbbbbb', door:'link', device:'Chrome on iPhone', person:'Severin', last_used:now - 2 * 86400, until:now + 28 * 86400, this:false}]};
    const ended = [];
    await page.route('**/session/list', r => r.fulfill({status:200, contentType:'application/json', body:JSON.stringify(list)}));
    await page.route('**/session/end', r => {
      const body = JSON.parse(r.request().postData() || '{}');
      ended.push(body.sid);
      list.sessions = list.sessions.filter(s => s.sid !== body.sid);
      return r.fulfill({status:200, contentType:'application/json', body:JSON.stringify({ended:1, self:false})});
    });
    await open('#settings/signin');
    try {
      const rows = page.locator('[data-key^="signin-row-"]');
      await rows.nth(1).waitFor();
      must((await rows.nth(0).innerText()).includes('This device'), 'this device is not marked');
      await shot('signin');  // with --out: the Sign-in tab at 1280, 1920 and 390 (UX checklist)
      must((await page.locator('[data-key="signin-stay"]').innerText()).includes('Sign-in lasts 30 days and renews on use.'), 'the 30 days line is missing');
      await page.getByRole('button', {name:'Sign out Chrome on iPhone', exact:true}).click();
      await page.locator('[data-key="signin-row-bbbbbbbbbbbbbbbb"]').waitFor({state:'detached'});
      must(ended.join() === 'bbbbbbbbbbbbbbbb', 'the other device was not signed out: ' + ended.join());
      must(await page.getByRole('button', {name:'Sign out everywhere', exact:true}).isVisible(), 'Sign out everywhere is missing');
    } finally { await page.unroute('**/session/list'); await page.unroute('**/session/end'); }
    const route = '**/session/device-link';
    await page.route(route, r => r.fulfill({status:200, contentType:'application/json',
      body:JSON.stringify({fragment:'#launch=example-only', base:null, valid_seconds:600})}));
    try {
      const make = page.getByRole('button', {name:'Create sign-in link', exact:true});
      await make.waitFor();
      const box = await make.boundingBox();
      must(box && box.y + box.height <= page.viewportSize().height, 'the device step is below the first screen');
      await make.click();
      const dialog = page.getByRole('dialog', {name:'Open on another device', exact:true});
      await dialog.waitFor();
      must((await dialog.innerText()).includes('Valid for 10 minutes, once.'), 'the link lifetime is missing');
      must(await dialog.locator('.device-qr svg').count() === 1, 'the shared QR is not rendered');
      must((await dialog.getByRole('link', {name:'Open dashboard'}).getAttribute('href')).endsWith('#launch=example-only'), 'the sign-in link is missing');
      must(await dialog.getByRole('button', {name:'Copy sign-in link'}).isVisible(), 'the copy action is missing');
      await page.keyboard.press('Escape');
      await dialog.waitFor({state:'detached'});
      must(await make.evaluate(n => n === document.activeElement), 'closing did not return keyboard focus');
      // ORCH-2571: a refusal shows the server's own sentence (another sign-in is told what works), no dialog
      const said = 'This sign-in cannot make that link. On the other device, sign in the way you signed in here.';
      // answered inside the page: a 403 from the network would count as a console error of this run
      await page.evaluate(text => {
        const real = window.fetch;
        window.fetch = (url, opts) => String(url) === '/session/device-link'
          ? (window.fetch = real, Promise.resolve(new Response(text, {status:403, headers:{'Content-Type':'text/plain; charset=utf-8'}})))
          : real(url, opts);
      }, said);
      await make.click();
      const toast = page.locator('#ui-toasts .ui-toast.error').filter({hasText:said});
      await toast.waitFor();
      must(await page.getByRole('dialog', {name:'Open on another device', exact:true}).count() === 0, 'a refused link still opened the dialog');
      must(await make.isEnabled(), 'the button stays off after a refusal');
      await toast.getByRole('button', {name:'Dismiss'}).first().click({timeout:2000}).catch(() => {});
    } finally { await page.unroute(route); }
  },
};
