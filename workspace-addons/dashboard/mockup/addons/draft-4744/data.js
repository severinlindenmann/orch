/* ORCH-4744 drafts: the same sample data for A, B and C, so the three can be compared.
   Shaped like what an add-on could print as plain JSON: text, numbers and tones only, never HTML.
   Tones: good, info (working), warn, bad, neutral (off). Every tone comes with a word. */
(() => {
  const mac = (o) => Object.assign({ kind: 'computer', icon: 'monitor' }, o);

  const workshop = mac({
    id: 'workshop', name: 'Workshop Mac', place: 'Workshop, on the shelf',
    tone: 'info', word: 'Working', on: true,
    note: '2 jobs are running. It has room for one more.',
    facts: [['Processors', '10'], ['Memory', '19 GB'], ['Free disk', '212 GB of 500 GB'], ['Jobs running', '2'], ['On since', 'Monday 07:30']],
    meters: [
      { label: 'Load', pct: 62, value: '6.2 of 10 processors busy', short: '62%', tone: 'good', word: 'Fine' },
      { label: 'Memory', pct: 60, value: '11.4 of 19 GB in use', short: '11.4 GB', tone: 'good', word: 'Fine' },
      { label: 'Disk', pct: 58, value: '288 of 500 GB in use', short: '288 GB', tone: 'good', word: 'Fine' },
    ],
    jobs: 2,
    act: { label: 'Turn off', ask: 'Turn off Workshop Mac?', lines: '2 jobs are running there. They stop and start again on the next free computer.', yes: 'Turn off', no: 'Keep it on', did: 'Workshop Mac is turning off', verb: 'off' },
  });

  const windowMac = mac({
    id: 'window', name: 'Window Mac', place: 'Office, by the window',
    tone: 'good', word: 'Ready', on: true,
    note: 'Nothing is running. The next heavy job goes here.',
    facts: [['Processors', '7'], ['Memory', '24 GB'], ['Free disk', '70 GB of 250 GB'], ['Jobs running', '0'], ['On since', 'Today 06:55']],
    meters: [
      { label: 'Load', pct: 18, value: '1.3 of 7 processors busy', short: '18%', tone: 'good', word: 'Fine' },
      { label: 'Memory', pct: 25, value: '6.1 of 24 GB in use', short: '6.1 GB', tone: 'good', word: 'Fine' },
      { label: 'Disk', pct: 72, value: '180 of 250 GB in use', short: '180 GB', tone: 'good', word: 'Fine' },
    ],
    jobs: 0,
    act: { label: 'Turn off', ask: 'Turn off Window Mac?', lines: 'Nothing is running there. Heavy jobs then all go to Workshop Mac.', yes: 'Turn off', no: 'Keep it on', did: 'Window Mac is turning off', verb: 'off' },
  });

  const printer = {
    id: 'printer', kind: 'printer', icon: 'file', name: 'Office printer', place: 'Hallway, next to the door',
    tone: 'warn', word: 'Magenta ink low', on: true,
    note: 'About 30 colour pages left. Black and white prints are fine.',
    facts: [['Paper', 'A4, about 180 sheets'], ['Pages today', '46'], ['Waiting to print', '0'], ['Lowest ink', 'Magenta, 9%'], ['On since', 'Friday 08:10']],
    meters: [
      { label: 'Black', pct: 72, value: '72% left', short: '72%', say: 'About 900 pages', tone: 'good', word: 'Fine', ink: 'black' },
      { label: 'Cyan', pct: 41, value: '41% left', short: '41%', say: 'About 140 pages', tone: 'good', word: 'Fine', ink: 'cyan' },
      { label: 'Magenta', pct: 9, value: '9% left, about 30 pages', short: '9%', say: 'About 30 pages', tone: 'warn', word: 'Low', ink: 'magenta' },
      { label: 'Yellow', pct: 55, value: '55% left', short: '55%', say: 'About 190 pages', tone: 'good', word: 'Fine', ink: 'yellow' },
    ],
    left: true,   // these meters show what is left, so a short bar is the warning
    jobs: 0,
    act: { label: 'Print a test page', ask: 'Print a test page on Office printer?', lines: 'It uses one sheet of paper and a little of every ink.', yes: 'Print it', no: 'Not now', did: 'Test page sent to Office printer', verb: 'test' },
  };

  const jobs = [
    { id: 'j1', name: 'Convert product photos for the spring catalogue', on: 'Workshop Mac', dev: 'workshop', at: 'Today 10:12', took: '14 min so far', tone: 'info', word: 'Running', tag: 'running' },
    { id: 'j2', name: 'Check the shop page on three screen sizes', on: 'Workshop Mac', dev: 'workshop', at: 'Today 10:20', took: '6 min so far', tone: 'info', word: 'Running', tag: 'running' },
    { id: 'j3', name: 'Build the price list as a PDF', on: 'Window Mac', dev: 'window', at: 'Today 09:31', took: '4 min 12 s', tone: 'good', word: 'Done', tag: 'done' },
    { id: 'j4', name: 'Run all tests for the booking form', on: 'Workshop Mac', dev: 'workshop', at: 'Today 09:02', took: '18 min 40 s', tone: 'good', word: 'Done', tag: 'done' },
    { id: 'j5', name: 'Print 40 flyers for the open day', on: 'Office printer', dev: 'printer', at: 'Today 08:47', took: '3 min', tone: 'good', word: 'Done', tag: 'done' },
    { id: 'j6', name: 'Render the product video preview', on: 'Window Mac', dev: 'window', at: 'Today 08:15', took: '22 min 5 s', tone: 'bad', word: 'Failed', tag: 'failed', why: 'It ran out of disk space. 12 GB more were needed.' },
    { id: 'j7', name: 'Back up the photo folder', on: 'Workshop Mac', dev: 'workshop', at: 'Yesterday 18:30', took: '41 min', tone: 'good', word: 'Done', tag: 'done' },
    { id: 'j8', name: 'Print the weekly report', on: 'Office printer', dev: 'printer', at: 'Yesterday 17:05', took: '1 min', tone: 'good', word: 'Done', tag: 'done' },
  ];

  const clone = (x) => JSON.parse(JSON.stringify(x));

  /* a computer that does not answer: its last numbers stay, marked as old */
  const lost = clone(windowMac);
  Object.assign(lost, {
    tone: 'bad', word: 'Cannot be reached', on: true, lost: true, seen: '09:41',
    note: 'No answer since 09:41. It may be asleep or off the private network. Its jobs go to Workshop Mac until it is back.',
    act: { label: 'Try again', did: 'Still no answer from Window Mac', verb: 'retry' },
  });
  lost.meters.forEach(m => { m.tone = 'neutral'; m.word = 'Old number'; });
  lost.facts[3] = ['Jobs running', 'Not known'];
  lost.facts[4] = ['Last answer', 'Today 09:41'];

  /* very long names and values: nothing may be cut off or push the page sideways */
  const longWorkshop = clone(workshop);
  Object.assign(longWorkshop, {
    name: 'Workshop Mac on the second shelf behind the label printer (the one with the cracked corner)',
    place: 'Workshop, second shelf from the top, left of the window, behind the label printer',
    word: 'Waiting for an update to finish',
    tone: 'warn',
    note: 'The system update is still installing, so no new job starts here before it is done. The 2 jobs that are running finish first; after that the Mac starts again by itself, which takes about ten minutes.',
  });
  longWorkshop.facts[2] = ['Free disk', '212 GB of 500 GB, of which 140 GB are kept free for the photo back-up on Friday evening'];
  longWorkshop.facts.push(['Last file', 'Produktfotos_Fruehjahrskatalog_2027_final_final_wirklich_final_web_1600px.zip']);
  longWorkshop.meters[0].value = '6.2 of 10 processors busy, most of it the system update';
  const longJobs = clone(jobs);
  longJobs[0].name = 'Convert all 1,240 product photos for the spring catalogue to web size, add the watermark and sort them into one folder per product group';
  longJobs[0].on = longWorkshop.name;
  longJobs[1].on = longWorkshop.name;
  longJobs[5].why = 'It ran out of disk space after 22 minutes: 12 GB more were needed for Produktvideo_Vorschau_Fruehjahr_2027_4K_unkomprimiert.mov, and nothing could be cleared by itself.';

  window.D4744 = {
    name: 'Office machines',
    line: 'Two spare Macs that take heavy jobs, and the office printer.',
    asOf: '10:26',
    scenes: {
      loaded: { devices: [workshop, windowMac, printer], jobs },
      empty: { devices: [], jobs: [] },
      lost: { devices: [workshop, lost, printer], jobs },
      long: { devices: [longWorkshop, windowMac, printer], jobs: longJobs },
    },
  };
})();
