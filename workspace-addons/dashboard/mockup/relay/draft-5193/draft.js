/* Draft for ORCH-5193: one team sign-in for a connection, on the relay admin page. Not built. Sample data only.
   ?v=a (the side panel every shared tool has) or ?v=b (a page of its own); &show=ok, empty or problem.
   Runs the real portal (relay/web/portal.html) with demo data; only the panel of "acme-docs" is new. */
(async () => {
  const q = new URLSearchParams(location.search), v = q.get('v') === 'b' ? 'b' : 'a', state = ['ok', 'empty', 'problem'].includes(q.get('show')) ? q.get('show') : 'ok';
  const root = new URL('../../../../../', location.href), at = p => new URL(p, root).href;
  // This runs inside the portal's own config(), so it uses its helpers (el, sheet, sw, settingRow, blocks).
  const draft = function () {
    const V = '%V%', S = '%S%';
    const TOOLS = [['search_docs', 'Finds pages by words', true, 'The service says: only reads'], ['read_page', 'Opens one page with its comments', true, 'The service says: only reads'], ['list_spaces', 'Lists the areas the account can see', true, 'The service says: only reads'],
      ['write_page', 'Makes or changes a page', false, 'Can change things'], ['delete_page', 'Deletes a page', false, 'Can change things'], ['invite_user', 'Invites a person to an area', false, 'Can change things']];
    const GIVEN = ['Marketing', 'Pilatus', 'Sales'];
    const CALLS = [['12:41', 'Pilatus', 'search_docs', 'Done', 'success'], ['12:40', 'Pilatus', 'read_page', 'Done', 'success'], ['12:22', 'Sales', 'write_page', 'Refused: tool is off', 'warning'], ['11:58', 'Marketing', 'read_page', 'Cut: it may have happened', 'warning']];
    const teamLine = () => S === 'empty' ? 'Team account · not signed in yet' : S === 'problem' ? 'Team account · sign in again' : 'Team account · 3 of 6 tools on';
    const demo = (text) => () => toast(text);
    const b = (text, cls, say) => el('button', {type: 'button', class: cls || 'outline', onclick: demo(say || text)}, text);
    function parts() {
      const empty = S === 'empty', bad = S === 'problem';
      const note = bad ? el('div', {class: 'banner attn'}, el('div', {class: 'grow'}, el('b', {}, 'acme-docs asks for a new sign-in.'), ' Since today 09:12 helpers in 3 workspaces go on without it.'), b('Sign in again', 'primary')) : null;
      const account = el('section', {class: 'card', 'aria-label': 'Sign-in'}, el('div', {class: 'card-h'}, el('h2', {}, 'Sign-in')),
        settingRow('Who signs in', [el('span', {}, 'One team account'), el('div', {class: 'meta'}, 'Kept on this relay. No workspace ever holds it.')], [b('Change', 'ghost')]),
        empty ? settingRow('Account', [el('span', {class: 'muted'}, 'Nobody has signed in yet'), el('div', {class: 'meta'}, 'Use an account made for this, with few rights: every workspace you pick can do what it may do.')], [b('Sign in', 'primary')])
          : settingRow('Account', [el('span', {}, 'orch-team@acme.example'), el('div', {class: 'meta'}, bad ? 'Signed in 12 December · ran out today 09:12' : 'Signed in 12 December · renews by itself')], [b('Sign out', 'ghost')]));
      const tools = el('section', {class: 'card', 'aria-label': 'Tools'}, el('div', {class: 'card-h'}, el('h2', {}, 'Tools'), el('span', {class: 'meta'}, empty ? '' : '3 of 6 on')),
        empty ? el('div', {class: 'card-row'}, el('span', {class: 'grow muted'}, 'The tools show here after the sign-in. All start off.')) : null,
        bad ? el('div', {class: 'card-row'}, el('span', {class: 'grow'}, '2 tools changed on 27 December. Helpers still get the old description until you look.'), b('Look')) : null,
        empty ? null : TOOLS.map(([n, d, on, say]) => el('label', {class: 'card-row tool-switch'}, el('div', {class: 'grow'}, el('strong', {class: 'mono'}, n), el('div', {class: 'meta'}, d + ' · ' + say)), sw(on, 'Allow ' + n, demo(n + ' changed'), 't:' + n))));
      const who = blocks().map((bl, i) => el('section', {class: 'card tool-who ' + gClass(bl.g)}, el('div', {class: 'card-h'}, el('h2', {}, bl.g ? bl.g.name : 'No group'), el('span', {class: 'meta'}, (empty ? 0 : bl.ws.filter(w => GIVEN.includes(w.name)).length) + ' of ' + bl.ws.length)),
        bl.ws.map(w => el('label', {class: 'card-row tool-switch'}, el('div', {class: 'grow'}, w.name, w.name === 'Studio' ? el('div', {class: 'meta'}, 'Needs a newer orch first') : null), sw(!empty && GIVEN.includes(w.name), 'Give acme-docs to ' + w.name, demo(w.name + ' changed'), 'w:' + w.id, empty ? 'Sign in and turn a tool on first' : w.name === 'Studio' ? 'Needs a newer orch first' : null)))));
      const whoSay = el('p', {class: 'meta muted'}, empty ? 'Pick workspaces after you signed in and turned a tool on.' : 'Only the ones you turn on. A group never gets it by itself. Turning one off also stops its running calls.');
      const calls = el('section', {class: 'card', 'aria-label': 'Last calls'}, el('div', {class: 'card-h'}, el('h2', {}, 'Last calls'), el('span', {class: 'grow'}), empty ? null : b('All calls', 'ghost')),
        empty ? el('div', {class: 'card-row'}, el('span', {class: 'grow muted'}, 'No calls yet.')) : CALLS.map(([t, w, n, r, c]) => el('div', {class: 'card-row'}, el('div', {class: 'grow'}, w + ' · ', el('span', {class: 'mono'}, n), el('div', {class: 'meta'}, 'Today ' + t)), el('span', {class: 'chip ' + c}, r))),
        el('div', {class: 'card-row'}, el('span', {class: 'meta'}, 'Kept 90 days, without what was asked or answered.')));
      const stop = b('Stop for everyone', 'outline', 'Stopped for everyone'), remove = b('Remove connection', 'danger');
      return {note, account, tools, who, whoSay, calls, stop, remove};
    }
    function teamSheet(n) {
      const p = parts(), empty = S === 'empty', d = sheet(n, el('div', {class: 'stack'}, el('p', {class: 'muted'}, 'Connection · docs.acme.example'), p.note, p.account, p.tools, el('h3', {}, 'Who gets it'), p.whoSay, ...p.who, p.calls, el('div', {class: 'actions tool-sheet-actions'}, empty ? null : p.stop, p.remove)));
      return d;
    }
    function teamPage(n) {
      const p = parts(), empty = S === 'empty';
      show(el('header', {class: 'page-heading tools-head'}, el('div', {}, el('a', {class: 'page-back', href: '#config'}, '← Shared tools'), el('h1', {tabindex: '-1'}, n), el('p', {class: 'muted'}, 'Connection · docs.acme.example')), el('div', {class: 'actions'}, empty ? null : p.stop, p.remove)),
        p.note, el('div', {class: 'portal-columns'}, el('div', {class: 'stack'}, p.account, p.tools, p.calls), el('section', {class: 'stack'}, el('h2', {}, 'Who gets it'), p.whoSay, ...p.who)));
    }
    function itemSheet(kind, n) { return kind === 'mcp' && n === 'acme-docs' ? (V === 'b' ? teamPage(n) : teamSheet(n)) : plainSheet(kind, n); }
  };
  const code = draft.toString().replace(/^function \(\) \{/, '').replace(/\}$/, '').replace('%V%', v).replace('%S%', state);
  let page = await (await fetch(at('relay/web/portal.html'))).text();
  const swap = (from, to) => { if (!page.includes(from)) throw Error('The portal changed: ' + from.slice(0, 60)); page = page.replace(from, () => to); };
  for (const [from, to] of [['widgets.css', 'workspace/src/orch_ui/static/widgets.css'], ['style.css', 'relay/web/style.css'], ['look.css', 'relay/web/look.css'], ['look.js', 'relay/web/look.js'], ['kit.js', 'relay/web/kit.js']]) page = page.replaceAll('/admin/' + from, at(to));
  swap('<head>', '<head><link rel="stylesheet" href="' + at('workspace/src/orch_ui/static/tokens.css') + '">');
  swap("try{token=sessionStorage.getItem('orch_admin')||''}catch{}", "token='demo';");
  swap('<script src="' + at('relay/web/kit.js') + '">', '<script src="' + new URL('../portal-demo.js', location.href).href + '"></' + 'script><script src="' + at('relay/web/kit.js') + '">');
  page = page.replace('Private network only', 'Preview · demo data');
  swap(' function itemSheet(kind,n){', code + '\n function plainSheet(kind,n){');
  swap(":kind==='skills'?skillFacts(it):'';", ":kind==='skills'?skillFacts(it):kind==='mcp'?(n==='acme-docs'?teamLine():'Each workspace signs in'):'';");
  document.open(); document.write(page); document.close();
})().catch(e => { document.querySelector('[role=status]').textContent = 'Could not load the draft: ' + e.message; });
