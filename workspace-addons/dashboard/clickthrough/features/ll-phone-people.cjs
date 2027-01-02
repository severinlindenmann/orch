// Settings > People > Phones and browsers (ORCH-1197, ORCH-6954): the stand-in relay's one paired phone is the owner's
// without any choice. The person cuts it off (asks once in the row; after a reload it says cut off), then lets it in
// again. At the end the file is moved away, so later click-throughs see a workspace nothing was cut in.
module.exports = {
  name: 'Settings People: cut off a lost phone, let it in again',
  covers: ['people.cut', 'people.let_in'],
  async run({ page, open, reload, act, must, orchAsPerson, python, workspace, standins, until }) {
    const r = standins.relay;
    orchAsPerson('addon', 'add', 'relay', '--yes');
    orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    await open('#settings/people');
    await until(s => (s.settings?.people_list?.phones || []).length > 0, 'the paired phone shows under People');
    await reload();
    const phones = () => page.locator('[data-key="settings-people-phones"]');
    const text = () => phones().innerText();
    must(/phone\./.test(await text()) && await phones().locator('select').count() === 0, 'the page still asks whose phone it is');

    await phones().getByRole('button', { name: /^Cut off/ }).first().click();
    await phones().getByRole('button', { name: 'Cancel' }).click();
    must(!(await text()).includes('Also remove it'), 'Cancel cut the phone off');
    await phones().getByRole('button', { name: /^Cut off/ }).first().click();
    await act('people.cut', () => phones().getByRole('button', { name: 'Cut off', exact: true }).click());
    await reload();
    must((await text()).includes('Cut off. Also remove it on the relay admin page.'), 'the phone does not say it is cut off after a reload');

    await act('people.let_in', () => phones().getByRole('button', { name: /^Let .* in again$/ }).click());
    await reload();
    must(!(await text()).includes('Cut off. Also remove it'), 'the phone is still cut off after Let in again');

    await python('import pathlib, sys; p = pathlib.Path(sys.argv[1]) / ".orch/local/people.json"; p.rename(p.with_name("people.json.ct-phones"))', workspace);
  },
};
