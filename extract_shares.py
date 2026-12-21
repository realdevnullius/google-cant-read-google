#!/usr/bin/env python3
# Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
# SPDX-License-Identifier: SUL-1.0
"""Batch-extract Google AI Mode (share.google/aimode/<ID>) & Gemini share links to Markdown + 1 ZIP.

v2 Multi-Turn & Browser Reliability Hardening (FIX-01..FIX-11+):
- FIX-01: Multi-turn LCA root selection across share-turn-viewer, div[data-subtree="aimc"], .CKgc1d, and .Eltaeb.
- FIX-02: Single-turn target_turn_idx extraction during missing-turn backfills (zero 0..k duplication).
- FIX-03: Full prompt & turn-count verification across aimode turns + deep-scroll retry + incremental virtualization harvest.
- FIX-04: Full whitespace/casefold-normalized root_prompt grouping + explicit branch/fork annotation.
- FIX-05: Preserves g.co/gemini/share/<ID> short-links and resolves Hop-1 redirects without 404 host-rewrites.
- FIX-06: Detects share.google/error dead/expired redirects and Hop-1 /sorry/ rate-limits upfront.
- FIX-07: Resolves <!--TgQPHd|...--> HTML-comment citation UUIDs (.WBgIic) directly + unwraps google.*/goto & /url?q=CAES... links.
- FIX-08: Rich inline Markdown inside <table> cells (including 1-row tables), [role="heading"], nested lists, KaTeX, and code fences.
- FIX-09: Open Shadow DOM piercing, display:contents support, Trusted-Types-safe JS, and hidden dialog exclusion.
- FIX-10: $GITHUB_STEP_SUMMARY public-fork privacy guard (--step-summary auto|true|false + REPO_IS_PRIVATE).
- FIX-11: Option D zero-CAPTCHA F12 Console / Snippet / Bookmarklet + --attach-browser real Edge/Chrome CDP contexts[0] reuse.
"""

import argparse
import asyncio
import base64
import concurrent.futures
import datetime
import email
import gzip
import hashlib
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

SID_RE = re.compile(r"^[A-Za-z0-9_-]{6,80}$")
GOOGLE_HOST_RE = re.compile(r"^(?:www\.)?google\.(?:com|[a-z]{2,3}|co\.[a-z]{2}|com\.[a-z]{2})$", re.IGNORECASE)
GOTO_URL_RE = re.compile(
    r"https://(?:www\.)?google\.(?:com|[a-z]{2,3}|co\.[a-z]{2}|com\.[a-z]{2})/"
    r"(?:goto\?url=[A-Za-z0-9_%+=-]+(?:&[A-Za-z0-9_%+=-]+)*"
    r"|url\?(?:[A-Za-z0-9_%+=-]+&)*(?:q|url)=CAES[A-Za-z0-9_%+=-]+(?:&[A-Za-z0-9_%+=-]+)*)"
)

