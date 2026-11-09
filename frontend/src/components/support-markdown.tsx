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
      // Some models incorrectly include the fence language inside inline
      // commands. It is not part of the executable shell command.
      const command = piece.slice(1, -1).replace(
        /^bash\s+(?=(?:hookstride|uv|pipx|python3?|pip|projects|events|billing)\b)/i,
        "",
      );
      return <code key={index}>{command}</code>;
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

export function SupportMarkdown({ content }: { content: string }) {
  const lines = content.replace(/\r\n?/g, "\n").split("\n").slice(0, 200);
  const blocks: ReactNode[] = [];

  for (let i = 0; i < lines.length; ) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }

    if (/^```/.test(line)) {
      const lang = line.slice(3).trim().slice(0, 24);
      const code: string[] = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]);
      if (i < lines.length) i++;
      blocks.push(<pre key={blocks.length} aria-label={lang ? lang + " example" : "Code example"}><code>{code.join("\n")}</code></pre>);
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
    while (i < lines.length && lines[i].trim() && !isBlock(lines[i])) {
      paragraph.push(lines[i++].trim());
    }
    blocks.push(<p key={blocks.length}>{inline(paragraph.join(" "))}</p>);
  }
  return <div className="hs-support-markdown">{blocks}</div>;
}
