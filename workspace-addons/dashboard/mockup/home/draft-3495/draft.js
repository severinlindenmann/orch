/* ORCH-3495 menu drafts: the small behaviour the three drafts need (no data, no network). */
(function () {
  'use strict';
  var body = document.body, root = document.documentElement, draft = body.dataset.draft;
  var side = document.querySelector('.sidebar'), wrap = document.querySelector('.d3495-wrap');
  var menu = document.querySelector('[data-menu-scroll]');
  var rail = window.matchMedia('(min-width:721px) and (max-width:1279px)');
  function flag(el, name, on) { if (on) el.setAttribute(name, ''); else el.removeAttribute(name); }

  // The phone: the menu opens from the top button, as today.
  var top = document.querySelector('[data-menu]');
  if (top) top.addEventListener('click', function () {
    var open = side.dataset.open !== 'true';
    side.dataset.open = String(open);
    top.setAttribute('aria-expanded', String(open));
  });

  // Where is there more? The menu's frame and the page each say it with data-up / data-down.
  function menuEdges() {
    if (!menu) return;
    flag(wrap, 'data-up', menu.scrollTop > 2);
    flag(wrap, 'data-down', menu.scrollTop + menu.clientHeight < menu.scrollHeight - 2);
  }
  function pageEdges() {
    flag(body, 'data-page-up', window.scrollY > 2);
    flag(body, 'data-page-down', window.scrollY + window.innerHeight < root.scrollHeight - 2);
  }
  var pagebar = null;
  if (draft === 'A') { pagebar = document.createElement('div'); pagebar.className = 'd3495-pagebar'; pagebar.setAttribute('aria-hidden', 'true'); body.appendChild(pagebar); }
  function placePagebar() {
    if (!pagebar) return;
    var vh = window.innerHeight, sh = root.scrollHeight;
    pagebar.style.height = Math.max(32, vh * vh / sh) + 'px';
    pagebar.style.transform = 'translateY(' + (window.scrollY / Math.max(1, sh - vh)) * (vh - Math.max(32, vh * vh / sh)) + 'px)';
  }
  function quietBar(el) {            // Draft A: the bar shows while the area moves, then goes
    clearTimeout(el._t); el.classList.add('is-scrolling');
    el._t = setTimeout(function () { el.classList.remove('is-scrolling'); }, 900);
  }

  // Draft C: how many rows are below the edge.
  var morePage = document.querySelector('[data-more-page]'), moreMenu = document.querySelector('[data-more-menu]');
  function countBelow(items, edge) {
    var n = 0;
    items.forEach(function (it) { if (it.offsetParent && it.getBoundingClientRect().bottom > edge + 4) n++; });
    return n;
  }
  function say(btn, n) { if (!btn) return; btn.hidden = n < 1; btn.querySelector('[data-n]').textContent = n; }
  function moreCounts() {
    if (morePage) say(morePage, countBelow(document.querySelectorAll('[data-row]'), window.innerHeight));
    if (moreMenu) say(moreMenu, window.innerWidth > 720 ? countBelow(menu.querySelectorAll('.nav-item'), menu.getBoundingClientRect().bottom) : 0);
  }
  if (morePage) morePage.addEventListener('click', function () { window.scrollBy({ top: window.innerHeight * 0.8, behavior: 'smooth' }); });
  if (moreMenu) moreMenu.addEventListener('click', function () { menu.scrollBy({ top: menu.clientHeight * 0.8, behavior: 'smooth' }); });

  // Draft C: the add-ons that do not fit sit behind one row.
  var showMore = document.querySelector('[data-show-more]');
  if (showMore) showMore.addEventListener('click', function () {
    var extra = document.querySelectorAll('[data-extra]'), open = showMore.getAttribute('aria-expanded') !== 'true';
    extra.forEach(function (e) { e.hidden = !open; });
    showMore.setAttribute('aria-expanded', String(open));
    showMore.querySelector('[data-more-word]').textContent = open ? 'Show fewer' : 'Show ' + extra.length + ' more';
    all();
  });

  // Draft A: the round arrow moves the menu down.
  var down = document.querySelector('[data-menu-down]');
  if (down) down.addEventListener('click', function () { menu.scrollBy({ top: menu.clientHeight * 0.7, behavior: 'smooth' }); });

  // Draft B: the name beside the icon you point at or reach with the keyboard (narrow menu only).
  if (draft === 'B') {
    var fly = document.createElement('div');
    fly.className = 'd3495-fly'; fly.hidden = true; fly.setAttribute('role', 'tooltip');
    body.appendChild(fly);
    var showFly = function (e) {
      var it = e.target.closest && e.target.closest('.sidebar .nav-item, .sidebar .ws-switch');
      if (!it || !rail.matches || it.matches('.nav-group > summary')) { fly.hidden = true; return; }
      var name = it.dataset.fly || (it.querySelector('.nav-label') || {}).textContent || it.getAttribute('aria-label');
      var count = it.querySelector('.count');
      var sub = it.dataset.flySub || (count ? count.getAttribute('aria-label') : '');
      fly.textContent = '';
      var b = document.createElement('strong'); b.textContent = name; fly.appendChild(b);
      if (sub) { var s = document.createElement('span'); s.textContent = sub; fly.appendChild(s); }
      var r = it.getBoundingClientRect();
      fly.style.left = (side.getBoundingClientRect().right + 6) + 'px';
      fly.style.top = (r.top + r.height / 2) + 'px';
      fly.hidden = false;
    };
    var hideFly = function () { fly.hidden = true; };
    side.addEventListener('mouseover', showFly); side.addEventListener('focusin', showFly);
    side.addEventListener('mouseleave', hideFly); side.addEventListener('focusout', hideFly);
    if (menu) menu.addEventListener('scroll', hideFly, { passive: true });
  }

  function all() { menuEdges(); pageEdges(); moreCounts(); placePagebar(); }
  if (menu) menu.addEventListener('scroll', function () { menuEdges(); moreCounts(); if (draft === 'A') quietBar(menu); }, { passive: true });
  window.addEventListener('scroll', function () { pageEdges(); moreCounts(); if (draft === 'A') { placePagebar(); quietBar(root); } }, { passive: true });
  window.addEventListener('resize', all);
  all();
})();
