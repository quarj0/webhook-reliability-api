"use client";

import { useState, type ReactNode } from "react";

function CodeExample({ text }: { text: string }) {
  const [status, setStatus] = useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setStatus("Copied");
    } catch {
      setStatus("Select the code and copy it manually.");
    }
  }
  return (
    <div className="hs-support-example">
      <button type="button" onClick={copy}>Copy code</button>
      <span role="status">{status}</span>
      <pre aria-label="Code example"><code>{text}</code></pre>
    </div>
  );
}

// Support output is untrusted text. Render a small customer-facing Markdown
// subset as React elements; never use raw HTML or dangerouslySetInnerHTML.
const INLINE =
  /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]{1,100}\]\([^)\n]{1,400}\)|\*[^*\n]+\*)/g;
const PUBLIC_PATHS = [
  "/docs", "/docs/reference", "/docs/cli", "/docs/sdks", "/support", "/how-it-works", "/pricing",
  "/integrations", "/billing-policy", "/security-policy", "/privacy",
  "/terms", "/acceptable-use", "/cookies", "/data-processing", "/subprocessors",
] as const;

export function safeSupportHref(raw: string): string | null {
  const url = raw.trim();
  if (
    url.startsWith("//") ||
    url.includes("\\") ||
    /[\u0000-\u001f\u007f]/.test(url)
  )
    return null;
  try {
    // Absolute links can only target published Hookstride pages.
    const parsed = new URL(url, "https://hookstride.com");
    // Allow only the exact public status destination, never arbitrary external paths.
    if (
      parsed.href === "https://status.hookstride.com/" ||
      parsed.href === "https://hookstride.com/status" ||
      parsed.href === "https://hookstride.com/status/"
    ) {
      return "https://status.hookstride.com/";
    }
    if (parsed.origin !== "https://hookstride.com" || parsed.username || parsed.password) return null;
    if (parsed.pathname === "/" && parsed.hash === "#pricing" && !parsed.search) {
      return "/#pricing";
    }
    // Use a known local route literal; never use arbitrary user-provided paths
    // as anchor destinations. The URL parser handles query/fragment encoding.
    const path = PUBLIC_PATHS.find(
      candidate => parsed.pathname === candidate || parsed.pathname === candidate + "/",
    );
    if (!path) return null;
    // Keep the canonical query/fragment (including order, duplicates and
    // existing percent escapes) rather than regenerating parameters. Encode
    // HTML-delimiting characters explicitly at the URL output boundary. The
    // WHATWG URL parser already percent-encodes these, so this is normally
    // a no-op and does not double-encode existing escapes or separators.
    const suffix = (parsed.search + parsed.hash)
      .replace(/</g, "%3C")
      .replace(/>/g, "%3E")
      .replace(/"/g, "%22");
    return path + suffix;
  } catch {
    return null;
  }
}

function inline(text: string): ReactNode[] {
  return text
    .split(INLINE)
    .filter(Boolean)
    .map((piece, index) => {
      if (piece.startsWith("**") && piece.endsWith("**")) {
        return <strong key={index}>{piece.slice(2, -2)}</strong>;
      }
      if (piece.startsWith("`") && piece.endsWith("`")) {
        const value = piece
          .slice(1, -1)
          .replace(
            /^bash\s+(?=(?:hookstride|uv|pipx|python(?:3)?|curl)\b)/i,
            "",
          );
        return <code key={index}>{value}</code>;
      }
      const link = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(piece);
      if (link) {
        const href = safeSupportHref(link[2]);
        return href ? (
          <a key={index} href={href} rel="noopener noreferrer">
            {link[1]}
          </a>
        ) : (
          <span key={index}>{link[1]}</span>
        );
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

// Render simple GFM-style tables as text-only React elements: untrusted
// content never becomes raw HTML, and unusually wide output stays scrollable.
function tableCells(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim());
}

function isTableStart(lines: string[], index: number): boolean {
  const heading = lines[index];
  const rule = lines[index + 1];
  if (!heading?.includes("|") || !rule?.includes("|")) return false;
  const headers = tableCells(heading);
  const separators = tableCells(rule);
  return (
    headers.length >= 2 &&
    headers.length <= 6 &&
    headers.length === separators.length &&
    separators.every((part) => /^:?-{3,}:?$/.test(part))
  );
}

export function SupportMarkdown({ content }: { content: string }) {
  const lines = content.replace(/\r\n?/g, "\n").split("\n").slice(0, 200);
  const blocks: ReactNode[] = [];

  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }

    if (/^```/.test(line)) {
      const code: string[] = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]);
      if (i < lines.length) i++;
      blocks.push(
        <CodeExample key={blocks.length} text={code.join("\n")} />,
      );
      continue;
    }

    if (isTableStart(lines, i)) {
      const headers = tableCells(lines[i]);
      i += 2;
      const rows: string[][] = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        lines[i].includes("|") &&
        rows.length < 25
      ) {
        const cells = tableCells(lines[i]);
        if (cells.length !== headers.length) break;
        rows.push(cells);
        i++;
      }
      blocks.push(
        <div key={blocks.length} className="hs-support-table-scroll">
          <table className="hs-support-table">
            <thead>
              <tr>
                {headers.map((value, j) => (
                  <th key={j} scope="col">
                    {inline(value)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((cells, j) => (
                <tr key={j}>
                  {cells.map((value, k) => (
                    <td key={k}>{inline(value)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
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
      blocks.push(
        ordered ? (
          <ol key={blocks.length}>{items}</ol>
        ) : (
          <ul key={blocks.length}>{items}</ul>
        ),
      );
      continue;
    }

    if (line.startsWith("> ")) {
      const quote: string[] = [];
      while (i < lines.length && lines[i].startsWith("> "))
        quote.push(lines[i++].slice(2));
      blocks.push(
        <blockquote key={blocks.length}>{inline(quote.join(" "))}</blockquote>,
      );
      continue;
    }

    const paragraph = [line.trim()];
    i++;
    while (
      i < lines.length &&
      lines[i].trim() &&
      !isBlock(lines[i]) &&
      !isTableStart(lines, i)
    ) {
      paragraph.push(lines[i++].trim());
    }
    blocks.push(<p key={blocks.length}>{inline(paragraph.join(" "))}</p>);
  }
  return <div className="hs-support-markdown">{blocks}</div>;
}
