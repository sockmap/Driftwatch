import { SEVERITIES, type Finding, type Severity } from "./report";

export interface Filter {
  severities: ReadonlySet<Severity>;
  operation: string | null;
  search: string;
}

export interface OperationCount {
  operation: string;
  total: number;
  worst: Severity;
}

function matchesSearch(finding: Finding, search: string): boolean {
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return true;
  const haystack = [
    finding.message,
    finding.rule,
    finding.old.pointer,
    finding.new.pointer,
    ...finding.usages.flatMap((usage) => [usage.operation, usage.section, usage.path]),
  ]
    .join("\n")
    .toLowerCase();
  return words.every((word) => haystack.includes(word));
}

export function filterFindings(findings: readonly Finding[], filter: Filter): Finding[] {
  return findings.filter(
    (finding) =>
      filter.severities.has(finding.severity) &&
      (filter.operation === null ||
        finding.usages.some((usage) => usage.operation === filter.operation)) &&
      matchesSearch(finding, filter.search),
  );
}

export function countBySeverity(findings: readonly Finding[]): Record<Severity, number> {
  const counts: Record<Severity, number> = { breaking: 0, risky: 0, safe: 0 };
  for (const finding of findings) counts[finding.severity] += 1;
  return counts;
}

export function countByOperation(findings: readonly Finding[]): OperationCount[] {
  const counts = new Map<string, OperationCount>();
  for (const finding of findings) {
    for (const operation of new Set(finding.usages.map((usage) => usage.operation))) {
      const found = counts.get(operation);
      if (!found) {
        counts.set(operation, { operation, total: 1, worst: finding.severity });
        continue;
      }
      found.total += 1;
      if (SEVERITIES.indexOf(finding.severity) < SEVERITIES.indexOf(found.worst)) {
        found.worst = finding.severity;
      }
    }
  }
  return [...counts.values()].sort(
    (left, right) =>
      SEVERITIES.indexOf(left.worst) - SEVERITIES.indexOf(right.worst) ||
      right.total - left.total ||
      left.operation.localeCompare(right.operation),
  );
}
