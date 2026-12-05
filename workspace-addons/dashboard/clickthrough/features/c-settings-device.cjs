// ORCH-2512: exercise the new Settings action without putting a real sign-in token in failure pictures.
// The endpoint's authentication, one-time use and lifetime are covered by test_page_session.py.
module.exports = {
  name: 'Settings: open on another device',
  covers: ['page:settings/general'],
  async run({page, open, must}) {
    await open('#settings/general');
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
      // ORCH-2571: a refusal shows the server's own sentence (a token login is told what works), no dialog
      const said = 'A token login cannot make this link. Log in with your token on the other device.';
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