_SHARED_DOM_HELPERS_JS = r"""
  const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const CHROME_NOISE_RE = /^(?:Shared\s*\/\s*\d+\s*files?|Use code with caution\.?)$/i;
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'PATH', 'NAV', 'HEADER', 'FOOTER', 'FORM', 'IFRAME']);
  const TURN_SELECTOR_SETS = [
    'share-turn-viewer',
    'div[data-subtree="aimc"]',
    '.CKgc1d, [data-xid="pJN44d"] .Eltaeb, .Eltaeb',
    '[data-xid="aim-mars-turn-root"]',
    '[data-subtree^="aim"]',
    '[data-container-id="main-col"]',
  ];
  const ANY_TURN_SEL = 'share-turn-viewer, div[data-subtree="aimc"], .CKgc1d, .Eltaeb, [data-xid="aim-mars-turn-root"]';

  function isGoogleHost(host) {
    return /^(?:www\.)?google\.(?:com|[a-z]{2,3}|co\.[a-z]{2}|com\.[a-z]{2})$/i.test(String(host || ''));
  }

  function decodeHtmlEntities(str) {
    if (!str) return '';
    return String(str).replace(/&(?:#x([0-9a-fA-F]+)|#(\d+)|(quot|apos|amp|lt|gt));/gi, (m, hex, dec, named) => {
      if (hex) {
        const cp = parseInt(hex, 16);
        return cp > 0 ? String.fromCodePoint(cp) : m;
      }
      if (dec) {
        const cp = parseInt(dec, 10);
        return cp > 0 ? String.fromCodePoint(cp) : m;
      }
      const low = String(named || '').toLowerCase();
      if (low === 'quot') return '"';
      if (low === 'apos') return "'";
      if (low === 'lt') return '<';
      if (low === 'gt') return '>';
      if (low === 'amp') return '&';
      return m;
    });
  }

  function collectTgQPHdCitations(targetMap) {
    const map = targetMap || Object.create(null);
    function scanJson(val, activeId) {
      if (!val) return;
      if (Array.isArray(val)) {
        const foundIds = [];
        const foundUrls = [];
        const foundTitles = [];
        for (const item of val) {
          if (typeof item === 'string') {
            const s = item.trim();
            if (UUID_RE.test(s)) foundIds.push(s.toLowerCase());
            else if (/^https?:\/\//i.test(s)) foundUrls.push(s);
            else if (s.length > 1 && s.length < 180 && !/^[0-9a-f-]{20,}$/i.test(s)) foundTitles.push(s);
          }
        }
        let bestUrl = '';
        for (const uStr of foundUrls) {
          try {
            const pu = new URL(uStr);
            if (!(isGoogleHost(pu.hostname) && pu.pathname === '/goto')) {
              bestUrl = uStr;
              break;
            }
          } catch {}
        }
        if (!bestUrl && foundUrls.length > 0) bestUrl = foundUrls[0];
        const idsToBind = foundIds.length ? foundIds : (activeId ? [activeId] : []);
        if (bestUrl && idsToBind.length) {
          for (const id of idsToBind) {
            if (!map[id]) map[id] = { url: bestUrl, title: foundTitles[0] || '' };
          }
        }
        for (const item of val) {
          if (item && typeof item === 'object') scanJson(item, foundIds[0] || activeId || '');
        }
      } else if (typeof val === 'object') {
        let objId = '';
        for (const [k, v] of Object.entries(val)) {
          if (UUID_RE.test(k)) scanJson(v, k.toLowerCase());
          else if (typeof v === 'string' && UUID_RE.test(v.trim())) objId = v.trim().toLowerCase();
        }
        const candUrl = val.url || val.uri || val.href || '';
        const useId = objId || activeId;
        if (useId && typeof candUrl === 'string' && /^https?:\/\//i.test(candUrl) && !map[useId]) {
          map[useId] = { url: candUrl, title: typeof val.title === 'string' ? val.title : '' };
        }
        for (const [k, v] of Object.entries(val)) {
          if (v && typeof v === 'object' && !UUID_RE.test(k)) scanJson(v, useId);
        }
      }
    }

    function walkComments(rootNode) {
      if (!rootNode || !document.createTreeWalker) return;
      const tw = document.createTreeWalker(rootNode, 128, null);
      let c;
      while ((c = tw.nextNode())) {
        const raw = c.nodeValue || '';
        const m = raw.match(/^\s*TgQPHd\|([\s\S]+)$/);
        if (!m) continue;
        const decoded = decodeHtmlEntities(m[1].trim());
        try {
          scanJson(JSON.parse(decoded), '');
        } catch {
          const pairRe = /([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})[\s\S]{0,260}?(https?:\/\/[^\s"'<>\\,\]]+)/gi;
          let pm;
          while ((pm = pairRe.exec(decoded))) {
            const uid = pm[1].toLowerCase();
            if (!map[uid]) map[uid] = { url: pm[2], title: '' };
          }
        }
      }
      const allEls = rootNode.querySelectorAll ? rootNode.querySelectorAll('*') : [];
      for (const el of allEls) {
        if (el.shadowRoot) walkComments(el.shadowRoot);
      }
    }

    try { walkComments(document); } catch {}
    return map;
  }

  function isVisibleEl(el) {
    if (!el || el.nodeType !== 1) return false;
    if (el.id === 'gcrg-batch-modal' || (el.closest && el.closest('#gcrg-batch-modal'))) return false;
    if (el.hasAttribute('hidden') || el.getAttribute('aria-hidden') === 'true') return false;
    if (el.closest && el.closest('[hidden], [aria-hidden="true"]')) return false;
    const dlg = el.closest && el.closest('[role="dialog"], dialog, [aria-modal="true"]');
    if (dlg) {
      const dst = window.getComputedStyle(dlg);
      const dr = dlg.getBoundingClientRect();
      if (!dst || dst.display === 'none' || dst.visibility === 'hidden' || parseFloat(dst.opacity || '1') === 0 || (dst.display !== 'contents' && (dr.width <= 0 || dr.height <= 0))) {
        return false;
      }
    }
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
    if (st.display === 'contents' || el.shadowRoot) return true;
    const r = el.getBoundingClientRect();
    return r.width > 0 || r.height > 0 || el.tagName === 'BR' || el.tagName === 'TR' || el.tagName === 'SLOT';
  }

  function queryAllDeep(rootNode, selector) {
    const out = [];
    function visit(scope) {
      if (!scope || !scope.querySelectorAll) return;
      for (const h of scope.querySelectorAll(selector)) out.push(h);
      for (const el of scope.querySelectorAll('*')) {
        if (el.shadowRoot) visit(el.shadowRoot);
      }
    }
    visit(rootNode || document);
    return out;
  }

  function discoverTurns() {
    for (const sel of TURN_SELECTOR_SETS) {
      const raw = queryAllDeep(document, sel).filter(isVisibleEl);
      const leafTurns = raw.filter((el) => !raw.some((o) => o !== el && el.contains(o)));
      if (leafTurns.length > 0) return leafTurns;
    }
    return [];
  }

  function findLCA(nodes) {
    const arr = Array.from(nodes || []).filter(isVisibleEl);
    if (!arr.length) return null;
    if (arr.length === 1) {
      const p = arr[0].parentElement;
      return (p && p !== document.body && ((p.innerText || '').length > (arr[0].innerText || '').length + 60)) ? p : arr[0];
    }
    let cur = arr[0];
    while (cur && cur !== document.documentElement) {
      if (arr.every((n) => cur.contains(n))) return cur;
      cur = cur.parentElement || (cur.getRootNode && cur.getRootNode().host) || null;
    }
    return document.body;
  }

  function makeFence(codeText, ch = '`') {
    const re = ch === '~' ? /~+/g : /`+/g;
    const runs = (codeText || '').match(re) || [];
    let maxLen = 2;
    for (const r of runs) {
      if (r.length > maxLen) maxLen = r.length;
    }
    return ch.repeat(Math.max(3, maxLen + 1));
  }

  function makeInlineCode(txt) {
    const clean = (txt || '').replace(/\r?\n+/g, ' ').trim();
    if (!clean) return '';
    const runs = clean.match(/`+/g) || [];
    let maxLen = 0;
    for (const r of runs) {
      if (r.length > maxLen) maxLen = r.length;
    }
    const ticks = '`'.repeat(maxLen + 1);
    const pad = (clean.startsWith('`') || clean.endsWith('`')) ? ' ' : '';
    return `${ticks}${pad}${clean}${pad}${ticks}`;
  }

  function cleanHref(href) {
    if (!href) return '';
    const trimmed = String(href).trim();
    if (/^(javascript|data|vbscript|mailto):/i.test(trimmed)) return '';
    try {
      const base = (location && location.origin && location.origin !== 'null') ? location.origin : 'https://www.google.com';
      const u = new URL(trimmed, base);
      if (!/^https?:$/i.test(u.protocol)) return '';
      if (isGoogleHost(u.hostname) && u.pathname === '/url') {
        const target = u.searchParams.get('q') || u.searchParams.get('url') || '';
        if (/^https?:\/\//i.test(target)) return target;
        return u.href;
      }
      return u.href;
    } catch {
      return '';
    }
  }

  function fallbackLinkLabel(node, href, citeEntry) {
    if (citeEntry && citeEntry.title) return citeEntry.title.replace(/\s+/g, ' ').trim();
    const lbl = (node.getAttribute('aria-label') || node.getAttribute('title') || node.getAttribute('data-tooltip') || '').trim();
    if (lbl) return lbl.replace(/\s+/g, ' ');
    try {
      const u = new URL(href);
      if (isGoogleHost(u.hostname) && (u.pathname === '/goto' || u.pathname === '/url')) {
        return 'source';
      }
      return u.hostname.replace(/^www\./i, '') || 'source';
    } catch {
      return 'source';
    }
  }

  function getCitationUuid(node) {
    if (!node || !node.getAttribute) return '';
    const direct = node.getAttribute('data-uuid') || node.getAttribute('data-cid') || node.getAttribute('data-citation-id') || '';
    if (direct && UUID_RE.test(direct.trim())) return direct.trim().toLowerCase();
    if (node.classList && node.classList.contains('WBgIic')) {
      const sub = node.querySelector && node.querySelector('[data-uuid]');
      if (sub) {
        const sv = (sub.getAttribute('data-uuid') || '').trim();
        if (UUID_RE.test(sv)) return sv.toLowerCase();
      }
    }
    const anc = node.closest && node.closest('.WBgIic[data-uuid], [data-uuid]');
    if (anc) {
      const av = (anc.getAttribute('data-uuid') || '').trim();
      if (UUID_RE.test(av)) return av.toLowerCase();
    }
    return '';
  }

  function isCitationChipNode(node) {
    if (!node || node.nodeType !== 1) return false;
    if (node.classList && node.classList.contains('WBgIic')) return true;
    if (node.closest && node.closest('.WBgIic')) return true;
    if (getCitationUuid(node)) return true;
    if (node.tagName && node.tagName.toUpperCase() === 'A') {
      const h = node.getAttribute('href') || '';
      if (h.includes('/goto?url=')) return true;
    }
    return false;
  }

  function getWalkableChildNodes(node) {
    if (node.tagName && node.tagName.toUpperCase() === 'SLOT' && typeof node.assignedNodes === 'function') {
      const assigned = node.assignedNodes({ flatten: true });
      if (assigned && assigned.length > 0) return Array.from(assigned);
    }
    if (node.shadowRoot) {
      const hasSlot = Boolean(node.shadowRoot.querySelector && node.shadowRoot.querySelector('slot'));
      const srKids = Array.from(node.shadowRoot.childNodes || []);
      if (hasSlot) return srKids;
      return srKids.concat(Array.from(node.childNodes || []));
    }
    return Array.from(node.childNodes || []);
  }

  function appendChildMd(acc, chunk, childNode) {
    if (!chunk) return acc;
    if (acc && !/[\s(\[{"'`]$/.test(acc) && /^\[[^\]]+\]\(https?:\/\//.test(chunk) && isCitationChipNode(childNode)) {
      return acc + ' ' + chunk;
    }
    return acc + chunk;
  }

  function walk(node, ctx) {
    if (!node) return '';
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || '';
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName.toUpperCase();
    if (SKIP.has(tag)) return '';
    if (!isVisibleEl(node)) return '';

    if ((tag === 'DIV' || tag === 'SPAN') && !node.shadowRoot && !node.querySelector('pre, code, table, a[href]')) {
      const rawLeafTxt = (node.textContent || '').trim();
      if (CHROME_NOISE_RE.test(rawLeafTxt)) return '';
    }

    const citeUuid = getCitationUuid(node);
    const citeEntry = (citeUuid && ctx.citeMap) ? ctx.citeMap[citeUuid] : null;
    if (tag === 'BUTTON' && !node.querySelector('a[href]') && !citeEntry) return '';

    let tex = node.getAttribute('data-math') || '';
    if (!tex && (tag === 'MATH' || (node.classList && node.classList.contains('katex')))) {
      const ann = node.querySelector('annotation[encoding="application/x-tex"]');
      if (ann && ann.textContent) tex = ann.textContent.trim();
    }
    if (tex) {
      const isDisp = tag === 'DIV' || (node.classList && node.classList.contains('katex-display'));
      return isDisp ? `\n\n$$\n${tex}\n$$\n\n` : `$${tex}$`;
    }

    if (tag === 'BR') return ctx.inTable ? ' <br> ' : '\n';
    if (tag === 'HR') return ctx.inTable ? ' --- ' : '\n\n---\n\n';
    if (tag === 'PRE') {
      const codeEl = node.querySelector('code');
      const cls = (codeEl && codeEl.className) || node.className || '';
      const m = String(cls).match(/language-([a-z0-9_+-]+)/i);
      const safeLang = m ? m[1] : '';
      let rawCode = ((codeEl || node).innerText || (codeEl || node).textContent || '').replace(/\n+$/, '');
      rawCode = rawCode.replace(/\nUse code with caution\.?\s*$/i, '');
      if (ctx.inTable) return makeInlineCode(rawCode);
      const fence = makeFence(rawCode, '`');
      return `\n\n${fence}${safeLang}\n${rawCode}\n${fence}\n\n`;
    }
    if (tag === 'CODE') return makeInlineCode(node.innerText || node.textContent || '');
    if (tag === 'TABLE' && !ctx.inTable) {
      const trs = Array.from(node.querySelectorAll('tr')).filter((tr) => tr.closest('table') === node);
      const hasHeaderTh = trs.length > 0 && Array.from(trs[0].children).some((c) => c.tagName && c.tagName.toUpperCase() === 'TH');
      const rows = trs.map((tr) =>
        Array.from(tr.children)
          .filter((c) => c.tagName.toUpperCase() === 'TH' || c.tagName.toUpperCase() === 'TD')
          .map((td) => {
            let cell = '';
            for (const ch of getWalkableChildNodes(td)) {
              cell = appendChildMd(cell, walk(ch, { listDepth: 0, inTable: true, root: ctx.root, citeMap: ctx.citeMap }), ch);
            }
            return cell.trim().replace(/\|/g, '\\|').replace(/[\s]{0,}\n+[\s]{0,}/g, ' <br> ');
          })
      ).filter((r) => r.length > 0);
      if (!rows.length) return '';
      const w = Math.max(...rows.map((r) => r.length));
      const pad = (r) => r.concat(Array(w - r.length).fill(''));
      const out = [];
      if (rows.length === 1 && !hasHeaderTh) {
        const synthHdr = Array.from({ length: w }, (_, idx) => `Col ${idx + 1}`);
        out.push('| ' + synthHdr.join(' | ') + ' |');
        out.push('| ' + synthHdr.map(() => '---').join(' | ') + ' |');
        out.push('| ' + pad(rows[0]).join(' | ') + ' |');
      } else {
        const hdr = pad(rows[0]);
        out.push('| ' + hdr.join(' | ') + ' |');
        out.push('| ' + hdr.map(() => '---').join(' | ') + ' |');
        for (const r of rows.slice(1)) out.push('| ' + pad(r).join(' | ') + ' |');
      }
      return '\n\n' + out.join('\n') + '\n\n';
    }
    if ((tag === 'UL' || tag === 'OL') && !ctx.inTable) {
      const isOl = tag === 'OL';
      const startNum = isOl ? (parseInt(node.getAttribute('start') || '1', 10) || 1) : 1;
      const items = [];
      let idx = 0;
      for (const li of Array.from(node.children)) {
        if (li.tagName.toUpperCase() !== 'LI' || !isVisibleEl(li)) continue;
        const bullet = isOl ? `${startNum + idx}. ` : '- ';
        idx++;
        const indent = '  '.repeat(ctx.listDepth);
        let liTxt = '';
        for (const ch of getWalkableChildNodes(li)) {
          liTxt = appendChildMd(liTxt, walk(ch, { listDepth: ctx.listDepth + 1, inTable: false, root: ctx.root, citeMap: ctx.citeMap }), ch);
        }
        const cleaned = liTxt.trim().replace(/\n{3,}/g, '\n\n');
        if (cleaned) items.push(indent + bullet + cleaned.replace(/\n/g, '\n' + indent + '  '));
      }
      if (!items.length) return '';
      return (ctx.listDepth === 0 ? '\n\n' : '\n') + items.join('\n') + (ctx.listDepth === 0 ? '\n\n' : '');
    }

    let inner = '';
    for (const c of getWalkableChildNodes(node)) inner = appendChildMd(inner, walk(c, ctx), c);

    let hLevel = 0;
    if (/^H[1-6]$/.test(tag)) {
      hLevel = Number(tag[1]);
    } else if (node.getAttribute('role') === 'heading') {
      const ariaLv = parseInt(node.getAttribute('aria-level') || '3', 10);
      hLevel = (ariaLv >= 1 && ariaLv <= 6) ? ariaLv : 3;
    }
    if (hLevel > 0 && !ctx.inTable) {
      const t = inner.trim().replace(/[\s]{0,}\n+[\s]{0,}/g, ' ');
      if (!t) return '';
      if (ctx.listDepth > 0) return `**${t}**\n`;
      return `\n\n${'#'.repeat(hLevel)} ${t}\n\n`;
    }
    if (tag === 'A') {
      const rawHref = cleanHref(node.getAttribute('href') || '');
      let isGotoHref = false;
      if (rawHref) {
        try {
          const hu = new URL(rawHref);
          isGotoHref = isGoogleHost(hu.hostname) && (hu.pathname === '/goto' || (hu.pathname === '/url' && rawHref.includes('CAES')));
        } catch {}
      }
      const href = (citeEntry && citeEntry.url && (!rawHref || isGotoHref)) ? citeEntry.url : rawHref;
      const t = inner.trim().replace(/\s+/g, ' ');
      if (!href) return t;
      const lbl = (t || fallbackLinkLabel(node, href, citeEntry)).replace(/\[/g, '\\[').replace(/\]/g, '\\]');
      return `[${lbl}](${href})`;
    }
    if (citeEntry && citeEntry.url && ((node.classList && node.classList.contains('WBgIic')) || node.hasAttribute('data-uuid')) && !node.querySelector('a[href]')) {
      const chipText = inner.trim().replace(/\s+/g, ' ');
      const chipLbl = (chipText || fallbackLinkLabel(node, citeEntry.url, citeEntry)).replace(/\[/g, '\\[').replace(/\]/g, '\\]');
      return `[${chipLbl}](${citeEntry.url})`;
    }
    if (tag === 'STRONG' || tag === 'B') return inner.trim() ? ` **${inner.trim()}** ` : '';
    if (tag === 'EM' || tag === 'I') return inner.trim() ? ` _${inner.trim()}_ ` : '';
    if (tag === 'BLOCKQUOTE' && !ctx.inTable) return inner.trim() ? `\n\n> ${inner.trim().replace(/\n/g, '\n> ')}\n\n` : '';
    if (!ctx.inTable && node.matches && node.matches(ANY_TURN_SEL) && node !== ctx.root) {
      return inner.trim() ? `\n\n---\n\n${inner.trim()}\n\n` : '';
    }
    if (!ctx.inTable && (tag === 'P' || tag === 'DIV' || tag === 'SECTION' || tag === 'ARTICLE')) {
      return inner.trim() ? `\n\n${inner.trim()}\n\n` : '';
    }
    return inner;
  }

  function normalizeMdOutput(md) {
    return String(md || '')
      .replace(/^\s*(?:Shared\s*\/\s*\d+\s*files?|Use code with caution\.?)\s*$/gim, '')
      .replace(/[ \t]+\n/g, '\n')
      .replace(/\n{3,}/g, '\n\n')
      .trim()
      .replace(/^(?:---\n+)+/, '')
      .trim();
  }

  function turnContainerUnit(turnEl, allTurnEls) {
    const p = turnEl.parentElement;
    if (p && p !== document.body && p !== document.documentElement && !allTurnEls.some((o) => o !== turnEl && p.contains(o))) {
      const tLen = (turnEl.innerText || turnEl.textContent || '').length;
      const pLen = (p.innerText || p.textContent || '').length;
      if (pLen > tLen + 8 && pLen <= tLen + 1200) return p;
    }
    return turnEl;
  }

  function snapshotHarvestState() {
    if (!window.__gcrgHarvest) {
      window.__gcrgHarvest = { turns: [], citeMap: Object.create(null) };
    }
    const state = window.__gcrgHarvest;
    collectTgQPHdCitations(state.citeMap);
    const vis = discoverTurns();
    for (const el of vis) {
      const unit = turnContainerUnit(el, vis);
      const md = normalizeMdOutput(walk(unit, { listDepth: 0, inTable: false, root: unit, citeMap: state.citeMap }));
      if (!md) continue;
      const fp = md.replace(/\s+/g, ' ').trim().slice(0, 140).toLowerCase();
      const assignedKey = el.getAttribute('data-gcrg-turn-key') || '';
      let matchIdx = -1;
      if (assignedKey) {
        matchIdx = state.turns.findIndex((x) => x.key === assignedKey);
      }
      if (matchIdx === -1 && fp.length >= 24) {
        matchIdx = state.turns.findIndex((x) => x.fp && (x.fp === fp || (fp.length >= 40 && x.fp.startsWith(fp.slice(0, 40))) || (x.fp.length >= 40 && fp.startsWith(x.fp.slice(0, 40)))));
      }
      if (matchIdx >= 0) {
        el.setAttribute('data-gcrg-turn-key', state.turns[matchIdx].key);
        if (md.length >= state.turns[matchIdx].md.length) {
          state.turns[matchIdx].md = md;
          state.turns[matchIdx].fp = fp;
        }
      } else {
        const newKey = `turn_${state.turns.length + 1}`;
        el.setAttribute('data-gcrg-turn-key', newKey);
        state.turns.push({ key: newKey, fp, md });
      }
    }
    return { state, vis };
  }
"""

