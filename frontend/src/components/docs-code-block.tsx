import { DocsCopyGlyph } from "@/components/docs-copy-glyph";

export function DocsCodeBlock({ id, copyLabel = "Copy code example", codeLabel = "Code example", children }: { id: string; copyLabel?: string; codeLabel?: string; children: string }) {
  return (
    <div className="docs-copy-box docs-copy-box-guide">
      <pre className="guide-code" tabIndex={0} aria-label={codeLabel}>
        <code id={id}>{children}</code>
      </pre>
      <button type="button" className="mini-copy docs-copy-icon docs-copy-inside" data-copy-target={id} aria-label={copyLabel}><DocsCopyGlyph /></button>
    </div>
  );
}
