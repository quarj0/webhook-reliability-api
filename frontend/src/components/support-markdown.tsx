"use client";

import type { ReactNode } from "react";

// Support output is untrusted text. Render a small customer-facing Markdown
// subset as React elements; never use raw HTML or dangerouslySetInnerHTML.
const INLINE = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]{1,100}\]\([^)\n]{1,400}\)|\*[^*\n]+\*)/g;
const PUBLIC_PATH = /^\/(?:docs(?:\/reference)?|support|how-it-works|pricing|security-policy)(?:\/|$)/;

export function safeSupportHref(raw: string): string | null {
  const url = raw.trim();
  if (url.startsWith("//") || url.includes("\\") || /[\u0000-\u001f\u007f]/.test(url)) return null;
  try {
    // Absolute links can only target published Hookstride pages.
    const parsed = new URL(url, "https://hookstride.com");
    if (parsed.origin !== "https://hookstride.com") return null;
    const path = decodeURIComponent(parsed.pathname);
    if (!PUBLIC_PATH.test(path) || path.includes("//") || path.includes("..")) return null;
    return parsed.pathname + parsed.search + parsed.hash;
  } catch {
    return null;
  }
}

function inline(text: string): ReactNode[] {
  return text.split(INLINE).filter(Boolean).map((piece, index) => {
    if (piece.startsWith("**") && piece.endsWith("**")) {
      return <strong key={index}>{piece.slice(2, -2)}</strong>;
    }
    if (piece.startsWith("`") && piece.endsWith("`")) {
      const value = piece.slice(1, -1).replace(
        /^bash\s+(?=(?:hookstride|uv|pipx|python(?:3)?|curl)\b)/i, "",
      );
      return <code key={index}>{value}</code>;
    }
    const link = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(piece);
    if (link) {
      const href = safeSupportHref(link[2]);
      return href
        ? <a key={index} href={href} rel="noopener noreferrer">{link[1]}</a>
        : <span key={index}>{link[1]}</span>;
    }
    if (piece.startsWith("*") && piece.endsWith("*") && piece.length > 2) {
      return <em key={index}>{piece.slice(1, -1)}</em>;
    }
    return piece;
  });
}

function isBlock(line: string): boolean {
  return /^(?:#{1,3} |\s*[-*] |\s*\d+\. |> |```)/.test(line);
}

// Only render well-formed, bounded Markdown tables. Untrusted cell content
// goes through the same safe inline renderer as paragraphs and lists.
function tableCells(line: string): string[] | null {
  const trimmed = line.trim();
  if (!trimmed.includes("|")) return null;
  const cells = trimmed.replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
  if (cells.length < 2 || cells.length > 8 || cells.some((cell) => cell.length > 300)) return null;
  return cells;
}

function startsTable(lines: string[], index: number): boolean {
  const header = tableCells(lines[index] ?? "");
  const divider = tableCells(lines[index + 1] ?? "");
  return Boolean(
    header && divider && header.length === divider.length &&
    divider.every((cell) => /^:?-{3,}:?$/.test(cell)),
  );
}

export function SupportMarkdown({ content }: { content: string }) {
  const lines = content.replace(/\r\n?/g, "\n").split("\n").slice(0, 200);
  const blocks: ReactNode[] = [];

  for (let i = 0; i < lines.length; ) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }

    if (/^```/.test(line)) {
      const code: string[] = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]);
      if (i < lines.length) i++;
      blocks.push(<pre key={blocks.length} aria-label="Code example"><code>{code.join("\n")}</code></pre>);
      continue;
    }

    if (startsTable(lines, i)) {
      const headers = tableCells(lines[i])!;
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].trim() && rows.length < 20) {
        const cells = tableCells(lines[i]);
        if (!cells || cells.length !== headers.length) break;
        rows.push(cells);
        i++;
      }
      blocks.push(
        <div className="hs-support-table-scroll" key={blocks.length}>
          <table>
            <thead><tr>{headers.map((cell, index) =>
              <th scope="col" key={index}>{inline(cell)}</th>)}</tr></thead>
            <tbody>{rows.map((cells, rowIndex) =>
              <tr key={rowIndex}>{cells.map((cell, cellIndex) =>
                <td key={cellIndex}>{inline(cell)}</td>)}</tr>)}</tbody>
          </table>
        </div>,
      );
      continue;
    }

    const heading = /^(#{1,3})\s+(.+)$/.exec(line);
    if (heading) {
      blocks.push(<h4 key={blocks.length}>{inline(heading[2])}</h4>);
      i++;
      continue;
    }

    const bullet = /^\s*([-*]|\d+\.)\s+(.+)$/.exec(line);
    if (bullet) {
      const ordered = /\d/.test(bullet[1]);
      const items: ReactNode[] = [];
      while (i < lines.length) {
        const match = /^\s*([-*]|\d+\.)\s+(.+)$/.exec(lines[i]);
        if (!match || /\d/.test(match[1]) !== ordered) break;
        items.push(<li key={items.length}>{inline(match[2])}</li>);
        i++;
      }
      blocks.push(ordered ? <ol key={blocks.length}>{items}</ol> : <ul key={blocks.length}>{items}</ul>);
      continue;
    }

    if (line.startsWith("> ")) {
      const quote: string[] = [];
      while (i < lines.length && lines[i].startsWith("> ")) quote.push(lines[i++].slice(2));
      blocks.push(<blockquote key={blocks.length}>{inline(quote.join(" "))}</blockquote>);
      continue;
    }

    const paragraph = [line.trim()];
    i++;
    while (i < lines.length && lines[i].trim() && !isBlock(lines[i]) && !startsTable(lines, i)) {
      paragraph.push(lines[i++].trim());
    }
    blocks.push(<p key={blocks.length}>{inline(paragraph.join(" "))}</p>);
  }
  return <div className="hs-support-markdown">{blocks}</div>;
}