SCROLL_AND_MEASURE_JS = (
    "async () => {\n"
    "  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));\n"
    + _SHARED_DOM_HELPERS_JS
    + r"""
  const expandRe = /^(show more|meer weergeven|view more|alles weergeven|expand|lees meer|show all|toon meer)$/i;
  function clickExpandButtons() {
    for (const b of queryAllDeep(document, 'button, [role="button"]')) {
      if (!isVisibleEl(b)) continue;
      const lbl = (b.innerText || b.getAttribute('aria-label') || '').trim();
      if (expandRe.test(lbl)) {
        try { b.click(); } catch {}
      }
    }
  }
  const scrollers = [document.scrollingElement || document.documentElement];
  for (const el of document.querySelectorAll('div, main, section')) {
    const st = window.getComputedStyle(el);
    if (st && (st.overflowY === 'auto' || st.overflowY === 'scroll') && el.scrollHeight > el.clientHeight + 120) {
      scrollers.push(el);
    }
  }
  if (!window.__gcrgScrolledTopOnce) {
    window.__gcrgScrolledTopOnce = true;
    for (const sc of scrollers) {
      try { sc.scrollTop = 0; } catch {}
    }
    await sleep(50);
    clickExpandButtons();
    snapshotHarvestState();
  }
  for (const sc of scrollers) {
    try {
      for (const frac of [0.25, 0.5, 0.75, 1.0]) {
        sc.scrollTop = Math.floor(sc.scrollHeight * frac);
        await sleep(70);
        clickExpandButtons();
        snapshotHarvestState();
      }
    } catch {}
  }
  const turnEls = discoverTurns();
  for (const t of turnEls) {
    try {
      if (t.scrollIntoView) t.scrollIntoView({ block: 'nearest' });
    } catch {}
  }
  await sleep(80);
  clickExpandButtons();
  const snap = snapshotHarvestState();
  const visibleGotoLinks = queryAllDeep(document, 'a[href*="/goto?url="], a[href*="CAES"]')
    .filter(isVisibleEl)
    .map((a) => a.href);
  const harvestLen = snap.state.turns.reduce((acc, x) => acc + x.md.length, 0);
  const domLen = (document.body && document.body.innerText) ? document.body.innerText.length : 0;
  return {
    turns: Math.max(snap.vis.length, snap.state.turns.length),
    mountedTurns: snap.vis.length,
    len: Math.max(domLen, harvestLen),
    visibleGotoCount: new Set(visibleGotoLinks).size,
  };
}"""
)

DOM_TO_MD_JS = (
    "(targetTurnIdx = -1) => {\n"
    + _SHARED_DOM_HELPERS_JS
    + r"""
  const snap = snapshotHarvestState();
  const matchedTurns = snap.vis;
  const harvested = snap.state.turns;
  const citeMap = snap.state.citeMap;

  if (typeof targetTurnIdx === 'number' && targetTurnIdx >= 0) {
    if (harvested.length > matchedTurns.length && targetTurnIdx < harvested.length) {
      return { markdown: harvested[targetTurnIdx].md, turnCount: harvested.length };
    }
    if (targetTurnIdx < matchedTurns.length) {
      const unit = turnContainerUnit(matchedTurns[targetTurnIdx], matchedTurns);
      const md = normalizeMdOutput(walk(unit, { listDepth: 0, inTable: false, root: unit, citeMap }));
      return { markdown: md, turnCount: Math.max(matchedTurns.length, harvested.length) };
    }
  }

  if (harvested.length > matchedTurns.length && harvested.length > 0) {
    return {
      markdown: harvested.map((x) => x.md).join('\n\n---\n\n'),
      turnCount: harvested.length,
    };
  }

  const root = matchedTurns.length > 0
    ? findLCA(matchedTurns)
    : (document.querySelector('main') || document.querySelector('#search') || document.body);
  let md = normalizeMdOutput(walk(root, { listDepth: 0, inTable: false, root, citeMap }));
  if (!md && harvested.length > 0) {
    md = harvested.map((x) => x.md).join('\n\n---\n\n');
  }
  return { markdown: md, turnCount: Math.max(matchedTurns.length, harvested.length) };
}"""
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_f12_console_script() -> str:
    here = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
    bm_path = os.path.join(here, "bookmarklet.js")
    if os.path.isfile(bm_path):
        with open(bm_path, "r", encoding="utf-8") as f:
            return f.read()
    return (
        "(async function () {\n"
        '  "use strict";\n'
        f"  var scrollFn = ({SCROLL_AND_MEASURE_JS});\n"
        f"  var domFn = ({DOM_TO_MD_JS});\n"
        "  async function hydrateAllTurns() {\n"
        "    for (var i = 0; i < 4; i++) {\n"
        "      await scrollFn();\n"
        "    }\n"
        "  }\n"
        "  await hydrateAllTurns();\n"
        "  var res = domFn(-1);\n"
        '  var bodyMd = (res && res.markdown) ? String(res.markdown) : "";\n'
        "  var turnCount = (res && res.turnCount) ? res.turnCount : 0;\n"
        '  var ts = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19) + "Z";\n'
        '  var titleSlug = (document.title || "ai_mode_export").replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 44) || "ai_mode_export";\n'
        '  var gotoMatches = bodyMd.match(/https:\\/\\/(?:www\\.)?google\\.[a-z.]+\\/(?:goto\\?url=|url\\?(?:q|url)=CAES)[^\\s)\\]>"]+/gi) || [];\n'
        '  var header = "# Google Share In-Tab Export (" + ts + ")\\n"\n'
        '    + "- **Source URL:** " + location.href + "\\n"\n'
        '    + "- **Title:** " + (document.title || "") + "\\n"\n'
        '    + "- **Visible turn containers:** " + turnCount + "\\n"\n'
        '    + "- **Captured `/goto` citations:** " + gotoMatches.length + "\\n\\n---\\n\\n";\n'
        '  var fullMd = header + bodyMd + "\\n";\n'
        '  var fname = titleSlug + "_" + ts + ".md";\n'
        '  var blob = new Blob([fullMd], { type: "text/markdown;charset=utf-8" });\n'
        "  var dlUrl = URL.createObjectURL(blob);\n"
        '  var a = document.createElement("a");\n'
        "  a.href = dlUrl;\n"
        "  a.download = fname;\n"
        "  document.body.appendChild(a);\n"
        "  a.click();\n"
        "  a.remove();\n"
        "  setTimeout(function () { URL.revokeObjectURL(dlUrl); }, 30000);\n"
        '  console.log("[google-cant-read-google] Auto-downloaded " + fname + " (" + fullMd.length + " chars, " + turnCount + " turn container(s), " + gotoMatches.length + " /goto citation(s)).");\n'
        "  return { filename: fname, chars: fullMd.length, turns: turnCount, gotoCitations: gotoMatches.length };\n"
        "})();"
    )


def build_bookmarklet_uri() -> str:
    raw = get_f12_console_script()
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("//")]
    one_line = " ".join(lines)
    if "/*" in one_line or "*/" in one_line:
        raise ValueError("Block comment token detected in bookmarklet source")
    return "javascript:" + urllib.parse.quote(one_line, safe="();,:=+!~*'()")


