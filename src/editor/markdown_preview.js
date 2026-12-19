/*
 * Markdown preview for sketch notes (README.md and other .md files the user keeps beside a sketch).
 * A toggle beside the source tabs switches an open .md file between its source and a rendered view
 * styled like GitHub's. Everything is escaped before it is formatted, so a note can never run script
 * or load the editor somewhere else; links open in the default browser. Written for MCU Flasher.
 */
(() => {
  'use strict';

  const escapeHtml = text => String(text).replace(/[&<>"']/g, ch => (
    {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]));
  const safeUrl = url => {
    const value = String(url || '').trim();
    return /^(https?:|mailto:|#)/i.test(value) ? value : '';
  };

  // Inline formatting, applied to text that is already HTML-escaped.
  function inline(source) {
    const stash = [];
    const keep = html => `\u0000${stash.push(html) - 1}\u0000`;
    let text = escapeHtml(source);
    text = text.replace(/`([^`]+)`/g, (_, code) => keep(`<code>${code}</code>`));
    text = text.replace(/!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;[^&]*&quot;)?\)/g, (_, alt, url) => {
      const href = safeUrl(url.replace(/&amp;/g, '&'));
      return keep(/^https?:/i.test(href) ? `<img src="${escapeHtml(href)}" alt="${alt}">` : `<span class="md-alt">${alt}</span>`);
    });
    text = text.replace(/\[([^\]]+)\]\(([^)\s]+)(?:\s+&quot;[^&]*&quot;)?\)/g, (_, label, url) => {
      const href = safeUrl(url.replace(/&amp;/g, '&'));
      return href ? keep(`<a href="#" data-href="${escapeHtml(href)}" title="${escapeHtml(href)}">${label}</a>`) : label;
    });
    text = text.replace(/&lt;(https?:\/\/[^\s&]+)&gt;|(https?:\/\/[^\s<]+[^\s<.,;:!?)])/g, (_, angled, bare) => {
      const href = (angled || bare).replace(/&amp;/g, '&');
      return keep(`<a href="#" data-href="${escapeHtml(href)}" title="${escapeHtml(href)}">${angled || bare}</a>`);
    });
    text = text
      .replace(/(\*\*|__)(?=\S)([\s\S]*?\S)\1/g, '<strong>$2</strong>')
      .replace(/(^|[^\w*])\*(?=\S)([^*]*?\S)\*(?!\*)/g, '$1<em>$2</em>')
      .replace(/(^|[^\w_])_(?=\S)([^_]*?\S)_(?!\w)/g, '$1<em>$2</em>')
      .replace(/~~(?=\S)([\s\S]*?\S)~~/g, '<del>$1</del>');
    return text.replace(/\u0000(\d+)\u0000/g, (_, index) => stash[Number(index)]);
  }

  const tableCells = line => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());
  const isTableRule = line => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(line);
  const listItem = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

  // Block structure: headings, fences, quotes, lists (nested by indent), tables, rules and paragraphs.
  function blocks(lines) {
    const out = [];
    let index = 0;
    while (index < lines.length) {
      const line = lines[index];
      if (!line.trim()) { index += 1; continue; }
      const fence = line.match(/^\s*(```|~~~)\s*([\w+-]*)/);
      if (fence) {
        const body = [];
        index += 1;
        while (index < lines.length && !lines[index].trim().startsWith(fence[1])) body.push(lines[index++]);
        index += 1;
        out.push(`<pre><code${fence[2] ? ` class="language-${escapeHtml(fence[2])}"` : ''}>${escapeHtml(body.join('\n'))}</code></pre>`);
        continue;
      }
      const heading = line.match(/^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/);
      if (heading) {
        out.push(`<h${heading[1].length}>${inline(heading[2])}</h${heading[1].length}>`);
        index += 1;
        continue;
      }
      if (/^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) { out.push('<hr>'); index += 1; continue; }
      if (/^\s{0,3}>/.test(line)) {
        const quoted = [];
        while (index < lines.length && /^\s{0,3}>/.test(lines[index])) quoted.push(lines[index++].replace(/^\s{0,3}>\s?/, ''));
        out.push(`<blockquote>${blocks(quoted)}</blockquote>`);
        continue;
      }
      if (line.includes('|') && index + 1 < lines.length && isTableRule(lines[index + 1])) {
        const head = tableCells(line);
        const align = tableCells(lines[index + 1]).map(cell =>
          cell.startsWith(':') && cell.endsWith(':') ? 'center' : cell.endsWith(':') ? 'right' : '');
        const cell = (tag, text, column) => `<${tag}${align[column] ? ` style="text-align:${align[column]}"` : ''}>${inline(text)}</${tag}>`;
        let html = `<table><thead><tr>${head.map((text, column) => cell('th', text, column)).join('')}</tr></thead><tbody>`;
        index += 2;
        while (index < lines.length && lines[index].includes('|') && lines[index].trim()) {
          html += `<tr>${tableCells(lines[index++]).map((text, column) => cell('td', text, column)).join('')}</tr>`;
        }
        out.push(html + '</tbody></table>');
        continue;
      }
      if (listItem.test(line)) {
        out.push(list(lines, index, result => { index = result; }));
        continue;
      }
      const paragraph = [];
      while (index < lines.length && lines[index].trim() && !listItem.test(lines[index])
             && !/^\s{0,3}(#{1,6}\s|>|```|~~~)/.test(lines[index])) {
        paragraph.push(lines[index++].trim());
      }
      out.push(`<p>${paragraph.map(inline).join('<br>')}</p>`);
    }
    return out.join('\n');
  }

  function list(lines, start, done) {
    const first = lines[start].match(listItem);
    const indent = first[1].length;
    const ordered = /\d/.test(first[2]);
    const items = [];
    let index = start;
    while (index < lines.length) {
      const match = lines[index].match(listItem);
      if (!match || match[1].length < indent) break;
      if (match[1].length > indent) {  // A nested list belongs to the previous item.
        items[items.length - 1] += list(lines, index, result => { index = result; });
        continue;
      }
      let text = match[3];
      index += 1;
      while (index < lines.length && lines[index].trim() && !listItem.test(lines[index])
             && /^\s+/.test(lines[index])) text += ' ' + lines[index++].trim();
      const task = text.match(/^\[([ xX])\]\s+(.*)$/);
      items.push(task ? `<input type="checkbox" disabled${task[1] === ' ' ? '' : ' checked'}> ${inline(task[2])}`
                      : inline(text));
      while (index < lines.length && !lines[index].trim() && index + 1 < lines.length
             && listItem.test(lines[index + 1]) && lines[index + 1].match(listItem)[1].length >= indent) index += 1;
    }
    done(index);
    const tag = ordered ? 'ol' : 'ul';
    return `<${tag}>${items.map(item => `<li>${item}</li>`).join('')}</${tag}>`;
  }

  function renderMarkdown(text) {
    return blocks(String(text || '').replace(/\r\n?/g, '\n').split('\n'));
  }

  // The toggle and the rendered view -------------------------------------------------------------
  const previewed = new Set();  // Paths of .md files shown rendered; each file remembers its own choice.
  let toggle = null;
  let pane = null;

  const activePath = () => {
    const file = window.__mcuProjectFileStore?.active?.();
    if (file?.path) return file.path;
    if (file?.name) return file.name;
    return document.querySelector('#tab-bar .tab.active')?._filePath || '';
  };
  const isMarkdown = path => /\.(md|markdown)$/i.test(path || '');

  function ensureElements() {
    if (toggle && pane) return true;
    const row = document.getElementById('editor-tab-row');
    const container = document.getElementById('editor-container');
    if (!row || !container) return false;
    toggle = document.createElement('button');
    toggle.id = 'md-preview-toggle';
    toggle.type = 'button';
    toggle.setAttribute('aria-pressed', 'false');
    toggle.title = 'Switch this Markdown file between its source and a formatted view';
    toggle.textContent = 'Preview';
    const before = document.getElementById('tab-secrets');
    row.insertBefore(toggle, before && before.parentNode === row ? before : null);
    pane = document.createElement('article');
    pane.id = 'md-preview';
    pane.className = 'markdown-body';
    pane.setAttribute('aria-label', 'Formatted Markdown');
    pane.tabIndex = 0;
    container.appendChild(pane);
    toggle.addEventListener('click', () => {
      const path = activePath();
      if (!isMarkdown(path)) return;
      if (previewed.has(path)) previewed.delete(path); else previewed.add(path);
      refresh();
      if (!previewed.has(path)) window.editorInstance?.focus();
    });
    pane.addEventListener('click', event => {
      const link = event.target.closest('a[data-href]');
      if (!link) return;
      event.preventDefault();
      const href = link.dataset.href;
      if (href.startsWith('#')) {
        const target = pane.querySelector(`[id="${CSS.escape(href.slice(1))}"]`);
        target?.scrollIntoView({block: 'start'});
        return;
      }
      window.pywebview?.api?.open_external_link?.(href);
    });
    return true;
  }

  function slug(text) {
    return text.toLowerCase().replace(/<[^>]+>/g, '').replace(/[^\w\- ]+/g, '').trim().replace(/\s+/g, '-');
  }

  function refresh() {
    if (!ensureElements()) return;
    const path = activePath();
    const markdown = isMarkdown(path);
    toggle.hidden = !markdown;
    const showing = markdown && previewed.has(path);
    toggle.setAttribute('aria-pressed', String(showing));
    toggle.textContent = showing ? 'Edit' : 'Preview';
    pane.hidden = !showing;
    document.body.classList.toggle('md-previewing', showing);
    if (showing) {
      pane.innerHTML = renderMarkdown(window.editorInstance?.getValue() || '');
      for (const heading of pane.querySelectorAll('h1, h2, h3, h4, h5, h6')) heading.id = slug(heading.innerHTML);
    }
  }

  function install() {
    const editor = window.editorInstance;
    if (!editor || !ensureElements()) {
      setTimeout(install, 500);
      return;
    }
    editor.onDidChangeModel(() => setTimeout(refresh, 0));
    editor.onDidChangeModelContent(() => { if (!pane.hidden) refresh(); });
    document.getElementById('tab-bar')?.addEventListener('click', () => setTimeout(refresh, 0));
    refresh();
  }

  window.renderMarkdownPreview = renderMarkdown;
  window.refreshMarkdownPreview = refresh;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install, {once: true});
  else install();
})();
