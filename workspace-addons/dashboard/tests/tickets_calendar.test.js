const test = require('node:test');
const assert = require('node:assert/strict');
const {calendar: C} = require('../src/orch_dashboard/web/helpers.js');

// ORCH-1081 (owner picked draft C): the Tickets calendar. Today is Fri 20 Nov 2026, 12:00 local.
const now = new Date(2026, 10, 20, 12, 0);
const day = (plan, d) => plan.weeks.flatMap(w => w.days).find(x => x.day === d);
const keys = list => list.map(t => t.key);

test('a ticket lands on its local due day, with or without a time', () => {
  const items = [{key:'D-1', due:'2026-11-23T18:30', status:'ready'}, {key:'D-2', due:'2026-11-23', status:'active'}, {key:'D-3', due:'2026-11-20T18:30', status:'active'}];
  const plan = C.plan(items, {now});
  assert.deepEqual(keys(day(plan, '2026-11-23').items), ['D-1', 'D-2'], 'by time; no time after the timed ones');
  assert.deepEqual(keys(day(plan, '2026-11-20').items), ['D-3'], 'due 18:30 today is not late at noon');
  assert.equal(day(plan, '2026-11-20').today, true);
  assert.equal(day(plan, '2026-11-24').items.length, 0);
  assert.equal(C.dayOf('2026-11-23T23:59'), '2026-11-23');
  assert.equal(C.dayOf('2026-02-30'), '', 'a day that does not exist is on no day');
});

test('a late ticket goes to the Late list, not on its day; finished ones stay on their day', () => {
  const items = [{key:'L-1', due:'2026-11-12', status:'ready'}, {key:'L-2', due:'2026-11-20T09:00', status:'active'},
    {key:'L-3', due:'2026-11-17', status:'done'}, {key:'L-4', due:'2026-11-19', status:'review'}];
  const plan = C.plan(items, {now});
  assert.deepEqual(keys(plan.late), ['L-1', 'L-4', 'L-2'], 'oldest first; a time that passed today is late too');
  assert.deepEqual(day(plan, '2026-11-12').items, []);
  assert.deepEqual(day(plan, '2026-11-20').items, []);
  assert.deepEqual(keys(day(plan, '2026-11-17').items), ['L-3']);
  const thisWeek = plan.weeks.find(w => w.when === 'now');
  assert.equal(thisWeek.name, 'This week');
  assert.equal(thisWeek.counts, '2 late, 1 done');
  assert.equal(plan.weeks.find(w => w.mon === '2026-11-09').name, 'Last week');
  assert.equal(plan.weeks.find(w => w.mon === '2026-11-02').counts, 'Nothing due');
  // the status as shown counts: a ticket shown as done is not late
  assert.deepEqual(keys(C.plan(items, {now, statusOf:t => t.key === 'L-1' ? 'done' : t.status}).late), ['L-4', 'L-2']);
});

test('tickets without a due date are counted, not placed', () => {
  const plan = C.plan([{key:'N-1', status:'open'}, {key:'N-2', due:'', status:'ready'}, {key:'N-3', due:'2026-11-25', status:'ready'}], {now});
  assert.equal(plan.noDue, 2);
  assert.equal(plan.weeks.flatMap(w => w.days).reduce((n, d) => n + d.items.length, 0), 1);
});

test('finished tickets are not counted as having no due date: the page holds only some of them (ORCH-6543)', () => {
  const plan = C.plan([{key:'F-1', status:'open'}, {key:'F-2', status:'done'}, {key:'F-3', status:'active'}],
    {now, statusOf:t => t.key === 'F-3' ? 'done' : t.status});
  assert.equal(plan.noDue, 1);
});

test('a day with five tickets shows three and "+2 more"; four show in full', () => {
  const five = Array.from({length:5}, (_, i) => ({key:'M-' + i, due:'2026-11-26', status:'ready'}));
  const items = day(C.plan(five, {now}), '2026-11-26').items;
  assert.equal(items.length, 5);
  assert.equal(C.cut(items).length, 3);
  assert.equal(items.length - C.cut(items).length, 2);
  assert.equal(C.cut(items.slice(0, 4)).length, 4);
});