def normalize_prompt_key(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().casefold()


def redact_url(raw_url: str) -> str:
    if not raw_url:
        return ""
    try:
        p = urllib.parse.urlsplit(raw_url)
        host = p.hostname or ""
        port = f":{p.port}" if p.port else ""
        auth = "***@" if (p.username or p.password) else ""
        q = "?***" if p.query else ""
        return f"{p.scheme}://{auth}{host}{port}{p.path}{q}"
    except Exception:
        return "<redacted>"


def parse_proxy_config(raw_proxy: str) -> dict | None:
    if not raw_proxy or not raw_proxy.strip():
        return None
    p = urllib.parse.urlsplit(raw_proxy.strip())
    if p.scheme not in ("http", "https", "socks5", "socks5h") or not p.hostname:
        raise ValueError("Proxy URL must start with http://, https://, or socks5://")
    port = f":{p.port}" if p.port else ""
    cfg = {"server": f"{p.scheme}://{p.hostname}{port}"}
    if p.username:
        cfg["username"] = urllib.parse.unquote(p.username)
    if p.password:
        cfg["password"] = urllib.parse.unquote(p.password)
    return cfg


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    val, shift = 0, 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
    return val, pos


def _parse_pb_bytes(buf: bytes) -> dict[int, list[bytes]]:
    pos, out = 0, {}
    while pos < len(buf):
        tag, pos = _read_varint(buf, pos)
        field, wire = tag >> 3, tag & 7
        if wire == 0:
            _, pos = _read_varint(buf, pos)
        elif wire == 2:
            ln, pos = _read_varint(buf, pos)
            out.setdefault(field, []).append(buf[pos : pos + ln])
            pos += ln
        elif wire == 1:
            pos += 8
        elif wire == 5:
            pos += 4
        else:
            break
    return out


def _hop1_location_with_status(target_url: str) -> tuple[int, str]:
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(target_url, headers={"User-Agent": "curl/8.5.0"})
    try:
        resp = opener.open(req, timeout=12)
        return getattr(resp, "status", 200), ""
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location", "") if e.code in (301, 302, 303, 307, 308) else ""
        return e.code, loc
    except Exception:
        return 0, ""


def _hop1_location(sid: str) -> str:
    if not SID_RE.match(sid):
        return ""
    _, loc = _hop1_location_with_status(f"https://www.google.com/share.google?q=aimode/{sid}")
    return loc


def _is_dead_share_location(status_code: int, loc: str) -> bool:
    if status_code in (404, 410):
        return True
    if not loc:
        return False
    try:
        p = urllib.parse.urlsplit(loc)
        host = (p.hostname or "").lower()
        path = (p.path or "").lower().rstrip("/")
        if host.endswith("share.google") and (path == "/error" or path.startswith("/error/")):
            return True
        if path == "/error" and "smstidx=" not in (p.query or ""):
            return True
    except Exception:
        pass
    return False


def _is_hop1_captcha_location(status_code: int, loc: str) -> bool:
    if status_code == 429:
        return True
    if loc and "/sorry/" in loc.lower():
        return True
    return False


_GOTO_CACHE_LOCK = threading.Lock()


def _goto_cache_path() -> str:
    base = os.environ.get("GCRG_DATA_DIR") or os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.cache")
    return os.path.join(base, "google-cant-read-google", "goto_cache_v1.json")


def _load_goto_cache() -> dict[str, str]:
    path = _goto_cache_path()
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}
    except Exception:
        pass
    return {}


def _record_goto_cache_entry(cache_key: str, resolved_url: str) -> None:
    path = _goto_cache_path()
    with _GOTO_CACHE_LOCK:
        try:
            cache = _load_goto_cache()
            cache[cache_key] = resolved_url
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if len(cache) > 4000:
                keys = list(cache.keys())[-3000:]
                cache = {k: cache[k] for k in keys}
            tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cache, f)
            os.replace(tmp, path)
        except Exception:
            pass


def _resolve_single_goto(goto_url: str) -> tuple[str, str]:
    cache_key = hashlib.sha256(goto_url.encode("utf-8")).hexdigest()
    with _GOTO_CACHE_LOCK:
        cached = _load_goto_cache().get(cache_key)
    if cached:
        return goto_url, cached
    try:
        p = urllib.parse.urlsplit(goto_url)
        if p.scheme != "https" or not GOOGLE_HOST_RE.match(p.hostname or "") or p.path not in ("/goto", "/url"):
            return goto_url, goto_url
        opener = urllib.request.build_opener(_NoRedirect)
        req = urllib.request.Request(
            goto_url,
            headers={
                "User-Agent": "curl/8.5.0",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        opener.open(req, timeout=10)
        return goto_url, goto_url
    except urllib.error.HTTPError as e:
        loc = (e.headers.get("Location") or "").strip() if e.code in (301, 302, 303, 307, 308) else ""
        if loc and loc.startswith(("https://", "http://")) and "/sorry/" not in loc:
            _record_goto_cache_entry(cache_key, loc)
            return goto_url, loc
        return goto_url, goto_url
    except Exception:
        return goto_url, goto_url


def unwrap_google_goto_links(markdown_text: str) -> tuple[str, int]:
    matches = sorted(set(GOTO_URL_RE.findall(markdown_text or "")))
    if not matches:
        return markdown_text, 0
    resolved: dict[str, str] = {}

    def _paced_resolve(idx_and_url: tuple[int, str]) -> tuple[str, str]:
        idx, u = idx_and_url
        if idx >= 3:
            time.sleep(0.08 * (idx % 3 + 1))
        return _resolve_single_goto(u)

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(3, len(matches))) as pool:
        for src, dst in pool.map(_paced_resolve, enumerate(matches)):
            if dst and dst != src:
                resolved[src] = dst
    out = markdown_text
    for src in sorted(resolved, key=len, reverse=True):
        out = out.replace(src, resolved[src])
    return out, len(resolved)


def make_slug(text: str, fallback: str = "share_export", max_len: int = 44) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", (text or "").strip()).strip("_")
    return s[:max_len].strip("_") or fallback


def decode_shmd_prompts(shmd: str) -> tuple[str, str]:
    if not shmd:
        return "", ""
    try:
        raw = gzip.decompress(base64.urlsafe_b64decode(shmd + "=" * (-len(shmd) % 4)))
        inner = _parse_pb_bytes(_parse_pb_bytes(raw).get(1, [b""])[0])
        turn_p = inner.get(1, [b""])[0].decode("utf-8", "replace").strip()
        root_p = inner.get(5, [b""])[0].decode("utf-8", "replace").strip() or turn_p
        return turn_p, root_p
    except Exception:
        return "", ""


def _parse_hop2_location_metadata(loc_url: str, fallback_sid: str) -> tuple[int, str, str]:
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(loc_url).query)
    idx_raw = (qs.get("smstidx") or ["-1"])[0]
    idx = int(idx_raw) if idx_raw.lstrip("-").isdigit() else -1
    turn_p = (qs.get("q") or [""])[0].strip()
    root_p = turn_p
    shmd = (qs.get("shmd") or [""])[0]
    if shmd:
        t_dec, r_dec = decode_shmd_prompts(shmd)
        turn_p = t_dec or turn_p
        root_p = r_dec or turn_p or root_p
    return idx, turn_p, (root_p or fallback_sid)


def inspect_target(kind: str, raw_sid: str) -> dict:
    if kind == "aimode_url":
        raw_url = raw_sid.strip()
        p = urllib.parse.urlsplit(raw_url)
        qs = urllib.parse.parse_qs(p.query)
        smstk = re.sub(r"[^A-Za-z0-9_-]", "", (qs.get("smstk") or [""])[0])[:17]
        sid = smstk if (len(smstk) >= 6 and SID_RE.match(smstk)) else ("udm50_" + hashlib.sha256(raw_url.encode("utf-8")).hexdigest()[:12])
        idx, turn_p, root_p = _parse_hop2_location_metadata(raw_url, sid)
        return {
            "kind": "aimode",
            "sid": sid,
            "url": raw_url,
            "original_url": raw_url,
            "smstidx": idx,
            "turn_prompt": turn_p,
            "root_prompt": root_p,
            "dead_error": False,
            "hop1_blocked": False,
        }

    if not SID_RE.match(raw_sid):
        raise ValueError(f"Invalid share ID: {raw_sid!r}")

    if kind == "share_google_short":
        short_url = f"https://share.google/{raw_sid}"
        code, loc = _hop1_location_with_status(short_url)
        if _is_dead_share_location(code, loc):
            return {
                "kind": "aimode",
                "sid": raw_sid,
                "url": short_url,
                "original_url": short_url,
                "smstidx": -1,
                "turn_prompt": "",
                "root_prompt": "",
                "dead_error": True,
                "error_location": loc or f"HTTP {code}",
            }
        if loc:
            m_ai = re.search(r"aimode(?:/|%2F)([A-Za-z0-9_-]{6,80})", loc, flags=re.IGNORECASE)
            if m_ai:
                res = inspect_target("aimode", m_ai.group(1))
                res["original_url"] = short_url
                return res
            if "gemini.google.com" in loc.lower():
                return {
                    "kind": "gemini",
                    "short_host": "share.google",
                    "sid": raw_sid,
                    "url": loc,
                    "original_url": short_url,
                    "smstidx": -1,
                    "turn_prompt": f"gemini:{raw_sid}",
                    "root_prompt": f"gemini:{raw_sid}",
                    "dead_error": False,
                }
            if "udm=50" in loc:
                idx, turn_p, root_p = _parse_hop2_location_metadata(loc, raw_sid)
                return {
                    "kind": "aimode",
                    "sid": raw_sid,
                    "url": short_url,
                    "original_url": short_url,
                    "smstidx": idx,
                    "turn_prompt": turn_p,
                    "root_prompt": root_p,
                    "dead_error": False,
                }
        return inspect_target("aimode", raw_sid)

    if kind in ("gemini", "gemini_short"):
        short_host = kind == "gemini_short"
        orig_url = f"https://g.co/gemini/share/{raw_sid}" if short_host else f"https://gemini.google.com/share/{raw_sid}"
        eff_url = orig_url
        dead = False
        if short_host:
            code, loc = _hop1_location_with_status(orig_url)
            if code in (404, 410) or _is_dead_share_location(code, loc):
                dead = True
            elif loc and re.match(r"^https://gemini\.google\.com/(?:u/\d+/)?share/", loc):
                eff_url = loc
        return {
            "kind": "gemini",
            "short_host": "g.co" if short_host else "gemini.google.com",
            "sid": raw_sid,
            "url": eff_url,
            "original_url": orig_url,
            "smstidx": -1,
            "turn_prompt": f"gemini:{raw_sid}",
            "root_prompt": f"gemini:{raw_sid}",
            "dead_error": dead,
        }

    sid = raw_sid
    code, loc = _hop1_location_with_status(f"https://www.google.com/share.google?q=aimode/{sid}")
    if (not loc or "smstidx=" not in loc) and len(raw_sid) > 17 and not _is_hop1_captcha_location(code, loc):
        code_trim, loc_trim = _hop1_location_with_status(f"https://www.google.com/share.google?q=aimode/{raw_sid[:17]}")
        if loc_trim and ("smstidx=" in loc_trim or "shmd=" in loc_trim):
            sid, code, loc = raw_sid[:17], code_trim, loc_trim
    url = f"https://share.google/aimode/{sid}"
    if _is_dead_share_location(code, loc):
        return {
            "kind": "aimode",
            "sid": sid,
            "url": url,
            "smstidx": -1,
            "turn_prompt": "",
            "root_prompt": "",
            "dead_error": True,
            "error_location": loc or f"HTTP {code}",
        }
    if _is_hop1_captcha_location(code, loc):
        return {
            "kind": "aimode",
            "sid": sid,
            "url": url,
            "smstidx": -1,
            "turn_prompt": "",
            "root_prompt": sid,
            "dead_error": False,
            "hop1_blocked": True,
        }
    if not loc:
        return {"kind": "aimode", "sid": sid, "url": url, "smstidx": -1, "turn_prompt": "", "root_prompt": "", "dead_error": False}
    idx, turn_p, root_p = _parse_hop2_location_metadata(loc, sid)
    return {
        "kind": "aimode",
        "sid": sid,
        "url": url,
        "smstidx": idx,
        "turn_prompt": turn_p,
        "root_prompt": root_p,
        "dead_error": False,
        "hop1_blocked": False,
    }


