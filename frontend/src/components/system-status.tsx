"use client";

import { useEffect, useState } from "react";
import { fetchHealth, type Health } from "@/lib/api";

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "loaded"; health: Health };

function describeOllama({ ollama }: Health): string {
  if (!ollama.reachable) return ollama.error ?? "Not reachable";
  if (ollama.missing_models.length > 0) {
    return `Missing models: ${ollama.missing_models.join(", ")}`;
  }
  return "Ready";
}

export function SystemStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    fetchHealth(controller.signal)
      .then((health) => setState({ kind: "loaded", health }))
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        const message = error instanceof Error ? error.message : "Unknown error";
        setState({ kind: "error", message });
      });
    return () => controller.abort();
  }, []);

  return (
    <section
      aria-labelledby="status-heading"
      className="rounded-lg border border-slate-800 bg-slate-900 p-6"
    >
      <h2 id="status-heading" className="text-lg font-medium">
        System status
      </h2>
      <div aria-live="polite" className="mt-4 text-sm">
        {state.kind === "loading" && <p className="text-slate-400">Checking the backend…</p>}
        {state.kind === "error" && (
          <p className="text-red-400">Backend unavailable: {state.message}</p>
        )}
        {state.kind === "loaded" && (
          <dl className="grid grid-cols-[6rem_1fr] gap-y-2">
            <dt className="text-slate-400">Backend</dt>
            <dd>Running (v{state.health.version})</dd>
            <dt className="text-slate-400">Ollama</dt>
            <dd className={state.health.status === "ok" ? "text-emerald-400" : "text-amber-400"}>
              {describeOllama(state.health)}
            </dd>
          </dl>
        )}
      </div>
    </section>
  );
}
