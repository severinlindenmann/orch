// What a person would see as broken, found inside the page (walk.cjs runs look() there, so it uses nothing from here but bring()).
//
//   sideways     the page scrolls sideways
//   cut off      words that end at the edge of their box or of the window, with no way to reach the rest
//   overlap      words drawn over other words
//   unreachable  a button, link or field that cannot be pressed: something lies over it, or it stays outside the window
//   program word undefined, NaN, null or [object Object] on the page
//
// Words shortened with "…" on purpose are notes, not problems, and only when the whole text is nowhere to be had.
// Each problem's element is marked data-ft="<number>", so the walk can take a picture of it and name its part.
'use strict';

/** Scrolls to an element as a person can: a box that hides what is too much stays as it is (scrollIntoView moves that too).
 *  It has to be in the page as window.ftBring before look() runs. */
function bring(el) {
  const still = [];
  for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) { const s = getComputedStyle(p);
    if (/hidden|clip/.test(s.overflowX + s.overflowY)) still.push([p, /hidden|clip/.test(s.overflowX) ? p.scrollLeft : null, /hidden|clip/.test(s.overflowY) ? p.scrollTop : null]); }
  el.scrollIntoView({ block: el.getBoundingClientRect().height > innerHeight ? 'start' : 'center', inline: 'center', behavior: 'instant' });
  for (const [p, left, top] of still) { if (left !== null) p.scrollLeft = left; if (top !== null) p.scrollTop = top; }
}

