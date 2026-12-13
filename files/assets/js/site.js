/* Site-wide script for fordsbranch.church.
 *
 * Everything that used to be an inline <script> or onerror="" attribute lives
 * here, so the CSP can forbid inline script (no 'unsafe-inline' in script-src).
 * Do NOT add inline <script> blocks or on*="" attributes to the pages: the
 * browser will block them. Put new behaviour in this file instead and bump the
 * ?v= on its <script> tag in every page (it is cached for a day).
 *
 * Loaded at the end of <body>, so the DOM above it is already parsed. Each
 * feature checks for its own elements and does nothing on pages without them.
 */
(function () {
  'use strict';

  // ── Mobile nav toggle (every page) ────────────────────────────────────────
  var toggle = document.getElementById('navToggle');
  var nav = document.getElementById('siteNav');
  if (toggle && nav) {
    toggle.addEventListener('click', function () {
      var open = nav.classList.toggle('open');
      toggle.setAttribute('aria-expanded', open);
    });
  }

  // ── Image fallbacks (home page) ───────────────────────────────────────────
  // Replaces the old onerror="" attributes. An image can fail before this
  // script runs, so check for an already-broken image as well as listening.
  function onImageFail(img, handler) {
    if (img.complete && img.naturalWidth === 0) {
      handler();
    } else {
      img.addEventListener('error', handler);
    }
  }

  var hero = document.getElementById('hero');
  var heroImg = hero && hero.querySelector('img');
  if (heroImg) {
    onImageFail(heroImg, function () {
      heroImg.style.display = 'none';
      hero.classList.add('hero-fallback');
    });
  }

  var pastorImg = document.querySelector('.pastor-card img');
  if (pastorImg) {
    onImageFail(pastorImg, function () {
      pastorImg.style.display = 'none';
    });
  }

  // ── Verse of the day (home page) ──────────────────────────────────────────
  var votdText = document.getElementById('votd-text');
  var votdRef = document.getElementById('votd-ref');
  if (votdText && votdRef) {
    var fallbackText = '“For God so loved the world that he gave his one and only Son, that whoever believes in him shall not perish but have eternal life.”';
    var fallbackRef = 'John 3:16';
    var fallbackUrl = 'https://www.biblegateway.com/passage/?search=John+3:16';

    var setVerse = function (text, ref, url) {
      votdText.textContent = text;
      votdRef.textContent = ref;
      votdRef.href = url;
    };

    fetch('https://labs.bible.org/api/?passage=votd&type=json&formatting=plain')
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!Array.isArray(data) || data.length === 0) { throw new Error('empty'); }
        var first = data[0], last = data[data.length - 1];
        var text = data.map(function (v) { return v.text.trim(); }).join(' ');
        // Verses that are quoted speech arrive with their own opening (and
        // sometimes closing) double quote. We wrap the verse in quotes below,
        // so drop those first or the page shows ““You have heard…
        text = text.replace(/^[“"]+/, '').replace(/[”"]+$/, '');
        var ref = first.bookname + ' ' + first.chapter + ':' + first.verse;
        if (data.length > 1) {
          ref += '-' + (last.chapter !== first.chapter ? last.chapter + ':' : '') + last.verse;
        }
        setVerse('“' + text + '”', ref,
          'https://www.biblegateway.com/passage/?search=' + encodeURIComponent(ref));
      })
      .catch(function () {
        setVerse(fallbackText, fallbackRef, fallbackUrl);
      });
  }

  // ── Tithe.ly give button (give page) ──────────────────────────────────────
  // give.js (loaded from tithe.ly just above this script on give.html) only
  // defines create_tithely_widget; it must be called to wire up the button.
  if (typeof window.create_tithely_widget === 'function') {
    window.tw = window.create_tithely_widget();
  }
})();
