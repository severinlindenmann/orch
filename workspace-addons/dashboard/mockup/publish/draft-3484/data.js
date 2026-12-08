// ORCH-3484 drafts: stand-in data for the Publish page, 100 shared files and 50 apps.
// Always the same (a fixed seed and a fixed "now"), so every screenshot shows the same rows.
// The product keeps pins in the workspace (so the phone and other browsers see the same pins);
// in these drafts a pin lives in memory only and is gone after a reload.
(function () {
  'use strict';
  var NOW = new Date(2026, 11, 8, 17, 30);  // Tue 8 Dec 2026, 17:30
  var DAY = 86400000;
  var seed = 3484;
  function rnd() { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; }
  function pick(list) { return list[Math.floor(rnd() * list.length)]; }
  function daysAgo(d, h, m) { var t = new Date(NOW.getTime() - d * DAY); t.setHours(h, m, 0, 0); return t; }
  function endIn(d) { var t = new Date(NOW.getTime() + d * DAY); t.setHours(23, 59, 0, 0); return t; }

  var TICKETS = {
    'PER-105': 'Family invite for the travel page',
    'PER-109': 'Japan in spring: first outline',
    'PER-112': 'Tax papers 2026',
    'PER-114': 'Vietnam: special or luxury train along the coast, Saigon to Hanoi',
    'PER-117': 'Flat hunt Zurich',
    'PER-121': 'Wedding of Lena and Tom',
    'PER-124': 'Ski week Arosa',
    'PER-128': 'Portfolio refresh',
    'PER-131': 'Health insurance change 2027',
    'PER-135': 'Kitchen renovation offers',
    'PER-139': 'Birthday trip for Mum',
    'PER-142': 'Photo book 2026',
    'PER-146': 'Car lease end',
    'PER-150': 'Client workshop Basel',
    'PER-153': 'Newsletter December',
    'PER-157': 'Bike tour Engadin',
    'PER-160': 'Talk at the data meetup',
    'PER-164': 'Household budget 2027'
  };

  // name, note, ticket, shared days ago (older ones are spread over a year below), ends in days (null = kept until deleted)
  var FILES = [
    ['vietnam-trains-page', 'Vietnam by train, three realistic budgets (PER-114)', 'PER-114', 0, null],
    ['family-invite-link.html', 'Family invite link for travel.severin.io (PER-105)', 'PER-105', 2, 5],
    ['vietnam-budget-three-options.pdf', 'Low, middle and comfort budget side by side', 'PER-114', 1, 13],
    ['vietnam-route-map.html', 'Saigon to Hanoi with the stops marked', 'PER-114', 1, null],
    ['night-train-compare.xlsx', '', 'PER-114', 3, 1],
    ['hanoi-hotels-shortlist.pdf', 'Five hotels near the old quarter', 'PER-114', 4, 9],
    ['visa-checklist-vietnam.pdf', '', 'PER-114', 6, 24],
    ['japan-outline-v2.pdf', 'Second outline after the call with Anna', 'PER-109', 0, 0],
    ['japan-rail-pass-prices.xlsx', 'Prices checked on 7 Dec', 'PER-109', 1, 6],
    ['kyoto-ryokan-picks.html', 'Three ryokans, with photos', 'PER-109', 2, 12],
    ['cherry-blossom-forecast.png', '', 'PER-109', 5, 2],
    ['tax-2026-summary.pdf', 'For the tax adviser', 'PER-112', 0, 1],
    ['tax-2026-receipts.zip', 'All receipts, sorted by month', 'PER-112', 3, 3],
    ['tax-deductions-list.xlsx', '', 'PER-112', 8, 21],
    ['pillar-3a-statement.pdf', 'Statement for the adviser', 'PER-112', 11, 19],
    ['flat-shortlist-zurich.html', 'Six flats, with the commute to work', 'PER-117', 1, null],
    ['flat-wiedikon-floorplan.pdf', '', 'PER-117', 2, 4],
    ['flat-application-letter.pdf', 'Letter for the landlord in Wiedikon', 'PER-117', 4, 10],
    ['rent-compare-2027.xlsx', 'Rent with and without parking', 'PER-117', 9, null],
    ['moving-checklist.pdf', '', 'PER-117', 14, 16],
    ['wedding-guest-list.xlsx', 'For Lena, who sits where', 'PER-121', 0, 0],
    ['wedding-speech-draft.pdf', 'Draft 3, please read before Friday', 'PER-121', 1, 2],
    ['wedding-photos-selection.zip', 'The 80 best photos', 'PER-121', 5, 25],
    ['wedding-menu-options.pdf', '', 'PER-121', 7, 7],
    ['wedding-playlist.html', 'Songs for the evening, vote on them', 'PER-121', 12, null],
    ['arosa-chalet-offers.pdf', 'Three chalets for eight people', 'PER-124', 2, 3],
    ['arosa-ski-pass-prices.xlsx', '', 'PER-124', 3, 11],
    ['arosa-packing-list.pdf', 'Who brings what', 'PER-124', 6, 22],
    ['arosa-who-drives.html', 'Seats in each car', 'PER-124', 10, null],
    ['portfolio-case-study-rail.pdf', 'Case study for the new portfolio', 'PER-128', 1, null],
    ['portfolio-photos-2026.zip', '', 'PER-128', 4, 26],
    ['cv-2026-english.pdf', 'CV for the recruiter', 'PER-128', 7, 8],
    ['cv-2026-deutsch.pdf', '', 'PER-128', 7, 8],
    ['reference-letter.pdf', 'Reference from the last project', 'PER-128', 15, null],
    ['insurance-compare-2027.xlsx', 'Four insurers, same cover', 'PER-131', 3, 14],
    ['insurance-cancel-letter.pdf', 'Letter to send before 31 Dec', 'PER-131', 5, 18],
    ['insurance-offer-family.pdf', '', 'PER-131', 9, 15],
    ['kitchen-offer-schreiner.pdf', 'Offer from the carpenter', 'PER-135', 2, 12],
    ['kitchen-offer-studio.pdf', 'Offer from the kitchen studio', 'PER-135', 2, 12],
    ['kitchen-plan-v3.png', 'Plan with the island moved', 'PER-135', 6, null],
    ['kitchen-compare.html', 'Both offers line by line', 'PER-135', 8, 27],
    ['kitchen-appliances-list.xlsx', '', 'PER-135', 13, null],
    ['mum-birthday-ideas.html', 'Three weekend ideas, shh', 'PER-139', 1, 6],
    ['lisbon-weekend-plan.pdf', 'Plan for the Lisbon idea', 'PER-139', 3, 20],
    ['mum-birthday-card.png', '', 'PER-139', 9, 5],
    ['photo-book-2026-preview.pdf', 'Preview before printing', 'PER-142', 2, 2],
    ['photo-book-cover-options.png', 'Three covers', 'PER-142', 4, 17],
    ['photos-summer-italy.zip', '', 'PER-142', 16, null],
    ['photos-autumn-hikes.zip', 'For the hiking group', 'PER-142', 20, null],
    ['car-lease-return-checklist.pdf', '', 'PER-146', 5, 23],
    ['car-damage-photos.zip', 'Photos for the garage', 'PER-146', 7, 9],
    ['car-offers-electric.xlsx', 'Three electric cars compared', 'PER-146', 12, null],
    ['workshop-basel-slides.pdf', 'Slides for the client workshop', 'PER-150', 0, 13],
    ['workshop-basel-agenda.pdf', 'Agenda, day one and two', 'PER-150', 1, 13],
    ['workshop-exercise-sheets.zip', '', 'PER-150', 2, 13],
    ['workshop-feedback-form.html', 'Feedback form for the room', 'PER-150', 3, null],
    ['workshop-hotel-list.pdf', 'Hotels near the venue', 'PER-150', 6, 4],
    ['newsletter-december.html', 'Preview for a last read', 'PER-153', 0, 1],
    ['newsletter-december-pictures.zip', '', 'PER-153', 2, 10],
    ['newsletter-readers-2026.xlsx', 'Opens and clicks this year', 'PER-153', 18, null],
    ['engadin-bike-route.gpx', 'Four days, the easy way', 'PER-157', 22, null],
    ['engadin-hotels.pdf', '', 'PER-157', 24, 28],
    ['engadin-route-map.html', 'Map with the climbs', 'PER-157', 25, null],
    ['meetup-talk-slides.pdf', 'Slides, final', 'PER-160', 4, 11],
    ['meetup-talk-notes.pdf', '', 'PER-160', 5, 11],
    ['meetup-demo-data.csv', 'The data from the demo', 'PER-160', 5, null],
    ['budget-2027-draft.xlsx', 'First draft, numbers from November', 'PER-164', 1, 3],
    ['budget-2027-fixed-costs.pdf', '', 'PER-164', 3, 15],
    ['budget-2026-review.html', 'Where the money went this year', 'PER-164', 10, null],
    ['savings-plan.xlsx', 'Plan with three speeds', 'PER-164', 17, null],
    ['saigon-food-tour.pdf', '', 'PER-114', 11, 6],
    ['halong-bay-boats.html', 'Boats for two nights', 'PER-114', 13, 20],
    ['hue-day-plan.pdf', 'One day in Hue', 'PER-114', 19, null],
    ['tokyo-first-days.pdf', '', 'PER-109', 21, 16],
    ['japan-budget.xlsx', 'Budget for two weeks', 'PER-109', 26, null],
    ['flat-oerlikon-photos.zip', 'Photos from the viewing', 'PER-117', 28, 2],
    ['flat-questions-landlord.pdf', '', 'PER-117', 30, null],
    ['wedding-directions.html', 'How to get to the barn', 'PER-121', 31, null],
    ['wedding-gift-list.html', 'Gift list for the family', 'PER-121', 33, 29],
    ['arosa-lessons-kids.pdf', '', 'PER-124', 35, 30],
    ['portfolio-talk-video.mp4', 'Recording of the talk', 'PER-128', 37, null],
    ['insurance-questions.pdf', 'Questions for the broker', 'PER-131', 40, 7],
    ['kitchen-tiles-samples.png', '', 'PER-135', 42, null],
    ['kitchen-timeline.pdf', 'Who comes when', 'PER-135', 44, 18],
    ['mum-flight-options.xlsx', 'Flights to Lisbon', 'PER-139', 46, 4],
    ['photo-book-text.pdf', '', 'PER-142', 48, null],
    ['car-lease-contract.pdf', 'Contract pages for the garage', 'PER-146', 50, 9],
    ['workshop-photos.zip', 'Photos from the first workshop', 'PER-150', 53, null],
    ['newsletter-november.html', '', 'PER-153', 55, null],
    ['newsletter-october.html', '', 'PER-153', 58, null],
    ['engadin-packing-list.pdf', 'What to bring', 'PER-157', 60, 14],
    ['meetup-speaker-bio.pdf', '', 'PER-160', 63, null],
    ['budget-october.xlsx', 'October in numbers', 'PER-164', 66, 21],
    ['budget-september.xlsx', '', 'PER-164', 69, null],
    ['vietnam-first-ideas.pdf', 'The very first sketch', 'PER-114', 72, null],
    ['japan-reading-list.html', 'Books before the trip', 'PER-109', 75, 24],
    ['flat-budget.xlsx', '', 'PER-117', 78, null],
    ['wedding-save-the-date.png', 'Save the date card', 'PER-121', 81, null],
    ['tax-2025-summary.pdf', 'Last year, for comparison', 'PER-112', 85, 5],
    ['cv-2025-english.pdf', '', 'PER-128', 89, 1]
  ];

  // name, kind, published days ago, state, who can open, ends in days
  var APPS = [
    ['portfolio', 'Python app', 0, 'running', 'private', null],
    ['planning-map', 'Static app', 2, 'running', 'private', null],
    ['drafts', 'Python app', 2, 'sleeping', 'private', null],
    ['picks', 'Python app', 2, 'sleeping', 'private', null],
    ['reisecockpit', 'Python app', 3, 'stopped', 'private', null],
    ['travel-budget', 'Python app', 2, 'sleeping', 'private', null],
    ['vietnam-trip-board', 'Static app', 1, 'running', 'private', null],
    ['japan-planner', 'Node app', 1, 'running', 'private', null],
    ['wedding-rsvp', 'Node app', 3, 'running', 'anyone', 25],
    ['wedding-photo-wall', 'Static app', 4, 'sleeping', 'anyone', 30],
    ['flat-finder', 'Python app', 4, 'running', 'private', null],
    ['tax-helper', 'Python app', 5, 'sleeping', 'private', null],
    ['ski-week-poll', 'Node app', 5, 'running', 'anyone', 3],
    ['kitchen-compare', 'Static app', 6, 'sleeping', 'private', null],
    ['budget-2027', 'Python app', 6, 'running', 'private', null],
    ['photo-book-picker', 'Node app', 7, 'sleeping', 'private', 12],
    ['workshop-signup', 'Node app', 7, 'running', 'anyone', 13],
    ['workshop-timer', 'Static app', 8, 'stopped', 'anyone', null],
    ['newsletter-preview', 'Static app', 8, 'sleeping', 'private', null],
    ['meetup-demo', 'Python app', 9, 'stopped', 'anyone', null],
    ['bike-route-viewer', 'Static app', 10, 'sleeping', 'private', null],
    ['insurance-compare', 'Python app', 11, 'sleeping', 'private', null],
    ['car-offers', 'Static app', 12, 'stopped', 'private', null],
    ['mum-birthday-vote', 'Node app', 12, 'running', 'anyone', 1],
    ['reading-list', 'Static app', 14, 'sleeping', 'private', null],
    ['recipe-box', 'Python app', 15, 'running', 'private', null],
    ['plant-watering', 'Node app', 17, 'sleeping', 'private', null],
    ['habit-tracker', 'Python app', 18, 'running', 'private', null],
    ['book-club-votes', 'Node app', 20, 'sleeping', 'anyone', null],
    ['hike-log', 'Static app', 21, 'sleeping', 'private', null],
    ['gift-ideas', 'Python app', 23, 'stopped', 'private', null],
    ['packing-lists', 'Static app', 24, 'sleeping', 'private', null],
    ['language-cards', 'Node app', 26, 'running', 'private', null],
    ['home-inventory', 'Python app', 28, 'sleeping', 'private', null],
    ['energy-meter', 'Python app', 30, 'running', 'private', null],
    ['invoice-maker', 'Python app', 32, 'sleeping', 'private', null],
    ['client-status-page', 'Static app', 34, 'running', 'anyone', null],
    ['time-sheet', 'Node app', 36, 'sleeping', 'private', null],
    ['meeting-notes-search', 'Python app', 39, 'stopped', 'private', null],
    ['offer-calculator', 'Python app', 41, 'sleeping', 'private', null],
    ['team-lunch-poll', 'Node app', 43, 'stopped', 'anyone', null],
    ['office-plan', 'Static app', 46, 'sleeping', 'private', null],
    ['price-watch', 'Python app', 49, 'running', 'private', null],
    ['train-delays', 'Python app', 52, 'sleeping', 'private', null],
    ['weather-wall', 'Static app', 56, 'stopped', 'private', null],
    ['italy-2026-diary', 'Static app', 60, 'sleeping', 'anyone', null],
    ['old-portfolio', 'Static app', 66, 'stopped', 'anyone', null],
    ['game-night-scores', 'Node app', 71, 'sleeping', 'private', null],
    ['garden-plan', 'Static app', 78, 'stopped', 'private', null],
    ['first-test-app', 'Python app', 88, 'stopped', 'private', 6]
  ];

  var PINNED = { 'portfolio': 1, 'planning-map': 1, 'travel-budget': 1, 'vietnam-trains-page': 1, 'family-invite-link.html': 1 };

  var files = FILES.map(function (f, i) {
    return {
      id: 'f' + (i + 1), type: 'file', name: f[0], note: f[1],
      ticket: f[2], ticketTitle: TICKETS[f[2]],
      when: daysAgo(i < 2 || f[3] <= 1 ? f[3] : f[3] * 4, 8 + Math.floor(rnd() * 13), Math.floor(rnd() * 60)),
      ends: f[4] === null ? null : endIn(f[4]),
      pinned: !!PINNED[f[0]]
    };
  });
  var apps = APPS.map(function (a, i) {
    return {
      id: 'a' + (i + 1), type: 'app', name: a[0], kind: a[1],
      when: daysAgo(i < 6 || a[2] <= 1 ? a[2] : a[2] * 4, 8 + Math.floor(rnd() * 13), Math.floor(rnd() * 60)),
      state: a[3], who: a[4],
      ends: a[5] === null ? null : endIn(a[5]),
      pinned: !!PINNED[a[0]]
    };
  });
  // "today" rows must lie before NOW
  files.concat(apps).forEach(function (x) { if (x.when > NOW) x.when = new Date(NOW.getTime() - (10 + Math.floor(rnd() * 400)) * 60000); });
  void pick;

  window.PUBLISH_DRAFT_DATA = { now: NOW, files: files, apps: apps };
})();
