// Minimal, XSS-safe Markdown renderer.
// Builds DOM nodes with createElement/textContent only (never innerHTML), so model output
// can never inject markup or scripts. Supports headings, paragraphs, lists (nested),
// blockquotes, fenced code, tables, horizontal rules, and inline code/bold/italic/links.
(function () {
  'use strict';

  const FENCE = /^\s*(```|~~~)/;
  const HEADING = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
  const HR = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;
  const QUOTE = /^\s{0,3}>\s?/;
  const LIST_ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
  const TABLE_SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
  const INLINE = /(`+)([\s\S]*?[^`]|[^`])\1(?!`)|\*\*([\s\S]+?)\*\*|__([\s\S]+?)__|\*([^*\s](?:[\s\S]*?[^*\s])?)\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g;

  // Models often write arrows as inline LaTeX ($\rightarrow$); show the symbol instead.
  const LATEX_SYMBOLS = { rightarrow: '→', Rightarrow: '⇒', leftarrow: '←', Leftarrow: '⇐', leftrightarrow: '↔', to: '→', times: '×', le: '≤', ge: '≥', neq: '≠', approx: '≈' };
  const LATEX_PATTERN = /\$\\(rightarrow|Rightarrow|leftarrow|Leftarrow|leftrightarrow|to|times|le|ge|neq|approx)\$/g;

  function textNode(text) {
    return document.createTextNode(text.replace(LATEX_PATTERN, (_, name) => LATEX_SYMBOLS[name]));
  }

  function el(tag, className) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    return node;
  }

  function appendInline(parent, text) {
    // A fresh regex per call: nested calls (bold inside link, etc.) must not share lastIndex.
    const pattern = new RegExp(INLINE.source, 'g');
    let last = 0;
    let match;
    while ((match = pattern.exec(text)) !== null) {
      if (match.index > last) parent.append(textNode(text.slice(last, match.index)));
      if (match[1]) {
        const code = el('code');
        code.textContent = match[2].trim() ? match[2].replace(/^ (.*) $/, '$1') : match[2];
        parent.append(code);
      } else if (match[3] !== undefined || match[4] !== undefined) {
        const strong = el('strong');
        appendInline(strong, match[3] !== undefined ? match[3] : match[4]);
        parent.append(strong);
      } else if (match[5] !== undefined) {
        const em = el('em');
        appendInline(em, match[5]);
        parent.append(em);
      } else if (match[6] !== undefined) {
        const link = el('a');
        link.href = match[7];
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        appendInline(link, match[6]);
        parent.append(link);
      }
      last = pattern.lastIndex;
    }
    if (last < text.length) parent.append(textNode(text.slice(last)));
  }

  function appendLines(parent, lines) {
    lines.forEach((line, index) => {
      if (index) parent.append(el('br'));
      appendInline(parent, line.trim());
    });
  }

  function isBlockStart(line, next) {
    return FENCE.test(line) || HEADING.test(line) || HR.test(line) || QUOTE.test(line) ||
      LIST_ITEM.test(line) || (line.includes('|') && next !== undefined && TABLE_SEP.test(next));
  }

  function indentOf(line) {
    return line.match(/^\s*/)[0].replace(/\t/g, '    ').length;
  }

  function splitRow(line) {
    let row = line.trim();
    if (row.startsWith('|')) row = row.slice(1);
    if (row.endsWith('|')) row = row.slice(0, -1);
    return row.split('|').map(cell => cell.trim());
  }

  function renderList(parent, lines) {
    const first = lines[0].match(LIST_ITEM);
    const baseIndent = indentOf(lines[0]);
    const ordered = /\d/.test(first[2]);
    const list = el(ordered ? 'ol' : 'ul');
    if (ordered && parseInt(first[2], 10) !== 1) list.start = parseInt(first[2], 10);
    let item = null;
    let body = [];
    const flush = () => {
      if (!item) return;
      // First line is the item text; deeper-indented lines are nested blocks (e.g. sub-lists).
      const [head, ...rest] = body;
      appendInline(item, head);
      if (rest.some(line => line.trim())) {
        const minIndent = Math.min(...rest.filter(line => line.trim()).map(indentOf));
        renderBlocks(item, rest.map(line => line.slice(Math.min(minIndent, indentOf(line)))));
      }
      list.append(item);
    };
    for (const line of lines) {
      const match = line.match(LIST_ITEM);
      if (match && indentOf(line) <= baseIndent + 1) {
        flush();
        item = el('li');
        body = [match[3]];
      } else {
        body.push(line);
      }
    }
    flush();
    parent.append(list);
  }

  function renderBlocks(parent, lines) {
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i += 1; continue; }

      if (FENCE.test(line)) {
        const fence = line.trim().slice(0, 3);
        const code = [];
        i += 1;
        while (i < lines.length && !lines[i].trim().startsWith(fence)) code.push(lines[i++]);
        i += 1;
        const pre = el('pre');
        const codeEl = el('code');
        codeEl.textContent = code.join('\n');
        pre.append(codeEl);
        parent.append(pre);
        continue;
      }

      const heading = line.match(HEADING);
      if (heading) {
        // Answers live inside cards that already use h2/h3, so shift levels down.
        const h = el(`h${Math.min(heading[1].length + 2, 6)}`);
        appendInline(h, heading[2]);
        parent.append(h);
        i += 1;
        continue;
      }

      if (HR.test(line)) { parent.append(el('hr')); i += 1; continue; }

      if (QUOTE.test(line)) {
        const quoted = [];
        while (i < lines.length && QUOTE.test(lines[i])) quoted.push(lines[i++].replace(QUOTE, ''));
        const blockquote = el('blockquote');
        renderBlocks(blockquote, quoted);
        parent.append(blockquote);
        continue;
      }

      if (line.includes('|') && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1])) {
        const wrap = el('div', 'table-wrap');
        const table = el('table');
        const headRow = el('tr');
        splitRow(line).forEach(cell => { const th = el('th'); appendInline(th, cell); headRow.append(th); });
        const thead = el('thead');
        thead.append(headRow);
        const tbody = el('tbody');
        i += 2;
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
          const tr = el('tr');
          splitRow(lines[i++]).forEach(cell => { const td = el('td'); appendInline(td, cell); tr.append(td); });
          tbody.append(tr);
        }
        table.append(thead, tbody);
        wrap.append(table);
        parent.append(wrap);
        continue;
      }

      if (LIST_ITEM.test(line)) {
        const block = [];
        const baseIndent = indentOf(line);
        while (i < lines.length) {
          const current = lines[i];
          if (!current.trim()) {
            // A blank line continues the list only if the next line is still part of it.
            const next = lines[i + 1];
            if (next !== undefined && (LIST_ITEM.test(next) || indentOf(next) > baseIndent)) { block.push(current); i += 1; continue; }
            break;
          }
          if (block.length && !LIST_ITEM.test(current) && indentOf(current) <= baseIndent && isBlockStart(current, lines[i + 1])) break;
          block.push(current);
          i += 1;
        }
        renderList(parent, block);
        continue;
      }

      const paragraph = [];
      while (i < lines.length && lines[i].trim() && !(paragraph.length && isBlockStart(lines[i], lines[i + 1]))) {
        paragraph.push(lines[i++]);
      }
      const p = el('p');
      appendLines(p, paragraph);
      parent.append(p);
    }
  }

  window.renderMarkdown = function renderMarkdown(container, text) {
    container.replaceChildren();
    renderBlocks(container, String(text || '').replace(/\r\n?/g, '\n').split('\n'));
  };
})();
