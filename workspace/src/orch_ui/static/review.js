/* Review stack page module (15 Nov 2026). Built on UI.swipeDeck (widgets.js). Plain DOM, text only via textContent.
   Needs: components.js (UI.toast), icons.js, widgets.js, and widgets.css / components.css for the look.

   UI.reviewPage(host, api, o)   the page body: Waiting deck + Answered list. Returns {reload, destroy, show}.
                                 o.empty() may give other {title, text} for the empty deck (the page knows more).
       o: {nav (element that receives the Waiting / Answered buttons, else they sit above the deck),
           meta (element whose text becomes "Review · <workspace>" once api.workspace is known),
           poll (ms, default 5000, 0 = off), now (Date, tests),
           onChange (deck: called when the deck is built and after every move or answer; the dashboard's "All cards" list),
           compare (false: no Compare button, ticks or pair in the deck's lists; O-06, owner 28 Nov),
           startId (open at this card first, e.g. core:q:t_x:q2),
           group ('quick'|'short'|'time'|'answered': what shows first) and onGroup(name, '' = Waiting) so a page keeps it
           in its address (ORCH-4802),
           hold (ms an answer waits before it is saved, default 6000, a little longer than the Undo toast: Undo takes it back for real until then, ORCH-183),
           ticketHref (ticket id -> link; the Answered list links each card's ticket key and title),
           laterDays (item -> [{label, onPick(item)}] or null; ORCH-3005: a ticket's question card gets these days under
           its one Later, the page puts the ticket off until the day picked; ORCH-2431's "Not now" button is gone from the card),
           ticketPanel (ticket id -> link; ORCH-1804: every waiting card gets "Open ticket", which shows its ticket beside the deck),
           decisionFirst (true or a function: the decision-first card, ORCH-2182; see UI.swipeDeck).
           The three attention groups (ORCH-2184, Focused review C; W-038 improved 28 Nov, owner: "still add Waiting /
               Answered and add Quick look, Short decision and Take your time as well") are filters in the same row:
               Waiting N · Quick look N · Short decision N · Take your time N · Answered (each card's attention.group
               from orch review list; a card without a known group is a Short decision, never a Quick look). A group
               with 0 has no button. A group shows only its cards in the deck (and in o.onChange's deck, so the page's
               list follows); Waiting shows all again (also Esc in the deck). When the group's last card is answered:
               "What you decided", "Still waiting:", "Next: <group>" and "All waiting". Groups only order the cards:
               nothing is answered by itself. page.group is the group shown ('' = all).
           moreItems (item -> [{label, icon, href, onClick, key}], ORCH-2185 Focused review D): the page's own rows in a
               decision-first card's More menu (the dashboard: Ask about this, Watch the helper),
           liveButton (item -> {label, onClick} or null, ORCH-6882): a button on the card, see UI.swipeDeck}
   UI.cardShown(card, o)       the pictures of a card as small tiles (the ticket page shows them with the question). o: {fileUrl}
   UI.answerRecord(entry, o)   one answer record (under the ticket questions and the Answered list). o: {fileUrl, now, ticketHref, showTicket (false on the ticket's own page)}
   UI.reviewViewer(shots, i, o) one tile of a card, large (a click or Enter on a tile opens it)
   UI.appliesNow(entries, o)   the "What applies now" block (null when nothing was answered yet)
   UI.reviewFetchApi(base, f)    the api for pages served by orch itself: same-origin /api/stack, /api/answered,
                                 /api/answer, /api/file (f = fetch, for tests); api.decisionFirst follows /api/stack's
                                 decision_first (ORCH-2187), for o.decisionFirst
   UI.review                     pure helpers (mapCard, verdictWord, fmtTime) for tests

   api (what the page needs; the dashboard passes its own):
     stack()    -> Promise<[card]>      card = one row of `orch review list --json` (null: not read yet, the page keeps what it shows):
                  {id, ticket, key, card:{kind,title,why,need,then,blocked,ok_label,open,preview}, digest, since,
                   joint ({key, name, noun, words}: a ticket's same-worded questions share a key and are one card with a row
                   each and one answer for all, or one opened to answer it alone, ORCH-5197),
                   text (the question, shown on the card), group (cards that belong together), recommended,
                   one_tap (a plain reversible question: tapping its named answer answers it, ORCH-1847)}
                  card.files: [{name, type:'img'|'page'|'file', ref}] the result's own files (a Check card); api.fileUrl gives their URL
                  answers: [{label, picked}] the card's own answer buttons (the dashboard sets them for a Factory start and a stuck card)
                  href: '#ticket/<id>' a link inside the page: the card's Open button, same tab (a stuck card)
                  card.kind 'stuck' (ORCH-1108): work that stopped (Home's rows); only its own buttons answer it, no Looks good / Don't do
                  card.hint: one plain line in the card's foot saying what its own buttons do (a stuck card)
                  card.no_label: the word of the "no" button; card.no_words: true = "no" opens the Comment sheet and needs
                  words, as a Check's Send back (the dashboard's Factory draft card: Ask for changes, ORCH-479)
                  preview refs are "reviewed/<sha12>/<name>" files; the page asks api.fileUrl for them
     answered() -> Promise<[entry]>     entry = {id, ticket, ticket_key, ticket_title, text, key, card, shown:{digest,copy,files}, at, by, via,
                  decision:{action:approve|use|use_with_changes|send_back|dont|none_of_these, picked, allows,
                  changes:[str], words:{text, voice:[{text,secs}]}, pins:[{n,on,x,y,text}], summary, replaces, replaced_by}}
     answer({id, digest, verdict:'ok'|'no'|'talk', picked, note}) -> Promise<{ok, error?:{code,message}}>
                  note = {text, pins:[{n,on,x,y,text}]} when the person wrote words or marked spots
     note({id, ticket, text, files}) -> Promise<{ok, error?}>   optional: "Add note" on the Comment sheet; saves words (and files) on the ticket, the card stays
     attach({ticket, files}) -> Promise<{ok, names?, error?}>   optional (ORCH-422): puts the Comment sheet's screenshots, files and
                  voice notes on the ticket before Send back is saved; its names are added to the note. api.box = the
                  sheet's UI.composer options (accept, maxFiles, maxBytes, voice). files = [{name, size, type, url (data URL)}]
     run({id, digest, confirmed}) -> Promise<{ok, exit, output, error?}>   optional (ORCH-848): Run it now on a run card (card.kind 'run',
                  card.run {command, cwd, class, changes, undo}; the row also has phone_run and run_last, and for a sign-in run_terminal and
                  run_login, ORCH-865). It answers the card itself; a sign-in's run opens the terminal (api.showTerminal(id) opens it again;
                  api.typing(row) -> {on, set, watch}: the card's "Turn on typing to sign in here" switch).
     runStop({id}) / runSaid({id, digest, worked}) -> Promise<{ok, error?}>   optional (ORCH-7015): Stop or Cancel of a command in the
                  card's own terminal; how it went in the person's words (I ran it, It worked anyway, It did not work).
     ranOf({id}) -> Promise<{at, exit, output}|null>   optional (ORCH-7015): how a card that left the stack while its command ran was
                  answered (null: another way); ranDone(item): the person pressed Next card on it
     discard({id, digest}) -> Promise<{ok, error?}>   optional (ORCH-3443): the card's Discard closes a question that no longer
                  matters (it waits o.hold ms for Undo, as an answer does); canDiscard(item) -> bool says which cards get it
     fileUrl(card, ref) -> string       URL of one reviewed file of that card or entry
     settled(item)  optional (ORCH-6431): the answer was refused because the card is decided already: it stays away (default: release)
     hold(item, verdict) / release(item)  optional (ORCH-548): an answer was made (it waits o.hold ms for Undo, then
                  saves) / it was taken back (Undo) or not saved. The dashboard shows a Looks good ticket as Done meanwhile.
   answer() error code 'decided': the Test results card, or a question (ORCH-921), was decided elsewhere; the message says who and when.
   A rejected stack()/answered() with error.code 'needs_person' (or 401/403) shows the plain sign-in state. */
