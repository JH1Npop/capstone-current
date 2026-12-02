import {
  FiAlertTriangle, FiCalendar, FiCheckCircle, FiClipboard, FiClock, FiCreditCard, FiFileText,
  FiHome, FiInbox, FiMapPin, FiPackage, FiRepeat, FiTool, FiTrendingUp, FiX,
} from 'react-icons/fi';

// How each kind of event looks. Status changes keep the status badge; the rest get a labelled chip.
const KIND_STYLES = {
  status: { icon: FiClock, dot: 'bg-brand-50 text-brand-600 ring-brand-100' },
  progress: { icon: FiTrendingUp, dot: 'bg-indigo-50 text-indigo-600 ring-indigo-100', chip: 'bg-indigo-50 text-indigo-700 ring-indigo-200' },
  request: { icon: FiInbox, dot: 'bg-slate-100 text-slate-600 ring-slate-200', chip: 'bg-slate-100 text-slate-700 ring-slate-200', label: 'Request' },
  quotation: { icon: FiFileText, dot: 'bg-violet-50 text-violet-600 ring-violet-100', chip: 'bg-violet-50 text-violet-700 ring-violet-200', label: 'Quotation' },
  payment: { icon: FiCreditCard, dot: 'bg-emerald-50 text-emerald-600 ring-emerald-100', chip: 'bg-emerald-50 text-emerald-700 ring-emerald-200', label: 'Payment' },
  sales: { icon: FiCheckCircle, dot: 'bg-emerald-50 text-emerald-600 ring-emerald-100', chip: 'bg-emerald-50 text-emerald-700 ring-emerald-200', label: 'Purchase record' },
  handover: { icon: FiHome, dot: 'bg-teal-50 text-teal-600 ring-teal-100', chip: 'bg-teal-50 text-teal-700 ring-teal-200', label: 'Handover' },
  inspection: { icon: FiClipboard, dot: 'bg-purple-50 text-purple-600 ring-purple-100', chip: 'bg-purple-50 text-purple-700 ring-purple-200', label: 'Inspection' },
  reschedule: { icon: FiCalendar, dot: 'bg-amber-50 text-amber-600 ring-amber-100', chip: 'bg-amber-50 text-amber-800 ring-amber-200', label: 'Reschedule' },
  equipment: { icon: FiPackage, dot: 'bg-sky-50 text-sky-600 ring-sky-100', chip: 'bg-sky-50 text-sky-700 ring-sky-200', label: 'Equipment' },
  arrival: { icon: FiMapPin, dot: 'bg-red-50 text-red-600 ring-red-100', chip: 'bg-red-50 text-red-700 ring-red-200', label: 'Arrival check' },
  after_sales: { icon: FiTool, dot: 'bg-orange-50 text-orange-600 ring-orange-100', chip: 'bg-orange-50 text-orange-700 ring-orange-200', label: 'After-sales' },
  maintenance: { icon: FiRepeat, dot: 'bg-cyan-50 text-cyan-600 ring-cyan-100', chip: 'bg-cyan-50 text-cyan-700 ring-cyan-200', label: 'Maintenance' },
};
const styleForKind = (kind) => KIND_STYLES[kind] || KIND_STYLES.status;
import StatusBadge from '../ui/StatusBadge';
import { ListSkeleton } from '../ui/LoadingSkeleton';
import { formatTicketId } from '../../utils/roleIds';
import useEscapeKey from '../../hooks/useEscapeKey';

const formatTimelineDate = (value) => {
  if (!value) return '-';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '-';
  return date.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit'
  });
};

const displayText = (value, fallback) => {
  if (value === null || value === undefined || value === '') return fallback;
  if (typeof value === 'string' || typeof value === 'number') return String(value);
  if (Array.isArray(value)) return value.map((item) => displayText(item, '')).filter(Boolean).join(', ') || fallback;
  if (typeof value === 'object') {
    return value.full_name || value.name || value.username || value.email || fallback;
  }
  return fallback;
};

const SummaryPill = ({ label, value }) => (
  <div className="rounded-2xl border border-surface-200 bg-white px-3 py-2 shadow-sm">
    <div className="text-xs font-semibold uppercase tracking-[0.18em] text-slate-500">{label}</div>
    <div className="mt-1 truncate text-sm font-semibold text-slate-900">{value}</div>
  </div>
);

