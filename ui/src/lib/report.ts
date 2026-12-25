export type Severity = "breaking" | "risky" | "safe";

export const SEVERITIES: readonly Severity[] = ["breaking", "risky", "safe"];

export interface DocumentInfo {
  file: string;
  title: string;
  version: string;
  openapi: string;
}

export interface Side {
  pointer: string;
  line: number | null;
  value: unknown;
}

export interface Usage {
  operation: string;
  section: string;
  path: string;
}

export interface Finding {
  rule: string;
  severity: Severity;
  message: string;
  why: string;
  old: Side;
  new: Side;
  usageCount: number;
  usages: Usage[];
}

export interface Ignore {
  rule: string;
  operation: string;
  path: string;
  reason: string;
  expires: string;
}

export interface IgnoredFinding extends Finding {
  ignore: Ignore;
}

export interface Report {
  asOf: string;
  failOn: Severity | "never";
  passed: boolean;
  old: DocumentInfo;
  new: DocumentInfo;
  findings: Finding[];
  ignored: IgnoredFinding[];
  expiredIgnores: Ignore[];
  unusedIgnores: Ignore[];
}

export type ParsedReport = { ok: true; report: Report } | { ok: false; problem: string };

type Fields = Record<string, unknown>;

class ShapeError extends Error {}

function fields(value: unknown, place: string): Fields {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ShapeError(`${place} is not an object`);
  }
  return value as Fields;
}

function text(holder: Fields, key: string, place: string): string {
  const value = holder[key];
  if (typeof value !== "string") throw new ShapeError(`${place}.${key} is not text`);
  return value;
}

function list<Item>(
  holder: Fields,
  key: string,
  place: string,
  read: (value: unknown, place: string) => Item,
): Item[] {
  const value = holder[key];
  if (!Array.isArray(value)) throw new ShapeError(`${place}.${key} is not a list`);
  return value.map((item, index) => read(item, `${place}.${key}[${index}]`));
}

function readDocument(value: unknown, place: string): DocumentInfo {
  const raw = fields(value, place);
  return {
    file: text(raw, "file", place),
    title: text(raw, "title", place),
    version: text(raw, "version", place),
    openapi: text(raw, "openapi", place),
  };
}

function readSide(value: unknown, place: string): Side {
  const raw = fields(value, place);
  const line = raw.line;
  return {
    pointer: text(raw, "pointer", place),
    line: typeof line === "number" ? line : null,
    value: raw.value ?? null,
  };
}

function readUsage(value: unknown, place: string): Usage {
  const raw = fields(value, place);
  return {
    operation: text(raw, "operation", place),
    section: text(raw, "section", place),
    path: text(raw, "path", place),
  };
}

function isSeverity(value: string): value is Severity {
  return SEVERITIES.some((severity) => severity === value);
}

function readFinding(value: unknown, place: string): Finding {
  const raw = fields(value, place);
  const severity = text(raw, "severity", place);
  if (!isSeverity(severity)) throw new ShapeError(`${place}.severity is unknown`);
  const usages = list(raw, "usages", place, readUsage);
  return {
    rule: text(raw, "rule", place),
    severity,
    message: text(raw, "message", place),
    why: text(raw, "why", place),
    old: readSide(raw.old, `${place}.old`),
    new: readSide(raw.new, `${place}.new`),
    usageCount: typeof raw.usageCount === "number" ? raw.usageCount : usages.length,
    usages,
  };
}

function readIgnore(value: unknown, place: string): Ignore {
  const raw = fields(value, place);
  return {
    rule: text(raw, "rule", place),
    operation: text(raw, "operation", place),
    path: text(raw, "path", place),
    reason: text(raw, "reason", place),
    expires: text(raw, "expires", place),
  };
}

function readReport(value: unknown): Report {
  const raw = fields(value, "report");
  if (raw.schema !== "driftwatch.diff/1") {
    throw new ShapeError("this is not a driftwatch diff report");
  }
  const failOn = text(raw, "failOn", "report");
  return {
    asOf: text(raw, "asOf", "report"),
    failOn: isSeverity(failOn) ? failOn : "never",
    passed: raw.passed === true,
    old: readDocument(raw.old, "report.old"),
    new: readDocument(raw.new, "report.new"),
    findings: list(raw, "findings", "report", readFinding),
    ignored: list(raw, "ignored", "report", (item, place) => ({
      ...readFinding(item, place),
      ignore: readIgnore(fields(item, place).ignore, `${place}.ignore`),
    })),
    expiredIgnores: list(raw, "expiredIgnores", "report", readIgnore),
    unusedIgnores: list(raw, "unusedIgnores", "report", readIgnore),
  };
}

export function parseReport(source: string): ParsedReport {
  let value: unknown;
  try {
    value = JSON.parse(source);
  } catch {
    return { ok: false, problem: "the file is not valid JSON" };
  }
  try {
    return { ok: true, report: readReport(value) };
  } catch (error) {
    if (error instanceof ShapeError) return { ok: false, problem: error.message };
    throw error;
  }
}