def parse_links(raw_text: str) -> list[tuple[str, str]]:
    spaced = re.sub(r"(?=https?://)", " ", raw_text or "")
    token_re = re.compile(r"https?://[^\s<>\"')\]}]+")
    aimode_re = re.compile(r"^https?://(?:www\.)?share\.google/aimode/(?P<sid>[A-Za-z0-9_-]{6,80})(?:[/?#]|$)", re.IGNORECASE)
    hop1_re = re.compile(
        r"^https?://(?:www\.)?google\.(?:com|[a-z]{2,3}|co\.[a-z]{2}|com\.[a-z]{2})/share\.google\?(?:[^#]*&)?q=aimode(?:/|%2F)(?P<sid>[A-Za-z0-9_-]{6,80})",
        re.IGNORECASE,
    )
    gemini_re = re.compile(r"^https?://(?:www\.)?gemini\.google\.com/(?:u/\d+/)?share/(?P<sid>[A-Za-z0-9_-]{6,80})(?:[/?#]|$)", re.IGNORECASE)
    gemini_short_re = re.compile(r"^https?://g\.co/gemini/share/(?P<sid>[A-Za-z0-9_-]{6,80})(?:[/?#]|$)", re.IGNORECASE)
    share_short_re = re.compile(r"^https?://(?:www\.)?share\.google/(?P<sid>[A-Za-z0-9_-]{6,80})(?:[/?#]|$)", re.IGNORECASE)

    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []
    for tok_m in token_re.finditer(spaced):
        tok = tok_m.group(0).rstrip(".,;:!?")
        item: tuple[str, str] | None = None
        m = aimode_re.match(tok) or hop1_re.match(tok)
        if m:
            sid = m.group("sid")
            if sid == "PASTE_LINKS_HERE":
                continue
            item = ("aimode", sid)
        elif (m := gemini_short_re.match(tok)) is not None:
            item = ("gemini_short", m.group("sid"))
        elif (m := gemini_re.match(tok)) is not None:
            item = ("gemini", m.group("sid"))
        elif (m := share_short_re.match(tok)) is not None:
            sid = m.group("sid")
            if sid.lower() in ("aimode", "error") or sid == "PASTE_LINKS_HERE":
                continue
            item = ("share_google_short", sid)
        else:
            try:
                p = urllib.parse.urlsplit(tok)
                if p.scheme in ("http", "https") and GOOGLE_HOST_RE.match(p.hostname or "") and p.path == "/search":
                    qs = urllib.parse.parse_qs(p.query)
                    if "50" in (qs.get("udm") or []) and any(k in qs for k in ("smstk", "shmd", "smstidx", "q")):
                        item = ("aimode_url", tok)
            except Exception:
                pass
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def inspect_and_group_links(raw_text: str, force_every_link: bool = False) -> tuple[list[dict], list[list[dict]]]:
    targets = parse_links(raw_text)
    if not targets:
        return [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(targets))) as pool:
        metas = list(pool.map(lambda t: inspect_target(t[0], t[1]), targets))

    groups: list[list[dict]] = []
    group_branch_nums: list[int] = []
    root_branch_counts: dict[str, int] = {}

    for m in metas:
        if m.get("dead_error"):
            groups.append([dict(m)])
            group_branch_nums.append(1)
            continue
        if force_every_link:
            groups.append([dict(m, forced_separate=True)])
            group_branch_nums.append(1)
            continue
        placed = False
        norm_root = normalize_prompt_key(m.get("root_prompt", ""))
        if m["kind"] == "aimode" and m["smstidx"] >= 0 and norm_root:
            for grp in groups:
                if (
                    not grp[0].get("dead_error")
                    and grp[0]["kind"] == "aimode"
                    and grp[0]["smstidx"] >= 0
                    and normalize_prompt_key(grp[0].get("root_prompt", "")) == norm_root
                    and all(x["smstidx"] != m["smstidx"] for x in grp)
                ):
                    grp.append(dict(m))
                    placed = True
                    break
        if not placed:
            b_num = 1
            item_copy = dict(m)
            if norm_root and m["kind"] == "aimode" and m["smstidx"] >= 0:
                b_num = root_branch_counts.get(norm_root, 0) + 1
                root_branch_counts[norm_root] = b_num
                item_copy = dict(item_copy, branch_number=b_num, fork_smstidx=m["smstidx"] if b_num > 1 else None)
            groups.append([item_copy])
            group_branch_nums.append(b_num)

    if not force_every_link:
        root_totals: dict[str, int] = {}
        for grp in groups:
            if len(grp) > 1 and all(x["smstidx"] >= 0 for x in grp):
                grp.sort(key=lambda x: x["smstidx"])
            nr = normalize_prompt_key(grp[0].get("root_prompt", ""))
            if grp[0]["kind"] == "aimode" and not grp[0].get("dead_error") and nr:
                root_totals[nr] = root_totals.get(nr, 0) + 1

        for grp, b_idx in zip(groups, group_branch_nums):
            nr = normalize_prompt_key(grp[0].get("root_prompt", ""))
            total_b = root_totals.get(nr, 1)
            if total_b > 1:
                for item in grp:
                    item["branch_number"] = b_idx
                    item["branch_total"] = total_b

    return metas, groups


def _prompt_matches_markdown(turn_prompt: str, norm_md: str) -> bool:
    probe = re.sub(r"\W+", " ", turn_prompt or "", flags=re.UNICODE).strip().lower()[:42]
    return (not probe) or (probe in norm_md)


async def render_markdown(
    context,
    item: dict,
    headed: bool = False,
    target_turn_idx: int | None = None,
    extra_scroll_rounds: int = 0,
    status_cb=None,
) -> tuple[bool, str, int]:
    if item.get("dead_error"):
        reason = item.get("error_location") or "share.google/error"
        return (
            False,
            f"> **[DEAD / EXPIRED SHARE LINK]** `{item['url']}` redirected to `{reason}` at Hop 1 (link expired, deleted, or invalid).\n",
            0,
        )
    page = await context.new_page()
    try:
        await page.goto(item["url"], wait_until="domcontentloaded", timeout=45000)
        for txt in ("Accept all", "Alles accepteren", "I agree", "Akkoord", "Reject all", "Alles afwijzen"):
            btn = page.locator(
                f"button:has-text('{txt}'), input[type='submit'][value*='{txt}'], [role='button']:has-text('{txt}')"
            ).first
            if await btn.count() > 0 and await btn.is_visible():
                was_consent = "consent.google." in page.url
                await btn.click()
                if was_consent:
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=8000)
                    except Exception:
                        pass
                await page.wait_for_timeout(1000)
                break
        if "share.google/error" in page.url:
            return (
                False,
                f"> **[DEAD / EXPIRED SHARE LINK]** `{item['url']}` resolved to `{page.url}` (expired or revoked share link).\n",
                0,
            )
        if "/sorry/" in page.url or await page.locator("form#captcha-form").count() > 0:
            if headed:
                action_msg = f"Solve Google verification (/sorry/) in the opened browser window for {item['sid']} (waiting up to 120s)..."
                print(f"  [ACTION] {action_msg}")
                if callable(status_cb):
                    status_cb("waiting_human_action", action_msg)
                for _ in range(60):
                    await page.wait_for_timeout(2000)
                    if "/sorry/" not in page.url and await page.locator("form#captcha-form").count() == 0:
                        break
            if "/sorry/" in page.url or await page.locator("form#captcha-form").count() > 0:
                return (
                    False,
                    f"> CAPTCHA (`/sorry/`) hit on `{item['url']}` -- use `--attach-browser` (real Edge/Chrome profile), Option A (`RESIDENTIAL_PROXY_URL` / `PLAYWRIGHT_CDP_URL`), Smart-Paste, or Option D F12 Console / Bookmarklet.\n",
                    0,
                )
        if "accounts.google.com" in page.url or "/ServiceLogin" in page.url:
            return (
                False,
                f"> **[SIGN-IN / ACCESS WALL]** `{item['url']}` redirected to `{redact_url(page.url)}`. Run with `--attach-browser` in a signed-in browser or use Option D in-tab.\n",
                0,
            )
        try:
            await page.wait_for_selector(
                'div[data-subtree="aimc"], share-turn-viewer, .CKgc1d, .Eltaeb, [data-container-id="main-col"], main, #search',
                timeout=20000,
            )
        except Exception:
            pass
        expected_turns = (item.get("smstidx", -1) + 1) if item.get("smstidx", -1) >= 0 else 1
        ready_stable, any_stable, empty_stable, prev_sig = 0, 0, 0, (-1, -1)
        max_rounds = 18 + max(0, extra_scroll_rounds)
        for _ in range(max_rounds):
            await page.wait_for_timeout(650)
            m = await page.evaluate(SCROLL_AND_MEASURE_JS)
            sig = (int(m.get("turns", 0)), int(m.get("len", 0)))
            if sig == prev_sig:
                if sig[1] > 120:
                    any_stable += 1
                    empty_stable = 0
                    if sig[0] >= expected_turns:
                        ready_stable += 1
                else:
                    empty_stable += 1
            else:
                any_stable = 0
                ready_stable = 0
                empty_stable = 0
            prev_sig = sig
            if ready_stable >= 2 or any_stable >= 4 or empty_stable >= 5:
                break
        await page.wait_for_timeout(300)
        arg_idx = target_turn_idx if (target_turn_idx is not None and target_turn_idx >= 0) else -1
        dom_res = await page.evaluate(DOM_TO_MD_JS, arg_idx)
        if isinstance(dom_res, dict):
            md_str = str(dom_res.get("markdown") or "").strip()
            t_cnt = int(dom_res.get("turnCount") or 0)
        else:
            md_str = str(dom_res or "").strip()
            t_cnt = 0

        low_md = md_str.lower()
        soft_blocked = t_cnt == 0 and (
            len(md_str) < 40
            or any(
                phrase in low_md
                for phrase in (
                    "ai mode isn't available",
                    "ai mode is not available",
                    "ai-modus is niet beschikbaar",
                    "unusual traffic from your computer network",
                    "ongebruikelijk verkeer van je computernetwerk",
                )
            )
        )
        if not md_str or soft_blocked:
            return (
                False,
                f"> **[EMPTY OR BLOCKED SHARE PAGE]** `{item['url']}` returned no AI Mode / Gemini turn content (`turnCount={t_cnt}`, `{len(md_str)}` chars). Google may have served a soft block, consent wall, or regional unavailability notice.\n",
                0,
            )
        return True, md_str, t_cnt
    finally:
        await page.close()