test('month and week: weeks as rows, titles and stepping', () => {
  const month = C.plan([], {now});
  assert.equal(month.title, 'November 2026');
  assert.deepEqual(month.weeks.map(w => w.mon), ['2026-10-26', '2026-11-02', '2026-11-09', '2026-11-16', '2026-11-23', '2026-11-30']);
  assert.deepEqual(month.weeks.map(w => w.when), ['past', 'past', 'past', 'now', 'next', 'later']);
  assert.equal(month.weeks[0].name, '26 Oct – 1 Nov');
  const week = C.plan([], {now, mode:'week', day:'2026-11-25'});
  assert.equal(week.title, '23 – 29 Nov 2026');
  assert.equal(week.weeks.length, 1);
  assert.equal(week.weeks[0].name, 'Next week');
  assert.equal(C.step('month', '2026-11-20', 1, '2026-11-20'), '2026-12-01');
  assert.equal(C.step('month', '2026-12-01', -1, '2026-11-20'), '2026-11-20', 'back to the month of today opens on today');
  assert.equal(C.step('month', '2027-01-31', -1, '2026-11-20'), '2026-12-01');
  assert.equal(C.step('week', '2026-11-20', -1), '2026-11-13');
  assert.equal(C.plan([], {now, day:'nonsense'}).day, '2026-11-20');
});

test('a broken due time is on no day and never shown as a time', () => {
  assert.equal(C.dayOf('2026-11-23T99:99'), '');
  assert.equal(C.dayOf('2026-11-23T24:00'), '');
  assert.equal(C.time('2026-11-23T99:99'), '');
  assert.equal(C.time('2026-11-23T23:59'), '23:59');
  const plan = C.plan([{key:'B-1', due:'2026-11-23T99:99', status:'ready'}], {now});
  assert.equal(plan.weeks.flatMap(w => w.days).some(d => d.items.length), false);
});

// Date math across daylight-saving changes and the new year, in zones that have them (the host zone may not).
const {execFileSync} = require('node:child_process');
for (const TZ of ['Europe/Zurich', 'America/New_York', 'Australia/Sydney', 'UTC']) {
  test('days, Mondays and steps stay right across DST and the new year in ' + TZ, () => {
    const script = `
      const {calendar: C} = require(${JSON.stringify(require.resolve('../src/orch_dashboard/web/helpers.js'))});
      const out = [];
      for (let d = '2026-01-01'; d < '2028-01-01'; d = C.add(d, 1)) out.push(d);
      const mondays = new Set(out.map(C.monday));
      const steps = [C.step('month', '2026-12-15', 1, ''), C.step('month', '2027-01-10', -1, ''), C.step('week', '2026-12-28', 1, ''),
        C.step('week', '2026-03-23', 1, ''), C.step('week', '2026-10-19', 1, ''), C.step('week', '2026-04-06', -1, '')];
      process.stdout.write(JSON.stringify({n: out.length, first: out[0], last: out[out.length - 1], mondays: [...mondays].map(m => new Date(m + 'T12:00').getDay()), steps,
        title: C.title('week', '2026-12-30')}));`;
    const r = JSON.parse(execFileSync(process.execPath, ['-e', script], {env: {...process.env, TZ}}).toString());
    assert.equal(r.n, 730, 'every day of 2026 and 2027 once, none skipped or doubled');
    assert.equal(r.last, '2027-12-31');
    assert.ok(r.mondays.every(d => d === 1), 'every week starts on a Monday');
    assert.deepEqual(r.steps, ['2027-01-01', '2026-12-01', '2027-01-04', '2026-03-30', '2026-10-26', '2026-03-30']);
    assert.equal(r.title, '28 Dec – 3 Jan 2027');
  });
}

