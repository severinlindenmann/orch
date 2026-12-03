// Relay and the phone, with a stand-in relay (server.py, on 127.0.0.1; one paired phone, one workspace "Kitchen"):
// the person turns the relay on and connects it here and opens Settings > Relay, which says Connected. There is no
// "Send questions to my phone" switch any more (ORCH-2833, D3): every question goes to all paired devices.
module.exports = {
  name: 'Phone: connect the relay, Settings > Relay says Connected, no Mobile mode switch',
  covers: ['page:settings/phone'],
  async run({ page, open, reload, must, text, orchAsPerson, standins, until }) {
    const r = standins.relay;
    orchAsPerson('addon', 'add', 'relay', '--yes');
    orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    await open('#home');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'phone'), 'the relay turned on and connected');
    await open('#settings/phone');
    // The panel reads the relay add-on's detail from the settings load, not from /api/state: a settings load made
    // before the connect landed still says "Connect this workspace". Reload (as a person would) until it says
    // Connected, up to 15 s (seen in CI: ORCH-2496, three queue groups red on this line only).
    for (let i = 0; i < 15 && !(await text()).includes('Connected'); i++) {
      await page.waitForTimeout(1000);
      await reload();
    }
    must((await text()).includes('Connected'),'Settings > Relay does not say Connected:\n' + (await text()).slice(0, 500));
    must(await page.getByTestId('mobile-mode-switch').count() === 0, 'a Mobile mode switch is still shown');
  },
};