export default function TicketTimelineModal({ ticket, events = [], loading = false, error = '', onClose }) {
  useEscapeKey(Boolean(ticket), onClose);
  if (!ticket) return null;

  const ticketId = ticket.ticket_id || ticket.ticketId || ticket.id;
  const serviceName = displayText(ticket.service_type_name || ticket.service || ticket.service_type, 'Service');
  const clientName = displayText(ticket.clientFullname || ticket.client, 'Client');

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
      <div role="dialog" aria-modal="true" aria-labelledby="ticket-timeline-title" className="w-full max-w-3xl overflow-hidden rounded-xl bg-white shadow-lg">
        <div className="flex items-start justify-between border-b border-slate-100 px-6 py-5">
          <div className="min-w-0">
            <h2 id="ticket-timeline-title" className="text-xl font-bold text-slate-900">{formatTicketId(ticketId)}</h2>
            <p className="mt-1 text-sm text-slate-600">
              {serviceName} for {clientName}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-2 text-slate-400 transition hover:bg-slate-50 hover:text-slate-600"
            aria-label="Close timeline dialog"
          >
            <FiX size={20} />
          </button>
        </div>

        <div className="max-h-[72vh] overflow-y-auto p-6">
          {error && (
            <div className="mb-4 rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
              {error}
            </div>
          )}

          <div className="mb-5 grid gap-3 sm:grid-cols-3">
            <SummaryPill label="Ticket" value={formatTicketId(ticketId)} />
            <SummaryPill label="Client" value={clientName} />
            <SummaryPill label="Service" value={serviceName} />
          </div>

          {loading ? (
            <ListSkeleton rows={4} compact />
          ) : events.length === 0 ? (
            <div className="rounded-3xl border border-dashed border-surface-200 bg-surface-50 p-8 text-center text-sm text-slate-500">
              No timeline events have been recorded for this ticket yet.
            </div>
          ) : (
            <ol className="space-y-4">
              {events.map((event, index) => {
                const style = styleForKind(event.kind);
                const Icon = event.tone === 'bad' ? FiAlertTriangle : style.icon;
                const isStatus = !event.kind || event.kind === 'status';
                return (
                <li key={event.id || `${event.status}-${event.timestamp}-${index}`} className="relative pl-10">
                  <span className={`absolute left-0 top-1 flex h-7 w-7 items-center justify-center rounded-full ring-1 ${style.dot}`}>
                    <Icon size={13} aria-hidden="true" />
                  </span>
                  {index < events.length - 1 && (
                    <span className="absolute left-[13px] top-8 h-[calc(100%+0.5rem)] w-px bg-surface-200" />
                  )}
                  <article className={`rounded-3xl border bg-white p-4 shadow-sm ${event.tone === 'bad' ? 'border-red-200' : 'border-surface-200'}`}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      {event.kind === 'progress' ? (
                        <span className="inline-flex rounded-full bg-indigo-50 px-2.5 py-1 text-xs font-semibold text-indigo-700 ring-1 ring-inset ring-indigo-200">
                          Progress update{event.percent !== null && event.percent !== undefined ? ` · ${event.percent}% done` : ''}
                        </span>
                      ) : isStatus ? (
                        <StatusBadge status={event.status} size="sm" />
                      ) : (
                        <span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ring-inset ${style.chip}`}>
                          {style.label}
                        </span>
                      )}
                      <span className="text-xs font-medium text-slate-500">{formatTimelineDate(event.timestamp)}</span>
                    </div>
                    {!isStatus && event.kind !== 'progress' && event.title ? (
                      <p className="mt-3 text-sm font-semibold text-slate-900">{event.title}</p>
                    ) : null}
                    {event.actor ? (
                      <p className={`${!isStatus && event.kind !== 'progress' ? 'mt-0.5 text-xs font-medium text-slate-500' : 'mt-3 text-sm font-semibold text-slate-900'}`}>{event.actor}</p>
                    ) : null}
                    {event.notes && (
                      <p className="mt-1 whitespace-pre-wrap text-sm leading-6 text-slate-600">{event.notes}</p>
                    )}
                    {event.kind === 'progress' && event.photos?.length ? (
                      <div className="mt-3 grid grid-cols-3 gap-2">
                        {event.photos.map((url, photoIndex) => (
                          <a key={url} href={url} target="_blank" rel="noopener noreferrer" aria-label={`Open progress photo ${photoIndex + 1}`} className="block aspect-square overflow-hidden rounded-lg border border-slate-200 bg-slate-50">
                            <img src={url} alt={`Progress photo ${photoIndex + 1}`} className="h-full w-full object-cover" />
                          </a>
                        ))}
                      </div>
                    ) : null}
                  </article>
                </li>
                );
              })}
            </ol>
          )}
        </div>
      </div>
    </div>
  );
}