test('ORCH-4346: a Waiting ticket without a due date sits on the day it waits until, never late', () => {
  const until = d => new Date(d).toISOString();  // the core stores the wake time as an ISO time
  const items = [
    {key:'W-1', status:'waiting', waiting_on:{kind:'time', until:until(new Date(2026, 10, 25, 9, 0))}},
    {key:'W-2', status:'waiting', waiting_on:{kind:'time', until:until(new Date(2026, 10, 18, 9, 0))}},
    {key:'W-3', status:'waiting', due:'2026-11-26', waiting_on:{kind:'time', until:until(new Date(2026, 10, 25, 9, 0))}},
    {key:'W-4', status:'waiting', waiting_on:{kind:'question'}},
    {key:'W-5', status:'ready', waiting_on:{kind:'time', until:until(new Date(2026, 10, 25, 9, 0))}},
    {key:'W-6', status:'waiting', waiting_on:{kind:'time', until:'not a time'}},
  ];
  const plan = C.plan(items, {now});
  assert.deepEqual(keys(day(plan, '2026-11-25').items), ['W-1'], 'on its wake day');
  assert.deepEqual(keys(day(plan, '2026-11-18').items), ['W-2'], 'a wake time that passed is not late');
  assert.deepEqual(keys(day(plan, '2026-11-26').items), ['W-3'], 'a due date wins over the wake time');
  assert.deepEqual(plan.late, []);
  assert.equal(plan.noDue, 3, 'a question, a ticket that no longer waits and a broken time stay off the calendar');
  assert.equal(C.at(items[0]), '2026-11-25T09:00');
  assert.equal(C.wake(items[0], 'done'), '', 'the status as shown counts');
  // a wait months ahead shows when its month is opened
  const feb = C.plan([{key:'W-7', status:'waiting', waiting_on:{kind:'time', until:until(new Date(2027, 1, 22, 0, 0))}}], {now, mode:'week', day:'2027-02-24'});
  assert.deepEqual(keys(feb.weeks[0].days[0].items), ['W-7']);
});

// ORCH-5663: the calendar says "Due now" for a wake time that has passed, as the wait line does (ORCH-2523)
test('ORCH-5663: a Waiting ticket whose time has passed reads Due now on the calendar, never Until or Waits until', () => {
  const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
  const helpers = require('../src/orch_dashboard/web/helpers.js');
  const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/tickets.js'), 'utf8');
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
  const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
  const c = {h, window:{DashHelpers:helpers, UI:{statusIcon:() => null}}, array:v => Array.isArray(v) ? v : [], clean:String, questions:() => [], shown:t => t,
    chip:t => h('span', {}, t), name:v => String(v || ''), href:id => '#ticket/' + id, overdue:() => false, dueText:() => '', statusWord:() => 'Waiting', SHORT_ICON:{}, ticketColumn:() => 'waiting', spaceChip:() => null, spaceWord:() => '', today:() => '2026-11-20'};
  vm.createContext(c);
  vm.runInContext(src.slice(src.indexOf('const CAL = () =>'), src.indexOf('const calMore =')) + '\nthis.calDueRow = calDueRow;', c);
  const at = (y, m, d) => new Date(y, m, d, 9, 0).toISOString();
  const past = {id:'p', key:'W-1', title:'Price list', status:'waiting', waiting_on:{kind:'time', until:at(2020, 10, 18)}};
  const ahead = {id:'a', key:'W-2', title:'Offer', status:'waiting', waiting_on:{kind:'time', until:at(2999, 10, 25)}};
  assert.equal(C.wakeDue(past), true);
  assert.equal(C.wakeDue(ahead), false);
  assert.equal(C.wakeDue(past, 'done'), false, 'the status as shown counts');
  assert.equal(C.wakeDue(ahead, 'waiting', Date.parse(at(2999, 10, 26))), true);
  assert.equal(C.wakeDue({status:'waiting', due:'2020-11-18'}), false, 'no wake time: nothing is due now');
  // the chip, its spoken label, the week card and the row of a day's list
  const chip = c.calChip(past), row = c.calDueRow(past), card = c.calCard(past);
  assert.match(text(chip), /Due now$/);
  assert.match(chip.attrs['aria-label'], /Waiting, Due now, set for Wed 18 Nov, 09:00$/);
  assert.match(text(card), /Due now$/);
  assert.match(row.fact, /Due now, set for 09:00$/);
  for (const words of [text(chip), chip.attrs['aria-label'], text(card), row.fact]) assert.doesNotMatch(words, /Until|Waits until/);
  // a time still ahead keeps its words
  assert.match(text(c.calChip(ahead)), /Until 09:00$/);
  assert.match(c.calChip(ahead).attrs['aria-label'], /Until \w+ 25 Nov, 09:00$/);
  assert.match(c.calDueRow(ahead).fact, /Waits until 09:00$/);
});
