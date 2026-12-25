import { CircleNotchIcon, FolderOpenIcon, WarningOctagonIcon } from "@phosphor-icons/react";
import { useRef, useState, type DragEvent } from "react";
import { cn } from "../lib/cn";
import { Button } from "./Button";

interface OpenReportProps {
  isLoading: boolean;
  problem: string | null;
  onFile: (file: File) => void;
}

export function OpenReport({ isLoading, problem, onFile }: OpenReportProps) {
  const input = useRef<HTMLInputElement>(null);
  const [isOver, setIsOver] = useState(false);

  function drop(event: DragEvent) {
    event.preventDefault();
    setIsOver(false);
    const [file] = event.dataTransfer.files;
    if (file) onFile(file);
  }

  return (
    <section
      onDragOver={(event) => {
        event.preventDefault();
        setIsOver(true);
      }}
      onDragLeave={() => setIsOver(false)}
      onDrop={drop}
      className={cn(
        "mx-auto mt-10 max-w-xl rounded-2xl border border-dashed p-6 transition-colors sm:p-10",
        isOver ? "border-teal bg-panel" : "border-line",
      )}
    >
      <h1 className="text-2xl font-bold tracking-tight text-balance">Open a Driftwatch report</h1>
      <p className="mt-2 max-w-prose text-muted">
        Drop a JSON report here, or choose one. The file stays on this device.
      </p>
      <code className="mt-4 block rounded-lg bg-panel p-3 font-mono text-[13px] break-words">
        driftwatch diff old.yaml new.yaml -o report.json
      </code>
      {problem && (
        <p role="alert" className="mt-4 flex gap-2 rounded-lg bg-breaking-wash p-3 text-breaking">
          <WarningOctagonIcon weight="duotone" size={20} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span className="min-w-0 break-words">The report could not be opened: {problem}.</span>
        </p>
      )}
      <input
        ref={input}
        type="file"
        accept=".json,application/json"
        aria-label="Report file"
        className="hidden"
        onChange={(event) => {
          const [file] = event.target.files ?? [];
          if (file) onFile(file);
          event.target.value = "";
        }}
      />
      <Button
        variant="solid"
        className="mt-6"
        disabled={isLoading}
        onClick={() => input.current?.click()}
      >
        {isLoading ? (
          <CircleNotchIcon weight="duotone" size={18} className="animate-spin" aria-hidden="true" />
        ) : (
          <FolderOpenIcon weight="duotone" size={18} aria-hidden="true" />
        )}
        {isLoading ? "Reading the report" : "Choose a report"}
      </Button>
    </section>
  );
}
