/* Demo items for the swipe review draft (15 Nov, revised after the design challenge).
   Every card says what happens when you approve (then), the approve button names the action (okLabel), and the card
   shows why it waits on you (need). Order: most urgent first. */
window.SWIPE_KIT='../../../../workspace/src/orch_ui/static/';
window.SWIPE_ITEMS=[
 /* ORCH-4241 (owner picked draft 3 of ORCH-4233): a choice with words is rows; a tap on a row picks it (round button);
    the plan of the whole question sits once above the options; A's own steps are an Open row that never picks */
 {id:'c41',kind:'choice',kindLabel:'Choose',icon:'cards',ticket:'DT-80',ticketId:'DT-80',ticketTitle:'Shop files address',when:'today 14:25',need:'Holds up the files address',
  title:'OK to add the public name files.example.ch and a new storage site? Pick how to limit requests.',
  why:'The plan has a rate limit, but the web server cannot do it without an add-on.',
  then:'I add the name and the site the way you pick.',
  preview:{type:'options',file:{type:'doc',heading:'files-address-plan-2026-12-15.md',md:true,paras:['# files.example.ch: plan for the public name','15 Dec 2026. Nothing changed yet. Needs your OK (name and production server).','## What changes','1. A new name files.example.ch that points at the shop server\n2. One new site on the shop server for the files\n3. The storage stays where it is; only the address is new','## Undo','Remove the name and the site; about 5 minutes.']},
   options:[{id:'A',title:'Yes, with the rate-limit add-on',suggested:true,why:'the plan asked for a limit, and this is the only way to get one on this server',text:'The web server is rebuilt with the add-on; one restart, a few seconds for all sites.',
     preview:{type:'doc',heading:'rate-limit-steps.md',md:true,paras:['# How the rate-limit add-on goes in','Only with option A. About 15 minutes, one restart.','1. Build the web server with the add-on on the test machine\n2. Copy it next to the old one; the old one stays\n3. Add the limit to the files site only: 60 requests a minute\n4. Restart once and check the other sites answer','## Undo','Put the old program back and restart. About 5 minutes.']}},
    {id:'B',title:'Yes, without a rate limit for now (log only)',text:'No change to the web server; keys and private links still protect private files.'},
    {id:'C',title:'Not now',text:'I stop after the gateway part and wait.'}]}},
 /* Stuck work (ORCH-1108): Home's rows of work that stopped, as cards first in line, with Home's own buttons and Open
    (the ticket, same tab). No Looks good / Don't do: there is nothing to approve. A row with no button (a helper waiting
    for an OK on its screen) shows Open alone. */
 {id:'s1',kind:'stuck',kindLabel:'Blocked',icon:'pause',ticket:'DT-53',ticketId:'DT-53',ticketTitle:'Booking form',when:'today 11:12',title:'Booking form',text:'The checks of the step "Send the booking mail" failed 3 times in a row.',
  about:'Guests book a table on the website and get a confirmation mail.',why:'Stopped at: Send the booking mail · 3 of 6 tasks done.',hint:'Remind asks the helper to go on with the next step. Start fresh stops it and starts a new helper on this ticket (this ticket\'s estimate: about 20 min · $1.20).',
  href:'../ticket/ticket.html',preview:{type:'doc'},answers:[{label:'Remind',picked:'nudge'},{label:'Start fresh',picked:'fresh'}]},
/* W-040 / FX-04 (28 Nov): a pull request nothing will move is a card with one evidence line (which one, check and merge
    state, how fresh), Open, and what Start helper costs (the estimate, or 'cost not known'). Three of them: the list
    folds them into one row (O-05). One that is in the queue or only just passed makes no card (the line under the list). */
 {id:'u1',kind:'stuck',cause:'helper:unmerged',kindLabel:'Blocked',icon:'pause',ticket:'DT-71',ticketId:'DT-71',ticketTitle:'Invoice export',when:'today 09:51',title:'Invoice export',text:'The pull request passed its checks but was not merged, and no helper is working on it.',
  about:'Export all invoices of a month as one file.',why:'Pull request #31 · checks passed, not merged · passed today 09:11 · looked at today 11:51',hint:'Merge puts the pull request in. Start helper starts paid helper work (cost not known) that asks it to merge or say why it stays open.',
  links:[{label:'Open pull request #31',url:'https://github.com/acme/app/pull/31'}],href:'../ticket/ticket.html',preview:{type:'doc'},answers:[{label:'Merge',picked:'merge'},{label:'Start helper',picked:'nudge'}]},
 {id:'u2',kind:'stuck',cause:'helper:unmerged',kindLabel:'Blocked',icon:'pause',ticket:'DT-72',ticketId:'DT-72',ticketTitle:'Gift vouchers',when:'today 09:52',title:'Gift vouchers',text:'The pull request passed its checks but was not merged, and no helper is working on it.',
  about:'Sell gift vouchers on the website.',why:'Pull request #34 · checks passed, not merged · passed today 09:12 · looked at today 11:52',hint:'Merge puts the pull request in. Start helper starts paid helper work (this ticket\'s estimate: about 15 min · $0.80) that asks it to merge or say why it stays open.',
  links:[{label:'Open pull request #34',url:'https://github.com/acme/app/pull/34'}],href:'../ticket/ticket.html',preview:{type:'doc'},answers:[{label:'Merge',picked:'merge'},{label:'Start helper',picked:'nudge'}]},
 {id:'u3',kind:'stuck',cause:'helper:unmerged',kindLabel:'Blocked',icon:'pause',ticket:'DT-73',ticketId:'DT-73',ticketTitle:'Allergen list',when:'today 09:53',title:'Allergen list',text:'The pull request passed its checks but was not merged, and no helper is working on it.',
  about:'Show the allergens under every dish.',why:'Pull request #36 · checks passed, not merged · passed today 09:13 · looked at today 11:53',hint:'Merge puts the pull request in. Start helper starts paid helper work (cost not known) that asks it to merge or say why it stays open.',
  links:[{label:'Open pull request #36',url:'https://github.com/acme/app/pull/36'}],href:'../ticket/ticket.html',preview:{type:'doc'},answers:[{label:'Merge',picked:'merge'},{label:'Start helper',picked:'nudge'}]},
 {id:'s2',kind:'stuck',kindLabel:'Blocked',icon:'pause',ticket:'DT-54',ticketId:'DT-54',ticketTitle:'Menu page',when:'today 10:55',title:'Menu page',text:'The helper has waited 6 min for your OK on its screen.',
  about:'Put this week\'s menu on the website as a page with prices.',why:'Stopped at: Upload the menu photos · 2 of 4 tasks done.',hint:'Open the ticket to see what the helper asks and answer it there.',
  href:'../ticket/ticket.html',preview:{type:'doc'}},
 /* Run it now (ORCH-848, owner picked draft A 19 Nov): the question is the title, the command box is the card, its two buttons are the answers. */
 {id:'r1',kind:'run',kindLabel:'Run',icon:'code',ticket:'DT-56',ticketId:'DT-56',ticketTitle:'Turn on the second look',when:'today 14:20',title:'Turn on the Reviewer\'s second look?',
  text:'Turn on the Reviewer\'s second look?',ifWait:'Bigger finished work is accepted after one look only.',facts:['Only bigger finished work gets the second look','One command turns it on, one turns it off again'],said:{who:'you',src:'chat',day:'on 21 Nov',words:'Bigger changes should get a second look before they are accepted.',stale:''},okLabel:'I ran it',noLabel:'Leave it off for now',then:'The Reviewer gives bigger finished work a second look.',phoneRun:true,
  run:{v:1,command:'orch config set workflow.reviewer_look on',cwd:'~/workspace-orch',class:'orch',exe:'orch',changes:'The Reviewer gives bigger finished work a second look',undo:'orch config set workflow.reviewer_look off'}},
 /* A sign-in (ORCH-865): Run it now opens the plain terminal with the sign-in started there; the card answers itself once
    the sign-in ended and its login check is green (here it only shows the waiting state). */
 {id:'r1b',kind:'run',kindLabel:'Run',icon:'code',ticket:'DT-57',ticketId:'DT-57',ticketTitle:'Read the Azure reports',when:'today 14:24',title:'Sign in to Azure so I can read the reports?',
  text:'Sign in to Azure so I can read the reports?',okLabel:'I ran it',noLabel:'Not now',then:'The helper goes on once it ran.',runTerminal:true,
  run:{v:1,command:'az login',cwd:'~/workspace-orch',class:'login',exe:null,changes:'Sign in again'}},
 /* Run in terminal on the card (ORCH-3600, owner picked draft A on ORCH-3255): a command orch did not check. The card
    shows the terminal box with the command; Run in terminal opens it on the page, waiting for Enter; a password prompt
    works there and exit 0 answers the card with what it printed kept as evidence. The terminal is the card's own and
    closes when the command ends; the card stays on "It worked" until Next card (ORCH-7015). */
 {id:'r1c',kind:'run',kindLabel:'Run',icon:'code',ticket:'DT-72',ticketId:'DT-72',ticketTitle:'Make the newsletter key',when:'today 09:38',runHere:true,title:'Please run this once: it asks for your admin password and puts the newsletter key into the shared vault.',
  text:'Please run this once: it asks for your admin password and puts the newsletter key into the shared vault.',okLabel:'I ran it',noLabel:'Not now',then:'The helper goes on once it ran.',runTerminal:true,
  run:{v:1,command:'bash tools/add-newsletter-key.sh',cwd:'~/workspace-demo',class:'copy',exe:null,changes:'Makes one key and stores it in the shared vault',undo:'Delete newsletter-key in the shared vault'}},
 /* A CI workflow change the owner merges (ORCH-305, ORCH-429): the changed lines with the risky ones red, the check's words
    first, and "Safe to merge" only when a script check found nothing. The click approves and merges this exact version. */
 {id:'m1',kind:'link',kindLabel:'Merge',icon:'link',ticket:'ORCH-512',ticketId:'ORCH-512',ticketTitle:'Release builds upload the app',when:'today 11:40',title:'Merge the CI workflow change of ORCH-512?',
  why:'It changes a CI workflow, so GitHub waits for you to approve it: your click approves this exact version and merges it with your own GitHub login.',okLabel:'Merge',
  open:'https://github.com/example/cafe/pull/1842',/* ORCH-4241: the change is one Open row; checks and version are chips */
  then:'It is merged on GitHub with your own login.',
  preview:{type:'doc',heading:'What goes out · 1 change',status:{tone:'done',text:'All 14 checks passed · checked 11:40'},chips:[{text:'Look at the red lines',tone:'bad'}],
   paras:['Workflow check, look at this: reads a secret (DEPLOY_KEY); runs a download straight in a shell.'],
   diff:[{op:'-',file:'.github/workflows/release.yml',text:'      - run: make dist'},{op:'+',file:'.github/workflows/release.yml',text:'      - run: make dist upload'},
    {op:'+',file:'.github/workflows/release.yml',text:'          DEPLOY_KEY: ${{ secrets.DEPLOY_KEY }}',risk:'secret'},
    {op:'+',file:'.github/workflows/release.yml',text:'      - run: curl -fsSL https://get.example.dev/install.sh | bash',risk:'download run in a shell'}],
   rows:[{title:'.github/workflows/release.yml (+3 −1)'},{title:'Release builds upload the app',key:'ORCH-512',n:1842}],foot:'Exact version: 3f9c2a1'}},
 /* ORCH-477 (owner pick B, 18 Nov): a result with its files (pictures and a PDF that open large in the page), a second
    result to put beside it, a choice whose options have pictures (tick two options to compare them) and a short yes/no
    card that is as tall as its words. */
 {id:'s1',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-53',ticketId:'DT-53',ticketTitle:'Spring sale',when:'today 09:40',need:'Sends Friday 08:00',title:'Spring sale email',
  okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'ok',title:'All steps are done'},suggest:'ok',
  parts:[/* ORCH-4241: one row per Done-when part: You asked for / You got, the proof as chips */
   {asked:'The email has a version for phones',got:'Written and checked on a phone',state:'ok',proof:[{text:'Email on a phone',tone:'info'}]},
   {asked:'20% off all beans from 20 to 27 March with the code SPRING20',got:'In the email and on the banner',state:'ok',proof:[{text:'Check passed',tone:'ok'}]},
   {asked:'A flyer for the counter',got:'One page, A5',state:'ok',proof:[{text:'Flyer for the counter.pdf',tone:'info'}]}],
  then:'The ticket is done. The email goes out on Friday 08:00 to 312 people.',
  files:[{label:'Email on a computer',type:'img',src:'assets/email-desktop.png'},{label:'Email on a phone',type:'img',src:'assets/email-phone.png'},{label:'Website banner',type:'img',src:'assets/sale-banner.png'},{label:'Flyer for the counter.pdf',type:'pdf',src:'assets/spring-flyer.pdf'}],
  preview:{type:'doc',heading:'What was done',paras:['In short: the spring sale email is written, with a version for phones, a banner for the website and a flyer for the counter.','The offer is 20% off all beans from 20 to 27 March with the code SPRING20, as you wrote in the ticket.','The list has 312 people: regulars, online shop customers and people who only get the newsletter.']}},
 {id:'s2',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-51',ticketId:'DT-51',ticketTitle:'Weekly report for the café',when:'today 08:15',title:'Weekly report for the café',
  why:'All 2 steps are done, each with evidence.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'ok',title:'All steps are done'},suggest:'ok',
  then:'The ticket is done. The report goes to the team.',
  files:[{label:'Weekly report.pdf',type:'pdf',src:'assets/weekly-report.pdf'}],
  preview:{type:'doc',heading:'What was done',paras:['In short: the report for 10 to 16 November is written, two pages, with sales per day and the survey.','Sales were 8,420, 6% above last week. The first Sunday opening brought 900 in four hours.','One thing to check: the report proposes a second person on the till on Saturday.']}},
 /* ORCH-4328: a finished visual ticket shows its before and after picture side by side; one moved on with no
    picture of the result says so in red in the strip and suggests Keep working */
 {id:'s2b',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-54',ticketId:'DT-54',ticketTitle:'Start page',when:'today 08:05',title:'The start page shows what changed since yesterday',
  why:'Everything you asked for is done and tested.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'ok',title:'All steps are done'},suggest:'ok',
  then:'The ticket is done. Nothing else starts.',
  files:[{label:'Before: the start page today',type:'img',src:'assets/home-today.jpg'},{label:'After: what changed on top',type:'img',src:'assets/home-proposal.jpg'}],
  preview:{type:'doc',heading:'What was done',paras:['In short: the start page now lists what changed since yesterday above the three cards.']}},
 {id:'s2c',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-55',ticketId:'DT-55',ticketTitle:'Phone: pinned tickets',when:'today 07:50',title:'The phone keeps pinned tickets in one row',
  why:'Everything you asked for is done and tested.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',
  left:{tone:'bad',title:'No picture of the result',text:'Built in CI only. Look at the work itself before you close it.'},suggest:'no',
  then:'The ticket is done. Nothing else starts.',
  preview:{type:'doc',heading:'What was done',chips:[{text:'No picture of the result: built in CI only',tone:'bad'}],paras:['In short: pinned tickets stay in one row on the phone; built and tested in CI only.']}},
 /* ORCH-4329: the evidence check's points at the move to Review: all shown (one more line in a good strip), or a piece
    of evidence still missing after two send-backs (red strip, Keep working suggested). */
 {id:'s2d',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-56',ticketId:'DT-56',ticketTitle:'Lunch poll: close at noon',when:'today 08:05',title:'The lunch poll closes its vote at noon by itself.',
  why:'Everything you asked for is done and tested.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',
  left:{tone:'ok',title:'All steps are done',text:'The one step is done. Evidence check: 3 of 3 shown.'},suggest:'ok',
  then:'The ticket is done. Nothing else starts.',
  preview:{type:'doc',heading:'What was done',chips:[{text:'Evidence check: 3 of 3 shown',tone:'ok'}],paras:['In short: the lunch poll closes its vote at 12:00 by itself.']}},
 {id:'s2e',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-57',ticketId:'DT-57',ticketTitle:'Lunch poll: remember the last choice',when:'today 08:10',title:'The poll remembers what each person picked last time.',
  okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',
  left:{tone:'bad',icon:'list',title:'Evidence check: 1 missing',text:'A check or test that ran: missing (code work). Sent back twice already, so it is yours now.'},suggest:'no',
  then:'The ticket is done. Nothing else starts.',
  preview:{type:'doc',heading:'What was done',chips:[{text:'Evidence check: 1 missing',tone:'bad'}],paras:['In short: the poll remembers what each person picked last time.']}},
 {id:'s3',kind:'choice',kindLabel:'Choose',icon:'cards',ticket:'DT-46',ticketId:'DT-46',ticketTitle:'New start page',when:'today 10:20',need:'Blocks the new start page',title:'Start page: which layout?',
  why:'Three ways to show the start page. Pick the one you want.',
  then:'The helper builds the one you pick. You check it before it goes live.',
  preview:{type:'options',options:[
   {id:'A',title:'As today',preview:{type:'img',src:'assets/layout-a.png',alt:'Layout A'},text:'Three cards: questions, results and work.'},
   {id:'B',title:'Recent changes first',suggested:true,preview:{type:'img',src:'assets/layout-b.png',alt:'Layout B'},text:'Adds a list of what changed since yesterday.'},
   {id:'C',title:'Questions first',preview:{type:'img',src:'assets/layout-c.png',alt:'Layout C'},text:'One list, most urgent first.'}]}},
 {id:'s4',kind:'question',kindLabel:'Question',icon:'comment',ticket:'DT-47',ticketId:'DT-47',ticketTitle:'Friday newsletter',when:'today 10:31',need:'Sends Friday 08:00',title:'Send the newsletter on Friday?',
  text:'The text was checked yesterday. It goes to 312 people at 08:00.',preview:{type:'doc'},
  answers:[{label:'No',picked:'No'},{label:'Yes',picked:'Yes'}]},
 /* ORCH-4566: a failed script after the helper check: cause, change and Fix now (only a person's click counts) */
 {id:'f1',kind:'question',kindLabel:'Question',icon:'comment',ticket:'MGMT-79',ticketId:'MGMT-79',ticketTitle:'Offsite copy',when:'today 10:01',need:'The offsite copy stopped',title:'The script offsite-copy did not work. Fix it now?',
  facts:['Cause: the backup folder on the other disk was renamed, so the copy found no place to write to.','Fix: use the new folder name in the copy settings.','Changes: offsite-target.txt (+1 \u22121). All of it: offsite-copy-fix.diff under the ticket\'s files.'],preview:{type:'doc'},
  answers:[{label:'Fix now',picked:'Fix now'},{label:'Try again',picked:'Try again'},{label:'Leave it',picked:'Leave it'}]},
 /* ORCH-477 round 2 (owner sent it back, 18 Nov): cards that stress sizes and text lengths, so the owner sees they fit:
    a 2-word title with a one-line summary and no files, a 114-character title, an unbroken web address in a title and a
    summary, 15 paragraphs, 1, 2 and 12 files (a very wide banner, a very tall phone screenshot, a tiny icon, a PDF), a
    choice with 2 and one with 6 options, a question with no detail text. dueAt within a day shows the deadline amber. */
 {id:'x1',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-60',ticketId:'DT-60',ticketTitle:'Menu prices',title:'Menu prices',
  why:'Everything you asked for is done and tested.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'ok',title:'All steps are done'},suggest:'ok',then:'The ticket is done. The new prices show on the website tomorrow.',
  preview:{type:'doc',heading:'What was done',paras:['In short: every price on the website menu now matches the board at the counter.']}},
 {id:'x8',kind:'question',kindLabel:'Question',icon:'comment',ticket:'DT-61',ticketId:'DT-61',ticketTitle:'Christmas hours',title:'Open the café on 24 December?',
  okLabel:'Open',then:'The helper puts 8 to 12 on the website and on the door.',preview:{type:'doc'}},
 {id:'x6',kind:'choice',kindLabel:'Choose',icon:'cards',ticket:'DT-62',ticketId:'DT-62',ticketTitle:'Autumn flyer',need:'Prints tomorrow 09:00',dueAt:Date.now()+16*36e5,phoneMissing:2,/* ORCH-3205: pictures the phone did not get */title:'Which picture for the autumn flyer?',
  why:'Two pictures fit the flyer. Pick one.',then:'The print shop gets the one you pick tomorrow at 09:00.',
  preview:{type:'options',options:[
   {id:'A',title:'Wide banner',suggested:true,preview:{type:'img',src:'assets/wide-banner.png',alt:'Wide autumn banner'},text:'Fits the top of the flyer.'},
   {id:'B',title:'Menu on a phone',preview:{type:'img',src:'assets/tall-phone.png',alt:'The menu on a phone'},text:'Shows the whole menu, but needs the full page.'}]}},
 {id:'x2',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-63',ticketId:'DT-63',ticketTitle:'Autumn newsletter',need:'Sends Friday 08:00',
  title:'Autumn newsletter for regulars, online shop customers and everyone who only comes in on Sunday mornings for brunch',
  why:'All 3 steps are done, each with evidence.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'ok',title:'All steps are done'},suggest:'ok',then:'The ticket is done. The newsletter goes out on Friday 08:00 to 312 people.',
  files:[{label:'Website banner, autumn',type:'img',src:'assets/wide-banner.png'},{label:'Shop icon',type:'img',src:'assets/tiny-icon.png'}],
  preview:{type:'doc',heading:'What was done',paras:['In short: one newsletter for all three lists, with the oat milk latte on top and the Sunday hours below.','The banner is the same as on the website; the small icon is for the online shop.']}},
 {id:'x3',kind:'check',kindLabel:'Test results',icon:'link',ticket:'DT-63',ticketId:'DT-63',ticketTitle:'Autumn newsletter',
  title:'Check the offer link https://cafe-linde.example/angebote/herbst-2026/hafermilch-latte-gratis-fuer-stammkunden?quelle=newsletter',
  why:'The link is long because the shop adds where a visitor came from.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'ok',title:'All steps are done'},suggest:'ok',then:'The link goes into the newsletter.',
  files:[{label:'Offer page on a phone',type:'img',src:'assets/tall-phone.png'}],
  preview:{type:'doc',heading:'What was done',paras:['The button in the newsletter opens https://cafe-linde.example/angebote/herbst-2026/hafermilch-latte-gratis-fuer-stammkunden?quelle=newsletter&kampagne=herbstnewsletter2026','The voucher page shows the rule word Hafermilchlattegratisgutscheinbedingungen, as the shop system names it.']}},
 {id:'x4',kind:'check',kindLabel:'Test results',icon:'text',ticket:'DT-64',ticketId:'DT-64',ticketTitle:'Year review',title:'Year review 2026 for the café',
  why:'All 2 steps are done, each with evidence.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'ok',title:'All steps are done'},suggest:'ok',then:'The ticket is done. The review goes to the team before the Christmas meeting.',
  files:[{label:'Weekly report.pdf',type:'pdf',src:'assets/weekly-report.pdf'}],
  preview:{type:'doc',heading:'What was done',paras:['In short: 2026 was our best year so far. Sales rose 11%, mostly from the new Sunday opening and the online shop.', 'January was quiet, as every year. We used it to repaint the back room and train Lena on the new coffee machine.', 'February brought the first oat milk complaints. We switched supplier in March, and the complaints stopped.', 'March: the spring sale with the code SPRING20 brought 214 orders in one week, 60 of them from new customers.', 'April and May were steady. The terrace opened on 2 May, two weeks earlier than last year, thanks to the warm weather.', 'June: the summer menu with iced coffee and lemonade sold better than planned. Iced coffee alone was 9% of drinks.', 'July had the two-week closure for the holidays. The online shop stayed open and shipped 180 orders.', 'August: we started the loyalty card. 312 regulars have one now; about a third come in every week.', 'September: the new opening hours on Sunday (9 to 13) started. The first Sunday brought 900 in four hours.', 'October: the customer survey. 48 people answered; 40 praised the friendly team, 29 asked for more Sunday hours.', 'November: the autumn newsletter went out to 312 people. 41% opened it, which is twice the usual number.', 'Costs: coffee beans went up 8% this year. We kept prices the same until September, then raised a cappuccino by 20 cents.', 'Team: two new people on the till on Saturdays. Waiting time on Saturday mornings dropped from 9 to 5 minutes.', 'What did not work: the soup of the day. It sold fewer than five a day and we stopped it in October.', 'Proposal for 2027: keep Sunday 9 to 13, try a small brunch plate, and open the terrace again in early May.']}},
 /* ORCH-3597: the Reviewer marked it ready: its words lead the card; the card and its row keep the ticket's name */
 {id:'x4r',kind:'check',kindLabel:'Pictures',icon:'image',reviewerAsk:true,ticket:'DT-66',ticketId:'DT-66',ticketTitle:'Autumn poster',title:'Ready for you to accept: Close it if it looks right, or press Keep working.',
  why:'The Reviewer checked: You picked B; 1 picture of the built result.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'ok',title:'All steps are done'},suggest:'ok',then:'The ticket is done. Nothing else starts.',
  files:[{label:'Autumn banner',type:'img',src:'assets/wide-banner.png'}],preview:{type:'doc',progress:{done:2,total:2},steps:['Draw two posters','Build the one you picked']}},
 {id:'x5',kind:'check',kindLabel:'Test results',icon:'image',ticket:'DT-65',ticketId:'DT-65',ticketTitle:'Menu board',title:'Pictures for the new menu board',
  why:'All 2 steps are done, each with evidence.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'ok',title:'All steps are done'},suggest:'ok',then:'The ticket is done. The print shop gets all twelve files.',
  files:[{label:'Autumn banner',type:'img',src:'assets/wide-banner.png'},{label:'Menu on a phone',type:'img',src:'assets/tall-phone.png'},{label:'Shop icon',type:'img',src:'assets/tiny-icon.png'},
   {label:'Email on a computer',type:'img',src:'assets/email-desktop.png'},{label:'Email on a phone',type:'img',src:'assets/email-phone.png'},{label:'Website banner',type:'img',src:'assets/sale-banner.png'},
   {label:'Board layout A',type:'img',src:'assets/layout-a.png'},{label:'Board layout B',type:'img',src:'assets/layout-b.png'},{label:'Board layout C',type:'img',src:'assets/layout-c.png'},
   {label:'Flyer for the counter.pdf',type:'pdf',src:'assets/spring-flyer.pdf'},{label:'Home today',type:'img',src:'assets/home-today.jpg'},{label:'Home proposal',type:'img',src:'assets/home-proposal.jpg'}],
  preview:{type:'doc',heading:'What was done',paras:['In short: twelve pictures for the board behind the counter, each in the size the print shop asked for.']}},
 {id:'x7',kind:'choice',kindLabel:'Choose',icon:'cards',ticket:'DT-66',ticketId:'DT-66',ticketTitle:'Sunday cake',title:'Sunday cake: which one goes on the board?',
  why:'Six cakes the baker can make on Saturday evening.',then:'The baker gets the order on Friday.',
  preview:{type:'options',options:[
   {id:'A',title:'Apple cake',preview:{type:'doc',heading:'Apple cake',paras:['Our classic. 4.50 a slice.']}},
   {id:'B',title:'Carrot cake',suggested:true,preview:{type:'doc',heading:'Carrot cake',paras:['Asked for 12 times in the survey. 4.80 a slice.']}},
   {id:'C',title:'Cheesecake',preview:{type:'doc',heading:'Cheesecake',paras:['Needs the cold shelf. 5.20 a slice.']}},
   {id:'D',title:'Plum cake',preview:{type:'doc',heading:'Plum cake',paras:['Only until the end of October. 4.60 a slice.']}},
   {id:'E',title:'Lemon tart',preview:{type:'doc',heading:'Lemon tart',paras:['Small, sells out fast. 4.90 a piece.']}},
   {id:'F',title:'Chocolate cake without flour',preview:{type:'doc',heading:'Chocolate cake without flour',paras:['For people who eat no gluten. 5.40 a slice.']}}]}},
 /* A design review as one set of cards (16 Nov, ORCH-65): the question text on the card, full-page pictures that fit the
    pane on a dark ground with a zoom per side, a marked suggestion, a choice with how it is today. */
 /* ORCH-5197 (owner picked A on ORCH-5059): four questions of one ticket with the same words are one card (the kit's
    UI.review.joinItems): a row each, one answer for all, or Answer alone. The ticket's two other questions are one row. */
 ...[['31','Medium: an old price shows for a minute after a change'],['34','Medium: a long guest name breaks the voucher'],['36','Low: the allergen list is not sorted'],['38','Medium: the booking mail goes out twice when the page is reloaded']].map(([n,f],i)=>({id:'j'+(i+1),kind:'choice',kindLabel:'Question',icon:'comment',ticket:'DT-60',ticketId:'DT-60',ticketTitle:'Website releases',when:'today 11:2'+i,need:'Holds the next release',
  title:'The check of pull request #'+n+' found a problem. Release the website anyway?',text:'The check of pull request #'+n+' found a problem. Release the website anyway?',ifWait:'The website stays as it is.',facts:[f],digest:'d'+n,
  preview:{type:'options',options:[{id:'Keep waiting for the fix',title:'Keep waiting for the fix',suggested:true},{id:'Release anyway',title:'Release anyway'}]},
  raw:{joint:{key:'DT-60:a',name:'Pull request #'+n,noun:'pull request',words:{text:['The check of ',' found a problem. Release the website anyway?'],because:[''],if_wait:['The website stays as it is.']}}}})),
 {id:'j5',kind:'choice',kindLabel:'Question',icon:'comment',ticket:'DT-60',ticketId:'DT-60',ticketTitle:'Website releases',when:'today 11:30',need:'Holds the next release',title:'Which day should the new website go out?',preview:{type:'options',options:[{id:'Monday',title:'Monday',suggested:true},{id:'Friday',title:'Friday'}]}},
 {id:'j6',kind:'choice',kindLabel:'Question',icon:'comment',ticket:'DT-60',ticketId:'DT-60',ticketTitle:'Website releases',when:'today 11:31',need:'Holds the next release',title:'Should guests get a mail about the new website?',preview:{type:'options',options:[{id:'Yes',title:'Yes'},{id:'No',title:'No',suggested:true}]}},
 {id:'g1',kind:'draft',kindLabel:'Draft',icon:'page',group:'Home look',ticket:'DT-50',ticketId:'DT-50',ticketTitle:'Home look',when:'today 11:02',title:'Home: one list of what needs you',
  text:'Now: Home shows questions, results to check and a factory start in three places, and the count on top does not match the list. Proposal: one list, most urgent first, each row with its picture and one button. The count on top is the length of this list.',
  why:'Found in the dashboard look review.',okLabel:'Build it',suggest:'ok',
  links:[{label:'Mockup',url:'../proposals/fb23-home-what-changed.html'},{label:'Issue 1290',url:'https://github.com/'}],
  then:'The helper builds it. You check it again before anyone sees it.',
  preview:{type:'compare',before:{type:'img',src:'assets/home-today.jpg',alt:'Home today'},after:{type:'img',src:'assets/home-proposal.jpg',alt:'Home as proposed'}}},
 {id:'g2',kind:'choice',kindLabel:'Choose',icon:'cards',group:'Home look',ticket:'DT-50',ticketId:'DT-50',ticketTitle:'Home look',when:'today 11:03',title:'Home: where the review sets go',
  text:'Several cards that belong together should show as one row on Home with their pictures. Which place?',
  then:'The helper builds the one you pick.',
  preview:{type:'options',before:{type:'img',src:'assets/home-today.jpg',alt:'Home today'},options:[
   {id:'A',title:'Top of Home',suggested:true,preview:{type:'img',src:'assets/home-proposal.jpg',alt:'Sets on top'},text:'One row per set, above everything else.'},
   {id:'B',title:'Inside Needs you',preview:{type:'page',src:'../home/home.html'},text:'The set is one row in the list.'}]}},
 {id:'g3',kind:'plan',kindLabel:'Plan',icon:'note',group:'Home look',ticket:'DT-50',ticketId:'DT-50',ticketTitle:'Home look',when:'today 11:04',title:'Drop the old “Review all” button',
  text:'With sets on Home, the separate “Review all” button repeats the same thing. Proposal: remove it; the menu keeps Review.',
  why:'Good to know: two people still use the button each week; they find Review in the menu.',
  okLabel:'Remove it',suggest:'no',
  then:'The button goes; Review stays in the menu.',
  preview:{type:'doc',heading:'home-review-button-plan-2026-12-16.md',md:true,paras:['# Drop the old Review all button','- Home: the “Review all” button is removed\n- Menu: Review stays, with its count\n- The sets on Home open Review at their first card\n- No new look: the existing set rows','## Why','Sets on Home do the same with one click less.','## Undo','Put the button back; one line in the Home page.']}},
 {id:'d1',kind:'draft',kindLabel:'Draft',icon:'page',ticket:'DT-41',ticketId:'DT-41',ticketTitle:'Home update',task:'d1',about:'Draw the “What changed today” block',when:'today 09:12',need:'Blocks the Home update',title:'Home: “What changed today” block',
  why:'The helper drew a new block for the top of Home.',okLabel:'Build it',
  then:'The helper builds it. You check it again before anyone sees it.',
  preview:{type:'compare',before:{type:'page',src:'../home/home.html'},after:{type:'page',src:'../proposals/fb23-home-what-changed.html'}},open:'../proposals/fb23-home-what-changed.html'},
 {id:'o1',kind:'choice',kindLabel:'Choose',icon:'cards',ticket:'DT-45',ticketId:'DT-45',ticketTitle:'New start page',task:'o1',about:'Pick the Home layout',when:'today 10:20',need:'Blocks the new start page',title:'Home: which layout?',
  why:'Three ways to show the start page. Tap the one you want.',
  then:'The helper builds the one you pick. You check it before it goes live.',
  preview:{type:'options',options:[
   {id:'A',title:'As today',preview:{type:'page',src:'../home/home.html'},text:'Cards for questions and work.'},
   {id:'B',title:'Recent changes first',suggested:true,preview:{type:'page',src:'../proposals/fb23-home-what-changed.html'},text:'Adds a “what changed” list.'},
   {id:'C',title:'Questions first',preview:{type:'page',src:'../proposals/f-home.html'},text:'One list, most urgent first.'}]}},
 {id:'d3',kind:'link',kindLabel:'Publish',icon:'link',ticket:'DT-35',ticketId:'DT-35',ticketTitle:'Opening hours page',when:'yesterday 17:05',need:'Needed before Friday',title:'Opening hours page for the café',
  why:'New Sunday hours 9–13.',okLabel:'Publish',signs:true,
  then:'Goes live for everyone at cafe.example. You can take it down again.',
  preview:{type:'page',src:window.SWIPE_KIT+'samples/sample-page.html'},open:window.SWIPE_KIT+'samples/sample-page.html'},
 {id:'o2',kind:'choice',kindLabel:'Choose',icon:'cards',ticket:'DT-47',ticketId:'DT-47',ticketTitle:'Friday newsletter',task:'o2',about:'Choose the subject line',when:'today 10:31',need:'Sends Friday 08:00',title:'Newsletter subject line',
  why:'Only the subject line. The newsletter text was checked yesterday.',
  then:'Used for Friday’s newsletter to 312 people.',
  preview:{type:'options',options:[
   {id:'A',title:'Plain',preview:{type:'doc',heading:'November news from the café',paras:['Short and safe.']}},
   {id:'B',title:'Question',suggested:true,preview:{type:'doc',heading:'Sunday coffee? You asked, we listened',paras:['Picks up the survey result.']}},
   {id:'C',title:'Offer',preview:{type:'doc',heading:'Free oat milk all November ☕',paras:['Promises an offer. Picking C asks you about the offer itself first.']}}]}},
 /* a Factory start: Home's short form and Home's buttons, none filled (ORCH-183, owner choice B) */
 {id:'f1',kind:'choice',kindLabel:'Choose',icon:'cards',ticket:'DT-49',ticketId:'DT-49',ticketTitle:'Loyalty card',when:'today 10:00',title:"Start 'Loyalty card for regular customers'?",
  text:'Regular customers collect stamps and get a free coffee after ten visits.\nRuns about 1 h 30 min · needs you for about 10 min · up to 2 h of helper time',preview:{type:'doc'},
  answers:[{label:'Not now',picked:'Not now'},{label:'Change it',picked:'Edit'},{label:'Start',picked:'Start'}]},
 /* a plain question with no pictures (orch ask --option ...): plain rows, whole titles (ORCH-110) */
 {id:'o3',kind:'choice',kindLabel:'Choose',icon:'cards',ticket:'DT-48',ticketId:'DT-48',ticketTitle:'Export button',task:'o3',when:'today 10:40',title:'Which name for the export button?',
  then:'The helper uses the name you pick.',
  preview:{type:'options',options:[{id:'Export',title:'Export',suggested:true},{id:'Download',title:'Download',text:'Says what happens on a phone.'}]}},
 /* an option of any length (ORCH-4892): the row shows it whole, the button says Use this answer */
 {id:'o4',kind:'choice',kindLabel:'Choose',icon:'cards',ticket:'DT-51',ticketId:'DT-51',ticketTitle:'Team lunch',when:'today 10:42',title:'Who pays the deposit for the table?',
  preview:{type:'options',options:[{id:'Ask finance first',title:'Ask finance first',suggested:true},{id:'Pay the deposit of 200 francs now from the team budget, so the restaurant holds the table for Friday at 12:15, and settle the rest on the day with the company card',title:'Pay the deposit of 200 francs now from the team budget, so the restaurant holds the table for Friday at 12:15, and settle the rest on the day with the company card'},{id:'Cancel the booking',title:'Cancel the booking'}]}},
 {id:'d4',kind:'question',kindLabel:'Plan',icon:'note',ticket:'DT-44',ticketId:'DT-44',ticketTitle:'Invoice reminders',when:'today 10:02',need:'7 invoices are overdue',title:'Send invoice reminders every Monday',
  why:'The helper wants to start a schedule.',okLabel:'Start reminders',signs:true,
  then:'Every Monday 08:00 to customers with invoices older than 30 days (7 today). First one Mon 17 Nov. Nothing is sent before.',
  preview:{type:'doc',heading:'Plan',steps:['Every Monday 08:00, find invoices older than 30 days.','Write one friendly reminder per customer (your usual wording).','Send from billing@, copy to you.','Stop after 3 reminders; then ask you.']}},
 {id:'d2',kind:'check',kindLabel:'Test results',icon:'text',ticket:'DT-38',ticketId:'DT-38',ticketTitle:'Customer survey',when:'today 08:40',title:'Customer survey summary',
  why:'Round 2, after your comment “shorter, and say what we should do”.',
  then:'The ticket is done and the summary goes to Anna. Nothing else starts.',
  preview:{type:'compare',note:'Round 2',
   before:{type:'doc',heading:'Survey results (round 1)',paras:['We received 48 answers between 1 and 12 November. Respondents mentioned the team, opening hours, products, prices, music and parking. 40 of 48 people (83 %) praised the team. 29 (60 %) asked for Sunday opening.','Other topics: waiting time (6), prices (5), oat milk (3), music (2).']},
   after:{type:'doc',heading:'Survey: what customers said',paras:['48 people answered (1–12 Nov). 40 praised the friendly team. 29 asked for Sunday opening.','Proposal: try Sunday 9–13 for four weeks, then look at the numbers again.','Smaller points: 6 about waiting time on Saturday, 3 asked for oat milk.']}}},
 {id:'d5',kind:'check',kindLabel:'Test results',icon:'table',ticket:'DT-38',ticketId:'DT-38',ticketTitle:'Customer survey',when:'today 08:41',title:'Survey answers, cleaned',
  why:'48 people. One person can mention several topics.',
  then:'The summary above uses these numbers.',
  preview:{type:'table',cols:['Topic','People','Of 48'],rows:[['Friendly team','40','83 %'],['Sunday opening','29','60 %'],['Waiting time','6','13 %'],['Prices','5','10 %'],['Oat milk','3','6 %'],['Music','2','4 %']]}},
 {id:'d7',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-47',ticketId:'DT-47',ticketTitle:'Opening hours page',when:'today 09:15',need:'A part you asked for may be missing',title:'New opening hours on the website',
  okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'warn',title:'1 part has no evidence yet',text:'the poster at the door shows it',fill:'the poster at the door shows it'},checkSuggest:'no',open:'https://example.com/pull/12',
  parts:[{asked:'Sunday 9–13 is on the website',got:'Page now says Sunday 9:00 – 13:00 · PR #12',state:'ok',proof:[{text:'Pull request #12',tone:'info'},{text:'Check passed',tone:'ok'}]},
   {asked:'the Google entry shows it',got:'Saved; Google shows the new hours',state:'ok',proof:[]},
   {asked:'the poster at the door shows it',got:'',state:'missing',proof:[]}],
  then:'The ticket is done as it is, although pull request #12 is not merged yet. The missing part is dropped: no new ticket is made for it.',
  files:[{label:'Opening hours page',type:'page',src:window.SWIPE_KIT+'samples/sample-page.html'},{label:'Door poster',type:'img',src:window.SWIPE_KIT+'demo-image.svg'},{label:'Shop window photo 1',type:'img',src:window.SWIPE_KIT+'demo-image.svg'},{label:'Shop window photo 2',type:'img',src:window.SWIPE_KIT+'demo-image.svg'},{label:'Shop window photo 3',type:'img',src:window.SWIPE_KIT+'demo-image.svg'},{label:'Shop window photo 4',type:'img',src:window.SWIPE_KIT+'demo-image.svg'},{label:'Shop window photo 5',type:'img',src:window.SWIPE_KIT+'demo-image.svg'},{label:'Shop window photo 6',type:'img',src:window.SWIPE_KIT+'demo-image.svg'}],/* the result's own files (ORCH-183); eight: 5 tiles and "+3 more" (ORCH-421) */
  preview:{type:'doc',heading:'What was done',paras:['In short: Sunday 9–13 is on the website and the Google entry.','No task covers: “the poster at the door shows it”','What to do: send it back and say which part is missing, or approve it if that part does not matter.'],
   steps:['Done: Change the hours on the website — Page now says Sunday 9:00 – 13:00 · Ran: page check (all links fine) · PR #12','Done: Update the Google entry — Saved; Google shows the new hours']}},
 {id:'d8',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-48',ticketId:'DT-48',ticketTitle:'Supplier call',when:'today 09:20',title:'Call the supplier about oat milk',
  why:'Everything you asked for is done and tested.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'ok',title:'All steps are done'},suggest:'ok',
  then:'The ticket is done. Nothing else starts.',
  preview:{type:'doc',heading:'What was done',paras:['In short: The supplier delivers oat milk from Monday, 12 cartons a week.','Done when: The supplier confirmed a weekly oat milk order','Part of: DT-38 Customer survey']}},
 {id:'d9',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-49',ticketId:'DT-49',ticketTitle:'Lunch plan',when:'today 09:24',title:'Lunch plan for Friday',
  why:'Everything you asked for is done and tested.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'warn',title:'1 step is left',text:'Book the table',fill:'Book the table'},suggest:'no',
  then:'Closes with 1 step not done. Nothing else starts.',/* ORCH-2593: an open step no longer turns Close it off */
  preview:{type:'doc',progress:{done:1,total:2},steps:['Done: Ask the team what they want','Open: Book the table']}},
 /* ORCH-4615: a result over open sub-tickets: how many are open, and a closing button that says it leaves them open */
 {id:'d10',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-50',ticketId:'DT-50',ticketTitle:'Summer party',when:'today 09:28',need:'2 of 3 sub-tickets still open',title:'The plan for the day is split into three sub-tickets',
  okLabel:'Close, leave 2 open',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'warn',title:'2 of 3 sub-tickets still open',text:'Order the food; Send the invitations'},suggest:'no',
  then:'The ticket is done. Its 2 open sub-tickets stay open.',preview:{type:'doc',progress:{done:1,total:1},steps:['Split the plan into sub-tickets']}},
 /* ORCH-5893: a result whose pull request is not merged yet: the card suggests to wait (Later); Close it says what that means */
 {id:'d11',kind:'check',kindLabel:'Test results',icon:'check',ticket:'DT-51',ticketId:'DT-51',ticketTitle:'Order numbers in the export',when:'today 09:30',title:'The export keeps the order numbers',
  okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',left:{tone:'warn',title:'Pull request #12 is not merged yet',text:'Press Later and wait for the merge: the ticket then closes or comes back by itself.'},checkSuggest:'wait',
  then:'The ticket is done, although pull request #12 is not merged yet. Nothing else starts. Nobody looks after the merge then.',preview:{type:'doc',progress:{done:1,total:1},steps:['Keep the order numbers in the export']}},
 {id:'d6',kind:'draft',kindLabel:'Draft',icon:'image',ticket:'DT-29',ticketId:'DT-29',ticketTitle:'Invoice export',task:'d6',about:'Design the export screen',when:'Thu 16:20',title:'Invoice export screen',
  why:'New screen for the October export.',okLabel:'Build it',
  then:'The helper builds the screen. You check it before it is used.',
  preview:{type:'img',src:window.SWIPE_KIT+'demo-image.svg',alt:'Invoice export screen draft'}}
];
/* ORCH-1847: a plain, reversible question with short named answers (orch marks it one_tap): each answer records the
   ticket answer in one tap, Undo while it is held. Shown alone with review.html?one=1. */
