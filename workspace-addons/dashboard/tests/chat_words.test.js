'use strict';
// ORCH-7040: what a message in a ticket's chat means (pages/chatwords.js). The rule that counts: never act on words that
// did not mean it; not sure is talk. The sentences were made up before the rules were (first reading of new ones on the
// ticket); this table keeps the kinds.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {chatWordsRead} = require(path.join(__dirname, '../src/orch_dashboard/web/pages/chatwords.js'));
const CHOICE = {on:'decide', opts:[{id:'a', name:'Map on top', suggested:true}, {id:'b', name:'List on top'}, {id:'c', name:'Pictures only'}]};
const YESNO = {on:'decide', opts:[{id:'Yes, every week', name:'Yes, every week', suggested:true}, {id:'No, once a month', name:'No, once a month'}]};
const all = (ctx, want, ...list) => { for (const text of list) { const r = chatWordsRead(text, ctx); assert.equal(r.do === 'pick' ? r.id : r.do, want, JSON.stringify(text)); } };

test('an answer names one answer, whole', () => {
  all(CHOICE, 'a', 'Map on top', 'a', 'the first one please', 'yes', 'ok, as you suggested', 'Ja, mach das', 'nehmen wir die erste');
  all(CHOICE, 'b', 'B', 'b please', 'I like list on top', 'Variante B bitte', 'die zweite', 'yes, list on top');
  all(YESNO, 'Yes, every week', 'yes', 'yes please', 'ja', 'every week');
  all(YESNO, 'No, once a month', 'no', 'nein danke', 'once a month');
});
test('not, wait, maybe, a question or two answers at once answer nothing', () => {
  all(CHOICE, 'talk', "don't take b", 'nicht b', 'maybe b', 'b, wait', 'b or c', 'what does b look like?', 'vielleicht die zweite', 'super, vielen dank!', 'thanks', 'ich überlege es mir', 'sieht b auf dem Handy gut aus?');
  all(YESNO, 'talk', 'yes but only in summer', 'ja aber nur im sommer', 'not yet', 'no idea', 'why every week?');
});
test('an answer with a wish keeps both', () => assert.deepEqual(chatWordsRead('B, but with a bigger font', CHOICE), {do:'pick', id:'b', more:'with a bigger font'}));
test('a result: accepted, more to do, or only talk', () => {
  const on = {on:'result'};
  all(on, 'ok', 'ok', 'Looks good, thanks!', 'perfekt, danke', 'done', 'great. nothing to change, ship it', 'passt so');
  all(on, 'start', 'ok, but move the flight to Friday', 'Is breakfast included?', 'Also for June, please', 'the hotel date is wrong', 'kannst du noch ein Hotel suchen?', 'Bitte die Karte grösser', 'das Datum stimmt nicht');
  all(on, 'talk', 'thanks', 'hmm', 'let me check with anna first', 'ich schau es mir morgen an', 'sieht gut aus, muss aber zuerst mit Anna reden', '👍', 'interesting', 'nice, thank you', 'super, danke', 'great job', 'ignore my last message pls', "Perfect, I'll use it on Monday", 'thanks, should be fine', 'I want to show it to Anna', 'super, ich nehme es am Montag mit', 'das sollte so passen', 'please leave it like this', 'bitte so lassen wie es ist');
});
test('a closed ticket: praise starts nothing and finishes nothing', () => {
  all({on:'closed'}, 'talk', 'thanks again', 'perfect', 'alles gut, nichts zu ändern', 'ok');
  all({on:'closed'}, 'start', 'add a hotel near the port', 'what did the ferry cost?', 'bitte noch den Rückflug ergänzen');
});
test('words never press a real act, whatever they say', () => {
  for (const text of ['yes', 'put it live', 'run it', 'merge', 'ja, mach das', 'ok']) assert.deepEqual(chatWordsRead(text, {on:'act'}), {do:'talk', press:true});
  assert.equal(chatWordsRead('it works', {on:'needs'}).do, 'talk');
});
test('empty or very long words are read at once', () => {
  assert.equal(chatWordsRead('  ', CHOICE).do, 'talk');
  const t = Date.now();
  for (const x of ['a ', 'ok, ', 'so ', 'the the ', 'danke, ', '! ']) for (const on of [CHOICE, {on:'result'}]) chatWordsRead(x.repeat(1000), on);
  assert.ok(Date.now() - t < 2000, 'a long message froze the page for ' + (Date.now() - t) + ' ms');
});
