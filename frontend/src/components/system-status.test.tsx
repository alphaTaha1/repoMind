import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SystemStatus } from "@/components/system-status";
import type { Health } from "@/lib/api";

function mockHealth(ollama: Partial<Health["ollama"]>, status: Health["status"] = "degraded") {
  const body: Health = {
    status,
    version: "0.1.0",
    ollama: { reachable: true, missing_models: [], error: null, ...ollama },
  };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(body)));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SystemStatus", () => {
  it("shows that everything is ready", async () => {
    mockHealth({}, "ok");
    render(<SystemStatus />);
    expect(await screen.findByText("Ready")).toBeDefined();
    expect(screen.getByText("Running (v0.1.0)")).toBeDefined();
  });

  it("names missing models", async () => {
    mockHealth({ missing_models: ["nomic-embed-text"] });
    render(<SystemStatus />);
    expect(await screen.findByText("Missing models: nomic-embed-text")).toBeDefined();
  });

  it("shows why Ollama is unreachable", async () => {
    mockHealth({ reachable: false, error: "Cannot reach Ollama (ConnectError)" });
    render(<SystemStatus />);
    expect(await screen.findByText("Cannot reach Ollama (ConnectError)")).toBeDefined();
  });

  it("reports backend HTTP errors", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 503 })));
    render(<SystemStatus />);
    expect(
      await screen.findByText("Backend unavailable: The backend returned HTTP 503"),
    ).toBeDefined();
  });

  it("reports a stopped backend", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    render(<SystemStatus />);
    expect(await screen.findByText("Backend unavailable: Failed to fetch")).toBeDefined();
  });
});