function look({ most = 25, ignore = '' } = {}) {
  const problems = [], notes = [];
  const vw = document.documentElement.clientWidth, vh = window.innerHeight;
  const name = el => `${el.tagName.toLowerCase()}${typeof el.className === 'string' && el.className.trim() ? '.' + el.className.trim().split(/\s+/).slice(0, 3).join('.') : ''}`;
  const words = v => String(v || '').replace(/\s+/g, ' ').trim().slice(0, 60);
  const count = {};
  const add = (kind, el, text) => {
    if (problems.some(p => p.kind === kind && p.text === text)) return;   // the same sample twice on one page
    count[kind] = (count[kind] || 0) + 1;
    if (count[kind] > most) return;
    el.dataset.ft = el.dataset.ft || String(document.querySelectorAll('[data-ft]').length + 1);
    problems.push({ kind, text, at: name(el), mark: el.dataset.ft });
  };
  const styles = new Map();
  const css = el => { let s = styles.get(el); if (!s) styles.set(el, s = getComputedStyle(el)); return s; };
  // Shown to a person: laid out, not faded out, not kept for screen readers only (a box of 1-2 px or a clip).
  const seen = new Map();
  const shown = el => {
    if (!el || el === document.documentElement) return true;
    if (seen.has(el)) return seen.get(el);
    const s = css(el), r = el.getBoundingClientRect();
    const flat = s.display !== 'contents' && s.overflow !== 'visible' && (r.width <= 2 || r.height <= 2);
    // a closed fold (details) keeps the boxes of what is in it: checkVisibility knows, the box does not
    const ok = (!el.checkVisibility || s.display === 'contents' || el.checkVisibility()) && s.display !== 'none' && s.visibility === 'visible' && parseFloat(s.opacity) > 0.05 && !flat && s.clipPath !== 'inset(50%)' && shown(el.parentElement);
    seen.set(el, ok);
    return ok;
  };
  const opaque = el => { const s = css(el), m = /rgba?\(([^)]+)\)/.exec(s.backgroundColor), a = m ? m[1].split(/[\s,/]+/).map(Number) : [];
    return s.backgroundImage !== 'none' || (a.length && (a.length < 4 || a[3] >= 0.9)); };
  const dialog = [...document.querySelectorAll('dialog[open]')].filter(d => d.matches(':modal')).pop();
  const inPlay = el => (!dialog || dialog.contains(el)) && !el.closest('[inert]');

  const wide = document.documentElement.scrollWidth - vw;
  if (wide > 1) {
    const far = [...document.body.querySelectorAll('*')].filter(e => shown(e) && e.getBoundingClientRect().right + scrollX > vw + 1)
      .sort((a, b) => b.getBoundingClientRect().right - a.getBoundingClientRect().right)[0];
    add('sideways', far || document.body, `The page scrolls ${wide} px sideways${far ? `; ${name(far)} "${words(far.textContent)}" reaches furthest` : ''}.`);
  }

  // Every line of words on the page, as boxes.
  const lines = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const el = n.parentElement;
    if (!n.textContent.trim() || !el || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|TITLE|OPTION)$/.test(el.tagName) || el.closest('svg') || !shown(el)) continue;
    const range = document.createRange();
    range.selectNodeContents(n);
    for (const r of range.getClientRects()) if (r.width > 1 && r.height > 1) lines.push({ n, el, r });
  }

  // A box that ends after N lines (line-clamp) keeps the boxes of the lines it does not paint: leave those out.
  const clamped = new Map();
  for (const l of lines) for (let p = l.el; p && p !== document.body; p = p.parentElement) if (/^\d+$/.test(css(p).webkitLineClamp)) { clamped.set(p, [...(clamped.get(p) || []), l]); break; }
  const unpainted = new Set();
  for (const [box, own] of clamped) {
    own.sort((a, b) => a.r.top - b.r.top);
    let row = 0, bottom = -Infinity;
    for (const l of own) { if (l.r.top >= bottom - 3) { row++; bottom = l.r.bottom; } if (row > Number(css(box).webkitLineClamp)) unpainted.add(l); }
    if (own.some(l => unpainted.has(l)) && !box.closest('[title],[aria-label]') && notes.length < most) notes.push(`shortened with no way to read all of it: "${words(box.textContent)}" (${name(box)})`);
  }
  for (let i = lines.length - 1; i >= 0; i--) if (unpainted.has(lines[i])) lines.splice(i, 1);

  const cutSeen = new Set();
  for (const { n, el, r } of lines) {
    if (cutSeen.has(n) || !/[\p{L}\p{N}]/u.test(n.textContent)) continue;   // an arrow or a dot fills only part of its box
    let x = true, y = true;   // still to be judged in this direction
    for (let p = el; p && p !== document.body && (x || y); p = p.parentElement) {
      const s = css(p);
      if (s.display === 'inline' || s.display === 'contents') continue;
      if (/auto|scroll/.test(s.overflowX)) x = false;
      if (/auto|scroll/.test(s.overflowY)) y = false;
      const b = p.getBoundingClientRect(), hideX = x && /hidden|clip/.test(s.overflowX), hideY = y && /hidden|clip/.test(s.overflowY);
      if (!hideX && !hideY) continue;
      const wholly = r.left >= b.right - 1 || r.right <= b.left + 1 || r.top >= b.bottom - 1 || r.bottom <= b.top + 1;
      const overX = hideX ? Math.max(r.right - b.right, b.left - r.left) : 0;
      const overY = hideY ? Math.max(r.bottom - b.bottom, b.top - r.top) : 0;
      if (wholly) { x = y = false; break; }   // a closed fold, a slide that is not the turn's: nothing of it shows
      if (overX > 2 || overY > r.height * 0.3) {
        cutSeen.add(n);
        const dots = overX > 2 && s.textOverflow === 'ellipsis';
        if (!dots) add('cut off', el, `"${words(n.textContent)}" is cut off ${overX > 2 ? `by ${Math.round(overX)} px at the side` : `by ${Math.round(overY)} px in height`} (${name(p)}).`);
        else if (!el.closest('[title],[aria-label]') && notes.length < most) notes.push(`shortened with no way to read all of it: "${words(n.textContent)}" (${name(p)})`);
        x = y = false;
      }
    }
    if (x && !cutSeen.has(n) && css(el).position !== 'fixed' && r.left < vw - 1 && r.right > vw + 2) {
      cutSeen.add(n);
      add('cut off', el, `"${words(n.textContent)}" runs ${Math.round(r.right - vw)} px over the edge of the window.`);
    }
  }

  // Two lines of words over each other. A plate with its own colour between them (a menu, a sticky bar) covers, that is fine.
  const plate = (el, other, box) => { for (let p = el; p && !p.contains(other); p = p.parentElement) { const b = p.getBoundingClientRect();
    if (opaque(p) && b.left <= box.left + 1 && b.right >= box.right - 1 && b.top <= box.top + 1 && b.bottom >= box.bottom - 1) return true; } return false; };
  const inside = l => { let { left, top, right, bottom } = l.r;   // only the part of the line its boxes let through
    for (let p = l.el; p && p !== document.body; p = p.parentElement) { const s = css(p); if (s.display === 'inline' || s.overflow === 'visible') continue;
      const b = p.getBoundingClientRect(); left = Math.max(left, b.left); right = Math.min(right, b.right); top = Math.max(top, b.top); bottom = Math.min(bottom, b.bottom); }
    return { left, top, right, bottom }; };
  const sorted = lines.map(l => ({ ...l, r: inside(l) })).filter(l => l.r.right - l.r.left > 1 && l.r.bottom - l.r.top > 1).sort((a, b) => a.r.top - b.r.top);
  const pairs = new Set();
  for (let i = 0; i < sorted.length; i++) for (let j = i + 1; j < sorted.length && sorted[j].r.top < sorted[i].r.bottom; j++) {
    const a = sorted[i], b = sorted[j];
    if (a.n === b.n) continue;
    const box = { left: Math.max(a.r.left, b.r.left), right: Math.min(a.r.right, b.r.right), top: Math.max(a.r.top, b.r.top), bottom: Math.min(a.r.bottom, b.r.bottom) };
    if (box.right - box.left < 4 || box.bottom - box.top < 0.4 * Math.min(a.r.bottom - a.r.top, b.r.bottom - b.r.top)) continue;
    if (plate(a.el, b.el, box) || plate(b.el, a.el, box)) continue;
    const key = [words(a.n.textContent), words(b.n.textContent)].sort().join('|');
    if (pairs.has(key)) continue;
    pairs.add(key);
    add('overlap', b.el, `"${words(b.n.textContent)}" lies over "${words(a.n.textContent)}".`);
  }

  for (const { n, el } of lines) {
    if (/(^|[\s:(])(undefined|NaN|null)([\s).,]|$)|\[object Object\]/.test(n.textContent) && !el.closest('code, pre, .xterm' + (ignore && ', ' + ignore))) add('program word', el, `The page says "${words(n.textContent)}".`);
  }

  // Last, because it scrolls: press every control in five places, as a finger would.
  const controls = 'button, a[href], input:not([type=hidden]), select, textarea, summary, [role=button], [role=tab], [role=switch], [role=checkbox], [role=menuitem], [role=option]';
  const home = [scrollX, scrollY];
  const press = (el, label) => {
    const r = [...el.getClientRects()].sort((a, b) => b.width * b.height - a.width * a.height)[0];   // a link over two lines: its larger piece
    if (!r) return { hit: true };
    let over = null, out = true;
    for (const [fx, fy] of [[0.5, 0.5], [0.2, 0.5], [0.8, 0.5], [0.5, 0.25], [0.5, 0.75]]) {
      const px = r.left + r.width * fx, py = r.top + r.height * fy;
      if (px < 0 || py < 0 || px >= vw || py >= vh) continue;
      out = false;
      const top = document.elementFromPoint(px, py);
      if (top && (el.contains(top) || (label && label.contains(top)) || (top.contains(el) && top.matches(controls)))) return { hit: true };
      over = over || top;
    }
    return { hit: false, over, out };
  };
  const frame = el => { const r = el.getBoundingClientRect(), x = (r.left + r.right) / 2, y = (r.top + r.bottom) / 2;   // the box that hides the middle of it
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) { const s = css(p), b = p.getBoundingClientRect();
      if ((/hidden|clip/.test(s.overflowX) && (x < b.left || x > b.right)) || (/hidden|clip/.test(s.overflowY) && (y < b.top || y > b.bottom))) return p; }
    return null; };
  let pressed = 0;
  for (const el of document.querySelectorAll(controls)) {
    if (!shown(el) || !inPlay(el) || el.disabled || el.getAttribute('aria-disabled') === 'true' || el.closest('[aria-hidden=true],.skip-link') || css(el).pointerEvents === 'none') continue;
    const box = el.getBoundingClientRect();
    if (box.width <= 2 || box.height <= 2) continue;   // a native field kept behind its own control
    pressed++;
    const label = el.closest('label') || (el.labels && el.labels[0]);
    if (press(el, label).hit) continue;
    window.ftBring(el);
    const got = press(el, label);
    if (got.hit) continue;
    const what = `${name(el)} "${words(el.getAttribute('aria-label') || el.innerText || el.placeholder || el.title || (label && label.textContent) || el.name || el.id || el.type)}"`;
    const cut = frame(el);
    add('unreachable', el, cut ? `${what} is hidden by the edge of its box (${name(cut)}).` : got.out ? `${what} stays outside the window.`
      : `${what} cannot be pressed: ${got.over ? `${name(got.over)} lies over it` : 'nothing answers there'}.`);
  }
  window.scrollTo(...home);
  for (const [kind, n] of Object.entries(count)) if (n > most) notes.push(`${n - most} more of the kind "${kind}" are not listed`);
  return { problems, notes, controls: pressed, lines: lines.length };
}

module.exports = { look, bring };
