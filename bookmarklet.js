// Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
// SPDX-License-Identifier: SUL-1.0
// Option D: Zero-CAPTCHA In-Tab & Same-Origin Batch Extractor (Trusted-Types-safe, F12 Console / Snippet / Bookmarklet)
(async function () {
  "use strict";
  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function isGoogleHost(host) {
    return /^(?:www\.)?google\.(?:com|[a-z]{2,3}|co\.[a-z]{2}|com\.[a-z]{2})$/i.test(String(host || ""));
  }

  function decodeHtmlEntities(str) {
    if (!str) return "";
    return String(str).replace(/&(?:#x([0-9a-fA-F]+)|#(\d+)|(quot|apos|amp|lt|gt));/gi, function (m, hex, dec, named) {
      if (hex) {
        var cpHex = parseInt(hex, 16);
        return cpHex > 0 ? String.fromCodePoint(cpHex) : m;
      }
      if (dec) {
        var cpDec = parseInt(dec, 10);
        return cpDec > 0 ? String.fromCodePoint(cpDec) : m;
      }
      var low = String(named || "").toLowerCase();
      if (low === "quot") return '"';
      if (low === "apos") return "'";
      if (low === "lt") return "<";
      if (low === "gt") return ">";
      if (low === "amp") return "&";
      return m;
    });
  }

  var UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

  function collectTgQPHdCitations(doc) {
    var map = Object.create(null);
    function scanJson(val, activeId) {
      if (!val) return;
      if (Array.isArray(val)) {
        var foundIds = [];
        var foundUrls = [];
        var foundTitles = [];
        for (var i = 0; i < val.length; i++) {
          var item = val[i];
          if (typeof item === "string") {
            var s = item.trim();
            if (UUID_RE.test(s)) {
              foundIds.push(s.toLowerCase());
            } else if (/^https?:\/\//i.test(s)) {
              foundUrls.push(s);
            } else if (s.length > 1 && s.length < 180 && !/^[0-9a-f-]{20,}$/i.test(s)) {
              foundTitles.push(s);
            }
          }
        }
        var bestUrl = "";
        for (var uIdx = 0; uIdx < foundUrls.length; uIdx++) {
          try {
            var pu = new URL(foundUrls[uIdx]);
            if (!(isGoogleHost(pu.hostname) && pu.pathname === "/goto")) {
              bestUrl = foundUrls[uIdx];
              break;
            }
          } catch (e) {}
        }
        if (!bestUrl && foundUrls.length > 0) bestUrl = foundUrls[0];
        var idsToBind = foundIds.length ? foundIds : (activeId ? [activeId] : []);
        if (bestUrl && idsToBind.length) {
          for (var k = 0; k < idsToBind.length; k++) {
            if (!map[idsToBind[k]]) {
              map[idsToBind[k]] = { url: bestUrl, title: foundTitles[0] || "" };
            }
          }
        }
        for (var j = 0; j < val.length; j++) {
          if (val[j] && typeof val[j] === "object") {
            scanJson(val[j], foundIds[0] || activeId || "");
          }
        }
      } else if (typeof val === "object") {
        var objId = "";
        var keys = Object.keys(val);
        for (var ki = 0; ki < keys.length; ki++) {
          var key = keys[ki];
          var v = val[key];
          if (UUID_RE.test(key)) {
            scanJson(v, key.toLowerCase());
          } else {
            if (typeof v === "string" && UUID_RE.test(v.trim())) objId = v.trim().toLowerCase();
          }
        }
        var candUrl = val.url || val.uri || val.href || "";
        var useId = objId || activeId;
        if (useId && typeof candUrl === "string" && /^https?:\/\//i.test(candUrl) && !map[useId]) {
          map[useId] = { url: candUrl, title: typeof val.title === "string" ? val.title : "" };
        }
        for (var kj = 0; kj < keys.length; kj++) {
          var kv = val[keys[kj]];
          if (kv && typeof kv === "object" && !UUID_RE.test(keys[kj])) {
            scanJson(kv, useId);
          }
        }
      }
    }

    function walkCommentsInRoot(rootNode) {
      if (!rootNode || !doc.createTreeWalker) return;
      var tw = doc.createTreeWalker(rootNode, 128, null);
      var c;
      while ((c = tw.nextNode())) {
        var raw = c.nodeValue || "";
        var m = raw.match(/^\s*TgQPHd\|([\s\S]+)$/);
        if (!m) continue;
        var decoded = decodeHtmlEntities(m[1].trim());
        try {
          scanJson(JSON.parse(decoded), "");
        } catch (e) {
          var pairRe = /([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})[\s\S]{0,260}?(https?:\/\/[^\s"'<>\\,\]]+)/gi;
          var pm;
          while ((pm = pairRe.exec(decoded))) {
            var uid = pm[1].toLowerCase();
            if (!map[uid]) map[uid] = { url: pm[2], title: "" };
          }
        }
      }
      var allEls = rootNode.querySelectorAll ? rootNode.querySelectorAll("*") : [];
      for (var i = 0; i < allEls.length; i++) {
        if (allEls[i].shadowRoot) walkCommentsInRoot(allEls[i].shadowRoot);
      }
    }

    try {
      walkCommentsInRoot(doc);
    } catch (e) {}
    return map;
  }

  function makeWindowHelpers(win, doc) {
    function isVisibleEl(el) {
      if (!el || el.nodeType !== 1) return false;
      if (el.id === "gcrg-batch-modal" || (el.closest && el.closest("#gcrg-batch-modal"))) return false;
      if (el.hasAttribute("hidden") || el.getAttribute("aria-hidden") === "true") return false;
      if (el.closest && el.closest("[hidden], [aria-hidden='true']")) return false;
      var dlg = el.closest && el.closest("[role='dialog'], dialog, [aria-modal='true']");
      if (dlg) {
        var dst = win.getComputedStyle(dlg);
        var dr = dlg.getBoundingClientRect();
        if (!dst || dst.display === "none" || dst.visibility === "hidden" || parseFloat(dst.opacity || "1") === 0 || (dst.display !== "contents" && (dr.width <= 0 || dr.height <= 0))) {
          return false;
        }
      }
      var st = win.getComputedStyle(el);
      if (!st || st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity || "1") === 0) return false;
      if (st.display === "contents" || el.shadowRoot) return true;
      var r = el.getBoundingClientRect();
      return r.width > 0 || r.height > 0 || el.tagName === "BR" || el.tagName === "TR" || el.tagName === "SLOT";
    }

    function queryAllDeep(rootNode, selector) {
      var out = [];
      function visit(scope) {
        if (!scope || !scope.querySelectorAll) return;
        var hits = scope.querySelectorAll(selector);
        for (var i = 0; i < hits.length; i++) out.push(hits[i]);
        var all = scope.querySelectorAll("*");
        for (var j = 0; j < all.length; j++) {
          if (all[j].shadowRoot) visit(all[j].shadowRoot);
        }
      }
      visit(rootNode || doc);
      return out;
    }

    var TURN_SELECTOR_SETS = [
      "share-turn-viewer",
      'div[data-subtree="aimc"]',
      '.CKgc1d, [data-xid="pJN44d"] .Eltaeb, .Eltaeb',
      '[data-xid="aim-mars-turn-root"]',
      '[data-subtree^="aim"]',
      '[data-container-id="main-col"]'
    ];

    var ANY_TURN_SEL = 'share-turn-viewer, div[data-subtree="aimc"], .CKgc1d, .Eltaeb, [data-xid="aim-mars-turn-root"]';

    function discoverTurns() {
      for (var sIdx = 0; sIdx < TURN_SELECTOR_SETS.length; sIdx++) {
        var raw = queryAllDeep(doc, TURN_SELECTOR_SETS[sIdx]).filter(isVisibleEl);
        var leafTurns = raw.filter(function (el) {
          return !raw.some(function (other) { return other !== el && el.contains(other); });
        });
        if (leafTurns.length > 0) return leafTurns;
      }
      return [];
    }

    function findLCA(nodes) {
      var arr = Array.prototype.slice.call(nodes || []).filter(isVisibleEl);
      if (!arr.length) return null;
      if (arr.length === 1) {
        var p = arr[0].parentElement;
        return (p && p !== doc.body && ((p.innerText || "").length > (arr[0].innerText || "").length + 60)) ? p : arr[0];
      }
      var cur = arr[0];
      while (cur && cur !== doc.documentElement) {
        if (arr.every(function (n) { return cur.contains(n); })) return cur;
        cur = cur.parentElement || (cur.getRootNode && cur.getRootNode().host) || null;
      }
      return doc.body;
    }

    function makeFence(codeText, ch) {
      var re = ch === "~" ? /~+/g : /`+/g;
      var m = (codeText || "").match(re) || [];
      var maxLen = 2;
      for (var i = 0; i < m.length; i++) {
        if (m[i].length > maxLen) maxLen = m[i].length;
      }
      return new Array(Math.max(3, maxLen + 1) + 1).join(ch);
    }

    function makeInlineCode(txt) {
      var clean = (txt || "").replace(/\r?\n+/g, " ").trim();
      if (!clean) return "";
      var m = clean.match(/`+/g) || [];
      var maxLen = 0;
      for (var i = 0; i < m.length; i++) {
        if (m[i].length > maxLen) maxLen = m[i].length;
      }
      var ticks = new Array(maxLen + 2).join("`");
      var pad = (clean.charAt(0) === "`" || clean.charAt(clean.length - 1) === "`") ? " " : "";
      return ticks + pad + clean + pad + ticks;
    }

    function cleanHref(href) {
      if (!href) return "";
      var trimmed = String(href).trim();
      if (/^(javascript|data|vbscript|mailto):/i.test(trimmed)) return "";
      try {
        var base = (win.location && win.location.origin && win.location.origin !== "null") ? win.location.origin : "https://www.google.com";
        var u = new URL(trimmed, base);
        if (!/^https?:$/i.test(u.protocol)) return "";
        if (isGoogleHost(u.hostname) && u.pathname === "/url") {
          var target = u.searchParams.get("q") || u.searchParams.get("url") || "";
          if (/^https?:\/\//i.test(target)) return target;
          return u.href;
        }
        return u.href;
      } catch (e) {
        return "";
      }
    }

    function fallbackLinkLabel(node, href, citeEntry) {
      if (citeEntry && citeEntry.title) return citeEntry.title.replace(/\s+/g, " ").trim();
      var lbl = (node.getAttribute("aria-label") || node.getAttribute("title") || node.getAttribute("data-tooltip") || "").trim();
      if (lbl) return lbl.replace(/\s+/g, " ");
      try {
        var u = new URL(href);
        if (isGoogleHost(u.hostname) && (u.pathname === "/goto" || u.pathname === "/url")) {
          return "source";
        }
        return u.hostname.replace(/^www\./i, "") || "source";
      } catch (e) {
        return "source";
      }
    }

    var SKIP = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, SVG: 1, PATH: 1, NAV: 1, HEADER: 1, FOOTER: 1, FORM: 1, IFRAME: 1 };
    var CHROME_NOISE_RE = /^(?:Shared\s*\/\s*\d+\s*files?|Use code with caution\.?)$/i;

    function getCitationUuid(node) {
      if (!node || !node.getAttribute) return "";
      var direct = node.getAttribute("data-uuid") || node.getAttribute("data-cid") || node.getAttribute("data-citation-id") || "";
      if (direct && UUID_RE.test(direct.trim())) return direct.trim().toLowerCase();
      if (node.classList && node.classList.contains("WBgIic")) {
        var sub = node.querySelector && node.querySelector("[data-uuid]");
        if (sub) {
          var sv = (sub.getAttribute("data-uuid") || "").trim();
          if (UUID_RE.test(sv)) return sv.toLowerCase();
        }
      }
      var anc = node.closest && node.closest(".WBgIic[data-uuid], [data-uuid]");
      if (anc) {
        var av = (anc.getAttribute("data-uuid") || "").trim();
        if (UUID_RE.test(av)) return av.toLowerCase();
      }
      return "";
    }

    function isCitationChipNode(node) {
      if (!node || node.nodeType !== 1) return false;
      if (node.classList && node.classList.contains("WBgIic")) return true;
      if (node.closest && node.closest(".WBgIic")) return true;
      if (getCitationUuid(node)) return true;
      if (node.tagName && node.tagName.toUpperCase() === "A") {
        var h = node.getAttribute("href") || "";
        if (h.indexOf("/goto?url=") !== -1) return true;
      }
      return false;
    }

    function getWalkableChildNodes(node) {
      if (node.tagName && node.tagName.toUpperCase() === "SLOT" && typeof node.assignedNodes === "function") {
        var assigned = node.assignedNodes({ flatten: true });
        if (assigned && assigned.length > 0) return Array.prototype.slice.call(assigned);
      }
      if (node.shadowRoot) {
        var hasSlot = Boolean(node.shadowRoot.querySelector && node.shadowRoot.querySelector("slot"));
        var srKids = Array.prototype.slice.call(node.shadowRoot.childNodes || []);
        if (hasSlot) return srKids;
        return srKids.concat(Array.prototype.slice.call(node.childNodes || []));
      }
      return Array.prototype.slice.call(node.childNodes || []);
    }

    function appendChildMd(acc, chunk, childNode) {
      if (!chunk) return acc;
      if (acc && !/[\s(\[{"'`]$/.test(acc) && /^\[[^\]]+\]\(https?:\/\//.test(chunk) && isCitationChipNode(childNode)) {
        return acc + " " + chunk;
      }
      return acc + chunk;
    }

    function walk(node, ctx) {
      if (!node) return "";
      if (node.nodeType === 3) return node.nodeValue || "";
      if (node.nodeType !== 1) return "";
      var tag = node.tagName.toUpperCase();
      if (SKIP[tag]) return "";
      if (!isVisibleEl(node)) return "";

      if ((tag === "DIV" || tag === "SPAN") && !node.shadowRoot && !node.querySelector("pre, code, table, a[href]")) {
        var rawLeafTxt = (node.textContent || "").trim();
        if (CHROME_NOISE_RE.test(rawLeafTxt)) return "";
      }

      var citeUuid = getCitationUuid(node);
      var citeEntry = (citeUuid && ctx.citeMap) ? ctx.citeMap[citeUuid] : null;

      if (tag === "BUTTON") {
        if (!node.querySelector("a[href]") && !citeEntry) return "";
      }

      var tex = node.getAttribute("data-math") || "";
      if (!tex && (tag === "MATH" || (node.classList && node.classList.contains("katex")))) {
        var ann = node.querySelector('annotation[encoding="application/x-tex"]');
        if (ann && ann.textContent) tex = ann.textContent.trim();
      }
      if (tex) {
        var isDisp = tag === "DIV" || (node.classList && node.classList.contains("katex-display"));
        return isDisp ? "\n\n$$\n" + tex + "\n$$\n\n" : "$" + tex + "$";
      }
      if (tag === "BR") return ctx.inTable ? " <br> " : "\n";
      if (tag === "HR") return ctx.inTable ? " --- " : "\n\n---\n\n";
      if (tag === "PRE") {
        var codeEl = node.querySelector("code");
        var cls = (codeEl && codeEl.className) || node.className || "";
        var lm = String(cls).match(/language-([a-z0-9_+-]+)/i);
        var lang = lm ? lm[1] : "";
        var rawCode = ((codeEl || node).innerText || (codeEl || node).textContent || "").replace(/\n+$/, "");
        rawCode = rawCode.replace(/\nUse code with caution\.?\s*$/i, "");
        if (ctx.inTable) return makeInlineCode(rawCode);
        var fence = makeFence(rawCode, "`");
        return "\n\n" + fence + lang + "\n" + rawCode + "\n" + fence + "\n\n";
      }
      if (tag === "CODE") return makeInlineCode(node.innerText || node.textContent || "");
      if (tag === "TABLE" && !ctx.inTable) {
        var trs = Array.prototype.slice.call(node.querySelectorAll("tr")).filter(function (tr) {
          return tr.closest("table") === node;
        });
        var hasHeaderTh = trs.length > 0 && Array.prototype.slice.call(trs[0].children).some(function (c) {
          return c.tagName && c.tagName.toUpperCase() === "TH";
        });
        var rows = trs.map(function (tr) {
          var cells = Array.prototype.slice.call(tr.children).filter(function (c) {
            var ct = c.tagName.toUpperCase();
            return ct === "TH" || ct === "TD";
          });
          return cells.map(function (td) {
            var cellTxt = "";
            var tdKids = getWalkableChildNodes(td);
            for (var i = 0; i < tdKids.length; i++) {
              cellTxt = appendChildMd(cellTxt, walk(tdKids[i], { listDepth: 0, inTable: true, root: ctx.root, citeMap: ctx.citeMap }), tdKids[i]);
            }
            return cellTxt.trim().replace(/\|/g, "\\|").replace(/[\s]{0,}\n+[\s]{0,}/g, " <br> ");
          });
        }).filter(function (r) { return r.length > 0; });
        if (!rows.length) return "";
        var w = Math.max.apply(null, rows.map(function (r) { return r.length; }));
        var padRow = function (r) {
          var cp = r.slice();
          while (cp.length < w) cp.push("");
          return cp;
        };
        var out = [];
        if (rows.length === 1 && !hasHeaderTh) {
          var synthHdr = [];
          for (var hi = 0; hi < w; hi++) synthHdr.push("Col " + (hi + 1));
          out.push("| " + synthHdr.join(" | ") + " |");
          out.push("| " + synthHdr.map(function () { return "---"; }).join(" | ") + " |");
          out.push("| " + padRow(rows[0]).join(" | ") + " |");
        } else {
          var hdr = padRow(rows[0]);
          out.push("| " + hdr.join(" | ") + " |");
          out.push("| " + hdr.map(function () { return "---"; }).join(" | ") + " |");
          for (var rIdx = 1; rIdx < rows.length; rIdx++) {
            out.push("| " + padRow(rows[rIdx]).join(" | ") + " |");
          }
        }
        return "\n\n" + out.join("\n") + "\n\n";
      }
      if ((tag === "UL" || tag === "OL") && !ctx.inTable) {
        var isOl = tag === "OL";
        var startNum = isOl ? (parseInt(node.getAttribute("start") || "1", 10) || 1) : 1;
        var items = [];
        var idx = 0;
        for (var cIdx = 0; cIdx < node.children.length; cIdx++) {
          var li = node.children[cIdx];
          if (li.tagName.toUpperCase() !== "LI" || !isVisibleEl(li)) continue;
          var bullet = isOl ? ((startNum + idx) + ". ") : "- ";
          idx++;
          var indent = new Array(ctx.listDepth * 2 + 1).join(" ");
          var liParts = "";
          var liKids = getWalkableChildNodes(li);
          for (var k = 0; k < liKids.length; k++) {
            liParts = appendChildMd(liParts, walk(liKids[k], { listDepth: ctx.listDepth + 1, inTable: false, root: ctx.root, citeMap: ctx.citeMap }), liKids[k]);
          }
          var cleanedLi = liParts.trim().replace(/\n{3,}/g, "\n\n");
          if (cleanedLi) items.push(indent + bullet + cleanedLi.replace(/\n/g, "\n" + indent + "  "));
        }
        if (!items.length) return "";
        return (ctx.listDepth === 0 ? "\n\n" : "\n") + items.join("\n") + (ctx.listDepth === 0 ? "\n\n" : "");
      }

      var inner = "";
      var kids = getWalkableChildNodes(node);
      for (var j = 0; j < kids.length; j++) {
        inner = appendChildMd(inner, walk(kids[j], ctx), kids[j]);
      }

      var hLevel = 0;
      if (/^H[1-6]$/.test(tag)) {
        hLevel = Number(tag.charAt(1));
      } else if (node.getAttribute("role") === "heading") {
        var ariaLv = parseInt(node.getAttribute("aria-level") || "3", 10);
        hLevel = (ariaLv >= 1 && ariaLv <= 6) ? ariaLv : 3;
      }
      if (hLevel > 0 && !ctx.inTable) {
        var ht = inner.trim().replace(/[\s]{0,}\n+[\s]{0,}/g, " ");
        if (!ht) return "";
        if (ctx.listDepth > 0) return "**" + ht + "**\n";
        return "\n\n" + new Array(hLevel + 1).join("#") + " " + ht + "\n\n";
      }

      if (tag === "A") {
        var rawHref = cleanHref(node.getAttribute("href") || "");
        var isGotoHref = false;
        if (rawHref) {
          try {
            var hu = new URL(rawHref);
            isGotoHref = isGoogleHost(hu.hostname) && (hu.pathname === "/goto" || (hu.pathname === "/url" && rawHref.indexOf("CAES") !== -1));
          } catch (e) {}
        }
        var href = (citeEntry && citeEntry.url && (!rawHref || isGotoHref)) ? citeEntry.url : rawHref;
        var at = inner.trim().replace(/\s+/g, " ");
        if (!href) return at;
        var label = at || fallbackLinkLabel(node, href, citeEntry);
        return "[" + label.replace(/\[/g, "\\[").replace(/\]/g, "\\]") + "](" + href + ")";
      }

      if (citeEntry && citeEntry.url && ((node.classList && node.classList.contains("WBgIic")) || node.hasAttribute("data-uuid")) && !node.querySelector("a[href]")) {
        var chipText = inner.trim().replace(/\s+/g, " ");
        var chipLabel = chipText || fallbackLinkLabel(node, citeEntry.url, citeEntry);
        return "[" + chipLabel.replace(/\[/g, "\\[").replace(/\]/g, "\\]") + "](" + citeEntry.url + ")";
      }

      if (tag === "STRONG" || tag === "B") return inner.trim() ? " **" + inner.trim() + "** " : "";
      if (tag === "EM" || tag === "I") return inner.trim() ? " _" + inner.trim() + "_ " : "";
      if (tag === "BLOCKQUOTE" && !ctx.inTable) return inner.trim() ? "\n\n> " + inner.trim().replace(/\n/g, "\n> ") + "\n\n" : "";
      if (!ctx.inTable && node.matches && node.matches(ANY_TURN_SEL) && node !== ctx.root) {
        return inner.trim() ? "\n\n---\n\n" + inner.trim() + "\n\n" : "";
      }
      if (!ctx.inTable && (tag === "P" || tag === "DIV" || tag === "SECTION" || tag === "ARTICLE")) {
        return inner.trim() ? "\n\n" + inner.trim() + "\n\n" : "";
      }
      return inner;
    }

    function normalizeMdOutput(md) {
      return String(md || "")
        .replace(/^\s*(?:Shared\s*\/\s*\d+\s*files?|Use code with caution\.?)\s*$/gim, "")
        .replace(/[ \t]+\n/g, "\n")
        .replace(/\n{3,}/g, "\n\n")
        .trim()
        .replace(/^(?:---\n+)+/, "")
        .trim();
    }

    function turnContainerUnit(turnEl, allTurnEls) {
      var p = turnEl.parentElement;
      if (
        p &&
        p !== doc.body &&
        p !== doc.documentElement &&
        !allTurnEls.some(function (o) { return o !== turnEl && p.contains(o); })
      ) {
        var tLen = (turnEl.innerText || turnEl.textContent || "").length;
        var pLen = (p.innerText || p.textContent || "").length;
        if (pLen > tLen + 8 && pLen <= tLen + 1200) return p;
      }
      return turnEl;
    }

    async function hydrateAllTurns() {
      var expandRe = /^(show more|meer weergeven|view more|alles weergeven|expand|lees meer|show all|toon meer)$/i;
      var harvested = [];
      var citeMap = collectTgQPHdCitations(doc);

      function getScrollers() {
        var list = [doc.scrollingElement || doc.documentElement];
        var candidates = doc.querySelectorAll("div, main, section");
        for (var i = 0; i < candidates.length; i++) {
          var el = candidates[i];
          var st = win.getComputedStyle(el);
          if (st && (st.overflowY === "auto" || st.overflowY === "scroll") && el.scrollHeight > el.clientHeight + 120) {
            list.push(el);
          }
        }
        return list;
      }

      function clickExpandButtons() {
        var btns = queryAllDeep(doc, 'button, [role="button"]');
        for (var b = 0; b < btns.length; b++) {
          if (!isVisibleEl(btns[b])) continue;
          var lbl = (btns[b].innerText || btns[b].getAttribute("aria-label") || "").trim();
          if (expandRe.test(lbl)) {
            try { btns[b].click(); } catch (e) {}
          }
        }
      }

      function snapshotMountedTurns() {
        var newCites = collectTgQPHdCitations(doc);
        var cKeys = Object.keys(newCites);
        for (var ci = 0; ci < cKeys.length; ci++) {
          if (!citeMap[cKeys[ci]]) citeMap[cKeys[ci]] = newCites[cKeys[ci]];
        }
        var vis = discoverTurns();
        for (var i = 0; i < vis.length; i++) {
          var el = vis[i];
          var unit = turnContainerUnit(el, vis);
          var md = normalizeMdOutput(walk(unit, { listDepth: 0, inTable: false, root: unit, citeMap: citeMap }));
          if (!md) continue;
          var fp = md.replace(/\s+/g, " ").trim().slice(0, 140).toLowerCase();
          var assignedKey = el.getAttribute("data-gcrg-turn-key") || "";
          var matchIdx = -1;
          if (assignedKey) {
            for (var h = 0; h < harvested.length; h++) {
              if (harvested[h].key === assignedKey) { matchIdx = h; break; }
            }
          }
          if (matchIdx === -1 && fp.length >= 24) {
            for (var h2 = 0; h2 < harvested.length; h2++) {
              var hFp = harvested[h2].fp;
              if (hFp && (hFp === fp || (fp.length >= 40 && hFp.indexOf(fp.slice(0, 40)) === 0) || (hFp.length >= 40 && fp.indexOf(hFp.slice(0, 40)) === 0))) {
                matchIdx = h2;
                break;
              }
            }
          }
          if (matchIdx >= 0) {
            el.setAttribute("data-gcrg-turn-key", harvested[matchIdx].key);
            if (md.length >= harvested[matchIdx].md.length) {
              harvested[matchIdx].md = md;
              harvested[matchIdx].fp = fp;
            }
          } else {
            var newKey = "turn_" + (harvested.length + 1);
            el.setAttribute("data-gcrg-turn-key", newKey);
            harvested.push({ key: newKey, fp: fp, md: md });
          }
        }
      }

      var scrollers = getScrollers();
      for (var s0 = 0; s0 < scrollers.length; s0++) {
        try { scrollers[s0].scrollTop = 0; } catch (e) {}
      }
      await sleep(70);
      clickExpandButtons();
      snapshotMountedTurns();

      var prevTotalHeight = 0;
      var prevHarvestCount = -1;
      for (var pass = 0; pass < 4; pass++) {
        scrollers = getScrollers();
        var totalH = 0;
        for (var s = 0; s < scrollers.length; s++) {
          var sc = scrollers[s];
          totalH += sc.scrollHeight || 0;
          try {
            var steps = [0.2, 0.4, 0.6, 0.8, 1.0];
            for (var k = 0; k < steps.length; k++) {
              sc.scrollTop = Math.floor(sc.scrollHeight * steps[k]);
              await sleep(75);
              clickExpandButtons();
              snapshotMountedTurns();
            }
          } catch (e) {}
        }
        var curTurns = discoverTurns();
        for (var t = 0; t < curTurns.length; t++) {
          try {
            if (curTurns[t].scrollIntoView) curTurns[t].scrollIntoView({ block: "nearest" });
          } catch (e) {}
        }
        await sleep(80);
        clickExpandButtons();
        snapshotMountedTurns();
        if (pass >= 1 && Math.abs(totalH - prevTotalHeight) < 40 && harvested.length === prevHarvestCount) {
          break;
        }
        prevTotalHeight = totalH;
        prevHarvestCount = harvested.length;
      }

      return { harvested: harvested, citeMap: citeMap };
    }

    async function extractThread() {
      var hyd = await hydrateAllTurns();
      var vis = discoverTurns();
      var bodyMd = "";
      var turnCount = Math.max(vis.length, hyd.harvested.length);
      if (hyd.harvested.length > vis.length && hyd.harvested.length > 0) {
        bodyMd = hyd.harvested.map(function (x) { return x.md; }).join("\n\n---\n\n");
      } else {
        var root = vis.length > 0 ? findLCA(vis) : (doc.querySelector("main") || doc.querySelector("#search") || doc.body);
        bodyMd = normalizeMdOutput(walk(root, { listDepth: 0, inTable: false, root: root, citeMap: hyd.citeMap }));
        if (!bodyMd && hyd.harvested.length > 0) {
          bodyMd = hyd.harvested.map(function (x) { return x.md; }).join("\n\n---\n\n");
        }
      }
      var gotoMatches = bodyMd.match(/https:\/\/(?:www\.)?google\.[a-z.]+\/(?:goto\?url=|url\?(?:q|url)=CAES)[^\s)\]>"]+/gi) || [];
      return {
        bodyMd: bodyMd,
        turnCount: turnCount,
        gotoCount: gotoMatches.length,
        url: win.location.href,
        title: doc.title || ""
      };
    }

    return {
      discoverTurns: discoverTurns,
      extractThread: extractThread
    };
  }

  function readVarint(buf, pos) {
    var val = 0;
    var shift = 0;
    while (pos < buf.length) {
      var b = buf[pos++];
      val += (b & 127) * Math.pow(2, shift);
      if (!(b & 128)) return [val, pos];
      shift += 7;
    }
    return [val, pos];
  }

  function parsePbBytes(buf) {
    var pos = 0;
    var out = {};
    while (pos < buf.length) {
      var tp = readVarint(buf, pos);
      var tag = tp[0];
      pos = tp[1];
      var field = Math.floor(tag / 8);
      var wire = tag & 7;
      if (wire === 0) {
        pos = readVarint(buf, pos)[1];
      } else if (wire === 2) {
        var lp = readVarint(buf, pos);
        var ln = lp[0];
        pos = lp[1];
        if (!out[field]) out[field] = [];
        out[field].push(buf.subarray(pos, pos + ln));
        pos += ln;
      } else if (wire === 1) {
        pos += 8;
      } else if (wire === 5) {
        pos += 4;
      } else {
        break;
      }
    }
    return out;
  }

  async function decodeShmdBrowser(shmd) {
    if (!shmd || typeof DecompressionStream === "undefined") return { turnPrompt: "", rootPrompt: "" };
    try {
      var b64 = shmd.replace(/-/g, "+").replace(/_/g, "/");
      while (b64.length % 4) b64 += "=";
      var binStr = atob(b64);
      var bytes = new Uint8Array(binStr.length);
      for (var i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i);
      var ds = new DecompressionStream("gzip");
      var writer = ds.writable.getWriter();
      writer.write(bytes);
      writer.close();
      var ab = await new Response(ds.readable).arrayBuffer();
      var outer = parsePbBytes(new Uint8Array(ab));
      if (!outer[1] || !outer[1][0]) return { turnPrompt: "", rootPrompt: "" };
      var inner = parsePbBytes(outer[1][0]);
      var dec = new TextDecoder("utf-8");
      var turnP = (inner[1] && inner[1][0]) ? dec.decode(inner[1][0]).trim() : "";
      var rootP = (inner[5] && inner[5][0]) ? dec.decode(inner[5][0]).trim() : "";
      return { turnPrompt: turnP, rootPrompt: rootP || turnP };
    } catch (e) {
      return { turnPrompt: "", rootPrompt: "" };
    }
  }

  function triggerMarkdownDownload(fullMd, fname) {
    var blob = new Blob([fullMd], { type: "text/markdown;charset=utf-8" });
    var dlUrl = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = dlUrl;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(dlUrl); }, 30000);
  }

  function parseAimodeLinksForBatch(rawText) {
    var spaced = String(rawText || "").replace(/(?=https?:\/\/)/g, " ");
    var re = /https?:\/\/(?:www\.)?(?:share\.google\/(?:aimode\/)?([A-Za-z0-9_-]{6,80})|google\.[a-z.]+\/share\.google\?q=aimode\/([A-Za-z0-9_-]{6,80}))/gi;
    var seen = Object.create(null);
    var aimodeIds = [];
    var m;
    while ((m = re.exec(spaced))) {
      var id = m[1] || m[2] || "";
      if (!id || id === "PASTE_LINKS_HERE" || id.toLowerCase() === "error") continue;
      if (id.length > 17 && !/^[A-Za-z0-9_-]{17}$/.test(id)) {
        id = id.slice(0, 17);
      }
      if (!seen[id]) {
        seen[id] = 1;
        aimodeIds.push(id);
      }
    }
    var geminiMatches = spaced.match(/https?:\/\/(?:gemini\.google\.com\/(?:u\/\d+\/)?share\/|g\.co\/gemini\/share\/)[A-Za-z0-9_-]{6,80}/gi) || [];
    return { aimodeIds: aimodeIds, geminiUrls: geminiMatches };
  }

  function openBatchModalOnGoogleOrigin() {
    var existing = document.getElementById("gcrg-batch-modal");
    if (existing) existing.remove();

    var overlay = document.createElement("div");
    overlay.id = "gcrg-batch-modal";
    overlay.style.cssText = "position:fixed;inset:0;z-index:2147483647;background:rgba(3,7,18,0.84);display:flex;align-items:center;justify-content:center;padding:16px;font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#f3f4f6";

    var panel = document.createElement("div");
    panel.style.cssText = "width:min(760px,100%);max-height:92vh;overflow:auto;background:#111827;border:1px solid #374151;border-radius:10px;padding:18px;box-shadow:0 20px 50px rgba(0,0,0,0.6)";

    var hdr = document.createElement("div");
    hdr.style.cssText = "display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:8px";
    var h2 = document.createElement("div");
    h2.style.cssText = "font-size:17px;font-weight:700;color:#10b981";
    h2.textContent = "google-cant-read-google | Same-Origin AI Mode Batch Runner";
    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.textContent = "Close";
    closeBtn.style.cssText = "background:#1f2937;color:#f3f4f6;border:1px solid #4b5563;border-radius:6px;padding:6px 12px;cursor:pointer;font-weight:600";
    closeBtn.onclick = function () { overlay.remove(); };
    hdr.appendChild(h2);
    hdr.appendChild(closeBtn);
    panel.appendChild(hdr);

    var desc = document.createElement("div");
    desc.style.cssText = "font-size:13px;color:#cbd5e1;margin-bottom:10px";
    desc.textContent = "Running on " + location.origin + " with your active browser cookies (zero extensions, zero Python). Paste 1 to 30+ share.google/aimode links or a raw WhatsApp/Telegram dump below. One helper popup tab will step through the links, collapse duplicate smstidx turns, and download 1 combined .md file.";
    panel.appendChild(desc);

    var ta = document.createElement("textarea");
    ta.rows = 7;
    ta.placeholder = "Paste https://share.google/aimode/... links or chat dump here...";
    ta.style.cssText = "width:100%;box-sizing:border-box;background:#030712;color:#f3f4f6;border:1px solid #374151;border-radius:6px;padding:10px;font:13.5px ui-monospace,Consolas,monospace";
    panel.appendChild(ta);

    var btnRow = document.createElement("div");
    btnRow.style.cssText = "display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-top:12px";
    var runBtn = document.createElement("button");
    runBtn.type = "button";
    runBtn.textContent = "Run Same-Origin Batch (.md)";
    runBtn.style.cssText = "background:#10b981;color:#052e16;border:0;border-radius:6px;padding:9px 16px;font-weight:700;cursor:pointer";
    btnRow.appendChild(runBtn);
    panel.appendChild(btnRow);

    var logBox = document.createElement("pre");
    logBox.style.cssText = "margin:12px 0 0;max-height:220px;overflow:auto;background:#030712;border:1px solid #1f2937;border-radius:6px;padding:10px;font:12.5px ui-monospace,Consolas,monospace;white-space:pre-wrap;color:#d1fae5";
    logBox.textContent = "Ready.";
    panel.appendChild(logBox);

    function appendLog(line) {
      logBox.textContent += "\n" + line;
      logBox.scrollTop = logBox.scrollHeight;
    }

    runBtn.onclick = function () {
      var parsed = parseAimodeLinksForBatch(ta.value);
      if (!parsed.aimodeIds.length) {
        logBox.textContent = "No share.google/aimode/<ID> links found in input.";
        if (parsed.geminiUrls.length) {
          appendLog("Note: gemini.google.com/share links are on a different origin from " + location.hostname + "; open them directly or run extract_shares.py --attach-browser.");
        }
        return;
      }
      var worker = window.open("about:blank", "gcrg_batch_worker", "width=1280,height=860");
      if (!worker) {
        logBox.textContent = "Popup blocked by browser! Allow popups for " + location.hostname + " in the address bar and click Run again.";
        return;
      }
      runBtn.disabled = true;
      logBox.textContent = "Starting batch across " + parsed.aimodeIds.length + " share.google/aimode link(s)...";
      if (parsed.geminiUrls.length) {
        appendLog("Skipped " + parsed.geminiUrls.length + " cross-origin gemini.google.com link(s) (extract those on gemini.google.com or via extract_shares.py).");
      }

      (async function () {
        var groups = [];
        try {
          for (var i = 0; i < parsed.aimodeIds.length; i++) {
            var sid = parsed.aimodeIds[i];
            if (worker.closed) {
              appendLog("Helper window was closed early; stopping at " + i + "/" + parsed.aimodeIds.length + ".");
              break;
            }
            var targetUrl = location.origin + "/share.google?q=aimode/" + encodeURIComponent(sid);
            appendLog("[" + (i + 1) + "/" + parsed.aimodeIds.length + "] Loading " + sid + "...");
            try {
              worker.location.href = targetUrl;
            } catch (navErr) {
              appendLog("  [ERROR] Navigation blocked by browser COOP/origin policy: " + navErr);
              break;
            }

            var loaded = false;
            var crossOriginDead = false;
            for (var waitTick = 0; waitTick < 90; waitTick++) {
              await sleep(250);
              if (worker.closed) break;
              try {
                var wHref = worker.location.href;
                if (wHref && wHref !== "about:blank" && wHref.indexOf("/share.google?q=aimode/") === -1 && worker.document && worker.document.readyState === "complete") {
                  loaded = true;
                  break;
                }
              } catch (secErr) {
                if (waitTick >= 12) {
                  crossOriginDead = true;
                  break;
                }
              }
            }

            if (worker.closed) break;
            if (crossOriginDead) {
              appendLog("  [DEAD / CROSS-ORIGIN] " + sid + " redirected off " + location.hostname + " (likely share.google/error expired link).");
              groups.push({
                sid: sid,
                smstidx: -1,
                rootKey: "dead:" + sid,
                rootPrompt: sid,
                dead: true,
                sids: [sid],
                bodyMd: "> **[DEAD / EXPIRED SHARE LINK]** `https://share.google/aimode/" + sid + "` redirected off-origin (expired or invalid).\n"
              });
              continue;
            }
            if (!loaded) {
              appendLog("  [WARN] Timed out waiting for " + sid + " to finish loading.");
              continue;
            }

            try {
              if (worker.location.href.indexOf("/sorry/") !== -1 || (worker.document && worker.document.querySelector("form#captcha-form"))) {
                appendLog("  [ACTION] Google verification (/sorry/) shown in helper window — complete it there (waiting up to 120s)...");
                for (var capWait = 0; capWait < 60; capWait++) {
                  await sleep(2000);
                  if (worker.closed) break;
                  if (worker.location.href.indexOf("/sorry/") === -1 && !worker.document.querySelector("form#captcha-form")) break;
                }
              }
            } catch (e) {}

            var wSearch = "";
            try { wSearch = worker.location.search || ""; } catch (e) {}
            var sp = new URLSearchParams(wSearch);
            var smstidx = parseInt(sp.get("smstidx") || "-1", 10);
            if (isNaN(smstidx)) smstidx = -1;
            var shmdInfo = await decodeShmdBrowser(sp.get("shmd") || "");
            var rootPrompt = shmdInfo.rootPrompt || sp.get("q") || sid;
            var rootKey = rootPrompt.replace(/\s+/g, " ").trim().toLowerCase();

            var existingGroup = null;
            if (smstidx >= 0 && rootKey) {
              for (var gIdx = 0; gIdx < groups.length; gIdx++) {
                var g = groups[gIdx];
                if (!g.dead && g.rootKey === rootKey && g.seenIdx[smstidx] === undefined) {
                  existingGroup = g;
                  break;
                }
              }
            }

            if (existingGroup && smstidx < existingGroup.maxIdx && existingGroup.bodyMd.length > 80) {
              existingGroup.sids.push(sid + " (idx=" + smstidx + ")");
              existingGroup.seenIdx[smstidx] = 1;
              appendLog("  [SKIP-COVERED] idx=" + smstidx + " already covered by head idx=" + existingGroup.maxIdx + ".");
              await sleep(500);
              continue;
            }

            await sleep(900);
            var helper = makeWindowHelpers(worker, worker.document);
            var ext = await helper.extractThread();
            if (existingGroup) {
              existingGroup.sids.push(sid + " (idx=" + smstidx + ")");
              existingGroup.seenIdx[smstidx] = 1;
              if (smstidx >= existingGroup.maxIdx || ext.bodyMd.length > existingGroup.bodyMd.length) {
                existingGroup.maxIdx = smstidx;
                existingGroup.sid = sid;
                existingGroup.bodyMd = ext.bodyMd;
                existingGroup.turnCount = ext.turnCount;
              }
              appendLog("  [MERGED] Updated thread head idx=" + existingGroup.maxIdx + " (" + ext.bodyMd.length + " chars, " + ext.turnCount + " turns).");
            } else {
              var seenMap = {};
              if (smstidx >= 0) seenMap[smstidx] = 1;
              groups.push({
                sid: sid,
                maxIdx: smstidx,
                rootKey: rootKey,
                rootPrompt: rootPrompt,
                dead: false,
                sids: [sid + " (idx=" + smstidx + ")"],
                seenIdx: seenMap,
                bodyMd: ext.bodyMd,
                turnCount: ext.turnCount
              });
              appendLog("  [OK] Extracted " + ext.bodyMd.length + " chars (" + ext.turnCount + " turns, idx=" + smstidx + ").");
            }
            if (i + 1 < parsed.aimodeIds.length) {
              await sleep(1100 + Math.floor(Math.random() * 500));
            }
          }
        } finally {
          try { if (worker && !worker.closed) worker.close(); } catch (e) {}
          runBtn.disabled = false;
        }

        if (!groups.length) {
          appendLog("No threads extracted.");
          return;
        }
        var ts = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19) + "Z";
        var sections = [
          "# Google Share Same-Origin Batch Export (" + ts + ")\n\n"
          + "Links pasted: " + parsed.aimodeIds.length + " | Distinct threads/branches: " + groups.length
        ];
        for (var k = 0; k < groups.length; k++) {
          var grp = groups[k];
          var hdrLine = "## Thread " + (k + 1) + (grp.dead ? " [DEAD / EXPIRED LINK]: " : ": ") + String(grp.rootPrompt || grp.sid).slice(0, 140) + "\n"
            + "- **Head link (`smstidx=" + grp.maxIdx + "`):** https://share.google/aimode/" + grp.sid + "\n"
            + "- **Pasted links (" + grp.sids.length + "):** " + grp.sids.join(", ") + "\n\n"
            + (grp.bodyMd || "> *(No visible AI Mode content extracted)*") + "\n";
          sections.push(hdrLine);
        }
        var combined = sections.join("\n\n================================================================================\n\n");
        var slug = String(groups[0].rootPrompt || groups[0].sid || "ai_mode_batch").replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40) || "ai_mode_batch";
        var fname = slug + (groups.length > 1 ? "_plus_" + (groups.length - 1) + "_more_" : "_") + ts + ".md";
        triggerMarkdownDownload(combined, fname);
        appendLog("DONE! Auto-downloaded " + fname + " (" + combined.length.toLocaleString() + " chars across " + groups.length + " thread(s)).");
      })();
    };

    overlay.appendChild(panel);
    document.body.appendChild(overlay);
    return { mode: "batch_modal", origin: location.origin };
  }

  var mainHelper = makeWindowHelpers(window, document);
  var initialTurns = mainHelper.discoverTurns();
  var isActiveSharePage = initialTurns.length > 0
    || /[?&]udm=50\b/.test(location.search || "")
    || /gemini\.google\.com\/(?:u\/\d+\/)?share\//i.test(location.href || "");

  if (window.GCRG_FORCE_BATCH || (!isActiveSharePage && isGoogleHost(location.hostname))) {
    return openBatchModalOnGoogleOrigin();
  }

  var res = await mainHelper.extractThread();
  var ts = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19) + "Z";
  var titleSlug = (res.title || "ai_mode_export").replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 44) || "ai_mode_export";
  var header = "# Google Share In-Tab Export (" + ts + ")\n"
    + "- **Source URL:** " + res.url + "\n"
    + "- **Title:** " + res.title + "\n"
    + "- **Visible turn containers:** " + res.turnCount + "\n"
    + "- **Captured `/goto` citations:** " + res.gotoCount + "\n\n---\n\n";
  var fullMd = header + res.bodyMd + "\n";
  var fname = titleSlug + "_" + ts + ".md";
  triggerMarkdownDownload(fullMd, fname);
  console.log("[google-cant-read-google] Auto-downloaded " + fname + " (" + fullMd.length.toLocaleString() + " chars, " + res.turnCount + " turn container(s), " + res.gotoCount + " /goto citation(s)) — zero clipboard cut-offs.");
  return { filename: fname, chars: fullMd.length, turns: res.turnCount, gotoCitations: res.gotoCount };
})();