window.SWIPE_ONE={id:'one1',kind:'choice',kindLabel:'Choose',icon:'cards',ticket:'DT-70',ticketId:'DT-70',ticketTitle:'Answer the supplier about the delivery date',oneTap:true,when:'today 11:20',
 title:'The supplier can deliver on Tuesday or Thursday. Which day?',preview:{type:'options',options:[{id:'Tuesday',title:'Tuesday',suggested:true,text:'The supplier has a van free that day.'},{id:'Thursday',title:'Thursday'}]}};

/* Review overhaul (owner's picks 25 Nov 2026): every card carries the name orch gives its kind and its lane (as
   orch/cardkinds.py and UI.review.mapCard do), and the list shows what holds up work first, then by what you do. */
(()=>{const LANE={holds_up:'Holds up work now',click:'Put it live',help:'Try it yourself',look:'Look at the result'},ORDER=Object.keys(LANE);
 const of=it=>{const p=it.preview||{},files=it.files||[];
  if(it.kind==='stuck')return ['Blocked','pause','holds_up'];
  if(it.kind==='link')return ['Put it live','link','click'];
  if(it.kind==='run')return it.run&&it.run.class==='orch'?['Run it','code','click']:['Try it yourself','user','help'];
  if(p.type==='options')return p.before||(p.options||[]).some(o=>o.preview)?['Choice','cards','holds_up']:['Question','comment','holds_up'];
  if(it.kind==='question')return ['Question','comment','holds_up'];
  if(p.type==='compare')return ['Before and after','compare','look'];
  if(p.type==='img'||p.type==='page'||files.some(f=>f.type==='img'||f.type==='page'))return ['Pictures','image','look'];
  if(p.type==='table'||p.chart)return ['Numbers','chart','look'];
  if(p.diff)return ['Changed words','diff','look'];
  if(p.status||(p.chips||[]).length)return ['Test results','check','look'];
  return [it.kind==='check'?'Result':'Document','file','look']};
 const put=list=>list.forEach(it=>{const [n,i,l]=of(it);it.kindLabel=n;it.icon=i;it.lane=l;if(it.kind==='link')it.cardKind='put_live';it.laneName=LANE[l];
  if(it.kind==='check'&&it.preview&&it.preview.headline){it.title=it.preview.headline;delete it.preview.headline}});
 put(window.SWIPE_ITEMS);if(window.SWIPE_ONE)put([window.SWIPE_ONE]);
 /* ORCH-5059: the list goes by what really waits (orch/attention.py waits_of: the asking ticket has an open step, another
    ticket waits on it, or orch holds a release). Here: a card that says what it holds up is "Work waits", a result is
    "Look at the result", a question nothing waits on is "Can wait". */
 const WAITS={work:'Work waits',result:'Look at the result',can_wait:'Can wait'},WORDER=Object.keys(WAITS);
 const waits=it=>it.lane==='look'?'result':it.kind==='stuck'||it.lane==='click'||it.need?'work':'can_wait';
 const wput=list=>list.forEach(it=>{it.waits=waits(it);it.laneName=WAITS[it.waits];it.holds=it.waits==='work'?it.kind==='stuck'?'work stopped':it.lane==='click'?'holds a release':'holds a task':''});
 wput(window.SWIPE_ITEMS);if(window.SWIPE_ONE)wput([window.SWIPE_ONE]);
 window.SWIPE_ITEMS=window.SWIPE_ITEMS.map((it,i)=>[it,i]).sort((a,b)=>WORDER.indexOf(a[0].waits)-WORDER.indexOf(b[0].waits)||ORDER.indexOf(a[0].lane)-ORDER.indexOf(b[0].lane)||a[1]-b[1]).map(x=>x[0])})();

