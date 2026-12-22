// The building blocks shared by the pictures (kit.html) and the video (video.html).
const TICK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="4.2" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 12.8l5 5L19.5 7"/></svg>';
const logo = (px, ring = 'currentColor', dot = 'currentColor', gap = 'var(--brand)') =>
  `<span class="logo" style="font-size:${px}px"><svg viewBox="8 6 48 48"><circle cx="32" cy="32" r="20" fill="none" stroke="${ring}" stroke-width="6"/><circle cx="32" cy="32" r="6" fill="${dot}"/><circle cx="47" cy="17" r="7" fill="${dot}" stroke="${gap}" stroke-width="3"/></svg>orch</span>`;
const logoDark = px => logo(px, 'var(--text)', 'var(--brand)', 'var(--bg)');
const box = on => `<span class="box${on ? ' on' : ''}">${on ? TICK : ''}</span>`;
// A part of a real dashboard picture: x, y, w, h in page pixels (1280 wide), shown "to" pixels wide.
const crop = (img, x, y, w, h, to, extra = '') => {
  const k = to / w;
  return `<div class="crop" style="width:${to}px;height:${h * k}px;border-radius:${14 * Math.min(k, 1.6)}px;background-image:url(shots/${img}.png);background-size:${1280 * k}px auto;background-position:${-x * k}px ${-y * k}px;${extra}"></div>`;
};
const ASKED = ['1-new', 246, 511, 700, 92], TASKS1 = ['2-tasks', 246, 511, 700, 190],
  QUESTION = ['3-question', 256, 453, 680, 288], RESULT = ['5-review', 256, 415, 680, 322], FILE = ['5-review', 275, 505, 346, 118];
// "up": how far the page is scrolled, in page pixels (390 wide)
const phone = (w, up = 0, extra = '') => `<div class="phone" style="width:${w}px;height:${(844 - up) * (w - 20) / 390 + 20}px;${extra}"><i style="background-image:url(shots/3-phone.png);background-position:0 ${-up * (w - 20) / 390}px"></i></div>`;
// The three tasks of the demo ticket with what shows each one, in big type for small screens
const EVIDENCE = [['Find out why the import stopped', 'unknown column order_total'], ['Fix it, with a test', 'pytest: 14 passed'], ['Load the two missing days', 'import-check.txt']];
const evidence = (px, small, done = 3) => EVIDENCE.map(([t, e], i) => `<div style="display:flex;gap:${px * .5}px;margin-bottom:${px * .8}px"><span style="font-size:${px * 1.25}px">${box(i < done)}</span>
  <div><div style="font-size:${px}px;font-weight:700;letter-spacing:-.03em;line-height:1.2">${t}</div><div style="font-size:${small}px;font-family:var(--font-mono);letter-spacing:-.02em;line-height:1.5;opacity:${i < done ? .8 : 0}">${e}</div></div></div>`).join('');
// orch's own words, as the command prints them (shots/terminal.txt)
const REFUSED = 'A task is done only with evidence.';
