"""Resilient LinkedIn POST detection patterns.

WHY THIS EXISTS
---------------
LinkedIn rotates its CSS-in-JS hash classes (``hcbayq hcbkdh`` today,
``dr0ayq dr0kdh`` last week, ``ekfayq ekfkdr`` before that). Any selector that
starts with one of those hashes silently returns **0 posts** on the next
rotation, even though the posts are plainly visible on screen. That is exactly
what happened in December 2026 (see logs: "0 containers in DOM" for every
keyword).

THE IDEA
--------
Never identify a post by its *class name*. Identify it by things LinkedIn
cannot rotate without breaking its own UI:

  1. stable attributes   - ``data-urn`` / ``data-id`` holding ``urn:li:...``
  2. structure            - a block with an author/profile link, a timestamp
                            marker, and a "...more" control
  3. semantic classes     - the old, hand-written classes (feed-shared-update-v2)
  4. hash classes         - LAST resort only, and clearly marked as temporary

``PostDetector.find()`` tries those strategies in order, remembers the one that
worked, and returns only the *innermost* matches (so a feed wrapper never
swallows the real posts). ``extract_post_keys()`` returns the stable identity
keys (URN / activity id / permalink) so the same post is recognised after a
hash rotation. ``dom_signature()`` reports the current hash classes at runtime,
which is what ``scripts/inspect_post_dom.py`` uses to print the latest CSS to
paste into ``selectors.py`` if you ever want the fallback refreshed.

Nothing in here talks to the database or decides whether a post is "hiring" —
this is purely "find the post boxes and give me their keys".
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from dataclasses import field
from typing import Any

from selenium.common.exceptions import WebDriverException

from ..helpers import find_all
from . import selectors as S

log = logging.getLogger(__name__)

# Order matters: most stable first. A failed strategy costs one JS call.
# "discovered" is the self-healing fallback: it finds today's hash classes at
# runtime by looking at post-shaped blocks, so a LinkedIn rotation needs no
# edit to selectors.py.
STRATEGIES = ("attribute", "structural", "semantic", "hashed", "discovered")


# --------------------------------------------------------------------------- #
# JavaScript probes
# --------------------------------------------------------------------------- #
# One detector for all strategies. `mode` is passed as arguments[0].
# Returns real DOM elements so Selenium can work with them as WebElements.
_DETECT_JS = r"""
return (function (mode) {
  var nodes = Array.from(document.querySelectorAll('div, article, li, section'));
  var text = function (el) { return ((el.innerText || el.textContent || '') + '').trim(); };

  function stableUrn(el) {
    var attrs = ['data-urn', 'data-id', 'data-occludable-update-urn',
                 'data-activity-urn', 'data-occludable-entity-urn'];
    var found = [];
    attrs.forEach(function (a) {
      var v = el.getAttribute && el.getAttribute(a);
      if (v && v.indexOf('urn:li:') >= 0) found.push(v);
    });
    var child = el.querySelector('[data-urn],[data-occludable-update-urn]');
    if (child) {
      var cv = child.getAttribute('data-urn') ||
               child.getAttribute('data-occludable-update-urn') || '';
      if (cv.indexOf('urn:li:') >= 0) found.push(cv);
    }
    return found;
  }
  function actorLink(el) {
    return !!el.querySelector("a[href*='/in/'],a[href*='/company/']," +
                              "a[href*='/feed/update/'],a[href*='/posts/']");
  }
  function moreControl(el) {
    return Array.from(el.querySelectorAll('button,a,[role="button"]')).some(function (b) {
      var s = (((b.innerText || b.textContent || '') + ' ' +
               (b.getAttribute('aria-label') || '')) + '').toLowerCase();
      return s.indexOf('more') >= 0 || s.indexOf('…') >= 0;
    });
  }
  function timeMark(el) {
    if (el.querySelector('time')) return true;
    return /( ago|•|\b\d+\s*(min|hr|hrs|h|d|w|mo)\b)/i.test(text(el).slice(0, 400));
  }
  function semantic(el) {
    var c = typeof el.className === 'string' ? el.className : '';
    return /feed-shared-update-v2|occludable-update|reusable-search__result-container/.test(c);
  }
  function hashed(el) {
    var c = typeof el.className === 'string' ? el.className : '';
    return /(^|\s)(ifxkfc|hcbayq|dr0ayq|dr0hiu|ekfayq)(\s|$)/.test(c);
  }

  var candidates = nodes.filter(function (el) {
    var t = text(el);
    if (t.length < 60) return false;
    if (mode === 'attribute') return stableUrn(el).length > 0;
    if (mode === 'semantic') return semantic(el);
    if (mode === 'hashed') return hashed(el);
    // structural: author link + timestamp + (a "more" toggle or a long body)
    return actorLink(el) && timeMark(el) && (moreControl(el) || t.length >= 120);
  });

  // Keep only the innermost matches: the scroll container / feed wrapper also
  // satisfies every test above, but is an ancestor of the actual post boxes.
  var inner = candidates.filter(function (el) {
    return !candidates.some(function (other) { return other !== el && el.contains(other); });
  });
  return inner.slice(0, 150);
})(arguments[0])
"""

# Pull stable identity keys out of one post box (and its immediate children).
_KEYS_JS = r"""
return (function (el) {
  var out = { hooks: {}, urn: '', permalink: '' };
  var names = ['data-urn', 'data-id', 'data-occludable-update-urn',
               'data-activity-urn', 'data-occludable-entity-urn', 'data-test-id'];
  names.forEach(function (n) {
    var v = el.getAttribute && el.getAttribute(n);
    if (v) out.hooks[n] = v;
    else {
      var child = el.querySelector('[' + n + ']');
      if (child) {
        var cv = child.getAttribute(n);
        if (cv) out.hooks[n] = cv;
      }
    }
  });
  var a = el.querySelector("a[href*='/feed/update/'],a[href*='/posts/']");
  if (a) out.permalink = a.getAttribute('href') || '';
  // Search-result cards carry no data-urn. These hooks still identify the
  // post and stay readable when the hash classes rotate.
  var ck = el.getAttribute && el.getAttribute('componentkey');
  if (ck) out.hooks.componentkey = ck;
  var menu = el.querySelector("button[aria-label*='control menu for post'],button[aria-label*='post by']");
  if (menu) out.hooks.post_label = menu.getAttribute('aria-label') || '';
  var profile = el.querySelector("a[href*='/in/']");
  if (profile) {
    out.hooks.author_href = profile.getAttribute('href') || '';
    out.hooks.author = profile.getAttribute('aria-label') || '';
  }
  var all = [el].concat(Array.from(el.querySelectorAll('[data-urn],[data-id]')));
  for (var i = 0; i < all.length; i++) {
    var u = all[i].getAttribute && (all[i].getAttribute('data-urn') ||
                                   all[i].getAttribute('data-id') || '');
    if (u && u.indexOf('urn:li:') >= 0) { out.urn = u; break; }
  }
  return out;
})(arguments[0])
"""

# The post body is the longest `[dir="auto"]` block; LinkedIn marks every
# user-written text block that way, independent of its hashed class names.
_TEXT_JS = r"""
return (function (el) {
  var collect = function (nodes) {
    return nodes.map(function (n) { return ((n.innerText || n.textContent || '') + '').trim(); })
                .filter(function (t) { return t.length >= 30; })
                .sort(function (a, b) { return b.length - a.length; });
  };
  // LinkedIn marks user text with dir=auto on some accounts; on others (Dec
  // 2026) the body is a <p> with hashed classes. Prefer paragraphs, then
  // spans, then divs so an author/header wrapper never wins over the body.
  var dirBlocks = collect(Array.from(el.querySelectorAll('[dir="auto"]')));
  if (dirBlocks.length) return dirBlocks[0];
  var groups = ['p', 'span', 'div'];
  for (var i = 0; i < groups.length; i++) {
    var blocks = collect(Array.from(el.querySelectorAll(groups[i])));
    if (blocks.length) return blocks[0];
  }
  return ((el.innerText || el.textContent || '') + '').trim();
})(arguments[0])
"""

# Self-healing fallback: discover hash-like classes that repeat on post-shaped
# blocks. No class name is hard-coded here — this is what survives the next
# LinkedIn rotation. Only innermost matches are returned.
_DISCOVER_JS = r"""
return (function () {
  var nodes = Array.from(document.querySelectorAll('div, article, li, section'));
  var generic = /^(artdeco|update|feed|comments|jobs|reusable|scaffold|container|content|wrapper|button|text|item|list|card|post|profile|actor|image|icon|link|title|body|root|global|nav|main|header|footer|section|active|hidden|visible|break|words|more)/;
  var counts = {};
  nodes.forEach(function (el) {
    var t = ((el.innerText || el.textContent || '') + '').trim();
    if (t.length < 60) return;
    var actor = !!el.querySelector("a[href*='/in/'],a[href*='/company/'],a[href*='/feed/update/']");
    var toggled = Array.from(el.querySelectorAll('button,a')).some(function (b) {
      var s = (((b.innerText || b.textContent || '') + ' ' +
               (b.getAttribute('aria-label') || '')) + '').toLowerCase();
      return s.indexOf('more') >= 0 || s.indexOf('…') >= 0;
    });
    var timed = /(•|\b\d+\s*(m|min|h|hr|d|w)\b)/i.test(t.slice(0, 200));
    if (!actor || !(toggled || timed)) return;
    [el, el.parentElement].forEach(function (n) {
      if (!n || typeof n.className !== 'string') return;
      n.className.split(/\s+/).forEach(function (c) {
        if (/^[a-z]{4,8}$/.test(c) && !generic.test(c)) counts[c] = (counts[c] || 0) + 1;
      });
    });
  });
  return Object.keys(counts).filter(function (c) { return counts[c] >= 3; })
           .sort(function (a, b) { return counts[b] - counts[a]; }).slice(0, 6);
})()
"""

_BY_CLASS_JS = r"""
return (function (classes) {
  if (!classes || !classes.length) return [];
  var selector = classes.map(function (c) { return 'div.' + c; }).join(',');
  var nodes = Array.from(document.querySelectorAll(selector));
  return nodes.filter(function (el) {
    return !nodes.some(function (other) { return other !== el && el.contains(other); });
  }).slice(0, 150);
})(arguments[0])
"""

# Diagnostic: which classes/keys exist on the current page? Used to refresh
# the CSS fallbacks in selectors.py after the next LinkedIn hash rotation.
_SIGNATURE_JS = r"""
return (function (els) {
  var counts = {};
  els.forEach(function (el) {
    var classes = typeof el.className === 'string' ? el.className.split(/\s+/) : [];
    classes.forEach(function (c) {
      if (c && /^[a-z]{4,8}$/.test(c) && !/^(artdeco|update|feed|comments|jobs|reusable|scaffold)/.test(c)) {
        counts[c] = (counts[c] || 0) + 1;
      }
    });
  });
  return Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; })
           .slice(0, 40).map(function (c) { return { cls: c, count: counts[c] }; });
})(arguments[0])
"""


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
@dataclass
class PostKeys:
    """Stable identity information for one post container."""

    urn: str = ""
    permalink: str = ""
    hooks: dict[str, str] = field(default_factory=dict)

    @property
    def activity_id(self) -> str:
        return self.urn.rsplit(":", 1)[-1] if self.urn else ""

    @property
    def key(self) -> str:
        """Same format the DB already uses, so old rows are not duplicated."""
        if self.urn:
            return re.sub(r"\W+", "_", self.urn)
        if self.permalink:
            return hashlib.sha1(self.permalink.encode("utf-8")).hexdigest()[:16]
        return ""

    @property
    def url(self) -> str:
        if self.urn.startswith("urn:li:"):
            return f"https://www.linkedin.com/feed/update/{self.urn}"
        if self.permalink.startswith("http"):
            return self.permalink
        if self.permalink.startswith("/"):
            return "https://www.linkedin.com" + self.permalink
        return ""


class PostDetector:
    """Find post containers using the most stable strategy that works.

    ``preferred`` is remembered for the lifetime of a scrape, so once we learn
    that e.g. structural detection is the one that sees posts, every scroll
    round uses it (no flicker between strategies mid-run).
    """

    def __init__(self, driver: Any):
        self.driver = driver
        self.preferred: str | None = None
        self.last_strategy: str = ""

    def find(self) -> list[Any]:
        order = list(STRATEGIES)
        if self.preferred:
            order.remove(self.preferred)
            order.insert(0, self.preferred)
        for name in order:
            elements = self._run(name) if name != "discovered" else self._discover()
            if elements:
                self.preferred = name
                self.last_strategy = name
                return elements
        # Last chance: the ordered CSS list in selectors.py (no JS needed).
        return find_all(self.driver, S.POST_CONTAINERS)

    def count(self) -> int:
        return len(self.find())

    def _run(self, name: str) -> list[Any]:
        try:
            found = self.driver.execute_script(_DETECT_JS, name) or []
        except (WebDriverException, TypeError, AttributeError):
            found = []
        return list(found)

    def _discover(self) -> list[Any]:
        """Learn the current hash classes from the live DOM and use them now."""
        try:
            classes = list(self.driver.execute_script(_DISCOVER_JS) or [])
        except (WebDriverException, TypeError, AttributeError):
            return []
        if not classes:
            return []
        try:
            found = list(self.driver.execute_script(_BY_CLASS_JS, classes[:4]) or [])
        except (WebDriverException, TypeError, AttributeError):
            found = []
        if found:
            log.warning(
                "posts: auto-discovered new hash classes %s (%d containers) — "
                "no selectors.py edit needed", classes[:4], len(found),
            )
        return found


def extract_post_keys(driver: Any, container: Any) -> PostKeys:
    """Read stable keys (URN / id / permalink) from one post container."""
    try:
        raw = driver.execute_script(_KEYS_JS, container) or {}
    except (WebDriverException, TypeError, AttributeError):
        raw = {}
    return PostKeys(
        urn=str(raw.get("urn") or ""),
        permalink=str(raw.get("permalink") or ""),
        hooks={str(k): str(v) for k, v in (raw.get("hooks") or {}).items()},
    )


def post_text(driver: Any, container: Any, fallback: str = "") -> str:
    """Body text of one post, chosen by structure rather than by class name."""
    try:
        text = str(driver.execute_script(_TEXT_JS, container) or "").strip()
    except (WebDriverException, TypeError, AttributeError):
        text = ""
    return text or fallback


def dom_signature(driver: Any, containers: list[Any]) -> dict[str, Any]:
    """Report the current hash classes and keys — for the diagnostic script.

    When LinkedIn rotates again, run ``scripts/inspect_post_dom.py``: it prints
    the fresh ``CSS(...)`` line to put at the bottom of ``POST_CONTAINERS``.
    """
    try:
        classes = driver.execute_script(_SIGNATURE_JS, containers) or []
    except (WebDriverException, TypeError, AttributeError):
        classes = []
    posts = []
    for el in containers[:5]:
        keys = extract_post_keys(driver, el)
        sample = post_text(driver, el)[:140]
        posts.append({
            "key": keys.key,
            "urn": keys.urn,
            "permalink": keys.permalink,
            "hooks": keys.hooks,
            "class": str(el.get_attribute("class") or "") if hasattr(el, "get_attribute") else "",
            "text": sample,
        })
    return {"containers": len(containers), "hot_classes": list(classes), "posts": posts}