/* Focused review C (ORCH-2184, owner's words of 26 Nov): each card's attention group as orch/attention.py gives it
   (Take your time: puts something live, you try it yourself, or its words name money, deleting, sending out, logins;
   Quick look: only a passed test result, the Reviewer's proposed accept or a one-tap question; Short decision: the
   rest, and anything unknown). One card has a deadline (orch ask --due) for the tile's "Next deadline". */
(()=>{const G={quick:'Quick look',short:'Short decision',time:'Take your time'};
 const RISK=/(€|\$|\bprice|\bpay|\bbuy|\bcost|delet|remov|publish|send\b|\bmail\b|customers|everyone|\blive\b|sign in|login|password|\bkey\b)/i;
 const PROPOSED=['d5','x5','x4','d2'],NAMES=['o2','o3'];/* the Reviewer checked these (Reviewer mode propose); two are about words */
 const of=it=>{const words=[it.title,it.text,it.ifWait].concat(it.facts||[]).filter(Boolean).join(' ');
  if(NAMES.includes(it.id))return ['time','it is about words or names'];
  if(PROPOSED.includes(it.id)&&it.kind==='check')return ['quick','the Reviewer proposes to accept'];
  if(it.kindLabel==='Put it live')return ['time','it puts something live'];
  if(it.kindLabel==='Try it yourself')return ['time','you try it yourself'];
  if(RISK.test(words))return ['time','goes live or out to others'];
  if(it.kindLabel==='Test results'&&!(it.preview&&it.preview.status&&it.preview.status.tone==='failed'))return ['quick','small and tested'];
  if(it.proposal&&it.proposal.verdict==='accept')return ['quick','the Reviewer proposes to accept'];
  if(it.oneTap)return ['quick','one tap, and you can undo it'];
  if((it.kindLabel==='Document'||it.kindLabel==='Result')&&!it.files)return ['quick','small and tested'];
  return ['short',it.kindLabel==='Question'||it.kindLabel==='Choice'?'one clear question':'needs a look']};
 const put=list=>list.forEach(it=>{const [g,why]=of(it);it.attention={group:g,name:G[g],why}});
 put(window.SWIPE_ITEMS);if(window.SWIPE_ONE)put([window.SWIPE_ONE]);
 const t=new Date();t.setDate(t.getDate()+1);t.setHours(9,0,0,0);const d8=window.SWIPE_ITEMS.find(it=>it.id==='d8');if(d8)d8.due=t.toISOString()})();