def format_thread_markdown(
    idx: int,
    grp: list[dict],
    head_md: str,
    backfills: list[str] | None = None,
    unverified_turns: list[int] | None = None,
) -> str:
    head = grp[-1]
    if head.get("dead_error"):
        return (
            f"## Thread {idx} [DEAD / EXPIRED LINK]: {head['sid']}\n"
            f"- **Link:** {head.get('original_url') or head['url']}\n"
            f"- **Status:** Expired or invalid (`{head.get('error_location') or 'share.google/error'}`)\n\n"
            f"{(head_md or '').strip()}\n"
        )
    present = {x["smstidx"] for x in grp if x["smstidx"] >= 0}
    missing = [i for i in range(head["smstidx"] + 1) if i not in present] if (head["smstidx"] > 0 and not head.get("forced_separate")) else []
    branch_total = int(head.get("branch_total") or 1)
    branch_num = int(head.get("branch_number") or 1)
    branch_badge = f" [Branch {branch_num}/{branch_total}]" if branch_total > 1 else ""
    fork_note = (
        f"- **Fork / Branch detected:** Branch `{branch_num}` of `{branch_total}` sharing the same root prompt.\n"
        if branch_total > 1
        else ""
    )
    gap_warn = (
        f"- **Note (`smstidx` gap in pasted links):** No separate link was pasted for 0-based turn(s) `{missing}` (`0..{head['smstidx']}` = {head['smstidx'] + 1} turns). Cumulative head extraction covers intermediate turns present on the head page.\n"
        if missing
        else ""
    )
    unver_warn = (
        f"- **Warning (unverified turn prompt(s) in DOM):** Turn index(es) `{unverified_turns}` could not be text-matched after deep scroll + backfill; inspect lazy turns manually.\n"
        if unverified_turns
        else ""
    )
    hdr = (
        f"## Thread {idx}{branch_badge}: {(head['root_prompt'] or head['sid'])[:140]}\n"
        f"- **Head link (`smstidx={head['smstidx']}`):** {head.get('original_url') or head['url']}\n"
        f"- **Pasted links ({len(grp)}):** "
        + ", ".join(f"`{x['sid']}` (idx={x['smstidx']})" for x in grp)
        + "\n"
        + fork_note
        + gap_warn
        + unver_warn
        + "\n"
    )
    bf = ("\n---\n".join(backfills) + "\n---\n") if backfills else ""
    return hdr + bf + (head_md or "").strip() + "\n"


def should_write_detailed_step_summary(mode: str | None = None, repo_is_private_env: str | None = None) -> tuple[bool, bool]:
    """Returns (write_any_summary, include_private_thread_titles)."""
    eff_mode = (mode or os.environ.get("WRITE_STEP_SUMMARY") or "auto").strip().lower()
    if eff_mode in ("false", "0", "no", "off"):
        return False, False
    is_priv = (repo_is_private_env if repo_is_private_env is not None else os.environ.get("REPO_IS_PRIVATE", "")).strip().lower() == "true"
    if eff_mode in ("true", "1", "yes", "always"):
        return True, True
    # "auto": write summary, but ONLY include private prompts/URLs when repository is strictly private
    return True, is_priv


def write_export_bundle(
    out_dir: str,
    metas: list[dict],
    groups: list[list[dict]],
    thread_markdowns: list[str],
    unwrap_goto: bool = True,
    step_summary_mode: str = "auto",
    captcha_threads: list[int] | None = None,
) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
    live_groups = [g for g in groups if not g[-1].get("dead_error")]
    lead_source = live_groups[0][0] if live_groups else groups[0][0]
    lead_slug = make_slug(lead_source.get("root_prompt") or lead_source.get("sid") or "share_export")
    dead_count = sum(1 for m in metas if m.get("dead_error"))
    captcha_count = len(captcha_threads or [])
    cap_suffix = f" | CAPTCHA-blocked threads: {captcha_count}" if captcha_count > 0 else ""
    sections = [
        f"# Google Share Batch Export ({ts} UTC)\n\n"
        f"Links pasted: {len(metas)} | Distinct threads/branches: {len(groups)} | Dead/expired links: {dead_count}{cap_suffix}\n"
    ]
    written_md_paths: list[str] = []
    total_unwrapped = 0
    for idx, (grp, raw_full_md) in enumerate(zip(groups, thread_markdowns), 1):
        full_md = raw_full_md
        if unwrap_goto:
            full_md, n_unw = unwrap_google_goto_links(full_md)
            total_unwrapped += n_unw
        head = grp[-1]
        slug = make_slug(head.get("root_prompt") or head["sid"], f"thread_{idx:02d}")
        per_path = os.path.join(out_dir, f"thread_{idx:02d}_{slug}_{ts}.md")
        with open(per_path, "w", encoding="utf-8") as f:
            f.write(full_md)
        written_md_paths.append(per_path)
        sections.append(full_md)
    combined_name = f"{lead_slug}_{ts}.md" if len(groups) == 1 else f"{lead_slug}_plus_{len(groups) - 1}_more_{ts}.md"
    combined_path = os.path.join(out_dir, combined_name)
    with open(combined_path, "w", encoding="utf-8") as f:
        f.write("\n\n================================================================================\n\n".join(sections))
    zip_base = combined_name[:-3]
    zip_path = os.path.join(out_dir, f"{zip_base}.zip")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(combined_path, arcname=os.path.basename(combined_path))
        if len(written_md_paths) > 1:
            for p in written_md_paths:
                zf.write(p, arcname=os.path.basename(p))
    do_write_sum, include_private_details = should_write_detailed_step_summary(step_summary_mode)
    public_safe_artifact = zip_base if include_private_details else f"share_export_{ts}"
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"artifact_name={public_safe_artifact}\n")
            f.write(f"combined_md={combined_path}\n")
            f.write(f"zip_path={zip_path}\n")
    gh_sum = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh_sum and do_write_sum:
        with open(gh_sum, "a", encoding="utf-8") as f:
            f.write(f"### Google Share Export (`{public_safe_artifact}`)\n")
            sum_cap = f" | **CAPTCHA-blocked:** {captcha_count}" if captcha_count > 0 else ""
            f.write(f"- **Links pasted:** {len(metas)} | **Threads/branches:** {len(groups)} | **Dead links:** {dead_count}{sum_cap} | **Unwrapped `/goto` citations:** {total_unwrapped}\n")
            if captcha_count > 0:
                f.write(
                    f"- **Warning:** Google `/sorry/` CAPTCHA blocked {captcha_count} thread(s) on this runner IP. "
                    "Configure `RESIDENTIAL_PROXY_URL` / `PLAYWRIGHT_CDP_URL`, use `runner_mode: self-hosted`, or extract locally (`--attach-browser`) / via `bookmarklet.js`.\n"
                )
            if include_private_details:
                for i, grp in enumerate(groups, 1):
                    h = grp[-1]
                    f.write(f"  - Thread {i}: `smstidx={h['smstidx']}` — {(h.get('root_prompt') or h['sid'])[:80]}\n")
            else:
                f.write("- _Thread prompts & share URLs omitted from public Step Summary (`WRITE_STEP_SUMMARY=auto` public-fork privacy guard). Download the ZIP artifact above._\n")
    return {
        "combined_path": combined_path,
        "combined_name": combined_name,
        "zip_path": zip_path,
        "zip_name": os.path.basename(zip_path),
        "artifact_name": zip_base,
        "thread_paths": written_md_paths,
        "unwrapped_goto_count": total_unwrapped,
        "dead_count": dead_count,
    }


def _default_profile_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.cache")
    return os.path.join(base, "google-cant-read-google", "pw-profile")


def _default_cdp_profile_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.cache")
    return os.path.join(base, "google-cant-read-google", "cdp-browser-profile")


