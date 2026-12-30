/**
 * Format only the presentation of an already-authorized, redacted JSON value.
 * Never reserialize parsed numbers or objects: numeric spellings, repeated keys,
 * and string escapes are part of the retained payload text.
 */
const MAX_INPUT = 262_144;
const MAX_OUTPUT = 1_048_576;
const MAX_DEPTH = 128;
const whitespace = (char: string) => char === " " || char === "\t" || char === "\r" || char === "\n";

export function formatInspectorJson(raw: string): string {
  if (!raw || raw.length > MAX_INPUT) return raw;
  try {
    // Syntax validation only. Do not use the parsed result.
    JSON.parse(raw);
  } catch {
    return raw;
  }
  let depth = 0, size = 0;
  const parts: string[] = [];
  const append = (value: string) => {
    size += value.length;
    if (size > MAX_OUTPUT) throw new RangeError("Display limit");
    parts.push(value);
  };
  const line = () => append("\n" + "  ".repeat(depth));
  const nextNonSpace = (offset: number) => {
    while (offset < raw.length && whitespace(raw[offset])) offset++;
    return raw[offset];
  };
  let previous = "";
  try {
    for (let i = 0; i < raw.length; i++) {
      const char = raw[i];
      if (whitespace(char)) continue;
      if (char === '"') {
        // Preserve the entire quoted token, including escaped quotes, Unicode
        // escapes, whitespace, and any punctuation inside the string.
        const start = i;
        while (++i < raw.length) {
          if (raw[i] === "\\") i++;
          else if (raw[i] === '"') break;
        }
        append(raw.slice(start, i + 1));
      } else if (char === "{" || char === "[") {
        append(char);
        if (++depth > MAX_DEPTH) return raw;
        if (nextNonSpace(i + 1) !== (char === "{" ? "}" : "]")) line();
      } else if (char === "}" || char === "]") {
        depth--;
        if (previous !== (char === "}" ? "{" : "[")) line();
        append(char);
      } else if (char === ",") {
        append(",");
        line();
      } else if (char === ":") {
        append(": ");
      } else {
        // Numbers, booleans and null are copied lexically, not converted.
        append(char);
      }
      previous = char;
    }
    return parts.join("");
  } catch {
    // Deep or unusually expanded data can still be inspected and copied
    // unchanged. Never clip, invent, or replace its contents.
    return raw;
  }
}
