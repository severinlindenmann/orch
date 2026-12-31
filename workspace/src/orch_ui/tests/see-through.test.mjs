// ORCH-6583: a picture without a background stands on paper in Review and in the files of a ticket, and only on its own
// box: a picture that fills its frame by object-fit contain would get white bars, so it takes its own size there.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const kit = new URL('../static/', import.meta.url), page = new URL('../../../../workspace-addons/dashboard/src/orch_dashboard/web/pages/', import.meta.url);
const rules = (base, name) => [...fs.readFileSync(new URL(name, base), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(m => [m[1].trim(), m[2]]);
// what the last rule with exactly this selector (alone or in a list) says about `about`
const last = (list, sel, about = '') => list.filter(([s, body]) => body.includes(about) && s.split(',').some(x => x.trim() === sel)).at(-1)?.[1];

const PLACES = [
  [kit, 'fileviewer.css', ['.fv-image img', '.file-type.has-thumb>img', '.fv-thumb img', '.fv-md img']],
  [kit, 'results.css', ['.result-pic img', '.result-thumb img']],
  [kit, 'widgets.css', ['.swipe-preview>img', '.cmp-pane>img', '.opt-thumb>img', '.review-viewer-body>img', '.swipe-file-thumb>img', '.result-card .thumb img', '.file-thumb img', '.task-file-pic img',
    '.swipe-card .swipe-opts:not(.plain) .opt-thumb>img']],
  [page, 'ticket.css', ['.ticket-preview img']],
];
for (const [base, file, sels] of PLACES) test('see-through pictures stand on paper: ' + file, () => {
  const list = rules(base, file);
  for (const sel of sels) assert.match(last(list, sel, 'background') || '', /background:var\(--paper\)/, sel);
});

test('a whole picture in a frame takes its own size, so its paper is never a bar beside it', () => {
  const results = rules(kit, 'results.css'), widgets = rules(kit, 'widgets.css');
  for (const [list, sel] of [[results, '.result[data-size=lg] .result-pic img'], [results, '.result-pic.fit img'], [widgets, '.swipe-card .swipe-opts:not(.plain) .opt-thumb>img']]) {
    assert.match(last(list, sel), /width:auto;height:auto;max-width:100%/, sel);
    assert.doesNotMatch(last(list, sel), /object-fit:contain/, sel);
  }
});