(()=>{'use strict';const UI=window.UI=window.UI||{};
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n};
const KIND={draft:['Draft','page'],check:['Review','check'],link:['Publish','link'],choice:['Choose','cards'],plan:['Plan','note'],run:['Run','code'],stuck:['Blocked','pause']};
/* The kinds of card in four families (owner's pick R3 B, 25 Nov 2026; orch/cardkinds.py names them on every
   stack item as card_kind {family, kind, name, lane}). A card without one (a page's own card: stuck, a Factory draft)
   gets its lane from its plain kind. Lanes are the list's groups, in order (R2 A): what holds up work first. */
const CARD_ICON={question:'comment',choice:'cards',before_after:'compare',pictures:'image',document:'file',result:'file',ideas:'file',changed_words:'diff',numbers:'chart',test_results:'check',check_result:'check',put_live:'link',run_it:'code',try_yourself:'user',stuck:'pause'};
const LANES={holds_up:'Holds up work now',click:'Put it live',help:'Try it yourself',look:'Look at the result',proposed:'Checked by the Reviewer'};
const LANE_ORDER=Object.keys(LANES);
const WAITS={work:'Work waits',result:'Look at the result',can_wait:'Can wait'};
const waitsRank=it=>Math.max(0,Object.keys(WAITS).indexOf(it.waits));
/* ORCH-5059: the line under each of the three numbers names what waits, from the same facts: cards = [{holds, key}] of one group */
const andList=a=>a.length<2?a.join(''):a.slice(0,-1).join(', ')+' and '+a[a.length-1];
const waitsLine=(group,cards)=>{const keys=[...new Set((cards||[]).map(c=>c.key).filter(Boolean))];
 if(group==='result')return !cards.length?'No result waits.':!keys.length?'Finished work for you to look at.':(keys.length>3?keys.slice(0,3).join(', ')+' and '+(keys.length-3)+' more':andList(keys))+'.';
 if(group==='can_wait')return cards.length?'Nothing else waits on these.':'Nothing is put off.';
 if(!cards.length)return 'Nothing holds up work.';
 const prs=new Set(),tickets=new Set(),tasks=new Set(),asked=new Set(),parts=[];const many=new Map();let release=false,stopped=0;
 cards.forEach((c,i)=>{const h=String(c.holds||''),w=h.replace(/^holds /,'');if(h==='holds a release')release=true;else if(h==='work stopped')stopped++;else if(h.endsWith(' waits'))asked.add(h.slice(0,-6));else if(h==='holds a task')tasks.add(c.key||i);else if(/^#[0-9]+$/.test(w))prs.add(w);else if(/^[0-9]+ tickets$/.test(w))many.set(c.key||i,parseInt(w,10));else if(h.startsWith('holds '))tickets.add(w)});
 const nt=tickets.size+[...many.values()].reduce((a,b)=>a+b,0);
 if(release)parts.push('releases');
 if(prs.size)parts.push(prs.size===1?'pull request '+[...prs][0]:prs.size+' pull requests');
 if(nt)parts.push(nt===1&&tickets.size?[...tickets][0]:nt+' waiting tickets');
 if(tasks.size)parts.push('open tasks on '+(tasks.size===1?'1 ticket':tasks.size+' tickets'));
 if(asked.size)parts.push(asked.size===1?(n=>n==='another workspace'?n:'the workspace '+n)([...asked][0]):asked.size+' other workspaces');
 if(stopped)parts.push('stopped work');
 const s=andList(parts);return s?s[0].toUpperCase()+s.slice(1)+'.':'Answer these first.'};
const PLAIN_LANE={choice:'holds_up',stuck:'holds_up',link:'click',run:'help'};
/* ORCH-4902 (owner picked A, 22 Dec): finished results orch suggests closing, with nothing to look at (`closes_in_list` of
   `orch review list`), stand as one card with a row per ticket when two or more wait. The items keep their own id and digest:
   closing the list answers each one, the same way its own card does. apart: ids the person took out to look at. */
const LIST_ID='core:results';
const foldResults=(items,apart)=>{const inList=it=>it.kind==='check'&&!!it.inList&&!(apart&&apart.has(it.id)),rows=items.filter(inList),n=rows.length;if(n<2)return items;
 const tested=rows.every(r=>r.inList.tested),list={id:LIST_ID,kind:'results',cardKind:'',kindLabel:'Results',icon:'check',lane:'look',laneName:LANES.look,ticket:n+' tickets',title:n+' results are ready to close',listTitle:n+' results ready to close',
  why:(tested?'For each one, everything you asked for is done and tested.':'For each one, every step is done, with evidence.')+' None has a picture to look at.',
  rows:rows.map(r=>Object.assign({},r,{got:r.inList.got})),digest:rows.map(r=>r.id+'@'+r.digest).join('|'),okLabel:'Close all '+n,noLabel:'One by one',suggest:'ok',
  left:{tone:'ok',title:'All steps are done on all '+n,text:'Every step has its evidence.'},then:'The '+n+' tickets are done. Nothing else starts. You can undo it.',noThen:'Opens that one as its own card, to comment or keep it working.',
  attention:{group:'quick',name:GROUPS.quick,why:'finished, nothing to look at'},files:[],links:[],answers:[],parts:[],openParts:[],facts:[],ideas:[],text:'',waits:rows[0].waits||'',holds:'',raw:{waits:(rows[0].raw||{}).waits}};/* waits: it stands where its results stand (ORCH-5059) */
 const at=items.indexOf(rows[0]);return items.filter(it=>!rows.includes(it)||it===rows[0]).map((it,i)=>i===at?list:it)};
/* the cards an item answers: a joint card its questions (ORCH-5197), the list of results its tickets, else itself. weigh: how
   many waiting things it stands for, so every number on the page stays the menu badge's; total: of several items */
const members=it=>it&&Array.isArray(it.joint)?it.joint:it&&Array.isArray(it.rows)&&it.rows.length?it.rows:[it];
const weigh=it=>members(it).length,total=items=>items.reduce((n,it)=>n+weigh(it),0);
const cardKindOf=c=>{const ck=c&&c.card_kind&&typeof c.card_kind==='object'?c.card_kind:null,k=(c&&c.card||{}).kind,kd=KIND[k]||[k||'Review','file'];
 if(ck&&typeof ck.name==='string'&&ck.name&&LANES[ck.lane])return {name:ck.name.slice(0,40),icon:CARD_ICON[ck.kind]||kd[1],lane:ck.lane,kind:CARD_ICON[ck.kind]?ck.kind:''};
 return {name:kd[0],icon:kd[1],lane:PLAIN_LANE[k]||'look',kind:''}};
const laneRank=it=>{const i=LANE_ORDER.indexOf(it&&it.lane);return i<0?0:i};
/* ORCH-2184: attention groups (orch/attention.py). An item without a known group is a Short decision, never a Quick look */
const GROUPS={quick:'Quick look',short:'Short decision',time:'Take your time'},GROUP_ORDER=Object.keys(GROUPS),ROUND=5;
const attentionOf=c=>{const a=c&&c.attention&&typeof c.attention==='object'?c.attention:null,g=a&&GROUPS[a.group]?a.group:'short';return {group:g,name:GROUPS[g],why:a&&g===a.group&&typeof a.why==='string'?a.why.slice(0,120):''}};

/* ---------- time: "today 09:12", "yesterday 17:05", "Thu 16:05", "12 Nov" ---------- */
const pad=n=>String(n).padStart(2,'0');
const toDate=v=>{if(v==null||v==='')return null;const d=typeof v==='number'?new Date(v<1e12?v*1000:v):new Date(v);return isNaN(d)?null:d};
const fmtTime=(v,now)=>{const d=toDate(v);if(!d)return '';now=now||new Date();const day=x=>new Date(x.getFullYear(),x.getMonth(),x.getDate()).getTime();
 const diff=Math.round((day(now)-day(d))/864e5),hm=pad(d.getHours())+':'+pad(d.getMinutes());
 if(diff===0)return 'today '+hm;if(diff===1)return 'yesterday '+hm;
 if(diff>1&&diff<7)return ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'][d.getDay()]+' '+hm;
 return d.getDate()+' '+['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][d.getMonth()]};
/* a deadline ahead: "today 09:00", "tomorrow 09:00", "Fri 09:00", else the day; one that passed reads as fmtTime */
const fmtDue=(v,now)=>{const d=toDate(v);if(!d)return '';now=now||new Date();const day=x=>new Date(x.getFullYear(),x.getMonth(),x.getDate()).getTime(),ahead=Math.round((day(d)-day(now))/864e5),hm=pad(d.getHours())+':'+pad(d.getMinutes());
 if(ahead<=0)return fmtTime(d,now);if(ahead===1)return 'tomorrow '+hm;if(ahead<7)return ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'][d.getDay()]+' '+hm;return fmtTime(d,now)};

/* "today", "yesterday", "on 21 Nov": the day a person's quoted words are from (ORCH-2183) */
const fmtDay=(v,now)=>{const d=toDate(v);if(!d)return '';now=now||new Date();const day=x=>new Date(x.getFullYear(),x.getMonth(),x.getDate()).getTime(),diff=Math.round((day(now)-day(d))/864e5);
 if(diff===0)return 'today';if(diff===1)return 'yesterday';return 'on '+d.getDate()+' '+['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][d.getMonth()]};
const SAID_WHO=new Set(['you','person','rule']),SAID_STALE=new Set(['gone','changed','goal','newer']);
/* orch's copy of a person's words (`said` in review list): who, the day, the words; out of date by gone/changed has no words */
/* ORCH-4983: each line's own answers (c.idea_words), only when they fit the lines one to one */
const mapIdeaWords=c=>{const w=c.idea_words,n=Array.isArray(c.ideas)?c.ideas.length:0;return Array.isArray(w)&&n>0&&n<=12&&w.length===n&&c.ideas.every(x=>typeof x==='string'&&x.trim())&&w.every(a=>Array.isArray(a)&&a.length>1&&a.length<4&&a.every(x=>typeof x==='string'&&x))?w:undefined};
const mapSaid=(s,now)=>{if(!s||typeof s!=='object'||!SAID_WHO.has(s.who))return undefined;const stale=SAID_STALE.has(s.stale)?s.stale:'';
 const words=typeof s.words==='string'&&!(stale==='gone'||stale==='changed')?s.words.slice(0,163):'';
 return {who:s.who,name:typeof s.name==='string'?s.name.slice(0,60):'',src:s.src==='history'?'history':s.src==='rules'?'rules':'chat',day:fmtDay(s.at,now),words,stale}};

/* ---------- card JSON -> the widget's item ---------- */
const refOf=p=>p&&(p.src||p.ref||p.file);
const mapPreview=(p,c,api)=>{if(!p||typeof p!=='object')return {type:'doc'};const q=Object.assign({},p);
 if(q.type==='page'||q.type==='img'){const r=refOf(p);q.src=r?api.fileUrl(c,r):'';delete q.ref;delete q.file}
 if(q.type==='compare'){q.before=mapPreview(p.before,c,api);q.after=mapPreview(p.after,c,api)}
 if(q.type==='options'){q.options=(p.options||[]).map(op=>Object.assign({},op,{preview:op.preview?mapPreview(op.preview,c,api):undefined,suggested:!!(op.suggested||(c&&c.recommended&&c.recommended===op.id))}));
  /* ORCH-3400 / ORCH-4241: the helper's reason (`because` of a stack row) shows under the suggested option, as its own
     "Suggested because" line; never in place of the option's own words */
  {const why=c&&typeof c.because==='string'?c.because.trim().slice(0,300):'';if(why)q.options.forEach(op=>{if(op.suggested)op.why=why})}if(p.before)q.before=mapPreview(p.before,c,api);
  /* ORCH-4241: a file about the whole question sits once above the options */if(p.file&&typeof p.file==='object')q.file=mapPreview(p.file,c,api);else delete q.file
  /* ORCH-3005: plain choices (no pictures, no Today) list the suggested one first, as Home and the ticket page do
     (QuestionCard); lettered options with pictures keep A, B, C in order */
  if(!p.before&&!q.options.some(op=>op.preview))q.options.sort((a,b)=>Number(!!b.suggested)-Number(!!a.suggested))}
 return q};
const mapFiles=(fs,c,api)=>(Array.isArray(fs)?fs:[]).filter(f=>f&&typeof f.ref==='string'&&typeof f.name==='string'&&f.name).slice(0,24)/* the card shows 5 and a "+N more" tile (ORCH-421) */
 .map(f=>({label:f.name.slice(0,80),type:f.type==='img'||f.type==='page'||f.type==='pdf'?f.type:/\.pdf$/i.test(f.name)?'pdf':'file',src:api.fileUrl(c,f.ref)||''})).filter(f=>f.src);/* a PDF tile shows its first page (ORCH-477) */
const safeOpen=u=>typeof u==='string'&&/^https?:\/\//i.test(u)?u:undefined;
const safeHere=u=>typeof u==='string'&&/^#[A-Za-z0-9/_%?=&.-]{1,300}$/.test(u)?u:undefined;/* a link inside the same page (#ticket/<id>), opened in the same tab */
/* R6 A (owner, 25 Nov): a finished-work card says what changed as its title (the helper's first summary sentence, orch's
   headline); the ticket's name stays in the card's quiet line. The headline is then not shown twice. */
/* ORCH-2521: a headline in a helper's own shorthand (a pull request number, a port, an item code such as "O-02") is no
   title for the person; the card keeps the ticket's name as its title then and the headline stays inside the card */
const SHORTHAND=/\b(?:PR|[Pp]ull request)\s*#?\d+|#\d{2,}\b|(?:localhost|127\.0\.0\.1)?:\d{4,5}\b|(?<![A-Za-z0-9-])[A-Z]{1,3}-\d{1,3}\b/;
const plainHead=h=>h&&!SHORTHAND.test(h)?h:'';
const resultTitle=k=>k.kind==='check'&&k.preview&&typeof k.preview.headline==='string'?plainHead(k.preview.headline.trim()).slice(0,200):'';
/* ORCH-4241: a check card's Done-when parts (review.check_parts): asked, got, proof chips, state ok | fail | missing */
const mapParts=ps=>(Array.isArray(ps)?ps:[]).filter(x=>x&&typeof x.asked==='string'&&x.asked).slice(0,12).map(x=>({asked:x.asked.slice(0,200),got:typeof x.got==='string'?x.got.slice(0,300):'',state:x.state==='ok'||x.state==='fail'?x.state:'missing',
 proof:(Array.isArray(x.proof)?x.proof:[]).filter(c=>c&&typeof c.text==='string'&&c.text).slice(0,3).map(c=>({text:c.text.slice(0,60),tone:['ok','bad','info','warn'].includes(c.tone)?c.tone:'info'}))}));
const mapCard=(c,api,now)=>{const wt=c.waits&&WAITS[c.waits.group]?c.waits:null;/* ORCH-5059: the list groups by what really waits when the core says it */const k0=c.card||{},head=resultTitle(k0),k=head?Object.assign({},k0,{title:head,preview:Object.assign({},k0.preview,{headline:undefined})}):k0,ck=cardKindOf(c),cw=compareWords(ck.kind,k0),pr=c.proposal&&typeof c.proposal==='object'&&(c.proposal.verdict==='accept'||c.proposal.verdict==='back')?c.proposal:null;
 return {id:c.id,kind:k.kind,cardKind:ck.kind,kindLabel:ck.name,icon:ck.icon,lane:ck.lane,openParts:(Array.isArray(k.open_parts)?k.open_parts:[]).filter(x=>x&&typeof x.asked==='string'&&x.asked).slice(0,5).map(x=>({asked:x.asked.slice(0,200),got:typeof x.got==='string'?x.got.slice(0,300):''})),parts:mapParts(k.parts),laneName:wt?WAITS[wt.group]:LANES[ck.lane],waits:wt?wt.group:'',holds:wt&&typeof wt.holds==='string'?wt.holds.slice(0,60):'',proposal:pr?{verdict:pr.verdict,why:typeof pr.why==='string'?pr.why.slice(0,300):''}:undefined,ticket:c.ticket_key||(/^(q[0-9]+|review)$/.test(c.key||'')?c.ticket:c.key)||c.ticket,ticketId:c.ticket,ticketTitle:c.ticket_title,reviewerAsk:k.kind==='check'&&typeof k0.ask==='string'&&!!k0.ask.trim(),about:c.about,task:c.task,when:fmtTime(c.since,now),need:k.need,title:k.title||'Review',
  why:k.why,hint:typeof k.hint==='string'?k.hint.slice(0,300):'',okLabel:cw?cw[0]:k.ok_label,then:k.then,noThen:typeof k.no_then==='string'?k.no_then.slice(0,200):'',checkSuggest:k.kind==='check'&&(k.suggest==='ok'||k.suggest==='no'||k.suggest==='wait')?k.suggest:undefined,left:k.kind==='check'&&k.left&&typeof k.left.title==='string'?{tone:k.left.tone==='bad'?'bad':k.left.tone==='warn'?'warn':'ok',title:k.left.title.slice(0,80),text:typeof k.left.text==='string'?k.left.text.slice(0,300):'',fill:typeof k.left.fill==='string'?k.left.fill.slice(0,600):'',icon:k.left.icon==='list'?'list':undefined}:undefined,blocked:typeof k.blocked==='string'?k.blocked:'',open:safeOpen(k.open),href:safeHere(c.href),preview:mapPreview(k.preview,c,api),digest:c.digest,raw:c,run:k.kind==='run'&&k.run&&typeof k.run==='object'?k.run:undefined,noLabel:typeof k.no_label==='string'&&k.no_label?k.no_label.slice(0,40):cw?cw[1]:undefined,noWords:k.no_words===true,phoneRun:c.phone_run===true,runLast:c.run_last&&typeof c.run_last==='object'?c.run_last:undefined,runTerminal:c.run_terminal===true,runHere:c.run_here===true,runLeft:c.run_left&&typeof c.run_left==='object'?c.run_left:undefined,runLogin:c.run_login&&typeof c.run_login==='object'?c.run_login:undefined,
  inList:c.closes_in_list&&typeof c.closes_in_list==='object'?{got:typeof c.closes_in_list.got==='string'?c.closes_in_list.got.slice(0,200):'',tested:c.closes_in_list.tested===true}:undefined,attention:attentionOf(c),due:typeof c.due==='string'&&toDate(c.due)?c.due:'',text:typeof c.text==='string'?c.text:'',whole:typeof c.whole==='string'?c.whole:'',ifWait:typeof c.if_wait==='string'?c.if_wait.slice(0,200):'',arrived:typeof c.arrived==='string'?c.arrived.slice(0,200):'',said:mapSaid(c.said,now),facts:(Array.isArray(c.facts)?c.facts:[]).filter(f=>typeof f==='string'&&f.trim()).slice(0,4).map(f=>f.slice(0,200)),ideas:(Array.isArray(c.ideas)?c.ideas:[]).filter(f=>typeof f==='string'&&f.trim()).slice(0,12).map(f=>f.slice(0,200)),ideaWords:mapIdeaWords(c),links:(Array.isArray(c.links)?c.links:[]).map(l=>l&&{label:String(l.label||'').slice(0,60),url:safeOpen(l.url)}).filter(l=>l&&l.label&&l.url).slice(0,5),group:typeof c.group==='string'?c.group:'',files:mapFiles(k.files,c,api),answers:(Array.isArray(c.answers)?c.answers:[]).filter(x=>x&&typeof x.label==='string'&&typeof x.picked==='string'&&x.label&&x.picked).slice(0,4).map(x=>({label:x.label.slice(0,40),picked:x.picked})),suggest:k.kind!=='choice'&&(c.recommended==='ok'||c.recommended==='no')?c.recommended:undefined,oneTap:c.one_tap===true&&k.kind==='choice',phoneMissing:Number.isInteger(c.phone_missing)&&c.phone_missing>0?Math.min(c.phone_missing,99):0}};

/* ORCH-7038: a comparison is answered in its own words, here and in the chat; a label the helper chose stays */
const COMPARE_WORDS={before_after:['Use it','Keep the old one'],changed_words:['Use the new words','Keep the old']};
const TRY_WORDS=['It works','It does not work'];/* ORCH-7039: orch ask --try */
const compareWords=(kind,k)=>kind==='try_yourself'&&k.kind==='draft'?TRY_WORDS:COMPARE_WORDS[kind]&&!['check','link','run','choice'].includes(k.kind)&&(!k.ok_label||k.ok_label==='Looks good')?COMPARE_WORDS[kind]:null;

/* ---------- one card for a ticket's same-worded questions (ORCH-5197, owner picked A on ORCH-5059) ----------
   orch marks them (`joint` {key, name, noun, words} of a stack row, orch/jointcards.py: a program's rule); here they become
   one item with item.joint = its questions, each a whole item with its own id and digest. One answer goes to each of
   them on its own, through api.answer; an item in `alone` was opened to be answered by itself. */
const jointOf=it=>{const j=it&&it.raw&&it.raw.joint;return j&&typeof j.key==='string'&&j.key&&j.words&&Array.isArray(j.words.text)&&j.words.text.every(x=>typeof x==='string')?j:null};
const jointWords=(ms,name)=>{const j=jointOf(ms[0]),p=Array.isArray(j.words[name])?j.words[name]:[''],names=[...new Set(ms.map(m=>jointOf(m).name))];
 /* at the start of a sentence or after "is" the verb is about one thing: "Each of 4 pull requests has a problem" */
 const one=String(names[0]).replace(/^Pull request /,x=>x.toLowerCase()),many=names.length+' '+j.noun+'s';
 const s=p.reduce((a,b)=>a+(names.length===1?one:(/(?:^|[.?!:]\s+|\b(?:is|was|has|does)\s+)$/i.test(a)?'each of ':'')+many)+b).trim();return s?s[0].toUpperCase()+s.slice(1):''};
/* a row: what the question is about and its facts, all of them: what differs must be seen before one answer goes to all.
   Only the address of the very pull request or issue the row names is left out, when every row's is in one repository. */
const ownAddress=(m,f)=>{const n=/^(Pull request|GitHub issue) #(\d+)(?: of (\S+))?$/.exec(jointOf(m).name||''),u=/^(?:(?:Pull request|(?:GitHub )?[Ii]ssue): ?)?https:\/\/github\.com\/([\w.-]+\/[\w.-]+)\/(pull|issues)\/(\d+)$/.exec(f.trim());
 return n&&u&&u[3]===n[2]&&(u[2]==='pull')===(n[1]==='Pull request')&&(!n[3]||n[3]===u[1])?u[1]:''};
const jointRows=ms=>{const repos=new Set(ms.flatMap(m=>(m.facts||[]).map(f=>ownAddress(m,f)).filter(Boolean)));
 return ms.map(m=>{const facts=(m.facts||[]).filter(f=>repos.size!==1||!ownAddress(m,f)),name=jointOf(m).name||'';return {name,text:facts.join(' \u00b7 ')||(name?'':'Asked '+m.when)}})};
const jointItem=ms=>{const f=ms[0],text=jointWords(ms,'text'),why=jointWords(ms,'because'),pv=Object.assign({},f.preview,{options:((f.preview||{}).options||[]).map(op=>op.suggested&&why?Object.assign({},op,{why}):op)});
 return Object.assign({},f,{id:'joint:'+jointOf(f).key,digest:ms.map(m=>m.id+'@'+m.digest).join('|'),joint:ms,jointRows:jointRows(ms),title:text,text,ifWait:jointWords(ms,'if_wait'),arrived:(ms.find(m=>m.arrived)||f).arrived,facts:[],preview:pv,oneTap:false})};
const joinItems=(items,alone)=>{const by=new Map(),all=new Map();items.forEach(it=>{const j=jointOf(it);if(!j)return;all.set(j.key,(all.get(j.key)||0)+1);if(!(alone&&alone.has(it.id)))by.set(j.key,(by.get(j.key)||[]).concat(it))});
 return items.flatMap(it=>{const j=jointOf(it);if(!j)return [it];if(alone&&alone.has(it.id))return [all.get(j.key)>1?Object.assign({},it,{jointAll:all.get(j.key)}):it];
  const ms=by.get(j.key);return ms.length<2?[it]:ms[0]===it?[jointItem(ms)]:[]})};

/* ---------- Answers: words, pill, record ---------- */
/* own words on a question (options, or a plain one without a card) are the answer, not a send-back; the same rule as review.own_words (ORCH-5102) */
const ownWords=e=>{const k=e.card||{};return (e.decision||{}).action==='send_back'&&(k.kind?k.kind==='choice':!Array.isArray(e.ideas))};
/* ORCH-4896 (owner, 22 Dec): one name for the click that puts something live, on the button, in the strip and in Answered;
   the stored answer keeps the card's own label. Another label of a link card ("Send it") stays. */
const liveWord=(w,link)=>/^merge$/i.test(w)||(link&&/^(looks good|publish)$/i.test(w))?'Put it live':w;
const verdictWord=e=>{const d=e.decision||{},k=e.card||{},n=(d.changes||[]).length;
 switch(d.action){
  case 'use':return 'Use '+d.picked;
  case 'use_with_changes':return 'Use '+d.picked+' with '+n+(n===1?' change':' changes');
  case 'send_back':return ownWords(e)?'Answered in your words':k.kind==='check'?(k.no_label||'Keep working'):'Sent back for changes';
  case 'none_of_these':return 'None of these';
  case 'dont':{const cw=compareWords((e.card_kind||{}).kind,k);return k.kind==='check'?(k.no_label||'Keep working'):cw?cw[1]:"Don't do"}
  /* ORCH-4884: an ideas answer says how it was sorted, in the words of the Undo strip */
  case 'approve':if(d.picks&&UI.picksWord)return UI.picksWord(d.picks);/* ORCH-4983: lines with their own answers */
   if(d.ideas&&UI.ideasWord){const s=d.ideas,c=w=>(Array.isArray(s[w])?s[w].length:0);return UI.ideasWord(s,c('keep')+c('no')+c('later'))}{const cw=compareWords((e.card_kind||{}).kind,k);if(cw)return cw[0]}return liveWord(d.allows||k.ok_label||'Looks good',k.kind==='link');
  default:return d.summary||'Answered'}};
const verdictClass=e=>{const a=(e.decision||{}).action;return a==='dont'||a==='none_of_these'?'no':a==='send_back'?'talk':'ok'};

/* A preview with nothing in it (no picture, page, table or words) gets no tile: no empty "Reviewed" box. */
const hasContent=pv=>!!pv&&(((pv.type==='img'||pv.type==='page')&&!!refOf(pv))||(pv.type==='table'&&(pv.rows||[]).length>0)||!!pv.heading||(pv.paras||[]).some(x=>String(x||'').trim()));
const thumbs=(e,o)=>{const k=e.card||{},p=k.preview||{},d=e.decision||{},out=[];
 const urlOf=pv=>{const r=refOf(pv);return r&&o.fileUrl?o.fileUrl(e,r):''};
 const content=(pv,label)=>{const w=el('span','opt-thumb');
  if(!pv)return w;
  if(pv.type==='img'||pv.type==='page'){const u=urlOf(pv);
   if(pv.type==='img'){const i=el('img');i.src=u;i.alt=pv.alt||label||'';i.draggable=false;w.append(i)}
   else{const f=el('iframe');f.src=u;f.title=pv.title||label||k.title||'Reviewed page';f.setAttribute('sandbox','');f.tabIndex=-1;f.loading='lazy';w.append(f)}}
  else if(pv.type==='table'){const t=el('div','doc');t.append(el('h4','',(pv.cols||[]).join(' · ')));(pv.rows||[]).slice(0,3).forEach(r=>t.append(el('p','',r.join(' · '))));w.append(t)}
  else{const t=el('div','doc');if(pv.status&&pv.status.text)t.append(el('p','',pv.status.text));if(pv.heading)t.append(el('h4','',pv.heading));(pv.paras||[]).slice(0,2).forEach(x=>t.append(el('p','',x)));(pv.rows||[]).slice(0,3).forEach(r=>r&&r.title&&t.append(el('p','',r.title)));w.append(t)}
  return w};
 /* every tile is a button: a click or Enter opens the picture large (UI.reviewViewer), with the card's other tiles a step away */
 const shot=(label,pv,on,taken,dim)=>{const b=el('button','decision-shot'+(taken?' taken':'')+(dim?' dim':''));b.type='button';b.dataset.on=on;
  const w=content(pv,label),cap=el('span');cap.append(el('b','',label));b.append(w,cap);b.setAttribute('aria-label','Open '+label+' large');
  if(window.icon){const z=el('span','decision-open');z.setAttribute('aria-hidden','true');const t=document.createElement('template');t.innerHTML=window.icon('expand',14);z.append(t.content);w.append(z)}
  const me={b,w,on,taken:!!taken,label,pv,src:pv&&(pv.type==='img'||pv.type==='page')?urlOf(pv):''};out.push(me);
  b.addEventListener('click',()=>UI.reviewViewer(out.map(x=>({label:x.label,preview:x.pv,src:x.src})),out.indexOf(me),{title:k.title||e.ticket_title||''}));return b};
 if(p.type==='options'&&p.before)shot('Today',p.before,'before');
 /* options with no picture (a plain question): no empty tiles, the verdict already names the pick */
 if(p.type==='options'){if(p.before||(p.options||[]).some(op=>op.preview))(p.options||[]).forEach(op=>shot((op.id&&op.id!==op.title?op.id+' · ':'')+(op.title||op.id)+(op.suggested?' (suggested)':''),op.preview,'option '+op.id,d.picked===op.id,d.picked&&d.picked!==op.id))}
 else if(p.type==='compare'){shot('Before',p.before,'before');shot('After',p.after,'after')}
 else if(hasContent(p))shot(k.title||e.ticket_title||'Reviewed',p,'');
 /* pins sit on the thumbnail they were set on (else the taken one, else the first) */
 (d.pins||[]).forEach((pn,i)=>{const t=out.find(x=>x.on&&(x.on===pn.on||x.on==='option '+pn.on))||out.find(x=>x.taken)||out[0];
  if(!t)return;const s=el('span','swipe-pin');s.style.left=pn.x+'%';s.style.top=pn.y+'%';s.title=pn.text||'';s.append(el('span','',String(pn.n||i+1)));t.w.append(s)});
 return out.map(x=>x.b)};

/* UI.reviewViewer(shots, index, o): one picture of a Review card, large (owner 17 Nov: "just use more of the screen").
   shots: [{label, preview, src, open}]; o: {title}. A result's own files open here too (ORCH-477): a PDF in the
   browser's own view without its toolbar, any other file with a plain line; "Open in new tab" (shot.open) stays inside. A native dialog through the shared overlay (× Close, Esc,
   focus back to the tile). A picture fits the width and a tall one scrolls, so it can be read in full; a page fills the
   dialog in a sandboxed frame; words show in full in short lines. ← → (and Previous / Next) go to the card's other tiles. */
UI.reviewViewer=(shots,index,o)=>{o=o||{};shots=(shots||[]).filter(Boolean);if(!shots.length||typeof document.body==='undefined')return null;
 let i=Math.max(0,Math.min(index||0,shots.length-1));
 const d=el('dialog','review-viewer');d.setAttribute('aria-label',o.title||'Picture');
 const head=el('header','review-viewer-head'),names=el('div','review-viewer-names'),cap=el('h2'),pos=el('p','meta');names.append(cap,pos);
 const nav=el('div','row'),mk=(label,step)=>{const b=el('button','btn outline sm',label);b.type='button';b.onclick=()=>go(i+step);return b};
 const prev=mk('← Previous',-1),next=mk('Next →',1),out=el('a','btn ghost sm','Open in new tab');out.target='_blank';out.rel='noopener';nav.append(prev,next,out);head.append(names,nav);
 const body=el('div','review-viewer-body');d.append(head,body);
 const big=s=>{const pv=s.preview||{};
  if(pv.type==='img'){const img=el('img');img.src=s.src||'';img.alt=pv.alt||s.label||'';return img}
  if(pv.type==='page'){const f=el('iframe');f.src=s.src||'';f.title=s.label||'Reviewed page';f.setAttribute('sandbox','');return f}
  if(pv.type==='pdf'){const ob=el('object');ob.type='application/pdf';/* loaded once the dialog has its size, else the PDF view fits a page into nothing; the whole page in the frame (FitH cuts an upright page in a wide frame) */
   const src=(s.src||'')+'#toolbar=0&navpanes=0&view=Fit';if(typeof requestAnimationFrame==='function')requestAnimationFrame(()=>requestAnimationFrame(()=>{ob.data=src}));else ob.data=src;ob.setAttribute('aria-label',s.label||'PDF');ob.append(el('p','meta','This browser cannot show the PDF here. Use Open in new tab.'));return ob}
  if(pv.type==='file'){const t=el('div','doc');t.append(el('p','','This file cannot be shown here. Use Open in new tab.'));return t}
  const t=el('div','doc');
  if(pv.type==='table'){const tb=el('table','mini-table'),hr=el('tr');(pv.cols||[]).forEach(c=>hr.append(el('th','',c)));tb.append(hr);(pv.rows||[]).forEach(r=>{const tr=el('tr');r.forEach(c=>tr.append(el('td','',c)));tb.append(tr)});t.append(tb);return t}
  if(UI.docBox)return UI.docBox(pv,'h3');/* the same words box as the card: status, steps, rows and footer too (ORCH-183) */
  if(pv.heading)t.append(el('h3','',pv.heading));(pv.paras||[]).forEach(x=>t.append(el('p','',x)));return t};
 const draw=()=>{const s=shots[i];cap.textContent=s.label||o.title||'Picture';pos.textContent=[o.title&&o.title!==s.label?o.title:'',shots.length>1?(i+1)+' of '+shots.length:''].filter(Boolean).join(' · ');
  prev.hidden=next.hidden=shots.length<2;out.hidden=!s.open;if(s.open)out.href=s.open;prev.disabled=i===0;next.disabled=i===shots.length-1;body.replaceChildren(big(s));body.scrollTop=0;d.dataset.kind=(s.preview||{}).type||'doc'};
 const go=n=>{if(n<0||n>=shots.length||n===i)return;i=n;draw()};
 d.addEventListener('keydown',e=>{if(e.metaKey||e.ctrlKey||e.altKey)return;if(e.key==='ArrowLeft'){e.preventDefault();go(i-1)}if(e.key==='ArrowRight'){e.preventDefault();go(i+1)}});
 /* Esc or Close: focus goes back to the tile it came from (ORCH-477 round 2) */
 const back=o.opener||document.activeElement;d.addEventListener('close',()=>{d.remove();if(back&&back!==document.body&&typeof back.focus==='function'&&back.isConnected!==false)back.focus()},{once:true});
 draw();document.body.append(d);d.showModal();return {dialog:d,go,get index(){return i}}};

/* Every answered card says what it was about: its own title, else the question (one line), else the ticket. */
const oneLine=(x,n)=>{x=String(x||'').replace(/\s+/g,' ').trim();if(x.length<=n)return x;const cut=x.slice(0,n),sp=cut.lastIndexOf(' ');return (sp>n*.6?cut.slice(0,sp):cut).replace(/[\s,;:.]+$/,'')+'…'};
const recordTitle=e=>{const k=e.card||{};return k.title||oneLine(e.text,120)||e.ticket_title||'Answered'};
const ticketLine=e=>[e.ticket_key,e.ticket_title].filter(x=>typeof x==='string'&&x).join(' · ');
/* UI.moreText(text, o): a long text cut to three lines with "Show more" / "Show less" (ORCH-294); a short one is plain.
   o.max: characters before it is cut (180); o.node: show this node (an editable .ed field) instead of a plain line,
   cut the same way (ORCH-1696). A text of more than three lines is cut too. */
UI.moreText=(text,o)=>{o=o||{};const t=String(text||''),w=el('div','more-text'),p=o.node||el('p','meta',t);w.append(p);
 if(t.length<=(o.max||180)&&t.split('\n').length<=3)return w;w.classList.add('clamped');
 const b=el('button','btn ghost sm','Show more');b.type='button';b.setAttribute('aria-expanded','false');
 b.onclick=()=>{const c=w.classList.toggle('clamped');b.textContent=c?'Show more':'Show less';b.setAttribute('aria-expanded',String(!c))};
 w.append(b);return w};
UI.cardShown=(c,o)=>{o=o||{};const th=thumbs({card:c.card||{},decision:{},ticket:c.ticket},o);if(!th.length)return null;const g=el('div','decision-shown');th.forEach(x=>g.append(x));return g};
UI.answerRecord=(e,o)=>{o=o||{};const d=e.decision||{},k=e.card||{},c=el('article','decision');c.dataset.id=e.id||'';
 const h=el('div','decision-h'),v=el('span','decision-verdict '+verdictClass(e),verdictWord(e));
 h.append(el('h3','',recordTitle(e)),v);
 const Q=window.QuestionCardState||{whoWord:x=>String(x||'').replace(/^human:/,''),viaWord:x=>x},by=[Q.whoWord(e.by),e.via==='phone'&&e.device||Q.viaWord(e.via),fmtTime(e.at,o.now)].filter(Boolean).join(' · ');
 c.append(h);const tk=o.showTicket===false?'':ticketLine(e);if(tk){const t=el('div','decision-by');if(o.ticketHref&&e.ticket){const a=el('a','',tk);a.href=o.ticketHref(e.ticket);t.append(a)}else t.textContent=tk;c.append(t)}
 c.append(el('div','decision-by',by));
 const th=thumbs(e,o);if(th.length){const g=el('div','decision-shown');th.forEach(x=>g.append(x));c.append(g)}
 const w=d.words||{},lines=[];if(w.text)lines.push(w.text);(w.voice||[]).forEach(x=>x&&x.text&&lines.push('Voice: '+x.text));
 (d.pins||[]).forEach((pn,i)=>lines.push('Spot '+(pn.n||i+1)+(pn.on?' on '+pn.on:'')+': '+pn.text));
 if(lines.length){const b=el('div','decision-words');lines.forEach(x=>b.append(el('p','',x)));c.append(b)}
 const f=el('div','decision-foot'),first=Object.keys((e.shown||{}).files||{})[0];
 if(o.fileUrl&&first){const a=el('a','btn ghost sm','View reviewed version');a.href=o.fileUrl(e,'reviewed/'+(((e.shown||{}).copy||'').replace(/^reviewed\//,'').replace(/\/$/,''))+'/'+first);a.target='_blank';a.rel='noopener';f.append(a)}
 /* ORCH-4896: "Kept exactly as you saw it." only when the card showed a file or a picture */
 const said=d.replaced_by?'Replaced by a later answer.':d.replaces?'Replaces your earlier answer.':d.action==='send_back'&&(e.card||{}).kind==='check'?'Your note went to the helper for a new version.':th.length||first?'Kept exactly as you saw it.':'';if(said)f.append(el('span','',said));
 if(d.replaced_by)c.classList.add('replaced');
 if(said||(o.fileUrl&&first))c.append(f);return c};

/* "What applies now": the newest answer that no later one replaced, with its changes. */
UI.appliesNow=(entries,o)=>{o=o||{};const live=(entries||[]).filter(e=>e.decision&&!e.decision.replaced_by);if(!live.length)return null;
 const e=live.slice().sort((a,b)=>(toDate(b.at)||0)-(toDate(a.at)||0))[0],d=e.decision,k=e.card||{},s=el('section','decision now');
 s.setAttribute('aria-label','What applies now');s.append(el('p','eyebrow','What applies now'));
 const h=el('h2','',ownWords(e)?verdictWord(e):d.summary?liveWord(d.summary,false):verdictWord(e));h.style.cssText='margin:0;font-size:20px;line-height:28px';s.append(h);
 if((d.changes||[]).length){const ol=el('ol');ol.style.cssText='margin:0;padding-left:20px;display:grid;gap:4px';d.changes.forEach(x=>ol.append(el('li','',x)));s.append(ol)}
 const next=d.next||(verdictClass(e)==='ok'?k.then:'');if(next){const p=el('p','decision-by');p.style.margin='0';p.append(el('strong','','Next: '),next);s.append(p)}
 return s};

/* ---------- api for pages served by orch itself ---------- */
UI.reviewFetchApi=(base,f)=>{base=base||'';f=f||((...a)=>window.fetch(...a));
 const fail=(r,msg)=>{const e=new Error(msg||'request failed');e.status=r.status;e.code=r.status===401||r.status===403?'needs_person':'error';return e};
 const get=async p=>{const r=await f(base+p,{headers:{accept:'application/json'},cache:'no-store'});if(!r.ok)throw fail(r);return r.json()};
 const api={workspace:'',decisionFirst:false,/* the workspace's workflow.decision_first, as /api/stack says it (ORCH-2187) */
  stack:async()=>{const j=await get('/api/stack');if(j&&!Array.isArray(j)){api.workspace=j.workspace||api.workspace;api.decisionFirst=j.decision_first===true;return j.cards||[]}return j},
  answered:async()=>{const j=await get('/api/answered');return Array.isArray(j)?j:(j&&j.entries)||[]},
  answer:async body=>{try{const r=await f(base+'/api/answer',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)});
    let j=null;try{j=await r.json()}catch{}
    if(j&&typeof j==='object'&&('ok' in j))return j;
    if(r.status===401||r.status===403)return {ok:false,error:{code:'needs_person',message:'Sign in first.'}};
    return r.ok?{ok:true}:{ok:false,error:{code:'error',message:'Could not save your answer.'}}}
   catch{return {ok:false,error:{code:'error',message:'Could not reach orch.'}}}},
  fileUrl:(c,ref)=>{const m=/^reviewed\/([^/]+)\/(.+)$/.exec(ref||'');if(!m)return '';
   return base+'/api/file?t='+encodeURIComponent(c.ticket)+'&c='+encodeURIComponent(m[1])+'&n='+encodeURIComponent(m[2])}};
 return api};

/* ---------- the phone's row ---------- */
/* UI.reviewBar(slot, o) (ORCH-4905, owner picked A on 22 Dec): on a phone the card comes first, so one row stands above it:
   "Review · 2 of 13 need you" and ← →. A tap opens a sheet with o.nav (Waiting, the groups, Answered), the page's own
   button (o.menu) and the list. It stands in every state (one card, no card, Answered), so the tabs are never lost. Undo
   shows in the row while it works, so the card never moves. Wider than a phone: o.nav stands in the slot as before.
   o: nav · deck() -> the swipeDeck or null · view() 'deck' | 'answered' · group() the group's name or '' · extra() rows the
   page lists beside the cards · text() a line for the sheet · menu() a node or null · toDeck() show the cards
   Returns {sync, close, destroy}. */
UI.reviewBar=(slot,o)=>{
 const wide=el('div','wide-only'),row=el('div','review-bar phone-only'),mk=(cls,label)=>{const b=el('button','btn '+cls);b.type='button';if(label)b.setAttribute('aria-label',label);return b};
 const list=mk('outline review-bar-list'),pos=el('span','meta'),undo=mk('outline review-bar-undo'),prev=mk('outline','Previous card'),next=mk('outline','Next card');
 const ic=n=>{const t=document.createElement('template');t.innerHTML=window.icon?window.icon(n,16):'';return t.content};
 list.append(ic('cards'),el('span','','Review'),pos);list.setAttribute('aria-haspopup','dialog');undo.append('Undo');prev.append('←');next.append('→');
 wide.append(o.nav);row.append(list,undo,prev,next);slot.append(wide,row);
 let sheet=null,box=null,menu=null,line=null,menuWas='';
 const words=()=>{const d=o.deck(),p=d?d.place:{at:-1,n:0},g=o.group?o.group():'',x=o.extra?o.extra():0,all=p.all==null?p.n:p.all,from=p.from||Math.max(p.at,0)+1;/* ORCH-4902: the words count tickets like the menu badge (a list of results is several); the arrows step cards */
  if(o.view()==='answered')return 'Answered';
  if(g)return !p.n?g:p.n===1&&all>1?all+' in '+g:from+' of '+all+' in '+g;
  const n=all+x;return !n?(o.loading&&o.loading()?'':'Nothing waits'):n===1?'1 needs you':p.n&&!(p.n===1&&!x)?from+' of '+n+' need you':n+' need you'};
 const drawSheet=()=>{if(!sheet)return;const d=o.deck(),m=o.menu?o.menu():null,t=o.text?o.text():'';
  if(line.textContent!==t)line.textContent=t;line.hidden=!t;
  const now=m?String(m.outerHTML).replace(/^(<[^>]*?) open(="")?/,'$1'):'';/* drawn again only when it says something else, so an open menu and the keyboard's place stay */
  if(now!==menuWas){menuWas=now;/* part of the sheet, not a floating menu: a press beside it must not fold it, or Close and the rows jump away under the finger (components.js menus()) */if(m)m.dataset.menuReady='true';menu.replaceChildren(...(m?[m]:[]))}
  if(d&&d.place.n)d.drawList(box);else box.replaceChildren()};
 const sync=()=>{const d=o.view()==='deck'?o.deck():null,p=d?d.place:{at:-1,n:0};undo.hidden=!(d&&d.undoable);
  const w=undo.hidden||p.n<2?words():words().replace(/ (need you|in .+)$/,'');/* beside Undo and the arrows there is room for the number alone */if(pos.textContent!==w)pos.textContent=w;
  prev.hidden=next.hidden=p.n<2;prev.disabled=p.at<=0;next.disabled=p.at<0||p.at>=p.n-1;drawSheet()};
 const close=()=>{if(sheet)sheet.close()};
 const open=()=>{if(sheet)return;const body=el('div','stack review-bar-sheet');line=el('p','meta');menu=el('div');box=el('div','review-list');
  body.append(line,o.nav,menu,box);sheet=el('dialog','dialog sheet-phone');sheet.setAttribute('aria-label','Review');sheet.dataset.reviewSheet='';
  sheet.append(el('h2','','Review'),body);document.body.append(sheet);sheet.showModal();/* the kit's sheet from below; overlay.js gives it its one Close */
  sheet.addEventListener('close',()=>{sheet.remove();wide.append(o.nav);sheet=box=menu=line=null;menuWas='';sync()},{once:true});
  body.addEventListener('click',e=>{const t=e.target;if(!t.closest)return;
   if(t.closest('.review-row')){if(o.view()!=='deck'&&o.toDeck)o.toDeck();close()}else if(o.nav.contains(t)&&t.closest('button'))close()});
  drawSheet();const now=box.querySelector('[aria-current]');if(now&&now.scrollIntoView)now.scrollIntoView({block:'nearest'})};
 list.onclick=open;undo.onclick=()=>{const d=o.deck();if(d)d.undo();sync()};prev.onclick=()=>{const d=o.deck();if(d)d.step(-1)};next.onclick=()=>{const d=o.deck();if(d)d.step(1)};
 /* the window grew past a phone: the tabs go back to their place */
 const mq=typeof window.matchMedia==='function'?window.matchMedia('(min-width:721px)'):null,grew=()=>{if(mq.matches)close()};if(mq&&mq.addEventListener)mq.addEventListener('change',grew);
 sync();return {sync,close,destroy:()=>{close();if(mq&&mq.removeEventListener)mq.removeEventListener('change',grew)}}};

/* ---------- the page ---------- */
UI.reviewPage=(host,api,o)=>{o=o||{};const pollMs=o.poll==null?5000:o.poll;
 const deckEl=el('section'),ansEl=el('section');deckEl.id='deck';deckEl.setAttribute('aria-label','Review deck');ansEl.id='answered';ansEl.hidden=true;ansEl.setAttribute('aria-label','Answered');
 const mkBtn=(label,view)=>{const b=el('button','btn sm');b.type='button';b.dataset.show=view;b.append(label,' ',el('span','meta',''));return b};
 const bWait=mkBtn('Waiting','deck'),bAns=mkBtn('Answered','answered'),nav=el('nav','segmented review-groups');nav.setAttribute('aria-label','Show');
 /* W-038 (owner 28 Nov): the attention groups stand between Waiting and Answered; a group with 0 has no button */
 const bGroups=GROUP_ORDER.map(g=>{const b=mkBtn(GROUPS[g],'deck');delete b.dataset.show;b.dataset.group=g;/* [data-show] stays Waiting and Answered */b.hidden=true;b.onclick=()=>pickGroup(g);return b});
 nav.append(bWait,...bGroups,bAns);
 let bar=null;const syncBar=()=>{if(bar)bar.sync()};/* o.phoneBar (ORCH-4905): UI.reviewBar on a phone; o.barText() and o.barMenu() fill its sheet */
 if(!o.phoneBar)(o.nav||host).append(nav);host.append(deckEl,ansEl);
 let loaded=false,deck=null,view='deck',timer=null,alive=true,dirty=false,loading=false;const gone=new Set();/* id@digest answered here */let back=null;/* id of a card whose answer was refused */
 const holdMs=o.hold==null?6000:o.hold,held=new Map();/* id -> {body, it, t}: answers not saved yet */
 const sig=it=>it.id+'@'+it.digest;
 const apart=new Set();/* ORCH-4902: the results taken out of the list with Look */
 const left=d=>total(d.items.filter(i=>!d.answers[i.id]));
 const extraNow=()=>typeof o.extra==='function'?Math.max(0,o.extra()|0):0;/* ORCH-2339: rows the page lists beside the cards count in the tab, so the tab, the heading and the menu badge are one number */
 /* in a group the deck holds only that group: Waiting still counts every waiting card */
 const waitCount=(n,withExtra)=>{if(round)n=total(waitingNow());n=n+(withExtra?extraNow():0);bWait.lastChild.textContent=n?String(n):'';syncGroups()};
 const pressed=()=>{bWait.setAttribute('aria-pressed',String(view==='deck'&&!round));bAns.setAttribute('aria-pressed',String(view==='answered'));
  bGroups.forEach(b=>b.setAttribute('aria-pressed',String(view==='deck'&&!!round&&round.group===b.dataset.group)));tellGroup();syncBar()};
 let firstGroup=GROUPS[o.group]?o.group:'',told=o.group==='answered'?'answered':firstGroup;/* the group asked for waits for the cards */
 const tellGroup=()=>{if(firstGroup)return;const now=view==='answered'?'answered':round?round.group:'';if(now!==told){told=now;if(o.onGroup)o.onGroup(now)}};
 const syncGroups=()=>{const rest=waitingNow();if(round){const n=total(rest)+extraNow();bWait.lastChild.textContent=n?String(n):''}bGroups.forEach(b=>{const n=total(rest.filter(i=>groupOf(i)===b.dataset.group));
   /* the group on screen keeps its button while its end view shows (its count is then empty) */
   b.hidden=!n&&!(round&&round.group===b.dataset.group);b.lastChild.textContent=n?String(n):''});pressed()};
 const setView=v=>{if(v==='answered'&&round){flushAll();round=null;deck=null;apply(lastCards,true)}/* Answered leaves the group */
  const was=view;view=v;pressed();deckEl.hidden=v!=='deck';ansEl.hidden=v!=='answered';if(v==='answered')drawAnswered();else if(deck)deckEl.focus({preventScroll:true});
  /* W-039: Waiting / Answered opens with the kit's motion (never on the first draw) */if(was!==v&&enterNow)enterNow(v==='answered'?ansEl:deckEl)};
 const enterNow=el=>{if(alive&&window.orch&&window.orch.enter)window.orch.enter(el)};
 const signIn=()=>{deck=null;deckEl.replaceChildren(UI.state({kind:'empty',title:'Sign in',text:'Run orch review in your terminal. It opens this page signed in.'}));waitCount(0)};
 const isAuth=e=>e&&(e.code==='needs_person'||e.status===401||e.status===403);
 const err=e=>{if(isAuth(e))return signIn();deck=null;deckEl.replaceChildren(UI.state({kind:'error',title:"Can't reach orch",text:'Is the review page still running in your terminal?',action:{label:'Try again',onClick:()=>load(true)}}));waitCount(0)};
 const touchMeta=()=>{if(o.meta&&api.workspace)o.meta.textContent='Review · '+api.workspace};
 /* answers go to orch; a failed one brings the card back */
 const letGo=(it,code)=>{if(code==='decided'&&api.settled)api.settled(it);else if(api.release)api.release(it)};
 const send=(it,verdict,note)=>{if(note&&note.ran){gone.add(sig(it));runNodes.delete(sig(it));if(api.ranDone)api.ranDone(it);return}/* Run it now answered the card itself (ORCH-848): nothing to hold or save */
  const body={id:it.id,digest:it.digest,verdict,picked:null,note:null};
  if(note&&note.picked)body.picked=note.picked;else if(note&&note.about&&note.about!=='all')body.picked=note.about;
  const w=note&&note.changes,files=w&&Array.isArray(w.files)?w.files:[];if(w&&(w.text||(w.pins||[]).length||files.length))body.note={text:w.text||'',pins:(w.pins||[]).map((p,i)=>({n:p.n||i+1,on:p.on||'',x:p.x,y:p.y,text:p.text}))};
  if(files.length)Object.defineProperty(body,'files',{value:files,enumerable:false});/* uploaded at save time (after Undo), never sent with the answer */
  if(note&&note.picks)body.note={...(body.note||{}),picks:note.picks};/* ORCH-4983: a line's own answer, in its words */
  if(note&&note.ideas)body.note={...(body.note||{}),ideas:note.ideas};/* ORCH-2186: how the ideas were sorted (Keep / Later / No) */
  if(round&&groupOf(it)===round.group){round.decided=round.decided.filter(x=>x.id!==it.id);round.decided.push({id:it.id,title:it.title,word:verdict==='ok'?(note&&note.picks?UI.picksWord(note.picks,(it.ideas||[]).length):note&&note.ideas?UI.ideasWord(note.ideas,(it.ideas||[]).length):UI.pickedWord(it,note)||liveWord(it.okLabel||'Looks good',it.cardKind==='put_live')):verdict==='discard'?'Discarded':verdict==='no'?(it.noLabel||(it.kind==='check'?'Send back':"Don't do")):'Comment'})}
  members(it).forEach(m=>gone.add(sig(m)));syncGroups();if(api.hold)members(it).forEach(m=>api.hold(m,verdict));/* ORCH-548: the page shows the outcome at once, not after the save */
  /* held for o.hold ms first: Undo in that time takes the answer back for real (nothing was saved); leaving the page
     or a newer answer saves it at once */
  const k=it.id;if(held.has(k))flushOne(k);held.set(k,{body,it,draft:note&&note.draft,t:setTimeout(()=>flushOne(k),holdMs)})};
 const flushOne=(k,leaving)=>{const h=held.get(k);if(!h)return;held.delete(k);clearTimeout(h.t);post(h.it,h.body,leaving===true,h.draft);if(deck&&deck.syncUndo)deck.syncUndo();syncBar()};
 const flushAll=leaving=>[...held.keys()].forEach(k=>flushOne(k,leaving)),onLeave=()=>flushAll(true);/* leaving: nothing runs after the page is gone */
 const unhold=it=>{const h=held.get(it.id);if(!h)return false;held.delete(it.id);if(round)round.decided=round.decided.filter(x=>x.id!==it.id);clearTimeout(h.t);members(h.it).forEach(x=>gone.delete(sig(x)));syncGroups();if(api.release)members(h.it).forEach(x=>api.release(x));return true};
 /* ORCH-5463: an answer that was not saved keeps what the person typed (words, recordings, files): the card comes back
    with them in its comment box. ids: the questions that were not saved (a joint card comes back as a plain card when
    only one is left). Returns the words the message ends with. */
 const unsent={},keepWords=(it,d,ids)=>{if(!d||!(String(d.text||'').trim()||(d.clips||[]).length||(d.files||[]).length))return '';unsent[it.id]={d,ids:ids||[it.id]};return ' Your words are kept.'};
 const named=(text,names)=>{const n=names.length,line='I added '+(n===1?'a file':n+' files')+' to this ticket: '+names.join(', ')+'.';return text?text+'\n\n'+line+' Read '+(n===1?'it':'them')+' first.':line+' Read '+(n===1?'it':'them')+' and carry on.'};
 const upload=(it,body)=>{const files=body.files;if(!files||!files.length||!api.attach)return Promise.resolve({ok:true});
  return Promise.resolve().then(()=>api.attach({ticket:it.ticketId,files})).then(r=>{if(!r||!r.ok)return r||{ok:false};
   const names=Array.isArray(r.names)&&r.names.length?r.names:files.map(f=>f.name);body.note={...(body.note||{text:'',pins:[]}),text:named((body.note&&body.note.text)||'',names)};return {ok:true}})};
 const save=body=>Promise.resolve().then(()=>body.verdict==='discard'&&api.discard?api.discard(body):api.answer(body)).catch(()=>({ok:false,error:{code:'error',message:'Could not reach orch.'}}));
 const signInWords=res=>{const m=String((res&&res.error&&res.error.message)||'');return /^Sign in to /.test(m)?m:'Sign in to answer: run orch review in your terminal.'};
 /* a joint card: one answer per question, all sent at once (the page may be closing), only for the ones the card showed.
    What was not saved is named; the rest stays saved. */
 const postJoint=(it,body,draft)=>{const ms=it.joint;
  upload(it,body).catch(()=>null).then(up=>up&&up.ok?Promise.all(ms.map(m=>save(Object.assign({},body,{id:m.id,digest:m.digest})))):ms.map(()=>({ok:false,error:(up&&up.error)||{code:'error',message:'The files could not be added.'}}))).then(rs=>{
   const bad=ms.map((m,i)=>({m,res:rs[i]||{},name:it.jointRows[i].name})).filter(x=>!x.res.ok);
   if(!bad.length){if(view==='answered')drawAnswered();return}
   const why=new Map();bad.forEach(x=>{const code=x.res.error&&x.res.error.code;letGo(x.m,code);if(code!=='decided'){gone.delete(sig(x.m));back=back||x.m.id}
    const w=code==='changed'?'the question changed, look at it again.':code==='needs_person'?signInWords(x.res):(x.res.error&&x.res.error.message)||(code==='decided'?'decided already.':'could not be saved, it waits again.');why.set(w,(why.get(w)||[]).concat(x))});
   const open=bad.filter(x=>!(x.res.error&&x.res.error.code==='decided')),kept=open.length?keepWords(it,draft,open.map(x=>x.m.id)):'',ok=ms.length-bad.length,said=[...why].map(([w,xs])=>(xs.every(x=>x.name)?andList(xs.map(x=>x.name)):xs.length+' of '+ms.length)+': '+w).join(' ');
   UI.toast(said+(ok?' '+(ok===1?'The other answer is saved.':'The other '+ok+' answers are saved.'):'')+kept,null,bad.every(x=>x.res.error&&x.res.error.code==='decided')?undefined:'error');
   dirty=true;load(true)})};
 /* ORCH-4902: Close all sends one answer per ticket, three at a time (all at once when the page is left), each with the
    digest that was shown. One that is refused (it changed, no connection) or no longer belongs in the list (a picture
    came while Undo was open) comes back; the others stay closed. */
 const postAll=async(it,leaving)=>{const out=r=>lastCards.some(c=>c.id===r.id&&c.digest===r.digest&&!c.closes_in_list),todo=it.rows.slice(),bad=[];
  const lane=async()=>{for(let r=todo.shift();r;r=todo.shift()){let res;if(out(r))res={ok:false,error:{code:'changed'}};else try{res=await api.answer({id:r.id,digest:r.digest,verdict:'ok',picked:null,note:null})}catch{res=null}
   if(res&&res.ok)continue;const e=(res&&res.error)||{code:'error',message:'Could not reach orch.'};letGo(r,e.code);if(e.code==='decided')continue;gone.delete(sig(r));bad.push({r,e})}};
  await Promise.all(Array.from({length:leaving?it.rows.length:3},lane));if(!alive)return;if(view==='answered')drawAnswered();if(!bad.length)return;
  const m=String(bad[0].e.message||'Could not save your answer.'),why=bad[0].e.code==='changed'?'It changed after you saw it.':m;
  UI.toast(bad.length===1?(bad[0].r.ticket||'One ticket')+' is not closed and waits again. '+why:bad.length+' of '+it.rows.length+' tickets are not closed and wait again. '+m,null,'error');dirty=true;load(true)};
 const post=(it,body,leaving,draft)=>{
  if(it.joint)return postJoint(it,body,draft);if(it.rows){postAll(it,leaving);return}
  upload(it,body).then(up=>up&&up.ok?(body.verdict==='discard'&&api.discard?api.discard(body):api.answer(body)):{ok:false,error:(up&&up.error)||{code:'error',message:'The files could not be added. Your answer is waiting again.'}}).catch(()=>({ok:false,error:{code:'error',message:'Could not reach orch.'}})).then(res=>{
   if(res&&res.ok){if(view==='answered')drawAnswered();return}
   const code=res&&res.error&&res.error.code;letGo(it,code);
   /* decided elsewhere (ORCH-548: the Reviewer, the phone, another tab): say who and when; the card stays answered */
   if(code==='decided'){UI.toast((res.error.message)||'This was decided already.');load(true);return}
   gone.delete(sig(it));back=it.id;/* the refused card is the one on screen again, not the next one (ORCH-4882) */const kept=keepWords(it,draft);
   if(code==='changed')UI.toast('This card changed. Showing the new version.'+kept);
   /* the server's own sign-in words when it sent them (the dashboard: a sign-in link; drafts are refused in the
      terminal, #1918); the orch review page's own fallback otherwise */
   else if(code==='needs_person'){const m=String((res.error&&res.error.message)||'');UI.toast((/^Sign in to /.test(m)?m:'Sign in to answer: run orch review in your terminal.')+kept,null,'error')}
   else UI.toast(((res&&res.error&&res.error.message)||'Could not save your answer. It is waiting again.')+kept,null,'error');
   dirty=true;load(true)})};
 let dfDrawn=false;const dfNow=()=>!!(typeof o.decisionFirst==='function'?o.decisionFirst():o.decisionFirst);
 /* Look: this result as its own card (row null: every one, "One by one"); the rest stay in the list */
 const look=(it,row)=>{members(it).filter(x=>!row||x.id===row.id).forEach(x=>apart.add(x.id));const to=row?row.id:it.rows[0].id;if(round){flushAll();round=null}o.startId=to;apply(lastCards,true);pressed();if(deck){deckEl.classList.add('quiet-focus');deckEl.focus({preventScroll:true})}};
 const build=(items,start,later,pins,drafts,picked,sorts)=>{const was=deck?{picking:deck.picking,ticked:deck.ticked}:{};deckEl.replaceChildren();/* a new card arriving keeps Compare mode and its ticks */
  flushAll();/* a new deck has no Undo for the old one's answers: save them now */
  dfDrawn=dfNow();deck=UI.swipeDeck(deckEl,items,{mode:'desk',voice:false,listTitle:'Needs you',compare:o.compare,decisionFirst:o.decisionFirst,...(round?{endView:roundEnd,onEscape:toStart}:{}),start,later,pins,drafts,picked,sorts,onLook:look,picking:was.picking,ticked:was.ticked,onDecide:send,onAlone:m=>openAlone(m),onTogether:it=>together(it),canDiscard:typeof api.discard==='function'?(it=>!api.canDiscard||members(it).every(m=>!!api.canDiscard(m))):undefined,onRun:(it,x)=>api.run?api.run({id:it.id,digest:it.digest,confirmed:!!x.confirmed}):Promise.resolve({ok:false,error:'This page cannot run it.'}),onShowTerminal:api.showTerminal?id=>api.showTerminal(id):undefined,onTermRun:api.termRun?it=>api.termRun({id:it.id,digest:it.digest}):undefined,onRunStop:api.runStop?it=>api.runStop({id:it.id}):undefined,onRunSaid:api.runSaid?(it,x)=>api.runSaid({id:it.id,digest:it.digest,worked:x.worked===true}):undefined,runNodes,onMountTerminal:api.mountTerminal?(h,id)=>api.mountTerminal(h,id):undefined,onTypeIn:api.typeIn?c=>api.typeIn(c):undefined,moreItems:typeof o.moreItems==='function'?o.moreItems:undefined,liveButton:typeof o.liveButton==='function'?o.liveButton:undefined,ticketLink:typeof o.ticketPanel==='function'?it=>it.ticketId?o.ticketPanel(it.ticketId):'':undefined,laterDays:typeof o.laterDays==='function'?o.laterDays:undefined,runTyping:api.typing?it=>api.typing(it.raw):undefined,onNote:api.note?(it,text,files)=>api.note({id:it.id,ticket:it.ticketId,text,files:files||[]}):undefined,...(api.attach&&api.box?{attach:api.box}:{}),canUndo:it=>held.has(it.id),onUndo:it=>{unhold(it)},onChange:()=>{if(deck&&alive){waitCount(left(deck),true);if(o.onChange)o.onChange(deck)}}});
  waitCount(left(deck),true);if(o.onChange)o.onChange(deck);
  const ae=document.activeElement;if(view==='deck'&&(!ae||ae===document.body)){deckEl.classList.add('quiet-focus');deckEl.focus({preventScroll:true})}};
 /* ORCH-5197: a question of a joint card opened to be answered alone, and back */
 const alone=new Set(),redraw=id=>{o.startId=id;apply(lastCards,true);enterNow(deckEl)};
 const openAlone=m=>{alone.add(m.id);redraw(m.id)};
 const together=it=>{const j=jointOf(it);if(!j)return;lastItems.forEach(i=>{const x=jointOf(i);if(x&&x.key===j.key)alone.delete(i.id)});redraw(it.id)};
 const holds=(i,id)=>i.id===id||members(i).some(m=>m.id===id);
 /* ORCH-6431: an answer that still waits for Undo while the list has no such card any more: it was answered elsewhere, so it
    is sent now and the page says who and when, not seconds later */
 const overtaken=cards=>{const ids=new Set(cards.map(c=>c.id));[...held].forEach(([k,h])=>{if(!members(h.it).some(m=>!/^core:/.test(m.id)||ids.has(m.id)))flushOne(k)})};
 /* ORCH-7015: the card on screen follows its command in place (the deck is drawn again only for other cards), and a command
    that worked answers its card: the card then stays, with what it printed, until the person presses Next card. */
 const runNodes=new Map(),ranFacts=new Map(),ranTries=new Map();
 const runNow=()=>{const it=deck&&deck.items[deck.index];return it&&it.run&&!deck.answers[it.id]?it:null};
 const followRuns=cards=>{const it=runNow();if(!it)return cards;const k=sig(it),n=runNodes.get(k),now=cards.find(c=>c.id===it.id);if(!n)return cards;
  if(now){if(now.digest===it.digest){const m=mapCard(now,api,o.now);n.runUpdate({underway:m.runLogin,last:m.runLast,left:m.runLeft})}return cards}
  if(gone.has(k))return cards;const st=(n.runSwap||n).dataset.state,at=Math.max(0,lastCards.findIndex(c=>c.id===it.id)),keep=()=>{const l=cards.slice();l.splice(at,0,it.raw);return l};
  if(st==='done'||(n.runSwap||n).dataset.saying)return keep();/* the page hears of the answer before the click does */
  if(!api.ranOf||!['live','opening','running','terminal','started'].includes(st)||ranFacts.get(k)===null)return cards;/* answered another way */
  if(!ranFacts.has(k)){ranFacts.set(k,undefined);Promise.resolve().then(()=>api.ranOf({id:it.id})).then(r=>{ranFacts.set(k,r||null);if(r)n.runUpdate({ran:r});load(true)},()=>{const n=(ranTries.get(k)||0)+1;ranTries.set(k,n);if(n<3)ranFacts.delete(k);else ranFacts.set(k,null)})}/* never said: it was taken back, or the page cannot know */
  return keep()};
 const apply=(cards,force)=>{loaded=true;cards=followRuns(cards);lastCards=cards;{const on=new Set(cards.map(c=>c.id+'@'+c.digest));[runNodes,ranFacts,ranTries].forEach(m=>[...m.keys()].forEach(k=>{if(!on.has(k))m.delete(k)}))}if(held.size)overtaken(cards);const own=cards.map(c=>mapCard(c,api,o.now)).filter(it=>!gone.has(sig(it)));if(o.startId&&own.some(i=>i.id===o.startId))apart.add(o.startId);/* opened for one result: its own card */
  /* ORCH-5059: what waits first; R2 A: the list's groups in order, the stack's own order inside */
  const all=joinItems(foldResults(own,apart).map((it,i)=>[it,i]).sort((a,b)=>waitsRank(a[0])-waitsRank(b[0])||laneRank(a[0])-laneRank(b[0])||a[1]-b[1]).map(x=>x[0]),alone);
  lastItems=all;if(firstGroup){const g=firstGroup;firstGroup='';if(all.some(i=>groupOf(i)===g))round={group:g,decided:[]}}/* a group with no card left opens Waiting */
  const items=round?all.filter(i=>groupOf(i)===round.group):all;syncGroups();
  if(!items.length&&!(deck&&Object.keys(deck.answers).length)){deck=null;/* D4: the one empty page; its step is See answers (ORCH-2094). The heading already says "Nothing waits for you." */
   /* o.empty() may bring its own step (ORCH-3780: a workspace with no tickets has no answers yet: New ticket) */
   const e={title:"You're up to date",text:'New cards appear here when a helper needs you.',...(typeof o.empty==='function'?o.empty()||{}:{})},see=e.step||{label:'See answers',onClick:()=>setView('answered')};delete e.step;
   deckEl.replaceChildren(UI.pageEmpty?UI.pageEmpty({...e,step:see}):UI.state({kind:'empty',...e,action:see}));waitCount(0);if(o.onChange)o.onChange(null);return}
  if(!items.length)return;/* everything answered here: keep the summary */
  const df=dfNow(),dfFlip=df!==dfDrawn;/* ORCH-2182: the switch changed (or the settings came after the first draw): draw again */
  const shape=i=>sig(i)+'@'+(i.waits||'')+'@'+(i.holds||'')+'@'+(held.size?'':i.jointAll||'');/* while an answer can still be undone, a partner that left draws nothing new: a new deck would save it at once */
  if(deck){const have=deck.items.filter(i=>!deck.answers[i.id]).map(shape).sort().join('|');if(!force&&!dfFlip&&have===items.map(shape).sort().join('|'))return;
   if(deck.busy){dirty=true;return}/* a sheet or a move is open: try again on the next poll */}
  dirty=false;const cur=deck&&deck.items[deck.index],same=cur?items.findIndex(i=>i.id===cur.id):-1,part=cur&&same<0?items.findIndex(i=>members(cur).some(m=>holds(i,m.id))):same,after=cur&&part<0?deck.items.slice(deck.index+1).map(n=>items.findIndex(i=>i.id===n.id)).find(n=>n>=0):undefined,at=after==null?part:after;/* ORCH-6431: answered elsewhere: the next one, not the first */
  const keep=new Set(deck?deck.items.map(sig):[]),pins={};if(deck)Object.keys(deck.pins).forEach(id=>{const n=items.find(i=>i.id===id);if(n&&keep.has(sig(n)))pins[id]=deck.pins[id]});
  const later=deck?[...deck.later].filter(id=>items.some(i=>i.id===id)):[];
  /* a chosen, not yet sent answer stays chosen on a card that did not change; a changed one is asked anew */
  const still=m=>Object.fromEntries(Object.entries((deck&&m)||{}).filter(([id])=>items.some(i=>i.id===id&&keep.has(sig(i)))));
  const picked=still(deck&&deck.picked),sorts=still(deck&&deck.sorts);
  let first=-1;if(o.startId){first=items.findIndex(i=>holds(i,o.startId));if(first>=0)o.startId=null}/* opened for one card (the ticket page's Look and answer) */
  if(back){const b=items.findIndex(i=>holds(i,back));back=null;if(b>=0)first=b}
  /* ORCH-5463: typed words outlive a redraw: the ones still in a comment box, and the ones of an answer that was not saved */
  const drafts={},give=(id,ids,d)=>{const to=items.find(i=>i.id===id)||items.find(i=>ids.some(x=>holds(i,x)));if(!to)return false;if(!drafts[to.id])drafts[to.id]=d;return true};
  Object.keys(unsent).forEach(id=>{if(give(id,unsent[id].ids,unsent[id].d))delete unsent[id]});
  Object.keys((deck&&deck.drafts)||{}).forEach(id=>{const was=deck.items.find(i=>i.id===id);give(id,was?members(was).map(m=>m.id):[],deck.drafts[id])});
  build(items,first>=0?first:at>=0?at:0,later,pins,drafts,picked,sorts)};
 /* ---- ORCH-2184 (Focused review C) / W-038 (owner 28 Nov): the attention groups filter the deck ---- */
 let round=null,lastCards=[],lastItems=[];/* round: {group, decided} while a group is shown */
 const groupOf=it=>(it.attention&&it.attention.group)||'short';
 const waitingNow=()=>lastItems.filter(i=>!members(i).every(m=>gone.has(sig(m))));
 const startRound=g=>{if(!waitingNow().some(i=>groupOf(i)===g))return;
  flushAll();round={group:g,decided:[]};deck=null;view='deck';deckEl.hidden=false;ansEl.hidden=true;apply(lastCards,true);pressed();enterNow(deckEl);
  if(deck){deckEl.classList.add('quiet-focus');deckEl.focus({preventScroll:true})}};
 /* a click on the group on screen, or on Waiting, shows every waiting card again */
 const pickGroup=g=>{if(round&&round.group===g&&view==='deck')toStart();else startRound(g)};
 const toStart=()=>{const was=round;flushAll();round=null;deck=null;apply(lastCards,true);setView('deck');if(was)enterNow(deckEl);
  const b=was&&bGroups.find(x=>x.dataset.group===was.group&&!x.hidden);(b||bWait).focus({preventScroll:true})};
 const roundEnd=()=>{const d=el('div','swipe-done attn-end'),h=el('h3','','What you decided');h.tabIndex=-1;d.append(h);
  if(round&&round.decided.length){const ul=el('ul','attn-decided');round.decided.forEach(x=>{const li=el('li','attn-decided-row');li.dataset.row='';li.append(el('span','grow',x.title),el('span','meta',x.word));ul.append(li)});d.append(ul)}
  const rest=waitingNow(),left=GROUP_ORDER.map(g=>[g,total(rest.filter(i=>groupOf(i)===g))]).filter(x=>x[1]);
  if(left.length)d.append(el('p','attn-still','Still waiting: '+left.map(([g,n])=>n+' in '+GROUPS[g]).join(', ')));
  const row=el('div','row attn-end-acts'),nx=left.find(x=>round&&x[0]===round.group)||left[0];
  if(nx){const b=el('button','btn primary','Next: '+GROUPS[nx[0]]);b.type='button';b.onclick=()=>startRound(nx[0]);row.append(b)}
  const back=el('button','btn outline','All waiting');back.type='button';back.onclick=toStart;row.append(back);d.append(row);
  setTimeout(()=>{if(window.orch&&window.orch.enter)window.orch.enter(d);if(d.isConnected&&view==='deck')h.focus({preventScroll:true})});return d};
 const load=async force=>{if(loading||!alive)return;loading=true;try{const cards=await api.stack();if(cards==null)return;/* ORCH-4161: not read yet, keep what shows */touchMeta();apply(cards,!!force)}catch(e){if(!deck||isAuth(e))err(e)}finally{loading=false}};
 const ANS_STEP=50;let ansShown=ANS_STEP;
 const drawAnswered=async()=>{try{const list=await api.answered();if(!alive)return;ansEl.replaceChildren();
   if(!list.length){ansEl.append(UI.state({kind:'empty',title:'No answers yet',text:'Your answers appear here and on each ticket.'}));return}
   /* ORCH-523: the first ANS_STEP answers, the next ones when the end scrolls into view (thousands at 10,000 tickets) */
   list.slice(0,ansShown).forEach(e=>ansEl.append(UI.answerRecord(e,{fileUrl:api.fileUrl,now:o.now,ticketHref:o.ticketHref})));
   if(list.length>ansShown){const more=el('p','meta');more.textContent='Loading more…';more.setAttribute('role','status');more.dataset.more='answered';ansEl.append(more);
    if(typeof IntersectionObserver==='function'){const io=new IntersectionObserver(es=>{if(es.some(x=>x.isIntersecting)&&alive){io.disconnect();ansShown+=ANS_STEP;drawAnswered()}},{rootMargin:'400px 0px'});io.observe(more)}}}
  catch(e){ansEl.replaceChildren(isAuth(e)?UI.state({kind:'empty',title:'Sign in',text:'Run orch review in your terminal. It opens this page signed in.'}):UI.state({kind:'error',title:"Can't reach orch",text:'Is the review page still running in your terminal?',action:{label:'Try again',onClick:drawAnswered}}))}};
 bWait.onclick=()=>{if(round)toStart();else setView('deck')};bAns.onclick=()=>setView('answered');
 if(o.phoneBar){const slot=o.nav||el('div');if(!o.nav)host.prepend(slot);
  bar=UI.reviewBar(slot,{nav,deck:()=>deck,view:()=>view,group:()=>round?GROUPS[round.group]:'',extra:extraNow,loading:()=>!loaded,text:o.barText,menu:o.barMenu,toDeck:()=>setView('deck')})}
 deckEl.replaceChildren(UI.state({kind:'loading'}));waitCount(0);setView(o.group==='answered'?'answered':'deck');
 const tick=()=>{if(typeof document!=='undefined'&&document.visibilityState==='hidden')return;load(dirty);if(view==='answered')drawAnswered()};
 load(false);if(pollMs>0)timer=setInterval(tick,pollMs);
 const onHide=()=>{if(document.visibilityState==='hidden')onLeave()};
 if(typeof window.addEventListener==='function'){window.addEventListener('pagehide',onLeave);window.addEventListener('visibilitychange',onHide)}
 return {reload:()=>load(true),show:setView,syncBar,get group(){return round?round.group:''},pick:pickGroup,destroy:()=>{onLeave();alive=false;if(bar)bar.destroy();clearInterval(timer);if(typeof window.removeEventListener==='function'){window.removeEventListener('pagehide',onLeave);window.removeEventListener('visibilitychange',onHide)}},get deck(){return deck},tick,get held(){return held.size}};
};
UI.review={foldResults,joinItems,weigh,laneOf:c=>cardKindOf(c).lane,mapCard,verdictWord,liveWord,fmtTime,fmtDue,mapPreview,recordTitle,ticketLine,LANES,WAITS,waitsLine,laneRank,GROUPS,ROUND};
})();
