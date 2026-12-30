import { SystemStatus } from "@/components/system-status";

export default function HomePage() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-8 px-6 py-16">
      <header>
        <h1 className="text-3xl font-semibold">RepoMind</h1>
        <p className="mt-2 text-slate-400">
          Ask questions about your codebase. Everything runs on this machine.
        </p>
      </header>
      <SystemStatus />
    </main>
  );
}
