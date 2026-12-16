/* ORCH-4281 drafts: the two tickets every draft shows (a working one and a closed one) and what gets dropped on them. */
window.D4281 = {
  drafts: [
    ['A', 'a-strip.html', 'Always there'],
    ['B', 'b-button.html', 'One button'],
    ['C', 'c-card.html', 'Beside the work']
  ],
  tickets: {
    working: {
      key: 'ORCH-12', title: 'Plan the autumn newsletter', state: 'Working', pill: 'pill helper-pill working', meta: ['Helper', '23 min'],
      asked: 'Write the autumn newsletter for the team: three short stories and a cover picture.', askedBy: 'Written by Anna · 13 Nov 12:26',
      tasks: [
        ['done', 'Collect the three stories', 'The plan lists three stories: new opening hours, the spring workshop and a customer spotlight.'],
        ['done', 'Write a short intro', '12:26 · Helper'],
        ['skipped', 'Add photos from the shop', 'We have no new photos this month.'],
        ['doing', 'Send a test mail to the team', 'The helper is on it.']
      ],
      dock: '● Collected the three stories and wrote the intro.\n● Sending a test mail to the team list…\n  ⎿  Test mail queued for 4 people',
      talk: [
        {t: '12:20', who: 'Anna', mine: true, text: 'Short and friendly, three stories.'},
        {t: '12:26', who: 'Helper', text: 'Added a file', file: ['MD', 'newsletter-plan-2026-11-13.md', 'Note · 12 KB']},
        {t: '12:30', ev: 'You moved it to Working'},
        {t: '12:32', ev: 'You skipped a task: Add photos from the shop'},
        {t: '12:34', who: 'Helper', text: 'The plan is in Files. The shop has not sent the photos yet, so I left that task for you.'},
        {t: '12:35', ev: 'Helper worked for 9 minutes · finished 2 tasks'}
      ],
      files: [
        {name: 'newsletter-plan-2026-11-13.md', kind: 'Note', size: '12 KB', when: '12:26', group: 'Result', who: 'Helper'},
        {name: 'workshop-story-2026-11-13.md', kind: 'Note', size: '3 KB', when: '11:40', group: 'Result', who: 'Helper'},
        {name: 'cover-idea.png', kind: 'Picture', size: '101 KB', when: '13 Nov', group: 'Added by you', who: 'You'}
      ],
      props: [['Owner', 'Anna'], ['Due', 'Tuesday 18:30'], ['Done when', 'A draft is ready to send on Tuesday'], ['Helper strength', 'Auto'], ['Kind', 'Small feature']],
      stamp: 'Created 12:26 · 13 Nov 2026 · updated 12:36 · today'
    },
    done: {
      key: 'ORCH-9', title: 'Order the paper for the autumn newsletter', state: 'Done', pill: 'pill done', meta: ['Finished by you', '3 days ago'],
      asked: 'Compare three suppliers for 6,000 sheets of 120 g recycled paper and order from the best one.', askedBy: 'Written by you · 9 Nov 08:10',
      result: ['Completion note · 10 Nov 16:02', 'Ordered 6,000 sheets from Papeterie Keller.', 'CHF 41.00 per 500 sheets, delivered on Thursday. The order confirmation is in Files.'],
      tasks: [
        ['done', 'Ask three suppliers for a price', 'Three answers came in by 10 Nov.'],
        ['done', 'Compare the offers', 'Papeterie Keller was the cheapest with free delivery.'],
        ['done', 'Place the order', 'Order 2026-1187 confirmed.']
      ],
      talk: [
        {t: '9 Nov 08:10', who: 'You', mine: true, text: 'Compare three suppliers for 6,000 sheets of 120 g recycled paper and order from the best one.'},
        {t: '10 Nov 15:40', who: 'Helper', text: 'Papeterie Keller is the cheapest with free delivery. Shall I order there?'},
        {t: '10 Nov 15:52', who: 'You', mine: true, text: 'Yes, order there.'},
        {t: '10 Nov 16:02', who: 'Helper', text: 'Ordered. The confirmation is in Files.', file: ['PDF', 'order-confirmation-2026-11-10.pdf', 'PDF · 84 KB']},
        {t: '10 Nov 16:20', ev: 'You marked it Done'}
      ],
      files: [
        {name: 'order-confirmation-2026-11-10.pdf', kind: 'PDF', size: '84 KB', when: '10 Nov', group: 'Result', who: 'Helper'},
        {name: 'supplier-offers-2026-11-10.xlsx', kind: 'Table', size: '18 KB', when: '10 Nov', group: 'Result', who: 'Helper'}
      ],
      props: [['Owner', 'You'], ['Done when', 'The paper is ordered and the confirmation is in Files'], ['Kind', 'Other']],
      stamp: 'Created 08:10 · 9 Nov 2026 · closed 16:20 · 10 Nov'
    }
  },
  /* what a person drops: a mail from a supplier, a Teams message, a web page, a price list, a picture */
  samples: {
    mail: 'From: Marta Keller <marta@papeterie-keller.example>\nSubject: Autumn prices for recycled paper\n\nHi Anna,\n\nfrom 1 October the 120 g recycled paper costs CHF 38.50 per 500 sheets (was 41.00). For 5,000 sheets or more we deliver for free within three working days. The full price list is attached.\n\nShall I hold 6,000 sheets for the newsletter until Friday?\n\nBest regards\nMarta Keller, Papeterie Keller',
    teams: 'Ben, Teams, 09:14: Marta just called. The 120 g paper is back in stock and she can deliver on Thursday if we order today.',
    link: 'https://papeterie-keller.example/prices/autumn-2026',
    pdf: {name: 'price-list-autumn-2026.pdf', type: 'application/pdf', bytes: 217000},
    picture: {name: 'teams-message-2026-12-16.jpg', type: 'image/jpeg', src: '../../inbox/screenshot-price-list.jpg'},
    big: {name: 'paper-catalogue-2026.pdf', type: 'application/pdf', size: 31 * 1048576}
  }
};
