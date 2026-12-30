const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export interface Health {
  status: "ok" | "degraded";
  version: string;
  ollama: {
    reachable: boolean;
    missing_models: string[];
    error: string | null;
  };
}

export async function fetchHealth(signal?: AbortSignal): Promise<Health> {
  const response = await fetch(`${API_URL}/api/health`, { cache: "no-store", signal });
  if (!response.ok) {
    throw new Error(`The backend returned HTTP ${response.status}`);
  }
  return (await response.json()) as Health;
}
