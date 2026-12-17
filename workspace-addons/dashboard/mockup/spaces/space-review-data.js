/* ORCH-4412 mockup (draft D of ORCH-4410): the Personal workspace as on the owner's screen. Questions of tickets in a Space show only in
   that Space's Review; the main Review keeps the questions of tickets in no Space.  */
(()=>{
 const q=(id,key,ticketTitle,title,o)=>({id,kind:'choice',kindLabel:'Question',icon:'comment',lane:'holds_up',laneName:'Holds up work now',
  ticket:key,ticketId:key,ticketTitle,title,attention:{group:'short',name:'Short decision',why:'one clear question'},...o});
 const time=why=>({attention:{group:'time',name:'Take your time',why}});
 const trip=[
  q('q166','PER-166','Book the flights','Flights to book now',{when:'today 09:40',need:'Holds up the flight bookings',...time('it is about money'),
   why:'Phuket to Saigon gets dearer every week. The two long flights are still at their normal price.',
   then:'I put your booked flights in the budget and check the booking details (names, dates, bags)',
   preview:{type:'options',options:[
    {id:'A',title:'Only Phuket-Saigon now (~CHF 200)',text:'The two long flights wait until the route through Japan is fixed.'},
    {id:'B',title:'Phuket-Saigon now + Shanghai-Fukuoka and Tokyo-Mexico City in 1-2 weeks',suggested:true,why:'the short flight is the only one whose price moves now',text:'I remind you when the two long flights should be booked.'}]}}),
  q('q190','PER-190','Sort the trip tickets','World Trip 2027 space now holds 23 trip tickets with sub-tickets: keep this order?',{when:'today 08:15',need:'Holds up the plan',
   why:'I sorted them by when they must be done: flights and visas first, then places to stay, then things to pack.',
   then:'I keep the plan in the order you pick',
   preview:{type:'options',options:[
    {id:'A',title:'Keep this order',suggested:true,why:'what has a deadline comes first',text:'Flights and visas, places to stay, things to pack.'},
    {id:'B',title:'Sort by country instead',text:'Thailand, Vietnam, China, Japan, Mexico: each with its own tickets.'}]}}),
  q('q201','PER-201','Places to stay in Vietnam','Hostel in Hoi An: 3 nights or 4?',{when:'yesterday 18:30',need:'Holds up the booking in Hoi An',...time('it is about money'),
   why:'The fourth night is the lantern festival. The hostel holds the room until Friday.',
   then:'I book the nights you pick and put them in the budget',
   preview:{type:'options',options:[
    {id:'A',title:'3 nights (CHF 54)',text:'You leave on the morning of the festival.'},
    {id:'B',title:'4 nights (CHF 72)',suggested:true,why:'the festival is the evening of the fourth day',text:'One day less in Da Nang.'}]}})];
 const wedding=[
  q('q93','PER-93','Find the venue','The review page now opens your wedding: will you pick the venue?',{when:'today 07:50',need:'Holds up the invitations',
   why:'Three venues are free on 14 August. Each holds the date for one more week.',
   then:'I ask the venue you pick for the contract',
   preview:{type:'options',options:[
    {id:'A',title:'Yes, show me the three venues',suggested:true,text:'One card with pictures and prices for each.'},
    {id:'B',title:'Not yet, ask again next week',text:'The dates may be gone by then.'}]}})];
 const own=[
  q('q88','PER-88','Tax return 2026','Tax return 2026: send the filled form to the accountant?',{when:'today 10:05',need:'Holds up the tax return',...time('it goes out to others'),
   why:'All 14 pages are filled in from your papers. Two numbers are estimates and are marked.',
   then:'I send the form and the papers to the accountant and tell you when she answers',
   preview:{type:'options',options:[
    {id:'A',title:'Send it now',suggested:true,why:'she asked for it by Friday',text:'The two estimates are marked for her.'},
    {id:'B',title:'Wait, I read it first',text:'I put the form on the ticket for you.'}]}}),
  q('q97','PER-97','Car insurance','Renew the car insurance at the same price?',{when:'yesterday 16:20',need:'Ends on 31 Dec',...time('it is about money'),
   why:'The insurer offers the same cover for CHF 1,140 a year, as this year.',
   then:'I answer the insurer and put the new end date in the calendar',
   preview:{type:'options',options:[
    {id:'A',title:'Renew for CHF 1,140 a year',suggested:true,text:'Nothing changes.'},
    {id:'B',title:'Ask two other insurers for a price first',text:'Takes about three days.'}]}})];
 const ago=h=>Date.now()-h*36e5;
 const rec=(id,key,title,text,opts,picked,h)=>({id,ticket:key,ticket_key:key,ticket_title:title,text,by:'Severin',via:'dashboard',at:ago(h),
  card:{kind:'choice',preview:{type:'options',options:opts.map(t=>({id:t,title:t}))}},decision:{action:'use',picked}});
 window.SpaceReviewData={
  own,ownAnswered:[rec('a1','PER-81','Dentist','Which day for the dentist: Tuesday or Thursday?',['Tuesday','Thursday'],'Thursday',5)],
  spaces:{
   trip:{key:'trip',icon:'\u{1F30F}',name:'World Trip 2027',goal:'Six months around the world, leaving 4 Feb 2027',items:trip,
    answered:[rec('a2','PER-158','Visa for Vietnam','Which visa for Vietnam?',['E-visa, 90 days','Visa on arrival'],'E-visa, 90 days',26)]},
   wedding:{key:'wedding',icon:'\u{1F48D}',name:'Wedding',goal:'Our wedding on 14 August 2027, 80 guests',items:wedding,answered:[]}}};
})();
