import { Fragment, useMemo } from "react";

/**
 * Pure React JSX Markdown renderer — ZERO CDN, ZERO dangerouslySetInnerHTML.
 *
 * All untrusted text (including raw HTML like <script>, <img onerror=...>,
 * or javascript: links) is rendered strictly as escaped React text nodes.
 * Supports headings, bold, italic, inline code, fenced code blocks, lists,
 * GFM tables, blockquotes, horizontal rules, and clickable [C#] citation pills.
 */

function renderCitationOrText(text, keyPrefix, citationMap, onOpenCitation) {
  if (!text) return null;
  const parts = text.split(/(\[C\d+\])/g);
  return parts.map((part, idx) => {
    const match = part.match(/^\[(C\d+)\]$/);
    if (!match) return <Fragment key={`${keyPrefix}-t${idx}`}>{part}</Fragment>;
    const cid = match[1];
    const cite = citationMap.get(cid);
    if (!cite || !onOpenCitation) {
      return <Fragment key={`${keyPrefix}-t${idx}`}>{part}</Fragment>;
    }
    return (
      <button
        key={`${keyPrefix}-c${idx}`}
        type="button"
        onClick={() => onOpenCitation(cite)}
        title={`${cite.document_name}${cite.page_number ? ` (p.${cite.page_number})` : ""}`}
        className="mx-0.5 inline-flex items-center rounded bg-indigo-500/20 px-1.5 py-0.5 align-baseline font-mono text-[11px] font-semibold text-indigo-300 ring-1 ring-indigo-500/40 transition hover:bg-indigo-500/35"
      >
        {cid}
      </button>
    );
  });
}

function renderInline(raw, keyPrefix, citationMap, onOpenCitation) {
  if (!raw) return null;
  // Tokenize inline code, bold+italic, bold, italic in priority order
  const tokenRe = /(`[^`]+`|\*\*\*[^*]+\*\*\*|\*\*[^*]+\*\*|__[^_]+__|\*(?!\s)[^*]+(?<!\s)\*|_(?!\s)[^_]+(?<!\s)_)/g;
  const nodes = [];
  let lastIdx = 0;
  let match;
  let i = 0;

  while ((match = tokenRe.exec(raw)) !== null) {
    if (match.index > lastIdx) {
      nodes.push(
        renderCitationOrText(raw.slice(lastIdx, match.index), `${keyPrefix}-p${i}`, citationMap, onOpenCitation)
      );
    }
    const tok = match[0];
    const k = `${keyPrefix}-f${i}`;
    if (tok.startsWith("`") && tok.endsWith("`")) {
      nodes.push(
        <code
          key={k}
          className="rounded bg-slate-800/90 px-1.5 py-0.5 font-mono text-[12px] text-emerald-300"
        >
          {tok.slice(1, -1)}
        </code>
      );
    } else if (tok.startsWith("***") && tok.endsWith("***")) {
      nodes.push(
        <strong key={k} className="font-semibold italic text-slate-50">
          {renderCitationOrText(tok.slice(3, -3), k, citationMap, onOpenCitation)}
        </strong>
      );
    } else if ((tok.startsWith("**") && tok.endsWith("**")) || (tok.startsWith("__") && tok.endsWith("__"))) {
      nodes.push(
        <strong key={k} className="font-semibold text-slate-50">
          {renderCitationOrText(tok.slice(2, -2), k, citationMap, onOpenCitation)}
        </strong>
      );
    } else if ((tok.startsWith("*") && tok.endsWith("*")) || (tok.startsWith("_") && tok.endsWith("_"))) {
      nodes.push(
        <em key={k} className="italic text-slate-200">
          {renderCitationOrText(tok.slice(1, -1), k, citationMap, onOpenCitation)}
        </em>
      );
    }
    lastIdx = tokenRe.lastIndex;
    i += 1;
  }

  if (lastIdx < raw.length) {
    nodes.push(
      renderCitationOrText(raw.slice(lastIdx), `${keyPrefix}-end`, citationMap, onOpenCitation)
    );
  }
  return nodes;
}

function splitTableRow(line) {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((c) => c.trim());
}

function isTableSeparator(line) {
  if (!line || !line.includes("|")) return false;
  const cells = splitTableRow(line);
  return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function parseBlocks(markdown) {
  const lines = String(markdown || "").replace(/\r\n/g, "\n").split("\n");
  const blocks = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Fenced code block
    const fenceMatch = trimmed.match(/^```([A-Za-z0-9_+-]*)/);
    if (fenceMatch) {
      const lang = fenceMatch[1] || "";
      const codeLines = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1; // consume closing ```
      blocks.push({ type: "code", lang, code: codeLines.join("\n") });
      continue;
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push({ type: "hr" });
      i += 1;
      continue;
    }

    // Heading
    const hMatch = trimmed.match(/^(#{1,6})\s+(.+)$/);
    if (hMatch) {
      blocks.push({ type: "heading", level: hMatch[1].length, text: hMatch[2].trim() });
      i += 1;
      continue;
    }

    // GFM Table
    if (line.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const headers = splitTableRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        rows.push(splitTableRow(lines[i]));
        i += 1;
      }
      blocks.push({ type: "table", headers, rows });
      continue;
    }

    // Blockquote
    if (trimmed.startsWith(">")) {
      const qLines = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        qLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push({ type: "blockquote", text: qLines.join(" ") });
      continue;
    }

    // Unordered list
    if (/^[-*+]\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        items.push(lines[i].trim().replace(/^[-*+]\s+/, ""));
        i += 1;
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].trim().replace(/^\d+\.\s+/, ""));
        i += 1;
      }
      blocks.push({ type: "ol", items });
      continue;
    }

    // Paragraph (gather contiguous normal lines)
    const pLines = [trimmed];
    i += 1;
    while (i < lines.length) {
      const next = lines[i].trim();
      if (
        !next ||
        next.startsWith("```") ||
        /^#{1,6}\s+/.test(next) ||
        /^[-*+]\s+/.test(next) ||
        /^\d+\.\s+/.test(next) ||
        next.startsWith(">") ||
        /^(-{3,}|\*{3,}|_{3,})$/.test(next) ||
        (lines[i].includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
      ) {
        break;
      }
      pLines.push(next);
      i += 1;
    }
    blocks.push({ type: "paragraph", text: pLines.join(" ") });
  }

  return blocks;
}

