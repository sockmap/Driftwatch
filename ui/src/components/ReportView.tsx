import {
  ArrowRightIcon,
  BinocularsIcon,
  CheckCircleIcon,
  ClockCountdownIcon,
  MagnifyingGlassIcon,
  XCircleIcon,
} from "@phosphor-icons/react";
import { useDeferredValue, useMemo, useState } from "react";
import { cn } from "../lib/cn";
import { countByOperation, countBySeverity, filterFindings } from "../lib/filter";
import { SEVERITIES, type DocumentInfo, type Ignore, type Report, type Severity } from "../lib/report";
import { Button } from "./Button";
import { FindingCard } from "./FindingCard";
import { OperationList } from "./OperationList";
import { SeverityFilter } from "./SeverityFilter";

const PAGE_SIZE = 50;

function firstSeverities(report: Report): ReadonlySet<Severity> {
  const counts = countBySeverity(report.findings);
  const hasWorse = counts.breaking + counts.risky > 0;
  return new Set(hasWorse ? ["breaking", "risky"] : SEVERITIES);
}

export function ReportView({ report }: { report: Report }) {
  const [severities, setSeverities] = useState(() => firstSeverities(report));
  const [operation, setOperation] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(PAGE_SIZE);
  const deferredSearch = useDeferredValue(search);
  const counts = useMemo(() => countBySeverity(report.findings), [report]);
  const operations = useMemo(
    () => countByOperation(report.findings.filter((finding) => severities.has(finding.severity))),
    [report, severities],
  );
  const visible = useMemo(
    () => filterFindings(report.findings, { severities, operation, search: deferredSearch }),
    [report, severities, operation, deferredSearch],
  );

  function toggle(severity: Severity) {
    const next = new Set(severities);
    if (!next.delete(severity)) next.add(severity);
    setSeverities(next);
    setOperation(null);
    setLimit(PAGE_SIZE);
  }

  function clear() {
    setSeverities(new Set(SEVERITIES));
    setOperation(null);
    setSearch("");
  }

  return (
    <main className="mx-auto max-w-6xl px-4 pb-16">
      <Verdict report={report} />
      <div className="mt-6">
        <SeverityFilter counts={counts} active={severities} onToggle={toggle} />
      </div>
      <IgnoreNotes report={report} />
      {report.findings.length === 0 ? (
        <Quiet
          title="No changes to report"
          text="Clients of the old document can use the new one as it is."
        />
      ) : (
        <div className="mt-8 grid gap-6 lg:grid-cols-[17rem_minmax(0,1fr)]">
          <div className="lg:sticky lg:top-4 lg:self-start">
            <OperationList operations={operations} selected={operation} onSelect={setOperation} />
          </div>
          <section aria-label="Findings" className="min-w-0">
            <label className="relative block">
              <span className="sr-only">Search findings</span>
              <MagnifyingGlassIcon
                weight="duotone"
                size={18}
                aria-hidden="true"
                className="absolute top-3.5 left-3 text-muted"
              />
              <input
                type="search"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search by field, rule or path"
                className="h-11 w-full rounded-lg border border-line bg-panel pr-3 pl-10 placeholder:text-muted"
              />
            </label>
            <p role="status" className="mt-3 text-sm text-muted">
              Showing {Math.min(limit, visible.length)} of {visible.length} matching findings
            </p>
            {visible.length === 0 ? (
              <Quiet title="Nothing matches" text="Loosen the search or show more severities.">
                <Button className="mt-4" onClick={clear}>
                  Clear filters
                </Button>
              </Quiet>
            ) : (
              <ul className="mt-3 space-y-2">
                {visible.slice(0, limit).map((finding) => (
                  <FindingCard
                    key={`${finding.rule} ${finding.old.pointer} ${finding.new.pointer} ${finding.message}`}
                    finding={finding}
                    oldInfo={report.old}
                    newInfo={report.new}
                  />
                ))}
              </ul>
            )}
            {visible.length > limit && (
              <Button className="mt-4 w-full" onClick={() => setLimit(limit + PAGE_SIZE)}>
                Show {Math.min(PAGE_SIZE, visible.length - limit)} more
              </Button>
            )}
          </section>
        </div>
      )}
      {report.ignored.length > 0 && (
        <section className="mt-12">
          <h2 className="text-xl font-bold tracking-tight">Ignored on purpose</h2>
          <ul className="mt-3 space-y-2">
            {report.ignored.map((finding, index) => (
              <FindingCard key={index} finding={finding} oldInfo={report.old} newInfo={report.new} />
            ))}
          </ul>
        </section>
      )}
    </main>
  );
}

