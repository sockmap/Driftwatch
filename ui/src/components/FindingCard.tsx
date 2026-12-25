import { CaretDownIcon, FileTextIcon, MapPinIcon } from "@phosphor-icons/react";
import { useId, useState } from "react";
import { cn } from "../lib/cn";
import type { DocumentInfo, Finding, IgnoredFinding, Side, Usage } from "../lib/report";
import { SeverityMark } from "./severity";

const SHOWN_USAGES = 8;

function shorten(text: string): string {
  return text.length > 300 ? `${text.slice(0, 300)}…` : text;
}

function UsageLine({ usage }: { usage: Usage }) {
  return (
    <span className="font-mono text-[13px] break-words">
      <span className="font-semibold">{usage.operation}</span>
      {usage.section && <span className="text-muted"> {usage.section}</span>}
      {usage.path && <span className="text-teal"> {usage.path}</span>}
    </span>
  );
}

function SidePanel({ label, side, info }: { label: string; side: Side; info: DocumentInfo }) {
  return (
    <div className="min-w-0 rounded-lg border border-line bg-fog p-3">
      <h4 className="flex items-center gap-1.5 text-sm font-semibold">
        <FileTextIcon weight="duotone" size={16} aria-hidden="true" className="text-teal" />
        {label}
      </h4>
      <p className="mt-1 font-mono text-[13px] break-all text-muted">
        {info.file}
        {side.line !== null && `:${side.line}`}
      </p>
      <p className="mt-1 font-mono text-[13px] break-all">{side.pointer}</p>
      {side.value !== null && (
        <pre className="mt-2 rounded bg-panel p-2 font-mono text-[13px] break-all whitespace-pre-wrap">
          {shorten(JSON.stringify(side.value))}
        </pre>
      )}
    </div>
  );
}

interface FindingCardProps {
  finding: Finding | IgnoredFinding;
  oldInfo: DocumentInfo;
  newInfo: DocumentInfo;
}

export function FindingCard({ finding, oldInfo, newInfo }: FindingCardProps) {
  const [isOpen, setIsOpen] = useState(false);
  const panelId = useId();
  const [first] = finding.usages;
  const hiddenUsages = finding.usageCount - Math.min(finding.usages.length, SHOWN_USAGES);
  return (
    <li className="rounded-xl border border-line bg-panel">
      <h3>
        <button
          type="button"
          aria-expanded={isOpen}
          aria-controls={panelId}
          onClick={() => setIsOpen(!isOpen)}
          className="flex w-full items-start gap-3 rounded-xl p-3 text-left hover:bg-fog/60 sm:p-4"
        >
          <SeverityMark severity={finding.severity} />
          <span className="min-w-0 flex-1">
            <span className="block font-semibold break-words first-letter:uppercase">{finding.message}</span>
            {first && (
              <span className="mt-0.5 block">
                <UsageLine usage={first} />
                {finding.usageCount > 1 && (
                  <span className="text-sm text-muted"> and {finding.usageCount - 1} more</span>
                )}
              </span>
            )}
            {"ignore" in finding && (
              <span className="mt-1 block text-sm text-muted">
                Ignored until {finding.ignore.expires}: {finding.ignore.reason}
              </span>
            )}
          </span>
          <CaretDownIcon
            size={18}
            weight="duotone"
            aria-hidden="true"
            className={cn("mt-2 shrink-0 text-muted transition-transform", isOpen && "rotate-180")}
          />
        </button>
      </h3>
      {isOpen && (
        <div id={panelId} className="animate-surface space-y-4 border-t border-line p-3 sm:p-4">
          <p className="max-w-prose">{finding.why}</p>
          <div className="grid gap-3 md:grid-cols-2">
            <SidePanel label="Old document" side={finding.old} info={oldInfo} />
            <SidePanel label="New document" side={finding.new} info={newInfo} />
          </div>
          <div>
            <h4 className="flex items-center gap-1.5 text-sm font-semibold">
              <MapPinIcon weight="duotone" size={16} aria-hidden="true" className="text-teal" />
              Where clients meet it
            </h4>
            <ul className="mt-1 space-y-1">
              {finding.usages.slice(0, SHOWN_USAGES).map((usage, index) => (
                <li key={index}>
                  <UsageLine usage={usage} />
                </li>
              ))}
              {hiddenUsages > 0 && (
                <li className="text-sm text-muted">and {hiddenUsages} more places</li>
              )}
            </ul>
          </div>
          <p className="text-sm text-muted">
            Rule <code className="font-mono text-[13px] break-all text-ink">{finding.rule}</code>
          </p>
        </div>
      )}
    </li>
  );
}
