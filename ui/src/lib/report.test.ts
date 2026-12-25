import { describe, expect, it } from "vitest";
import { countByOperation, countBySeverity, filterFindings } from "./filter";
import { parseReport, SEVERITIES, type Finding, type Severity } from "./report";

function finding(severity: Severity, message: string, ...operations: string[]): Finding {
  const side = { pointer: "#/paths", line: 3, value: null };
  return {
    rule: "path-removed",
    severity,
    message,
    why: "Because.",
    old: side,
    new: side,
    usageCount: operations.length,
    usages: operations.map((operation) => ({ operation, section: "response 200", path: "a.b" })),
  };
}

const info = { file: "a.yaml", title: "A", version: "1", openapi: "3.1.0" };
const valid = {
  schema: "driftwatch.diff/1",
  asOf: "2026-01-01",
  failOn: "breaking",
  passed: false,
  old: info,
  new: info,
  findings: [finding("breaking", "gone", "GET /a")],
  ignored: [],
  expiredIgnores: [],
  unusedIgnores: [],
};

describe("parseReport", () => {
  it("reads a valid report", () => {
    const parsed = parseReport(JSON.stringify(valid));
    expect(parsed.ok && parsed.report.findings[0]?.message).toBe("gone");
  });

  it.each([
    ["{", "the file is not valid JSON"],
    ["[]", "report is not an object"],
    ["{}", "this is not a driftwatch diff report"],
    [JSON.stringify({ ...valid, findings: {} }), "report.findings is not a list"],
    [JSON.stringify({ ...valid, old: null }), "report.old is not an object"],
    [
      JSON.stringify({ ...valid, findings: [{ ...valid.findings[0], severity: "odd" }] }),
      "report.findings[0].severity is unknown",
    ],
    [
      JSON.stringify({ ...valid, ignored: [finding("safe", "x", "GET /a")] }),
      "report.ignored[0].ignore is not an object",
    ],
  ])("explains what is wrong with %s", (source, problem) => {
    expect(parseReport(source)).toEqual({ ok: false, problem });
  });
});

describe("filters", () => {
  const findings = [
    finding("safe", "field added", "GET /b"),
    finding("breaking", "field removed", "GET /a", "GET /b"),
    finding("risky", "value added", "GET /a", "GET /a"),
  ];
  const all = { severities: new Set(SEVERITIES), operation: null, search: "" };

  it("combines severity, operation and search", () => {
    expect(filterFindings(findings, all)).toHaveLength(3);
    expect(filterFindings(findings, { ...all, severities: new Set(["safe"]) })).toHaveLength(1);
    expect(filterFindings(findings, { ...all, operation: "GET /b" })).toHaveLength(2);
    expect(filterFindings(findings, { ...all, search: " ADDED  /a " })).toEqual([findings[2]]);
  });

  it("counts each finding once per operation and sorts the worst first", () => {
    expect(countBySeverity(findings)).toEqual({ breaking: 1, risky: 1, safe: 1 });
    expect(countByOperation(findings)).toEqual([
      { operation: "GET /a", total: 2, worst: "breaking" },
      { operation: "GET /b", total: 2, worst: "breaking" },
    ]);
  });
});