function Verdict({ report }: { report: Report }) {
  const { breaking, risky } = countBySeverity(report.findings);
  const Mark = report.passed ? CheckCircleIcon : XCircleIcon;
  const total = breaking + risky;
  const headline =
    breaking > 0
      ? `${breaking} ${breaking === 1 ? "change breaks" : "changes break"} existing clients`
      : risky > 0
        ? `${total} ${total === 1 ? "change needs" : "changes need"} a closer look`
        : "Existing clients keep working";
  const rule =
    report.failOn === "never" ? "This check never fails" : `This check fails on ${report.failOn}`;
  return (
    <header className="pt-6 sm:pt-10">
      <p
        className={cn(
          "flex flex-wrap items-center gap-x-1.5 text-sm font-semibold",
          report.passed ? "text-safe" : "text-breaking",
        )}
      >
        <Mark weight="duotone" size={18} aria-hidden="true" />
        {report.passed ? "Passed" : "Failed"}
        <span className="font-normal text-muted">
          {rule}, judged on <span className="whitespace-nowrap">{report.asOf}</span>
        </span>
      </p>
      <h1 className="mt-2 max-w-3xl text-3xl font-bold tracking-tight text-balance sm:text-5xl">
        {headline}
      </h1>
      <div className="mt-5 flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-4">
        <DocumentName label="Old" info={report.old} />
        <ArrowRightIcon
          weight="duotone"
          size={20}
          aria-hidden="true"
          className="hidden shrink-0 text-muted sm:block"
        />
        <DocumentName label="New" info={report.new} />
      </div>
    </header>
  );
}

function DocumentName({ label, info }: { label: string; info: DocumentInfo }) {
  return (
    <p className="min-w-0">
      <span className="font-semibold">{info.title || label}</span>
      {info.version && <span> {info.version}</span>}
      <span className="block font-mono text-[13px] break-all text-muted">
        {info.file} (OpenAPI {info.openapi})
      </span>
    </p>
  );
}

function IgnoreNotes({ report }: { report: Report }) {
  if (report.expiredIgnores.length + report.unusedIgnores.length === 0) return null;
  return (
    <section aria-label="Ignore rules" className="mt-4 rounded-xl bg-risky-wash p-4">
      <h2 className="flex items-center gap-1.5 text-sm font-semibold text-risky">
        <ClockCountdownIcon weight="duotone" size={18} aria-hidden="true" />
        Ignore rules to tidy up
      </h2>
      <ul className="mt-2 space-y-1 text-sm">
        {report.expiredIgnores.map((ignore, index) => (
          <IgnoreNote key={index} ignore={ignore} state={`expired on ${ignore.expires}`} />
        ))}
        {report.unusedIgnores.map((ignore, index) => (
          <IgnoreNote key={index} ignore={ignore} state="matched nothing" />
        ))}
      </ul>
    </section>
  );
}

function IgnoreNote({ ignore, state }: { ignore: Ignore; state: string }) {
  return (
    <li className="break-words">
      <code className="font-mono text-[13px]">{ignore.rule}</code> on {ignore.operation} {state} (
      {ignore.reason})
    </li>
  );
}

interface QuietProps {
  title: string;
  text: string;
  children?: React.ReactNode;
}

function Quiet({ title, text, children }: QuietProps) {
  return (
    <div className="mt-6 rounded-2xl border border-dashed border-line px-6 py-12 text-center">
      <BinocularsIcon weight="duotone" size={40} aria-hidden="true" className="mx-auto text-teal" />
      <h2 className="mt-3 text-lg font-bold">{title}</h2>
      <p className="mt-1 text-muted">{text}</p>
      {children}
    </div>
  );
}
