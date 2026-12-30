import { expect, test } from "@playwright/test";
import { formatInspectorJson } from "../../src/lib/inspector-json-display";

test("redacted JSON text preserves repeated keys, numeric spellings and escapes @device-independent", () => {
  const retained = '{"same":1e+2,"same":-0,"n":9007199254740993,"nested":{"x":[true,null,"[redacted]"]},"s":"a\\\"b"}';
  const formatted = formatInspectorJson(retained);
  expect(formatted).toContain('\n  "same": 1e+2,\n  "same": -0,');
  expect(formatted).toContain('"n": 9007199254740993');
  expect(formatted).toContain('"[redacted]"');
  expect(formatted).toContain('"s": "a\\\"b"');
  expect(retained).not.toContain("\n");
  expect(formatInspectorJson("not JSON")).toBe("not JSON");
  expect(formatInspectorJson('{"bad":}')).toBe('{"bad":}');
  expect(formatInspectorJson("null")).toBe("null");
  expect(formatInspectorJson("[".repeat(129)+"0"+"]".repeat(129))).toBe("[".repeat(129)+"0"+"]".repeat(129));
});
