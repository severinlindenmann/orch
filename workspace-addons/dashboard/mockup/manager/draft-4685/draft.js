/* ORCH-4685 Manager drafts: draws draft A, B or C from data.js. Sample page, nothing is saved. */
(() => {
  'use strict';
  const M = window.MGR, which = document.body.dataset.draft, box = document.getElementById('m85');
  const q = new URLSearchParams(location.search);
  let stopped = q.get('stopped') === '1', kind = M.kinds[q.get('kind')] ? q.get('kind') : 'software', on = q.get('on') !== '0', tab = q.get('tab') || 'tasks';
  let open = null, limit = {}, always = new Set(M.always.map(a => a[0])), gone = {}, msgs = [], prop = null, earnNo = false;
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const K = () => M.kinds[kind], tasks = () => K().groups.flatMap(g => g[1]), task = id => tasks().find(t => t.id === id);
  const lim = () => limit[kind] ?? K().limit, usd = n => '$' + n.toFixed(2);
  const say = t => { const o = window.orch && window.orch.toast; if (o) o(t, 'ok'); };
  const pick = (t, cls = '') => `<select class="${cls || 'select'}" data-v="${t.may}" data-may="${t.id}" aria-label="${esc(t.n)}: what the Manager may do">` +
    Object.entries(M.words).map(([k, w]) => `<option value="${k}"${t.may === k ? ' selected' : ''}>${w}</option>`).join('') + '</select>';
  const sw = () => `<label class="m85-onoff"><input type="checkbox" class="switch" data-on ${on ? 'checked' : ''} aria-label="Manager on"><span>${on ? 'On' : 'Off'}</span></label>`;
  const bar = () => `<div class="m85-bar"><strong>Draft ORCH-4685</strong>` + [['a', 'A Manager page'], ['b', 'B Daily report'], ['c', 'C Job description']].map(([f, n]) =>
    `<a href="${f}.html?kind=${kind}"${f.toUpperCase() === which ? ' aria-current="page"' : ''}>${n}</a>`).join('') +
    `<label>Example workspace <select data-kind class="select"><option value="software"${kind === 'software' ? ' selected' : ''}>Software team</option><option value="office"${kind === 'office' ? ' selected' : ''}>Office with customers</option></select></label></div>`;
  const offNote = () => on && stopped ? `<div class="banner error slim"><p class="grow"><strong>The Manager stopped at 06:10.</strong> Nothing is looked after until it runs again.</p><button class="btn primary sm" data-restart>Start it again</button></div>` : on ? '' : `<div class="banner info slim"><p class="grow"><strong>The Manager is off.</strong> It looks at nothing and costs nothing. Your choices are kept.</p></div>`;
  const left = l => l.filter(x => !gone[kind + x.id]);
  const spend = () => `<div class="progress" style="--value:${Math.min(100, K().spent / lim() * 100)}%" role="img" aria-label="${usd(K().spent)} of ${usd(lim())} used today"><span></span></div>`;
  const limSel = () => `<select class="select" data-limit aria-label="Limit per day">${[1, 2, 4, 6, 10, 20].map(n => `<option value="${n}"${lim() === n ? ' selected' : ''}>$${n} a day</option>`).join('')}</select>`;

  function needs(next) {
    const l = left(K().needs);
    return l.length ? l.map(n => `<div class="m85-need"><div><strong>${esc(n.t)}</strong><p class="muted">${esc(n.p)}</p></div><div class="r"><button class="btn primary sm" data-yes="${n.id}">${esc(n.yes)}</button><button class="btn outline sm" data-no="${n.id}">${esc(n.no)}</button><span class="grow"></span>` +
      (next ? `<label class="m85-next">Next time ${pick(task(n.task))}</label>` : '') + '</div></div>').join('') : '<p class="muted" style="padding:16px">Nothing needs you.</p>';
  }
  const doneRows = next => K().done.map(d => `<div class="m85-line"><time>${d.at}</time><div><strong>${esc(d.t)}</strong><p class="muted">${esc(d.p)}${d.cost ? ' Cost ' + usd(d.cost) + '.' : ''}</p></div><div class="r">` +
    (d.undo ? (gone[kind + d.id] ? '<span class="meta">Undone</span>' : `<button class="btn outline sm" data-undo="${d.id}">Undo</button>`) : '') + (next ? pick(task(d.task)) : '') + '</div></div>').join('');

  function drawA() {
    const t = tasks(), alone = t.filter(x => x.may === 'alone').length;
    const row = x => `<div class="may-row${x.may === 'off' ? ' is-off' : ''}"><div class="may-name"><div class="may-h"><button class="btn link" data-open="${x.id}" aria-expanded="${open === x.id}">${esc(x.n)}</button></div><p class="meta">${esc(x.when)} · ${esc(x.last)}${x.cost ? ' · ' + usd(x.cost) + ' today' : ''}</p></div>` +
      `<div class="may-ctl"><div class="segmented" role="group" aria-label="${esc(x.n)}">${Object.entries(M.words).map(([k, w]) => `<button class="btn" aria-pressed="${x.may === k}" data-set="${x.id}:${k}">${w}</button>`).join('')}</div></div>` +
      (x.yes && x.may === 'ask' && !earnNo ? `<div class="m85-earn"><span class="grow">You said yes ${x.yes} of ${x.yes} times.</span><button class="btn outline sm" data-set="${x.id}:alone">Let it do this alone</button><button class="btn ghost sm" data-earnno>Keep asking</button></div>` : '') +
      (open === x.id ? `<div class="m85-more"><label class="fld"><span class="muted">What it does</span><textarea class="input" rows="2">${esc(x.say)}</textarea></label><label class="fld"><span class="muted">When it looks</span><select class="select"><option>${esc(x.when)}</option><option>Every hour</option><option>Every day at 08:00</option><option>Only when I ask</option></select></label><label class="fld"><span class="muted">Helper model</span><select class="select"><option>Small first, bigger when needed</option><option>Always small</option><option>Always the biggest</option></select></label><div class="r"><button class="btn outline sm" data-run="${x.id}">Look now</button></div></div>` : '') + '</div>';
    const lvl = ['tell', 'ask', 'alone'].find(k => t.every(x => x.may === k || x.may === 'off'));
    const panes = {
      tasks: () => `<section class="card may-table"><div class="may-sum"><div class="may-sum-h"><h3>All tasks</h3><span class="meta">${lvl ? 'All on ' + M.words[lvl] + '.' : alone + ' of ' + t.length + ' run alone.'}</span><span class="grow"></span><span class="meta">Set all to:</span>${['tell', 'ask', 'alone'].map(k => `<button class="btn outline sm" aria-pressed="${lvl === k}" data-all="${k}">${M.words[k]}</button>`).join('')}</div></div>` +
        K().groups.map(g => `<div class="may-group"><h4>${esc(g[0])}</h4></div>` + g[1].map(row).join('')).join('') +
        `<form class="m85-add" data-add><input class="input" aria-label="New task" placeholder="${esc(K().add)}"><button class="btn outline">Add a task</button></form></section>` +
        `<section class="card"><div class="card-h"><h2>Always asks you first</h2><span class="muted">Also when a task runs alone</span></div>${M.always.map(([k, w]) => `<label class="m85-check"><input type="checkbox" data-always="${k}" ${always.has(k) ? 'checked' : ''}><span class="grow">${w}</span></label>`).join('')}</section>`,
      did: () => `<section class="card">${doneRows(false)}</section>`,
      cost: () => `<section class="card"><div class="card-h"><h2>Limit</h2></div><div class="m85-need"><div class="r"><span class="grow">Most it may use</span>${limSel()}</div>${spend()}<p class="muted">${usd(K().spent)} used today, with the helpers it starts. At 80 % it stops using the big model. At the limit it still looks, but without AI, and tells you once.</p></div></section>` +
        `<section class="card"><div class="card-h"><h2>Today by task</h2></div>${t.map(x => `<div class="m85-line no-t"><span>${esc(x.n)}</span><span class="${x.cost ? '' : 'muted'}">${x.cost ? usd(x.cost) : 'No AI used'}</span></div>`).join('')}</section>`
    };
    const need = left(K().needs).length;
    return `<header class="m85-top"><div><h1>Manager</h1><p class="muted">Looks after this workspace.${on && !stopped ? ' Looked at 09:25, next at 09:30.' : ''}</p></div><div class="m85-act"><a class="btn outline" href="c.html?kind=${kind}">Talk to it</a>${sw()}</div></header>${offNote()}` +
      `<div class="m85 m85-live"><div class="m85-stats"><div class="stat-tile"><span class="stat-label">Needs you</span><span class="stat-value">${need}</span></div><div class="stat-tile"><span class="stat-label">Done lately</span><span class="stat-value">${K().done.length}</span></div><div class="stat-tile"><span class="stat-label">Used today</span><span class="stat-value">${usd(K().spent)} <span class="meta">of ${usd(lim())}</span></span>${spend()}</div></div>` +
      (need ? `<section class="card"><div class="card-h"><h2>Needs you</h2></div>${needs(false)}</section>` : '') +
      `<div class="tabs" role="tablist">${[['tasks', 'Tasks'], ['did', 'What it did'], ['cost', 'Cost']].map(([k, n]) => `<button role="tab" aria-selected="${tab === k}" data-tab="${k}">${n}</button>`).join('')}</div>${panes[tab]()}</div>`;
  }

  function drawB() {
    const n = left(K().needs).length, s = left(K().saw);
    return `<header class="m85-top"><div><h1>Good morning, Severin</h1><p class="muted">Tuesday 22 December</p></div></header>` +
      `<section class="card m85-report"><div class="card-h"><h2>Manager</h2><span class="muted">since yesterday 18:00</span><span class="grow"></span>${sw()}</div>` + (on ? (stopped ? offNote() : '') +
        `<div class="m85-need"><p class="m85-lead">I did ${K().done.length} things. ${n ? n + (n === 1 ? ' needs' : ' need') + ' you.' : 'Nothing needs you.'} ${s.length ? 'I noticed ' + s.length + ' more.' : ''}</p></div>` +
        (n ? `<div class="may-group"><h4>Needs you</h4></div>${needs(true)}` : '') +
        `<div class="may-group"><h4>Done</h4><span class="meta">Next time</span></div>${doneRows(true)}` +
        (s.length ? `<div class="may-group"><h4>Noticed</h4><span class="meta">Next time</span></div>` + s.map(x => `<div class="m85-line no-t"><div><strong>${esc(x.t)}</strong><p class="muted">${esc(x.p)}</p></div><div class="r"><button class="btn outline sm" data-yes="${x.id}">${esc(x.act)}</button>${pick(task(x.task))}</div></div>`).join('') : '') +
        `<div class="m85-need"><div class="r"><span>${usd(K().spent)} used today, with the helpers it starts. At most</span>${limSel()}</div>${spend()}</div>` +
        `<form class="m85-add" data-add><input class="input" aria-label="Tell the Manager" placeholder="Tell the Manager: ${esc(K().add)}"><button class="btn outline">Send</button></form>`
        : `<div class="m85-need"><p>The Manager is off. It looks at nothing and costs nothing.</p></div>`) + '</section>' +
      `<section class="card"><div class="card-h"><h2>Working now</h2></div>${(kind === 'software' ? ['Get PR 5521 merged', 'Manager overhaul: proposals'] : ['Offer for Huber AG', 'Price list 2027']).map(x => `<div class="card-row"><span class="badge working">Working</span><span class="title grow">${x}</span></div>`).join('')}</section>`;
  }

  function drawC() {
    const sen = x => `<div class="m85-s${x.may === 'off' ? ' is-off' : ''}${x.isNew ? ' is-new' : ''}"><span>${esc(x.say)}</span>${pick(x, 'm85-pick')}</div>`;
    const log = msgs.length ? msgs : [['it', 'Tell me what to look after, or what to stop. I change the page when you agree.']];
    return `<header class="m85-top"><div><h1>Manager</h1><p class="muted">This page is its job. It does what is written here, nothing else.</p></div>${sw()}</header>${offNote()}` +
      `<div class="m85-two m85-live"><article class="card m85-paper">${K().groups.map(g => `<section><h2>${esc(g[0])}</h2>${g[1].map(sen).join('')}</section>`).join('')}` +
      `<section><h2>Always ask me before you</h2><p class="muted">${(s => s[0].toUpperCase() + s.slice(1))(M.always.map(a => a[1].toLowerCase()).join(', '))}.</p></section>` +
      `<section><h2>Money</h2><div class="m85-s"><span>Use at most this much. Then look without AI and tell me once.</span>${limSel()}</div>${spend()}<p class="muted">${usd(K().spent)} used today.</p></section></article>` +
      `<aside class="card m85-chat" aria-label="Talk to the Manager"><div class="card-h"><h2>Talk to it</h2></div><div class="m85-log">${log.map(([w, t]) => `<div class="msg${w === 'me' ? ' me' : ''}">${esc(t)}</div>`).join('')}` +
      (prop ? `<div class="m85-prop"><p class="muted">New line on the page</p><strong>${esc(prop)}</strong><div class="m85-try"><button class="btn primary sm" data-apply>Add it</button><button class="btn outline sm" data-drop>Leave it</button></div></div>` : '') +
      (msgs.length ? '' : `<div class="m85-try"><button class="chip chip-btn" data-try="${esc(K().add)}">${esc(K().add)}</button><button class="chip chip-btn" data-try="What did you do today?">What did you do today?</button></div>`) +
      `</div><form class="m85-in" data-talk><input class="input" aria-label="Message the Manager" placeholder="Message the Manager"><button class="btn primary">Send</button></form></aside></div>`;
  }

  function draw() {
    box.className = 'm85' + (on ? '' : ' is-off');
    box.innerHTML = bar() + { A: drawA, B: drawB, C: drawC }[which]();
    document.querySelectorAll('[data-ws-name]').forEach(e => { e.textContent = K().name; });
    document.querySelectorAll('[data-ws-letter]').forEach(e => { e.textContent = K().letter; });
  }
  const addTask = (text, may) => K().groups[K().groups.length - 1][1].push({ id: 'x' + Date.now(), n: text, may, when: whenOf(text), last: 'New', cost: 0, say: text, isNew: true });
  const mayOf = t => /\btell me\b|^list\b|, list\b/i.test(t) ? 'tell' : 'ask';
  const whenOf = t => (/^(every [a-z]+|on the first of the month|on [a-z]+days?)/i.exec(t) || ['Every day at 08:00'])[0];
  const talk = t => {
    msgs.push(['me', t]);
    if (/\?\s*$/.test(t)) { msgs.push(['it', K().done.map(d => d.t).join('. ') + '. Used today: ' + usd(K().spent) + '.']); prop = null; }
    else { msgs.push(['it', mayOf(t) === 'tell' ? 'I would add this line. I only tell you, I change nothing.' : 'I would add this line. I ask you first until you change that.']); prop = t; }
    draw();
  };
  box.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return; const d = b.dataset;
    if (d.set) { const [id, k] = d.set.split(':'); task(id).may = k; }
    else if (d.all) tasks().forEach(t => { if (t.may !== 'off') t.may = d.all; });
    else if (d.open) open = open === d.open ? null : d.open;
    else if (d.tab) tab = d.tab;
    else if (d.yes) { gone[kind + d.yes] = 1; say('Done.'); }
    else if (d.no) gone[kind + d.no] = 1;
    else if (d.undo) { gone[kind + d.undo] = 1; say('Undone.'); }
    else if (d.run) { task(d.run).last = 'Looked just now, nothing to do'; }
    else if ('restart' in d) { stopped = false; say('Running again.'); }
    else if ('earnno' in d) earnNo = true;
    else if ('apply' in d) { addTask(prop, mayOf(prop)); prop = null; msgs.push(['it', 'Added.']); }
    else if ('drop' in d) { prop = null; msgs.push(['it', 'Left as it is.']); }
    else if (d.try) return talk(d.try);
    else return;
    draw();
  });
  box.addEventListener('change', e => {
    const d = e.target.dataset;
    if ('on' in d) on = e.target.checked;
    else if ('kind' in d) { kind = e.target.value; msgs = []; prop = null; open = null; }
    else if (d.may) task(d.may).may = e.target.value;
    else if ('limit' in d) limit[kind] = Number(e.target.value);
    else if (d.always) { e.target.checked ? always.add(d.always) : always.delete(d.always); return; }
    else return;
    draw();
  });
  box.addEventListener('submit', e => {
    e.preventDefault(); const i = e.target.querySelector('input'), t = i.value.trim(); if (!t) return i.focus();
    if ('talk' in e.target.dataset) return talk(t);
    addTask(t, mayOf(t)); if (which === 'A') open = tasks().at(-1).id; say(which === 'A' ? 'Added. Check when it looks and what it may do.' : 'Added: ' + M.words[mayOf(t)] + '.'); draw();
  });
  draw();
})();