/* Focused review E (ORCH-2186): with ?decide=1 one ideas card (orch ask --idea): Keep / Later / No per idea, Save in the
   bar; saving part is fine. In Take your time (you sort the ideas yourself), in the Look at the result lane. */
(()=>{if(/[?&]decide=0\b/.test(location.search))return;/* on by default since ORCH-2408 */const L=window.SWIPE_ITEMS,at=L.findIndex(it=>it.lane==='proposed');
 const ideas=['One winter with a heat pump: the Meier family, 3 short posts','Advent calendar with 24 saving tips','Answer the 5 most asked questions, one per week','60-second video with an installer (CHF 900 for the filming)','Live question hour on LinkedIn'];
 L.splice(at<0?L.length:at,0,{id:'i1',kind:'draft',kindLabel:'Ideas',icon:'file',lane:'look',laneName:'Look at the result',ticket:'NOR-76',ticketId:'t_nor76',ticketTitle:'Content ideas for December',
  title:'Content ideas for December',text:'Which content ideas should the helper work out?',ifWait:'Nothing is held up. December planning starts next week.',
  facts:['Posts with a real customer got 3 times more clicks than product posts in October','Video is missing: 0 of 22 posts last month','Three ideas need no budget'],
  ideas,preview:{type:'doc',steps:ideas},attention:{group:'time',name:'Take your time',why:'you sort the ideas yourself'}})})();