def _find_installed_desktop_browser() -> str:
    candidates: list[str] = []
    if os.name == "nt":
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        pfx86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        lad = os.environ.get("LOCALAPPDATA", "")
        for exe in (
            shutil.which("msedge") or "",
            os.path.join(pfx86, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(lad, "Microsoft", "Edge", "Application", "msedge.exe") if lad else "",
            shutil.which("chrome") or "",
            os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(pfx86, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(lad, "Google", "Chrome", "Application", "chrome.exe") if lad else "",
        ):
            if exe:
                candidates.append(exe)
    elif sys.platform == "darwin":
        candidates.extend([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ])
    else:
        for cmd in ("google-chrome", "google-chrome-stable", "microsoft-edge", "microsoft-edge-stable", "chromium", "chromium-browser"):
            w = shutil.which(cmd)
            if w:
                candidates.append(w)

    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


def _probe_cdp_endpoint(port: int) -> bool:
    try:
        raw = urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/json/version", timeout=1.2).read()
        data = json.loads(raw.decode("utf-8", "replace"))
        return isinstance(data, dict) and bool(data.get("webSocketDebuggerUrl") or data.get("Browser"))
    except Exception:
        return False


def ensure_local_cdp_browser(port: int = 9222, user_data_dir: str = "") -> str:
    """Attach to an already-running local CDP browser on 127.0.0.1:<port>, or launch installed Edge/Chrome with a dedicated non-default profile."""
    eff_port = int(port or 9222)
    endpoint = f"http://127.0.0.1:{eff_port}"
    if _probe_cdp_endpoint(eff_port):
        return endpoint
    exe = _find_installed_desktop_browser()
    if not exe:
        raise RuntimeError(
            f"No active browser found on {endpoint} and no installed Microsoft Edge or Google Chrome binary was found. "
            f"Start Edge/Chrome manually with --remote-debugging-port={eff_port} --user-data-dir=<custom_dir> or use --headed / Option D."
        )
    prof = user_data_dir or _default_cdp_profile_dir()
    os.makedirs(prof, exist_ok=True)
    popen_kw: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        popen_kw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kw["start_new_session"] = True
    subprocess.Popen(
        [
            exe,
            "--remote-debugging-address=127.0.0.1",
            f"--remote-debugging-port={eff_port}",
            f"--user-data-dir={prof}",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
        ],
        **popen_kw,
    )
    for _ in range(50):
        time.sleep(0.25)
        if _probe_cdp_endpoint(eff_port):
            return endpoint
    raise RuntimeError(
        f"Launched {os.path.basename(exe)} with --user-data-dir={prof}, but {endpoint}/json/version did not become ready within 12.5s."
    )


def extract_html_from_mhtml_or_html(raw_bytes: bytes, filename: str = "") -> tuple[str, str]:
    """Extract (html_text, source_url) from a saved .mhtml/.mht archive or plain .html file using stdlib only."""
    if not raw_bytes:
        return "", ""
    head_sample = raw_bytes[:4096].decode("latin-1", "replace")
    is_mhtml = (
        filename.lower().endswith((".mhtml", ".mht"))
        or "MIME-Version:" in head_sample
        or "Multipart/Related" in head_sample
        or "Snapshot-Content-Location:" in head_sample
    )
    if is_mhtml:
        msg = email.message_from_bytes(raw_bytes)
        src_url = (msg.get("Snapshot-Content-Location") or msg.get("Content-Location") or "").strip()
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                if not src_url:
                    src_url = (part.get("Content-Location") or "").strip()
                payload = part.get_payload(decode=True)
                if payload is None:
                    raw_p = part.get_payload()
                    payload = raw_p.encode("utf-8", "replace") if isinstance(raw_p, str) else b""
                charset = part.get_content_charset() or "utf-8"
                try:
                    html_txt = payload.decode(charset, "replace")
                except LookupError:
                    html_txt = payload.decode("utf-8", "replace")
                return html_txt, src_url

    html_txt = raw_bytes.decode("utf-8", "replace")
    src_url = ""
    m_sf = re.search(r"saved from url=\(\d+\)(https?://[^\s>\"'-]+)", html_txt[:4096], flags=re.IGNORECASE)
    if m_sf:
        src_url = m_sf.group(1).strip()
    return html_txt, src_url


async def convert_single_saved_html_to_markdown(html_text: str, unwrap_goto: bool = False) -> tuple[str, int]:
    """Render saved HTML in an offline local Playwright page via DOM_TO_MD_JS (0 external network calls during DOM parse)."""
    if not (html_text or "").strip():
        return "", 0
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is required to render saved HTML/MHTML via DOM_TO_MD_JS.") from exc

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            ctx = await browser.new_context(viewport={"width": 1440, "height": 900}, java_script_enabled=False)
            page = await ctx.new_page()
            await page.route("**/*", lambda route: route.abort())
            await page.set_content(html_text, wait_until="domcontentloaded")
            dom_res = await page.evaluate(DOM_TO_MD_JS, -1)
        finally:
            await browser.close()

    md = str(dom_res.get("markdown") or "").strip() if isinstance(dom_res, dict) else str(dom_res or "").strip()
    turns = int(dom_res.get("turnCount") or 0) if isinstance(dom_res, dict) else 0
    if unwrap_goto and md:
        md, _ = unwrap_google_goto_links(md)
    return md, turns


async def convert_saved_files_to_dir(
    file_paths: list[str],
    out_dir: str,
    unwrap_goto: bool = True,
    step_summary_mode: str = "auto",
) -> dict | None:
    if not file_paths:
        return None
    metas: list[dict] = []
    groups: list[list[dict]] = []
    thread_mds: list[str] = []
    for idx, fpath in enumerate(file_paths, 1):
        with open(fpath, "rb") as f:
            raw_bytes = f.read()
        html_txt, src_url = extract_html_from_mhtml_or_html(raw_bytes, filename=fpath)
        md, _ = await convert_single_saved_html_to_markdown(html_txt, unwrap_goto=False)
        base_slug = make_slug(os.path.splitext(os.path.basename(fpath))[0], f"saved_file_{idx:02d}", max_len=36)
        eff_url = src_url if src_url.startswith(("http://", "https://")) else f"file://{os.path.basename(fpath)}"
        meta = {
            "kind": "gemini" if "gemini.google.com" in eff_url else "aimode",
            "sid": base_slug,
            "url": eff_url,
            "original_url": eff_url,
            "smstidx": -1,
            "turn_prompt": base_slug,
            "root_prompt": base_slug,
            "dead_error": False,
        }
        metas.append(meta)
        grp = [meta]
        groups.append(grp)
        thread_mds.append(format_thread_markdown(idx, grp, md or "> *(No visible content found in saved file)*"))
    res = write_export_bundle(out_dir, metas, groups, thread_mds, unwrap_goto=unwrap_goto, step_summary_mode=step_summary_mode)
    res["captcha_threads"] = []
    res["live_threads"] = len(groups)
    res["clean_count"] = len(groups)
    res["total_threads"] = len(groups)
    res["all_captcha_blocked"] = False
    res["groups"] = groups
    res["metas"] = metas
    return res


def _render_accepts_status_cb(fn) -> bool:
    try:
        sig_target = fn.side_effect if callable(getattr(fn, "side_effect", None)) else fn
        sig = inspect.signature(sig_target)
        return "status_cb" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
    except Exception:
        return False


async def run_batch_to_dir(
    raw_text: str,
    out_dir: str,
    force_every_link: bool = False,
    headed: bool = False,
    user_data_dir: str = "",
    proxy_url: str = "",
    cdp_url: str = "",
    unwrap_goto: bool = True,
    step_summary_mode: str = "auto",
    attach_browser: bool = False,
    cdp_port: int = 9222,
    status_cb=None,
) -> dict | None:
    def _emit(phase: str, message: str) -> None:
        if callable(status_cb):
            try:
                status_cb(phase, message)
            except Exception:
                pass

    print("[1/3] Hop-1 inspection of pasted link(s) (0 CAPTCHA risk)...")
    _emit("hop1", "Running Hop-1 shmd link inspection and thread grouping...")
    metas, groups = inspect_and_group_links(raw_text, force_every_link=force_every_link)
    if not metas:
        print("No share.google/aimode or gemini.google.com/share links found.", file=sys.stderr)
        return None
    hop1_blocked_count = sum(1 for m in metas if m.get("hop1_blocked"))
    if hop1_blocked_count:
        print(
            f"  [WARN] {hop1_blocked_count}/{len(metas)} link(s) hit HTTP 429 or /sorry/ on Hop 1; thread collapsing may be partial.",
            file=sys.stderr,
        )
    for m in metas:
        status_tag = " [DEAD: share.google/error]" if m.get("dead_error") else (" [HOP1-RATE-LIMITED]" if m.get("hop1_blocked") else "")
        print(f"  - {m['kind']}:{m['sid']}{status_tag} | smstidx={m['smstidx']} | prompt={m['turn_prompt'][:70]!r}")
    print(f"[2/3] Detected {len(groups)} distinct thread(s) / branch(es).")
    _emit("grouped", f"Collapsed {len(metas)} link(s) into {len(groups)} distinct thread(s) / branch(es).")

    eff_cdp = (cdp_url or os.environ.get("PLAYWRIGHT_CDP_URL") or "").strip()
    if attach_browser and not eff_cdp:
        _emit("launching_browser", f"Attaching to local desktop Edge/Chrome on 127.0.0.1:{cdp_port}...")
        eff_cdp = ensure_local_cdp_browser(port=cdp_port, user_data_dir=user_data_dir)
        print(f"[Attach Browser] Attached to local desktop browser over CDP ({eff_cdp})")

    eff_proxy_raw = (proxy_url or os.environ.get("RESIDENTIAL_PROXY_URL") or "").strip()
    proxy_cfg = parse_proxy_config(eff_proxy_raw) if eff_proxy_raw else None
    is_interactive_window = bool(headed or attach_browser)
    pass_status_cb = status_cb if (status_cb is not None and _render_accepts_status_cb(render_markdown)) else None

    thread_mds: list[str] = []
    clean_thread_markdowns: list[str] = []
    captcha_threads: list[int] = []

    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run: pip install playwright && playwright install chromium "
            "(or use $0.00 Browser Smart-Paste / Option D F12 Console Paste)."
        ) from exc

    async with async_playwright() as p:
        direct_browser = None
        direct_ctx = None
        aimode_remote_browser = None
        aimode_ctx = None
        aimode_ctx_is_shared_cdp = False
        try:
            if headed and not attach_browser:
                prof = user_data_dir or _default_profile_dir()
                os.makedirs(prof, exist_ok=True)
                launch_kw = dict(
                    user_data_dir=prof,
                    headless=False,
                    viewport={"width": 1440, "height": 900},
                    args=["--disable-blink-features=AutomationControlled"],
                )
                if proxy_cfg:
                    launch_kw["proxy"] = proxy_cfg
                channels = [("msedge", "Microsoft Edge"), ("chrome", "Chrome")] if os.name == "nt" else [("chrome", "Chrome"), ("msedge", "Microsoft Edge")]
                for ch_id, ch_label in channels:
                    try:
                        direct_ctx = await p.chromium.launch_persistent_context(channel=ch_id, **launch_kw)
                        print(f"[Browser] Using installed {ch_label} (headed persistent profile)")
                        break
                    except Exception:
                        continue
                if direct_ctx is None:
                    direct_ctx = await p.chromium.launch_persistent_context(**launch_kw)
                    print("[Browser] Using Playwright Chromium (headed persistent profile)")
                aimode_ctx = direct_ctx
            elif attach_browser and eff_cdp:
                aimode_remote_browser = await p.chromium.connect_over_cdp(eff_cdp)
                existing_ctxs = getattr(aimode_remote_browser, "contexts", None) or []
                if existing_ctxs:
                    aimode_ctx = existing_ctxs[0]
                    aimode_ctx_is_shared_cdp = True
                else:
                    aimode_ctx = await aimode_remote_browser.new_context(viewport={"width": 1440, "height": 900})
                direct_ctx = aimode_ctx
            else:
                direct_browser = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
                direct_ctx = await direct_browser.new_context(viewport={"width": 1440, "height": 900})
                if eff_cdp:
                    print(f"[Option A] Connecting remote browser for share.google/aimode via CDP ({redact_url(eff_cdp)})")
                    if eff_cdp.startswith(("ws://", "wss://")) and "playwright" in eff_cdp.lower():
                        aimode_remote_browser = await p.chromium.connect(eff_cdp)
                    else:
                        aimode_remote_browser = await p.chromium.connect_over_cdp(eff_cdp)
                    existing_ctxs = getattr(aimode_remote_browser, "contexts", None) or []
                    if existing_ctxs:
                        aimode_ctx = existing_ctxs[0]
                        aimode_ctx_is_shared_cdp = True
                    else:
                        aimode_ctx = await aimode_remote_browser.new_context(viewport={"width": 1440, "height": 900})
                elif proxy_cfg:
                    print(f"[Option A] Routing share.google/aimode Hop-2 loads via residential proxy ({redact_url(eff_proxy_raw)})")
                    aimode_ctx = await direct_browser.new_context(
                        viewport={"width": 1440, "height": 900},
                        proxy=proxy_cfg,
                    )
                else:
                    print("[Option B / Direct] Rendering via direct residential/host IP")
                    aimode_ctx = direct_ctx

            def _call_render(ctx, item_dict, **extra_kw):
                if pass_status_cb is not None:
                    extra_kw["status_cb"] = pass_status_cb
                return render_markdown(ctx, item_dict, headed=is_interactive_window, **extra_kw)

            for idx, grp in enumerate(groups, 1):
                head = grp[-1]
                if head.get("dead_error"):
                    _, dead_md, _ = await _call_render(direct_ctx, head)
                    thread_mds.append(format_thread_markdown(idx, grp, dead_md))
                    clean_thread_markdowns.append(dead_md)
                    continue

                ctx = aimode_ctx if head["kind"] == "aimode" else direct_ctx
                msg = f"Rendering thread {idx}/{len(groups)}: {head['sid']} (smstidx={head['smstidx']}, covers {len(grp)} link(s))..."
                print(f"[3/3] {msg}")
                _emit("rendering", msg)
                ok, head_md, turn_cnt = await _call_render(ctx, head)
                expected_turns = (head["smstidx"] + 1) if head["smstidx"] >= 0 else 1

                # FIX-03: Verify final turn grp[-1] prompt & expected turn count on aimode; retry with extra scroll rounds if truncated
                norm_md = re.sub(r"\W+", " ", head_md, flags=re.UNICODE).lower()
                if ok and head["kind"] == "aimode" and (
                    not _prompt_matches_markdown(head.get("turn_prompt", ""), norm_md)
                    or (head["smstidx"] >= 0 and turn_cnt > 0 and turn_cnt < expected_turns)
                ):
                    print(f"  [RETRY] Head turn smstidx={head['smstidx']} incomplete ({turn_cnt}/{expected_turns} turns); running deep-scroll retry...")
                    ok2, head_md2, turn_cnt2 = await _call_render(ctx, head, extra_scroll_rounds=12)
                    if ok2 and len(head_md2) >= len(head_md):
                        ok, head_md, turn_cnt = ok2, head_md2, turn_cnt2
                        norm_md = re.sub(r"\W+", " ", head_md, flags=re.UNICODE).lower()

                if ok:
                    print(f"  [OK] Extracted {len(head_md):,} chars ({turn_cnt} turn container(s)) from {head['sid']} (smstidx={head['smstidx']})")
                else:
                    captcha_threads.append(idx)
                    print(f"  [WARN] CAPTCHA (/sorry/) or block on {head['sid']}")

                backfills: list[str] = []
                unverified: list[int] = []
                if ok and head["kind"] == "aimode":
                    for earlier in grp[:-1]:
                        if not _prompt_matches_markdown(earlier.get("turn_prompt", ""), norm_md):
                            print(f"  -> Backfilling single turn smstidx={earlier['smstidx']} ({earlier['sid']})...")
                            ok_sub, sub_md, _ = await _call_render(
                                ctx,
                                earlier,
                                target_turn_idx=earlier["smstidx"] if earlier["smstidx"] >= 0 else None,
                            )
                            if ok_sub and sub_md.strip():
                                backfills.append(
                                    f"### Backfilled Turn `smstidx={earlier['smstidx']}` (`{earlier['url']}`)\n"
                                    f"**Prompt:** {earlier['turn_prompt']}\n\n{sub_md}\n"
                                )
                            else:
                                unverified.append(earlier["smstidx"])
                    if not _prompt_matches_markdown(head.get("turn_prompt", ""), norm_md):
                        unverified.append(head["smstidx"])

                bf_joined = ("\n---\n".join(backfills) + "\n---\n") if backfills else ""
                clean_thread_markdowns.append((bf_joined + head_md).strip() if ok else "")
                thread_mds.append(format_thread_markdown(idx, grp, head_md, backfills, unverified_turns=unverified or None))

                if idx < len(groups) and not groups[idx][-1].get("dead_error"):
                    await asyncio.sleep(1.1)
        finally:
            close_aimode_ctx = aimode_ctx if (aimode_ctx is not direct_ctx and not aimode_ctx_is_shared_cdp) else None
            close_direct_ctx = direct_ctx if not (aimode_ctx_is_shared_cdp and direct_ctx is aimode_ctx) else None
            for obj in (close_aimode_ctx, close_direct_ctx, aimode_remote_browser, direct_browser):
                if obj is not None:
                    try:
                        await obj.close()
                    except Exception:
                        pass

    _emit("unwrapping", "Writing export bundle and unwrapping /goto citation redirects...")
    res = write_export_bundle(
        out_dir,
        metas,
        groups,
        thread_mds,
        unwrap_goto=unwrap_goto,
        step_summary_mode=step_summary_mode,
        captcha_threads=captcha_threads,
    )
    live_threads = sum(1 for g in groups if not g[-1].get("dead_error"))
    clean_count = max(0, live_threads - len(captcha_threads))
    all_captcha_blocked = live_threads > 0 and len(captcha_threads) == live_threads
    res["captcha_threads"] = captcha_threads
    res["live_threads"] = live_threads
    res["clean_count"] = clean_count
    res["total_threads"] = len(groups)
    res["all_captcha_blocked"] = all_captcha_blocked
    res["groups"] = groups
    res["metas"] = metas
    res["clean_thread_markdowns"] = clean_thread_markdowns
    res["hop1_blocked_count"] = hop1_blocked_count
    print(
        f"DONE ({res['clean_count']}/{live_threads} live threads clean, {len(captcha_threads)} CAPTCHA, "
        f"{res['dead_count']} dead, {res['unwrapped_goto_count']} /goto citations unwrapped) -> {res['combined_path']} | ZIP -> {res['zip_path']}"
    )
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="Batch-extract Google AI Mode & Gemini share links to Markdown + ZIP.")
    ap.add_argument("--input-file", default="", help="Path to text file with links (else reads SHARE_LINKS_RAW env or stdin).")
    ap.add_argument("--from-file", action="append", default=[], help="Convert saved .mhtml/.html file(s) offline to Markdown + ZIP (repeatable).")
    ap.add_argument("--out-dir", default="exports", help="Output folder for Markdown and ZIP files.")
    ap.add_argument("--force-every-link", action="store_true", help="Render every link without smstidx thread grouping.")
    ap.add_argument("--attach-browser", action="store_true", help="Attach to real installed Microsoft Edge / Google Chrome over local CDP (persistent cookies, recommended on desktop).")
    ap.add_argument("--cdp-port", type=int, default=9222, help="Local CDP port for --attach-browser (default 9222).")
    ap.add_argument("--headed", action="store_true", help="Use visible Edge/Chrome/Chromium via Playwright persistent profile.")
    ap.add_argument("--user-data-dir", default="", help="Custom browser profile directory for --attach-browser or --headed.")
    ap.add_argument("--proxy", default="", help="Option A residential/ISP proxy URL for share.google/aimode (else RESIDENTIAL_PROXY_URL).")
    ap.add_argument("--cdp-url", default="", help="Option A remote Scraping Browser CDP/WS endpoint (else PLAYWRIGHT_CDP_URL).")
    ap.add_argument("--no-unwrap-goto", action="store_true", help="Skip unwrapping google.*/goto?url=CAES... redirect links.")
    ap.add_argument("--step-summary", default=os.environ.get("WRITE_STEP_SUMMARY", "auto"), choices=["auto", "true", "false"], help="GitHub Step Summary privacy mode.")
    ap.add_argument("--allow-captcha-stub", action="store_true", help="Exit 0 even if every live thread was blocked by Google /sorry/ CAPTCHA.")
    ap.add_argument("--print-f12-script", action="store_true", help="Print the Option D F12 DevTools Console JavaScript extractor and exit.")
    ap.add_argument("--print-bookmarklet", action="store_true", help="Print the Option D javascript:... bookmarklet URI and exit.")
    args = ap.parse_args()
    if args.print_f12_script:
        print(get_f12_console_script())
        return 0
    if args.print_bookmarklet:
        print(build_bookmarklet_uri())
        return 0
    if args.from_file:
        res_files = asyncio.run(
            convert_saved_files_to_dir(
                args.from_file,
                args.out_dir,
                unwrap_goto=not args.no_unwrap_goto,
                step_summary_mode=args.step_summary,
            )
        )
        return 0 if res_files else 1
    if args.input_file:
        with open(args.input_file, "r", encoding="utf-8") as f:
            raw = f.read()
    elif os.environ.get("SHARE_LINKS_RAW"):
        raw = os.environ["SHARE_LINKS_RAW"]
    else:
        raw = sys.stdin.read()
    res = asyncio.run(
        run_batch_to_dir(
            raw,
            args.out_dir,
            force_every_link=args.force_every_link,
            headed=args.headed,
            user_data_dir=args.user_data_dir,
            proxy_url=args.proxy,
            cdp_url=args.cdp_url,
            unwrap_goto=not args.no_unwrap_goto,
            step_summary_mode=args.step_summary,
            attach_browser=args.attach_browser,
            cdp_port=args.cdp_port,
        )
    )
    if not res:
        return 1
    if res.get("all_captcha_blocked") and not args.allow_captcha_stub:
        print(
            "[ERROR] All live thread(s) were blocked by Google /sorry/ CAPTCHA or soft-block on Hop 2 — only stub error Markdown was written.\n"
            "Use one of these paths instead:\n"
            "  - Local Real Browser (recommended on Windows/macOS/Linux): add --attach-browser (uses real installed Edge/Chrome over local CDP with persistent cookies).\n"
            "  - Option D ($0.00, zero Python): run bookmarklet.js on an open share tab OR on https://www.google.com for the Same-Origin Batch Modal.\n"
            "  - Option C ($0.00 Smart-Paste / .mhtml load): use web_app.py or offline aimode_cloud_extractor_widget.html.\n"
            "  - Option A (cloud IP): set RESIDENTIAL_PROXY_URL or PLAYWRIGHT_CDP_URL.\n"
            "(Pass --allow-captcha-stub to exit 0 anyway.)",
            file=sys.stderr,
        )
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
