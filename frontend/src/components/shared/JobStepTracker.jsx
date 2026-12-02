import { FiCheck, FiPause } from 'react-icons/fi';

// Step tracker for a job (Admin Dashboard "Technician Job Progress", client Request Detail).
// `showDetail` adds the times under each step and the plain-words line about the current step.
// Step tracker: which recorded job status puts the job on which step.
const SERVICE_STEPS = [
  { label: 'Scheduled', statuses: ['Not Started', 'For Inspection', 'Inspection Completed', 'Awaiting Materials', 'Ready for Service'] },
  { label: 'On the way', statuses: ['Navigating'] },
  { label: 'On site', statuses: ['Arrived on Site'] },
  { label: 'Working', statuses: ['In Progress'] },
  { label: 'Done', statuses: ['Completed', 'Turned Over / Accepted'] },
];
const INSPECTION_STEPS = [
  { label: 'Scheduled', statuses: ['Not Started', 'For Inspection'] },
  { label: 'On the way', statuses: ['Navigating'] },
  { label: 'On site', statuses: ['Arrived on Site'] },
  { label: 'Inspecting', statuses: ['In Progress'] },
  { label: 'Report sent', statuses: ['Inspection Completed', 'Completed', 'Turned Over / Accepted'] },
];

// How far the line after the current step is filled: the technician's reported share of the
// "Working" stage (the server maps 0-100% reported onto 70-99), otherwise a short start.
const nextLineFill = (job, steps, currentIndex) => {
  if (currentIndex >= steps.length - 1) return 1;
  if (job.progress_basis === 'technician_report' && steps[currentIndex].statuses.includes('In Progress')) {
    return Math.min(Math.max((Number(job.progress) - 70) / 29, 0.05), 1);
  }
  return 0.35;
};