const HEADING_CLASSES = {
  1: "mt-3 mb-1.5 text-base font-bold text-slate-50",
  2: "mt-3 mb-1.5 text-sm font-bold text-slate-50",
  3: "mt-2.5 mb-1 text-sm font-semibold text-indigo-200",
  4: "mt-2 mb-1 text-xs font-semibold uppercase tracking-wide text-slate-200",
  5: "mt-2 mb-0.5 text-xs font-semibold text-slate-300",
  6: "mt-2 mb-0.5 text-xs font-medium text-slate-400",
};

export default function MarkdownMessage({ content, citations, onOpenCitation }) {
  const citationMap = useMemo(
    () => new Map((citations || []).map((c) => [c.citation_id, c])),
    [citations]
  );
  const blocks = useMemo(() => parseBlocks(content), [content]);

  if (!content) return null;

  return (
    <div className="space-y-2 break-words text-sm leading-relaxed text-slate-100">
      {blocks.map((blk, bi) => {
        const kp = `b${bi}`;
        if (blk.type === "heading") {
          const Tag = `h${Math.min(6, Math.max(1, blk.level))}`;
          return (
            <Tag key={kp} className={HEADING_CLASSES[blk.level] || HEADING_CLASSES[3]}>
              {renderInline(blk.text, kp, citationMap, onOpenCitation)}
            </Tag>
          );
        }
        if (blk.type === "code") {
          return (
            <div key={kp} className="overflow-hidden rounded-lg border border-slate-700/80 bg-slate-950">
              {blk.lang && (
                <div className="border-b border-slate-800 bg-slate-900/70 px-3 py-1 font-mono text-[10px] uppercase text-slate-400">
                  {blk.lang}
                </div>
              )}
              <pre className="overflow-x-auto p-3 font-mono text-xs text-slate-200">
                <code>{blk.code}</code>
              </pre>
            </div>
          );
        }
        if (blk.type === "hr") {
          return <hr key={kp} className="border-slate-800" />;
        }
        if (blk.type === "blockquote") {
          return (
            <blockquote
              key={kp}
              className="border-l-2 border-indigo-500/60 bg-indigo-950/20 py-1 pl-3 italic text-slate-300"
            >
              {renderInline(blk.text, kp, citationMap, onOpenCitation)}
            </blockquote>
          );
        }
        if (blk.type === "ul") {
          return (
            <ul key={kp} className="list-disc space-y-1 pl-5 text-slate-100">
              {blk.items.map((item, ii) => (
                <li key={`${kp}-li${ii}`}>
                  {renderInline(item, `${kp}-li${ii}`, citationMap, onOpenCitation)}
                </li>
              ))}
            </ul>
          );
        }
        if (blk.type === "ol") {
          return (
            <ol key={kp} className="list-decimal space-y-1 pl-5 text-slate-100">
              {blk.items.map((item, ii) => (
                <li key={`${kp}-li${ii}`}>
                  {renderInline(item, `${kp}-li${ii}`, citationMap, onOpenCitation)}
                </li>
              ))}
            </ol>
          );
        }
        if (blk.type === "table") {
          return (
            <div key={kp} className="overflow-x-auto rounded-lg border border-slate-700/80">
              <table className="w-full border-collapse text-left text-xs">
                <thead className="bg-slate-800/80 text-slate-200">
                  <tr>
                    {blk.headers.map((h, hi) => (
                      <th key={`${kp}-th${hi}`} className="border-b border-slate-700 px-3 py-2 font-semibold">
                        {renderInline(h, `${kp}-th${hi}`, citationMap, onOpenCitation)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800 bg-slate-950/50">
                  {blk.rows.map((row, ri) => (
                    <tr key={`${kp}-tr${ri}`} className="hover:bg-slate-900/60">
                      {blk.headers.map((_h, ci) => (
                        <td key={`${kp}-td${ri}-${ci}`} className="px-3 py-2 text-slate-200">
                          {renderInline(row[ci] ?? "", `${kp}-td${ri}-${ci}`, citationMap, onOpenCitation)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        return (
          <p key={kp}>
            {renderInline(blk.text, kp, citationMap, onOpenCitation)}
          </p>
        );
      })}
    </div>
  );
}
