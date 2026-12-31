export default function PhasePlaceholderPage({ title, phase, description }) {
  return (
    <div className="mx-auto max-w-3xl">
      <div className="card-surface p-8">
        <span className="inline-flex rounded-full bg-indigo-500/10 px-3 py-1 text-xs font-medium text-indigo-300 ring-1 ring-indigo-500/30">
          Scheduled for {phase}
        </span>
        <h2 className="mt-4 text-xl font-semibold text-slate-100">{title}</h2>
        <p className="mt-2 text-sm text-slate-400">{description}</p>
        <p className="mt-4 text-xs text-slate-500">
          No mock or placeholder metrics are shown here. Real backend data will populate this view once {phase} is implemented.
        </p>
      </div>
    </div>
  );
}