const isToday = (date) => date.toDateString() === new Date().toDateString();
// "9:46 AM" today, "Dec 1" on another day.
const formatStepTime = (value) => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return isToday(date)
    ? date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    : date.toLocaleDateString([], { month: 'short', day: 'numeric' });
};
// A calendar date ("2026-12-18") read as a local date.
const formatDay = (value) => {
  const match = String(value || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!match) return '';
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
    .toLocaleDateString([], { month: 'short', day: 'numeric' });
};
const SLOT_LABELS = { morning: 'AM', afternoon: 'PM', whole_day: 'all day' };
const minutesSince = (value) => {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return null;
  return Math.max(Math.round((Date.now() - date.getTime()) / 60000), 0);
};
const formatDuration = (minutes) => {
  if (minutes === null) return '';
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h ${minutes % 60 ? `${minutes % 60} min` : ''}`.trim();
  return `${Math.floor(hours / 24)} days`;
};

// When a step was reached: the latest recorded time of any of its statuses.
const stepTime = (job, step) => {
  const times = job.status_times || {};
  return step.statuses
    .map((status) => times[status])
    .filter(Boolean)
    .sort()
    .pop() || '';
};

// One line about where the job is now, in plain words.
const currentStepDetail = (job, step, paused) => {
  const since = stepTime(job, step);
  const sinceText = since ? formatStepTime(since) : '';
  const elapsed = formatDuration(minutesSince(since));
  const report = job.latest_report;
  if (paused) {
    const heldAt = (job.status_times || {})['On Hold'];
    return `Paused at "${step.label}"${heldAt ? ` since ${formatStepTime(heldAt)}` : ''}.`;
  }
  if (step.statuses.includes('Navigating')) return `Travelling to the site${sinceText ? ` since ${sinceText}` : ''}${elapsed ? ` (${elapsed})` : ''}.`;
  if (step.statuses.includes('Arrived on Site')) return `On site${sinceText ? ` since ${sinceText}` : ''}${elapsed ? ` (${elapsed})` : ''}; work not started yet.`;
  if (step.statuses.includes('In Progress')) {
    const base = `Working${sinceText ? ` since ${sinceText}` : ''}${elapsed ? ` (${elapsed})` : ''}`;
    if (!report) return `${base}. No progress report yet.`;
    const percent = report.percent !== null && report.percent !== undefined ? ` · ${report.percent}% done` : '';
    const note = report.note ? ` "${report.note}"` : '';
    return `${base}. Last report ${formatStepTime(report.at)}:${note}${percent}`;
  }
  if (step.label === 'Scheduled') {
    const day = formatDay(job.scheduled_date);
    const slot = SLOT_LABELS[job.scheduled_time_slot] || '';
    return day ? `Visit on ${day}${slot ? ` (${slot})` : ''}; the technician has not left yet.` : 'Waiting for the visit.';
  }
  return sinceText ? `${step.label} at ${sinceText}.` : '';
};

export default function JobStepTracker({ job, showDetail = true }) {
  const steps = job.progress_track === 'inspection' ? INSPECTION_STEPS : SERVICE_STEPS;
  const paused = Boolean(job.progress_paused || job.status === 'On Hold');
  // A paused job sits on the stage it reached before the hold; otherwise the live status decides.
  const stageStatus = paused ? (job.progress_stage_status || job.status) : job.status;
  const found = steps.findIndex((step) => step.statuses.includes(stageStatus));
  const currentIndex = found === -1 ? 0 : found;
  const fill = nextLineFill(job, steps, currentIndex);
  const active = paused ? 'bg-amber-500' : 'bg-brand-600';
  const activeText = paused ? 'text-amber-700' : 'text-slate-900';
  const detail = currentStepDetail(job, steps[currentIndex], paused);

  return (
    <>
    <ol
      className="grid"
      style={{ gridTemplateColumns: `repeat(${steps.length}, minmax(0, 1fr))` }}
      aria-label={`Job steps: ${steps[currentIndex].label}${paused ? ' (paused)' : ''}`}
    >
      {steps.map((step, index) => {
        const reached = index <= currentIndex;
        const isCurrent = index === currentIndex;
        const lineFill = index < currentIndex ? 1 : index === currentIndex ? fill : 0;
        return (
          <li key={step.label} aria-current={isCurrent ? 'step' : undefined} className="relative flex flex-col items-center text-center">
            {index < steps.length - 1 ? (
              <span className="absolute left-1/2 top-[11px] h-1 w-full rounded-full bg-slate-200" aria-hidden="true">
                <span className={`block h-full rounded-full ${active}`} style={{ width: `${lineFill * 100}%` }} />
              </span>
            ) : null}
            <span
              className={`relative z-10 flex h-6 w-6 items-center justify-center rounded-full ${
                reached ? `${active} text-white` : 'border-2 border-slate-300 bg-white'
              }`}
              aria-hidden="true"
            >
              {reached ? (isCurrent && paused ? <FiPause size={12} /> : <FiCheck size={13} strokeWidth={3} />) : null}
            </span>
            <span className={`mt-1.5 px-0.5 text-[11px] leading-tight sm:text-xs ${
              isCurrent ? `font-bold ${activeText}` : reached ? 'text-slate-700' : 'text-slate-400'
            }`}
            >
              {step.label}
              {isCurrent && paused ? <span className="block font-semibold text-amber-700">Paused</span> : null}
            </span>
            {(() => {
              const when = !showDetail ? '' : index === 0 ? formatDay(job.scheduled_date) : reached ? formatStepTime(stepTime(job, step)) : '';
              return when ? <span className="mt-0.5 text-[10px] tabular-nums text-slate-500 sm:text-[11px]">{when}</span> : null;
            })()}
          </li>
        );
      })}
    </ol>
    {showDetail && detail ? (
      <p className={`mt-3 rounded-lg px-3 py-2 text-xs ${paused ? 'bg-amber-50 text-amber-900' : 'bg-slate-50 text-slate-700'}`}>
        {detail}
      </p>
    ) : null}
    </>
  );
}