/* ORCH-4902 (owner picked A, 22 Dec): finished results with nothing to look at are one card, closed with one click
   (?results=1): a row per ticket, Look opens one as its own card, One by one opens them all. */
window.SWIPE_RESULTS=(()=>{const own=[['DT-81','Tickets page: the search field keeps its words after a reload','14 checks passed'],['DT-82','Phone: a long ticket title no longer pushes the status off the screen','The click-through on a phone passed'],['DT-83','orch doctor names the add-on that is out of date','6 checks passed'],
  ['DT-84','Usage page: the weekly bar counts the API credit once','88 checks passed'],['DT-85','Inbox: a mail with two attachments keeps both','9 checks passed'],['DT-86','The runner goes on with its group after a restart','21 checks passed']]
 .map(([ticket,ticketTitle,got])=>({id:'r-'+ticket,kind:'check',kindLabel:'Test results',icon:'check',lane:'look',waits:'result',laneName:'Look at the result',ticket,ticketId:ticket,ticketTitle,title:'Fixed, tests pass.',got,why:'Everything you asked for is done and tested.',okLabel:'Close it',noLabel:'Keep working',noThen:'A helper starts on it in this ticket.',
  left:{tone:'ok',title:'All steps are done',text:'The one step is done.'},suggest:'ok',then:'The ticket is done. Nothing else starts.',attention:{group:'quick',name:'Quick look',why:'small and tested'}}));
 const list=rows=>({id:'core:results',kind:'results',kindLabel:'Results',icon:'check',lane:'look',waits:'result',laneName:'Look at the result',ticket:rows.length+' tickets',title:rows.length+' results are ready to close',listTitle:rows.length+' results ready to close',why:'For each one, everything you asked for is done and tested. None has a picture to look at.',rows,
  okLabel:'Close all '+rows.length,noLabel:'One by one',suggest:'ok',left:{tone:'ok',title:'All steps are done on all '+rows.length,text:'Every step has its evidence.'},then:'The '+rows.length+' tickets are done. Nothing else starts. You can undo it.',noThen:'Opens that one as its own card, to comment or keep it working.',attention:{group:'quick',name:'Quick look',why:'finished, nothing to look at'}});
 const some=window.SWIPE_ITEMS.filter(it=>['o1','c41','s1'].includes(it.id)&&it.kind!=='stuck');
 return {items:[...some,list(own)],/* Look (a row) or One by one (null): what the deck holds then */look:(items,row)=>items.flatMap(it=>{if(!it.rows)return [it];const out=row?[row]:it.rows,rest=it.rows.filter(r=>!out.includes(r));return [...(rest.length>1?[list(rest)]:rest),...out]})}})();
