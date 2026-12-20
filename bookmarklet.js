// Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
// SPDX-License-Identifier: SUL-1.0
// Option D: Zero-CAPTCHA In-Tab Extractor — works BOTH pasted into F12 DevTools Console AND as a 1-click Bookmarklet!
(async function () {
  "use strict";
  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function isVisibleEl(el) {
    if (!el || el.nodeType !== 1) return false;
    if (el.hasAttribute("hidden") || el.getAttribute("aria-hidden") === "true") return false;
    if (el.closest && el.closest("[hidden], [aria-hidden='true']")) return false;
    var dlg = el.closest && el.closest("[role='dialog'], dialog, [aria-modal='true']");
    if (dlg) {
      var dst = window.getComputedStyle(dlg);
      var dr = dlg.getBoundingClientRect();
      if (!dst || dst.display === "none" || dst.visibility === "hidden" || parseFloat(dst.opacity || "1") === 0 || dr.width <= 0 || dr.height <= 0) {
        return false;
      }
    }
    var st = window.getComputedStyle(el);
    if (!st || st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity || "1") === 0) return false;
    var r = el.getBoundingClientRect();
    return r.width > 0 || r.height > 0 || el.tagName === "BR" || el.tagName === "TR";
  }

  async function hydrateAllTurns() {
    var expandRe = /^(show more|meer weergeven|view more|alles weergeven|expand|lees meer|show all|toon meer)$/i;
    var scrollers = [document.scrollingElement || document.documentElement];
    var candidates = document.querySelectorAll("div, main, section");
    for (var i = 0; i < candidates.length; i++) {
      var el = candidates[i];
      var st = window.getComputedStyle(el);
      if (st && (st.overflowY === "auto" || st.overflowY === "scroll") && el.scrollHeight > el.clientHeight + 120) {
        scrollers.push(el);
      }
    }
    for (var s = 0; s < scrollers.length; s++) {
      var sc = scrollers[s];
      try {
        var steps = [0.25, 0.5, 0.75, 1.0];
        for (var k = 0; k < steps.length; k++) {
          sc.scrollTop = Math.floor(sc.scrollHeight * steps[k]);
          await sleep(90);
        }
      } catch (e) {}
    }
    var turns = document.querySelectorAll('div[data-subtree="aimc"], share-turn-viewer');
    for (var t = 0; t < turns.length; t++) {
      try {
        if (turns[t].scrollIntoView) turns[t].scrollIntoView({ block: "nearest" });
      } catch (e) {}
    }
    await sleep(120);
    var btns = document.querySelectorAll('button, [role="button"]');
    for (var b = 0; b < btns.length; b++) {
      if (!isVisibleEl(btns[b])) continue;
      var lbl = (btns[b].innerText || btns[b].getAttribute("aria-label") || "").trim();
      if (expandRe.test(lbl)) {
        try { btns[b].click(); } catch (e) {}
      }
    }
    await sleep(120);
    try { window.scrollTo(0, 0); } catch (e) {}
  }

  function findLCA(nodes) {
    var arr = Array.prototype.slice.call(nodes || []).filter(isVisibleEl);
    if (!arr.length) return null;
    if (arr.length === 1) {
      var p = arr[0].parentElement;
      return (p && p !== document.body && ((p.innerText || "").length > (arr[0].innerText || "").length + 60)) ? p : arr[0];
    }
    var cur = arr[0];
    while (cur && cur !== document.documentElement) {
      if (arr.every(function (n) { return cur.contains(n); })) return cur;
      cur = cur.parentElement;
    }
    return document.body;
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
      var base = (location && location.origin && location.origin !== "null") ? location.origin : "https://www.google.com";
      var u = new URL(trimmed, base);
      if (!/^https?:$/i.test(u.protocol)) return "";
      if ((u.hostname === "www.google.com" || u.hostname === "google.com") && u.pathname === "/url") {
        return u.searchParams.get("q") || u.searchParams.get("url") || u.href;
      }
      return u.href;
    } catch (e) {
      return "";
    }
  }

  function fallbackLinkLabel(node, href) {
    var lbl = (node.getAttribute("aria-label") || node.getAttribute("title") || node.getAttribute("data-tooltip") || "").trim();
    if (lbl) return lbl.replace(/\s+/g, " ");
    try {
      var u = new URL(href);
      if ((u.hostname === "www.google.com" || u.hostname === "google.com") && u.pathname === "/goto") {
        return "source";
      }
      return u.hostname.replace(/^www\./i, "") || "source";
    } catch (e) {
      return "source";
    }
  }

  var SKIP = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, SVG: 1, PATH: 1, NAV: 1, HEADER: 1, FOOTER: 1, FORM: 1, IFRAME: 1 };
  var TURN_SEL = 'div[data-subtree="aimc"], share-turn-viewer';

  function walk(node, ctx) {
    if (!node) return "";
    if (node.nodeType === 3) return node.nodeValue || "";
    if (node.nodeType !== 1) return "";
    var tag = node.tagName.toUpperCase();
    if (SKIP[tag]) return "";
    if (!isVisibleEl(node)) return "";
    if (tag === "BUTTON") {
      if (!node.querySelector("a[href]")) return "";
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
      var rawCode = (node.innerText || node.textContent || "").replace(/\n+$/, "");
      if (ctx.inTable) return makeInlineCode(rawCode);
      var fence = makeFence(rawCode, "`");
      return "\n\n" + fence + lang + "\n" + rawCode + "\n" + fence + "\n\n";
    }
    if (tag === "CODE") return makeInlineCode(node.innerText || node.textContent || "");
    if (tag === "TABLE" && !ctx.inTable) {
      var trs = Array.prototype.slice.call(node.querySelectorAll("tr")).filter(function (tr) {
        return tr.closest("table") === node;
      });
      var rows = trs.map(function (tr) {
        var cells = Array.prototype.slice.call(tr.children).filter(function (c) {
          var ct = c.tagName.toUpperCase();
          return ct === "TH" || ct === "TD";
        });
        return cells.map(function (td) {
          var cellTxt = "";
          for (var i = 0; i < td.childNodes.length; i++) {
            cellTxt += walk(td.childNodes[i], { listDepth: 0, inTable: true, root: ctx.root });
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
      var hdr = padRow(rows[0]);
      var out = ["| " + hdr.join(" | ") + " |", "| " + hdr.map(function () { return "---"; }).join(" | ") + " |"];
      for (var rIdx = 1; rIdx < rows.length; rIdx++) {
        out.push("| " + padRow(rows[rIdx]).join(" | ") + " |");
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
        for (var k = 0; k < li.childNodes.length; k++) {
          liParts += walk(li.childNodes[k], { listDepth: ctx.listDepth + 1, inTable: false, root: ctx.root });
        }
        var cleanedLi = liParts.trim().replace(/\n{3,}/g, "\n\n");
        if (cleanedLi) items.push(indent + bullet + cleanedLi.replace(/\n/g, "\n" + indent + "  "));
      }
      if (!items.length) return "";
      return (ctx.listDepth === 0 ? "\n\n" : "\n") + items.join("\n") + (ctx.listDepth === 0 ? "\n\n" : "");
    }
    var inner = "";
    for (var j = 0; j < node.childNodes.length; j++) {
      inner += walk(node.childNodes[j], ctx);
    }
    if (/^H[1-6]$/.test(tag) && !ctx.inTable) {
      var ht = inner.trim().replace(/[\s]{0,}\n+[\s]{0,}/g, " ");
      return ht ? "\n\n" + new Array(Number(tag.charAt(1)) + 1).join("#") + " " + ht + "\n\n" : "";
    }
    if (tag === "A") {
      var href = cleanHref(node.getAttribute("href") || "");
      var at = inner.trim().replace(/\s+/g, " ");
      if (!href) return at;
      var label = at || fallbackLinkLabel(node, href);
      return "[" + label.replace(/\[/g, "\\[").replace(/\]/g, "\\]") + "](" + href + ")";
    }
    if (tag === "STRONG" || tag === "B") return inner.trim() ? " **" + inner.trim() + "** " : "";
    if (tag === "EM" || tag === "I") return inner.trim() ? " _" + inner.trim() + "_ " : "";
    if (tag === "BLOCKQUOTE" && !ctx.inTable) return inner.trim() ? "\n\n> " + inner.trim().replace(/\n/g, "\n> ") + "\n\n" : "";
    if (!ctx.inTable && node.matches && node.matches(TURN_SEL) && node !== ctx.root) {
      return "\n\n---\n\n" + inner.trim() + "\n\n";
    }
    if (!ctx.inTable && (tag === "P" || tag === "DIV" || tag === "SECTION" || tag === "ARTICLE")) {
      return inner.trim() ? "\n\n" + inner.trim() + "\n\n" : "";
    }
    return inner;
  }

  await hydrateAllTurns();

  var turnSets = [
    document.querySelectorAll("share-turn-viewer"),
    document.querySelectorAll('div[data-subtree="aimc"]'),
    document.querySelectorAll('[data-subtree^="aim"]'),
    document.querySelectorAll('[data-container-id="main-col"]')
  ];
  var root = null;
  var turnCount = 0;
  for (var sIdx = 0; sIdx < turnSets.length; sIdx++) {
    var vis = Array.prototype.slice.call(turnSets[sIdx] || []).filter(isVisibleEl);
    if (vis.length > 0) {
      turnCount = vis.length;
      root = findLCA(vis);
      break;
    }
  }
  if (!root) {
    root = document.querySelector("main") || document.querySelector("#search") || document.body;
  }
  var bodyMd = walk(root, { listDepth: 0, inTable: false, root: root })
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .replace(/^(---\n\n)+/, "")
    .trim();
  var ts = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19) + "Z";
  var titleSlug = (document.title || "ai_mode_export").replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 44) || "ai_mode_export";
  var gotoMatches = bodyMd.match(/https:\/\/(?:www\.)?google\.com\/goto\?url=[^\s)\]>"]+/g) || [];
  var header = "# Google Share In-Tab Export (" + ts + ")\n"
    + "- **Source URL:** " + location.href + "\n"
    + "- **Title:** " + (document.title || "") + "\n"
    + "- **Visible turn containers:** " + turnCount + "\n"
    + "- **Captured `/goto` citations:** " + gotoMatches.length + "\n\n---\n\n";
  var fullMd = header + bodyMd + "\n";
  var fname = titleSlug + "_" + ts + ".md";
  var blob = new Blob([fullMd], { type: "text/markdown;charset=utf-8" });
  var dlUrl = URL.createObjectURL(blob);
  var a = document.createElement("a");
  a.href = dlUrl;
  a.download = fname;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(function () { URL.revokeObjectURL(dlUrl); }, 30000);
  console.log("[google-cant-read-google] Auto-downloaded " + fname + " (" + fullMd.length.toLocaleString() + " chars, " + turnCount + " turn container(s), " + gotoMatches.length + " /goto citation(s)) — zero clipboard cut-offs.");
  return { filename: fname, chars: fullMd.length, turns: turnCount, gotoCitations: gotoMatches.length };
})();
