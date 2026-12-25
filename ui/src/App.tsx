import { FolderOpenIcon, MoonIcon, SunIcon } from "@phosphor-icons/react";
import { useEffect, useLayoutEffect, useState } from "react";
import { Button } from "./components/Button";
import { Logo } from "./components/Logo";
import { OpenReport } from "./components/OpenReport";
import { ReportView } from "./components/ReportView";
import { parseReport, type Report } from "./lib/report";

type View =
  | { kind: "open"; problem: string | null }
  | { kind: "loading" }
  | { kind: "report"; report: Report; id: number };

type Theme = "light" | "dark";

function viewOf(source: string): View {
  const parsed = parseReport(source);
  return parsed.ok
    ? { kind: "report", report: parsed.report, id: Date.now() }
    : { kind: "open", problem: parsed.problem };
}

function firstView(): View {
  const embedded = document.getElementById("driftwatch-report")?.textContent.trim() ?? "";
  if (embedded === "" || embedded.startsWith("__")) return { kind: "open", problem: null };
  return viewOf(embedded);
}

function preferredTheme(): Theme {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function App() {
  const [view, setView] = useState(firstView);
  const [theme, setTheme] = useState(preferredTheme);

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  useEffect(() => {
    document.title =
      view.kind === "report"
        ? `${view.report.passed ? "Passed" : "Failed"}: ${view.report.new.title || view.report.new.file}`
        : "Driftwatch report";
  }, [view]);

  async function openFile(file: File) {
    setView({ kind: "loading" });
    try {
      setView(viewOf(await file.text()));
    } catch {
      setView({ kind: "open", problem: "the file could not be read" });
    }
  }

  const nextTheme = theme === "dark" ? "light" : "dark";
  const ThemeIcon = theme === "dark" ? SunIcon : MoonIcon;
  return (
    <>
      <div className="border-b border-line">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-2 px-4">
          <Logo className="size-8" />
          <span className="flex-1 text-lg font-bold tracking-tight">Driftwatch</span>
          {view.kind === "report" && (
            <Button
              variant="icon"
              aria-label="Open another report"
              title="Open another report"
              onClick={() => setView({ kind: "open", problem: null })}
            >
              <FolderOpenIcon weight="duotone" size={20} aria-hidden="true" />
            </Button>
          )}
          <Button
            variant="icon"
            aria-label={`Use the ${nextTheme} theme`}
            title={`Use the ${nextTheme} theme`}
            onClick={() => setTheme(nextTheme)}
          >
            <ThemeIcon weight="duotone" size={20} aria-hidden="true" />
          </Button>
        </div>
      </div>
      {view.kind === "report" ? (
        <ReportView key={view.id} report={view.report} />
      ) : (
        <main className="px-4 pb-16">
          <OpenReport
            isLoading={view.kind === "loading"}
            problem={view.kind === "open" ? view.problem : null}
            onFile={(file) => void openFile(file)}
          />
        </main>
      )}
    </>
  );
}
