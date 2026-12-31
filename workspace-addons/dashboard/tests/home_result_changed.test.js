'use strict';
// Home's Close it row (pages/review.js mountHomeResult): a redraw leaves a mounted row alone, so a result that changed while
// Home is open mounts it again. With the card of the first paint every click was refused until the person left Home.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const web = f => fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web', f), 'utf8');

function home() {
  const mount = /^function mountHomeResult\(host\) \{[\s\S]*?^\}/m.exec(web('pages/review.js'))[0];
  const paint = /main\.querySelectorAll\('\[data-result\]'\)\.forEach\(host => \{[\s\S]*?\n  \}\);/.exec(web('app.js'))[0];
  const at = {phase:'idle', sent:[], shown:[], toasts:[], card:{id:'core:review:t_a', ticket:'t_a', digest:'one', card:{ok_label:'Close it', title:'Flyer'}}};
  const window = {orch:{toast:words => at.toasts.push(words)}, QuestionCard:{mount:(host, q, opts) => {
    at.send = opts.send; at.shown.push(q.title); at.phase = 'idle';
    return {state:{getState:() => ({phase:at.phase})}, destroy() {}};
  }}};
  const host = {dataset:{result:'core:review:t_a', key:'need-close'}}, main = {querySelectorAll:() => [host]};
  at.paint = new Function('window', 'main', 'mounts', 'reviewCardOf', 'ticketOf', 'clean', 'locks', 'acceptHold', 'acceptRelease', 'reviewSendAnswer',
    mount + '; return () => { ' + paint + ' };')(window, main, new Map(), () => at.card, () => ({title:'Flyer'}), x => String(x || ''), new Set(), () => {}, () => {},
    async a => { at.sent.push(a.digest); return {ok:false, error:{message:'This result changed.'}}; });
  at.paint();
  return at;
}
const changed = at => { at.card = {...at.card, digest:'two', card:{ok_label:'Close it', title:'Flyer, second try'}}; };

test('a result that changed while Home is open shows and closes its new card', async () => {
  const at = home();
  changed(at);
  await at.send();
  at.phase = 'error';
  assert.deepEqual(at.toasts, ['This result changed.']);
  at.paint();
  await at.send();
  assert.deepEqual(at.sent, ['one', 'two']);
  assert.deepEqual(at.shown, ['Flyer', 'Flyer, second try']);
});

test('an answer on its way keeps the card the person clicked on, and an unchanged result is not mounted again', () => {
  const at = home();
  at.paint();
  changed(at);
  for (const phase of ['pending', 'sending', 'sent']) { at.phase = phase; at.paint(); }
  assert.deepEqual(at.shown, ['Flyer']);
});
