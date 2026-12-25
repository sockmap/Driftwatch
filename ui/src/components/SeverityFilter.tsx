import { cn } from "../lib/cn";
import { SEVERITIES, type Severity } from "../lib/report";
import { SEVERITY_STYLES } from "./severity";

interface SeverityFilterProps {
  counts: Record<Severity, number>;
  active: ReadonlySet<Severity>;
  onToggle: (severity: Severity) => void;
}

export function SeverityFilter({ counts, active, onToggle }: SeverityFilterProps) {
  return (
    <div role="group" aria-label="Show findings by severity" className="grid grid-cols-3 gap-2 sm:gap-3">
      {SEVERITIES.map((severity) => {
        const style = SEVERITY_STYLES[severity];
        const Mark = style.icon;
        const isOn = active.has(severity);
        return (
          <button
            key={severity}
            type="button"
            aria-pressed={isOn}
            onClick={() => onToggle(severity)}
            className={cn(
              "rounded-xl border p-3 text-left transition-colors sm:p-4",
              isOn ? "border-line bg-panel" : "border-dashed border-line text-muted",
            )}
          >
            <span className="flex items-center gap-1.5 text-sm font-semibold">
              <Mark
                weight="duotone"
                size={18}
                aria-hidden="true"
                className={cn("shrink-0", isOn && style.text)}
              />
              {style.label}
            </span>
            <span className="mt-1 block text-3xl font-bold tabular-nums tracking-tight sm:text-4xl">
              {counts[severity]}
            </span>
            <span className="hidden text-sm text-muted sm:block">
              {isOn ? style.hint : "Hidden, select to show"}
            </span>
          </button>
        );
      })}
    </div>
  );
}
