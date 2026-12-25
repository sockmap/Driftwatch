import { useState } from "react";
import { cn } from "../lib/cn";
import type { OperationCount } from "../lib/filter";
import { SEVERITY_STYLES } from "./severity";

const FIRST_OPERATIONS = 30;

interface OperationListProps {
  operations: OperationCount[];
  selected: string | null;
  onSelect: (operation: string | null) => void;
}

export function OperationList({ operations, selected, onSelect }: OperationListProps) {
  const [showsAll, setShowsAll] = useState(false);
  const shown = showsAll ? operations : operations.slice(0, FIRST_OPERATIONS);
  return (
    <>
      <label className="block lg:hidden">
        <span className="mb-1 block text-sm font-semibold">Operation</span>
        <select
          value={selected ?? ""}
          onChange={(event) => onSelect(event.target.value || null)}
          className="h-11 w-full rounded-lg border border-line bg-panel px-3"
        >
          <option value="">All operations</option>
          {operations.map(({ operation, total }) => (
            <option key={operation} value={operation}>
              {operation} ({total})
            </option>
          ))}
        </select>
      </label>
      <nav aria-label="Operations" className="hidden lg:block">
        <h2 className="text-sm font-semibold">Operations</h2>
        <ul className="mt-2 max-h-[calc(100vh-8rem)] space-y-0.5 overflow-y-auto p-1">
          <li>
            <OperationButton isSelected={selected === null} onClick={() => onSelect(null)}>
              <span className="flex-1">All operations</span>
            </OperationButton>
          </li>
          {shown.map(({ operation, total, worst }) => (
            <li key={operation}>
              <OperationButton
                isSelected={selected === operation}
                onClick={() => onSelect(selected === operation ? null : operation)}
              >
                <span
                  aria-hidden="true"
                  className={cn("mt-1.5 size-2 shrink-0 rounded-full", SEVERITY_STYLES[worst].bar)}
                />
                <span className="min-w-0 flex-1 font-mono text-[13px] break-all">{operation}</span>
                <span className="text-muted tabular-nums">
                  {total}
                  <span className="sr-only">{total === 1 ? " finding" : " findings"}, worst is {worst}</span>
                </span>
              </OperationButton>
            </li>
          ))}
          {shown.length < operations.length && (
            <li>
              <OperationButton isSelected={false} onClick={() => setShowsAll(true)}>
                <span className="text-teal">Show all {operations.length} operations</span>
              </OperationButton>
            </li>
          )}
        </ul>
      </nav>
    </>
  );
}

interface OperationButtonProps {
  isSelected: boolean;
  onClick: () => void;
  children: React.ReactNode;
}

function OperationButton({ isSelected, onClick, children }: OperationButtonProps) {
  return (
    <button
      type="button"
      aria-pressed={isSelected}
      onClick={onClick}
      className={cn(
        "flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left text-sm transition-colors hover:bg-panel",
        isSelected && "bg-panel font-semibold ring-1 ring-line",
      )}
    >
      {children}
    </button>
  );
}
