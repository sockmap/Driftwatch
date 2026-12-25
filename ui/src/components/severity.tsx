import { CheckCircleIcon, WarningIcon, XCircleIcon, type Icon } from "@phosphor-icons/react";
import { cn } from "../lib/cn";
import type { Severity } from "../lib/report";

interface SeverityStyle {
  label: string;
  hint: string;
  icon: Icon;
  text: string;
  wash: string;
  bar: string;
}

export const SEVERITY_STYLES: Record<Severity, SeverityStyle> = {
  breaking: {
    label: "Breaking",
    hint: "Existing clients fail",
    icon: XCircleIcon,
    text: "text-breaking",
    wash: "bg-breaking-wash",
    bar: "bg-breaking",
  },
  risky: {
    label: "Risky",
    hint: "Some clients can fail",
    icon: WarningIcon,
    text: "text-risky",
    wash: "bg-risky-wash",
    bar: "bg-risky",
  },
  safe: {
    label: "Safe",
    hint: "Clients keep working",
    icon: CheckCircleIcon,
    text: "text-safe",
    wash: "bg-safe-wash",
    bar: "bg-safe",
  },
};

export function SeverityMark({ severity }: { severity: Severity }) {
  const style = SEVERITY_STYLES[severity];
  const Mark = style.icon;
  return (
    <span
      className={cn("grid size-9 shrink-0 place-items-center rounded-lg", style.wash, style.text)}
    >
      <Mark weight="duotone" size={20} aria-hidden="true" />
      <span className="sr-only">{style.label}</span>
    </span>
  );
}
