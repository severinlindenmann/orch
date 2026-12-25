// ORCH-5821: "Start tickets by themselves" is on only because it came with the workspace's files. The Queue tab says that
// nothing starts here and Home has one quiet row; one press turns it on on this computer and both are gone.
module.exports = {
  name: 'Queue and Home: a switch that came with the files waits for one press on this computer',
  covers: ['page:tickets', 'page:home', 'setting.set'],
  async run({ page, open, reload, act, must, orchAsPerson, python, workspace, until, addonOn, addonOff, shot }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    await open('#home');
    await addonOn('automation');
    orchAsPerson('start', 'automation');
    // the file as a copied workspace brings it: the switch is on and nobody turned it on here
    python('import sys; from pathlib import Path; from orch import config; r = Path(sys.argv[1]); config.set_dispatcher(r, False, "human:me"); config.set_key(r, "workflow", "dispatcher", True)', workspace);
    // Automation asks this once a minute; here its orch is gone with the short-lived uv environment that started it
    orchAsPerson('run', 'own-passes', '--from', 'automation');
    try {
      await until(s => s.settings?.passes_run === true && (s.settings?.not_here || []).includes('workflow.dispatcher'), 'Automation runs and the switch waits', 90);
      await open('#tickets?shelf=queue');
      await k('queue-idle').waitFor({ timeout: 20000 });
      must(/until you turn it on here/.test(await k('queue-idle').innerText()), 'the Queue tab does not say what is missing');
      await shot('queue', k('queue-idle'));
      await open('#home');
      const row = k('need-core:switch');
      await row.waitFor({ timeout: 20000 });
      must(/came turned on with this workspace/.test(await row.innerText()), 'Home does not say it');
      await shot('home', row);
      await act('setting.set', () => k('need-core:switch-here').click());
      await until(s => !(s.settings?.not_here || []).length, 'the switch counts here');
      await reload();
      must(!(await k('need-core:switch').count()), 'the row stays after the press');
      await open('#tickets?shelf=queue');
      await k('queue-page').waitFor({ timeout: 15000 });
      must(!(await k('queue-idle').count()), 'the notice stays after the press');
    } finally {
      orchAsPerson('config', 'set', 'workflow.dispatcher', 'off');
      await addonOff('automation');
    }
  },
};
