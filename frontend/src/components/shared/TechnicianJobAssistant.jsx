import { useEffect, useMemo, useRef, useState } from 'react';
import { FiMessageCircle, FiRefreshCw, FiRotateCcw, FiSend, FiX } from 'react-icons/fi';
import { useLocation, useNavigate } from 'react-router-dom';
import { fetchTechnicianJobs } from '../../api/technician';
import DraggableAssistantButton from './DraggableAssistantButton';

// A rule-based helper: it answers only from the signed-in technician's own jobs (the same list
// the Jobs page loads) and from fixed how-to guidance. It never calls an AI service.

const BASE_QUESTIONS = [
  "What's my next job?",
  'How many jobs do I have today?',
  'What do I still need to finish?',
  'How does arrival check-in work?',
  'What if I lose internet?',
];

const PAGE_CONTEXT = [
  { prefix: '/technician/my-jobs', label: 'Jobs', questions: ['What do I still need to finish?', 'How do I request more equipment?'] },
  { prefix: '/technician/schedule', label: 'Schedule', questions: ["What's my next job?", 'How many jobs do I have today?'] },
  { prefix: '/technician/checklist', label: 'Checklist', questions: ['What do I still need to finish?', 'How do I upload proof photos?'] },
  { prefix: '/technician/inspection-checklist', label: 'Inspection Checklist', questions: ['How do I submit an inspection?', 'What do I still need to finish?'] },
  { prefix: '/technician/messages', label: 'Messages', questions: ['How do I message the office?'] },
  { prefix: '/technician/job-history', label: 'Job History', questions: ['How many jobs did I finish?'] },
  { prefix: '/technician/dashboard', label: 'Dashboard', questions: ["What's my next job?", 'How many jobs do I have today?'] },
];

const CLOSED = new Set(['completed', 'turned_over_accepted', 'cancelled', 'canceled']);
const DONE = new Set(['completed', 'turned_over_accepted']);
const STATUS_LABELS = {
  not_started: 'Not Started',
  for_inspection: 'For Inspection',
  inspection_completed: 'Inspection Completed',
  ready_for_service: 'Ready for Service',
  awaiting_materials: 'Awaiting Materials',
  navigating: 'Navigating',
  arrived_on_site: 'Arrived on Site',
  in_progress: 'In Progress',
  completed: 'Completed',
  turned_over_accepted: 'Turned Over / Accepted',
  on_hold: 'On Hold',
  cancelled: 'Cancelled',
};

const statusKey = (value) => String(value || '').toLowerCase().replace(/[^a-z]+/g, '_').replace(/^_+|_+$/g, '');
const statusLabel = (value) => STATUS_LABELS[statusKey(value)] || String(value || 'Unknown');
const containsAny = (text, terms) => terms.some((term) => text.includes(term));
const localDateKey = (date = new Date()) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
const dateKey = (value) => String(value || '').slice(0, 10);

const formatDate = (value) => {
  const key = dateKey(value);
  if (!key) return 'no date set';
  const parsed = new Date(`${key}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return key;
  return parsed.toLocaleDateString('en-PH', { weekday: 'short', month: 'short', day: 'numeric' });
};

const jobTime = (job) => {
  if (job.scheduledTime) return String(job.scheduledTime).slice(0, 5);
  if (job.scheduledTimeSlot) return job.scheduledTimeSlot.charAt(0).toUpperCase() + job.scheduledTimeSlot.slice(1);
  return 'time to be confirmed';
};

const jobCode = (job) => job.ticketCode || `TKT-${String(job.ticketId).padStart(4, '0')}`;
const jobPath = (job) => `/technician/my-jobs?ticketId=${job.ticketId}`;
const clientName = (job) => job.client?.full_name || 'the client';

const jobLine = (job) => `${jobCode(job)} · ${job.service} for ${clientName(job)} · ${formatDate(job.scheduledDate)}, ${jobTime(job)} · ${statusLabel(job.status)}${job.address ? ` · ${job.address}` : ''}`;

const byScheduleAsc = (left, right) => `${dateKey(left.scheduledDate)} ${left.scheduledTime || ''}`.localeCompare(`${dateKey(right.scheduledDate)} ${right.scheduledTime || ''}`);

// Lists what is still open on a job, using only what the job record shows.
const remainingWork = (job) => {
  const key = statusKey(job.status);
  const steps = [];
  if (['not_started', 'ready_for_service', 'for_inspection'].includes(key)) steps.push('start navigation and check in on arrival');
  if (key === 'navigating') steps.push('check in when you reach the site');
  if (key === 'awaiting_materials') steps.push('wait for the office to release the materials');
  if (key === 'on_hold') steps.push('the job is on hold; wait for the office before resuming');
  if (job.checklistTotalSteps > 0 && !job.checklistCompleted) {
    steps.push(`finish the checklist (${job.checklistCompletedSteps} of ${job.checklistTotalSteps} steps done)`);
  }
  if (key === 'arrived_on_site') steps.push('start the job');
  if (['arrived_on_site', 'in_progress'].includes(key)) {
    steps.push(job.assignmentRole === 'lead'
      ? 'upload completion proof photos and notes, then mark the job finished'
      : 'help finish the work; only the lead technician can mark the job finished');
  }
  return steps;
};

const response = (text, actions = []) => ({ text, actions });

export const buildTechnicianAnswer = (question, jobs, available, today = localDateKey()) => {
  const normalized = question.toLowerCase().trim();
  const openJobs = jobs.filter((job) => !CLOSED.has(statusKey(job.status)));
  const upcoming = openJobs.filter((job) => dateKey(job.scheduledDate) >= today).sort(byScheduleAsc);
  const todays = openJobs.filter((job) => dateKey(job.scheduledDate) === today).sort(byScheduleAsc);
  const overdue = openJobs.filter((job) => job.scheduledDate && dateKey(job.scheduledDate) < today).sort(byScheduleAsc);
  const ticketMatch = question.match(/(?:tkt|ticket|job)[\s#-]*(\d+)/i);
  const referenced = ticketMatch ? jobs.find((job) => Number(job.ticketId) === Number(ticketMatch[1])) : null;
  const needsJobs = (text, actions) => (available ? null : response(text, actions));

  if (containsAny(normalized, ['password', 'api key', 'secret', 'token', 'credential', 'other technician', 'another technician', 'all clients'])) {
    return response('I cannot show passwords, keys, or other people’s records. I only use the jobs assigned to your own account.', [{ label: 'Open profile', path: '/technician/profile' }]);
  }

  if (containsAny(normalized, ['fire', 'smoke', 'sparking', 'electric shock', 'electrocut', 'injur', 'emergency', 'unsafe'])) {
    return response('Stop work and move everyone to a safe distance. Do not touch damaged electrical, battery, or solar equipment. Call local emergency services if anyone is hurt or there is fire, then tell the office. Put the job on hold rather than finishing it.', [{ label: 'Message the office', path: '/technician/messages' }]);
  }

  if (referenced) {
    const steps = remainingWork(referenced);
    const phone = referenced.client?.phone ? ` Client phone: ${referenced.client.phone}.` : '';
    return response(`${jobLine(referenced)}.${phone}${steps.length ? ` Still to do: ${steps.join('; ')}.` : ''}`, [{ label: `Open ${jobCode(referenced)}`, path: jobPath(referenced) }]);
  }
  if (ticketMatch && available) {
    return response('That ticket is not in your assigned jobs. Check the number on your Jobs page, or ask the office if it should be assigned to you.', [{ label: 'Open my jobs', path: '/technician/my-jobs' }]);
  }

  if (containsAny(normalized, ['next job', 'next visit', 'where do i go', 'where am i going', 'upcoming'])) {
    const missing = needsJobs('I could not load your jobs. Use Refresh, or open your Jobs page.', [{ label: 'Open my jobs', path: '/technician/my-jobs' }]);
    if (missing) return missing;
    const next = upcoming[0];
    if (!next) return response(overdue.length ? `You have no upcoming jobs, but ${overdue.length} open ${overdue.length === 1 ? 'job is' : 'jobs are'} past the scheduled date. Check with the office.` : 'You have no upcoming jobs assigned right now.', [{ label: 'Open my schedule', path: '/technician/schedule' }]);
    const actions = [{ label: `Open ${jobCode(next)}`, path: jobPath(next) }];
    if (next.latitude != null && next.longitude != null) actions.push({ label: 'Navigate', path: `/technician/map-navigation?ticketId=${next.ticketId}` });
    return response(`Your next job: ${jobLine(next)}.`, actions);
  }

  if (containsAny(normalized, ['did i finish', 'did i complete', 'have i finished', 'jobs finished', 'completed jobs', 'done jobs'])) {
    const missing = needsJobs('I could not load your jobs. Open Job History instead.', [{ label: 'Open job history', path: '/technician/job-history' }]);
    if (missing) return missing;
    const done = jobs.filter((job) => DONE.has(statusKey(job.status)));
    return response(`${done.length} of your assigned jobs ${done.length === 1 ? 'is' : 'are'} finished. Job History has the full list with dates.`, [{ label: 'Open job history', path: '/technician/job-history' }]);
  }

  if (containsAny(normalized, ['today', 'how many jobs', 'my jobs', 'workload'])) {
    const missing = needsJobs('I could not load your jobs. Use Refresh, or open your Schedule.', [{ label: 'Open my schedule', path: '/technician/schedule' }]);
    if (missing) return missing;
    const lines = todays.slice(0, 5).map((job) => `• ${jobLine(job)}`).join('\n');
    const overdueNote = overdue.length ? `\n${overdue.length} older open ${overdue.length === 1 ? 'job is' : 'jobs are'} past the scheduled date.` : '';
    return response(`You have ${todays.length} ${todays.length === 1 ? 'job' : 'jobs'} today and ${openJobs.length} open in total.${lines ? `\n${lines}` : ''}${overdueNote}`, [{ label: 'Open my schedule', path: '/technician/schedule' }]);
  }

  if (containsAny(normalized, ['still need', 'finish', 'left to do', 'remaining', 'what to do', 'unfinished'])) {
    const missing = needsJobs('I could not load your jobs. Use Refresh, or open your Jobs page.', [{ label: 'Open my jobs', path: '/technician/my-jobs' }]);
    if (missing) return missing;
    const withWork = [...openJobs].sort(byScheduleAsc).map((job) => [job, remainingWork(job)]).filter(([, steps]) => steps.length).slice(0, 3);
    if (!withWork.length) return response('Nothing is waiting on you: none of your open jobs has an unfinished step I can see.', [{ label: 'Open my jobs', path: '/technician/my-jobs' }]);
    return response(withWork.map(([job, steps]) => `${jobCode(job)} (${job.service}): ${steps.join('; ')}.`).join('\n'), withWork.map(([job]) => ({ label: `Open ${jobCode(job)}`, path: jobPath(job) })));
  }

  if (containsAny(normalized, ['arrival', 'arrive', 'check in', 'check-in', 'gps', 'location'])) {
    return response('Start navigation from the job, then tap the arrival button when you reach the site. Your phone’s GPS must place you within the arrival distance the office set, and you must check in before you can start the job. If GPS cannot confirm you (weak signal, wrong pin), stay on site and message the office: they can confirm your arrival from their side.', [{ label: 'Open my jobs', path: '/technician/my-jobs' }, { label: 'Message the office', path: '/technician/messages' }]);
  }

  if (containsAny(normalized, ['offline', 'internet', 'no signal', 'no connection', 'sync'])) {
    return response('If you lose internet, keep working: field updates you record are saved on this phone and shown in the offline queue banner at the top. They are sent automatically when the connection returns. Do not clear the browser data or log out until the queue is empty.');
  }

  if (containsAny(normalized, ['equipment', 'material', 'stock', 'parts', 'return'])) {
    if (containsAny(normalized, ['return'])) {
      return response('After the job, open it and request an equipment return for the unused items, with their condition. The office verifies the return before the stock is restored.', [{ label: 'Open my jobs', path: '/technician/my-jobs' }]);
    }
    return response('Open the job and request additional equipment, choosing the items and quantities. You can pause the job while you wait; the office reviews and releases the stock.', [{ label: 'Open my jobs', path: '/technician/my-jobs' }]);
  }

  if (containsAny(normalized, ['inspection'])) {
    return response('For an inspection job, open the Inspection Checklist, record the site findings and remarks, add the required photos, then submit. The office uses it to prepare the quotation and the installation job.', [{ label: 'Open inspection checklist', path: '/technician/inspection-checklist' }]);
  }

  if (containsAny(normalized, ['proof', 'photo', 'picture', 'upload', 'checklist'])) {
    return response('Open the Checklist for the job, tick each completed procedure, then upload the completion proof photos and notes. A job cannot be finished until the checklist and proof are in, and only the lead technician can mark it finished.', [{ label: 'Open checklist', path: '/technician/checklist' }]);
  }

  if (containsAny(normalized, ['message', 'office', 'contact', 'admin', 'call'])) {
    return response('Use Messages to reach the office or your crew. For a specific job, mention its ticket number (for example TKT-0012) so the office can find it quickly.', [{ label: 'Open messages', path: '/technician/messages' }]);
  }

  if (containsAny(normalized, ['client', 'phone', 'customer'])) {
    const missing = needsJobs('I could not load your jobs. Open the job to see the client details.', [{ label: 'Open my jobs', path: '/technician/my-jobs' }]);
    if (missing) return missing;
    const next = upcoming[0];
    if (!next) return response('You have no upcoming job, so there is no client to show.');
    return response(`Your next client is ${clientName(next)}${next.client?.phone ? `, phone ${next.client.phone}` : ''}, for ${jobCode(next)} at ${next.address || 'the address on the job'}.`, [{ label: `Open ${jobCode(next)}`, path: jobPath(next) }]);
  }

  if (containsAny(normalized, ['what can you do', 'help', 'assistant'])) {
    return response('I read your own assigned jobs and explain the field steps: your next job, today’s jobs, what is left on a job, arrival check-in, offline work, equipment requests and returns, checklists and proof photos, and messaging the office. I cannot change any job.');
  }

  return response('I did not match that question. Ask about your next job, today’s jobs, what is left to finish, a ticket number (TKT-0012), arrival check-in, offline work, equipment, checklists, or messaging the office.', [{ label: 'Open my jobs', path: '/technician/my-jobs' }]);
};

const initialMessages = [{ sender: 'assistant', text: 'Hi! I can tell you about your assigned jobs and explain the field steps. I cannot change any job.' }];

export default function TechnicianJobAssistant() {
  const navigate = useNavigate();
  const location = useLocation();
  const messageListRef = useRef(null);
  const inputRef = useRef(null);
  const [isOpen, setIsOpen] = useState(false);
  const [input, setInput] = useState('');
  const [jobs, setJobs] = useState([]);
  const [available, setAvailable] = useState(false);
  const [loading, setLoading] = useState(false);
  const [dataLoaded, setDataLoaded] = useState(false);
  const [lastUpdated, setLastUpdated] = useState(null);
  const [messages, setMessages] = useState(initialMessages);

  const pageContext = useMemo(() => PAGE_CONTEXT.find((entry) => location.pathname.startsWith(entry.prefix)) || { label: 'Technician Workspace', questions: [] }, [location.pathname]);
  const quickQuestions = useMemo(() => [...new Set([...pageContext.questions, ...BASE_QUESTIONS])].slice(0, 6), [pageContext]);

  const loadJobs = async () => {
    setLoading(true);
    try {
      setJobs(await fetchTechnicianJobs());
      setAvailable(true);
    } catch {
      setJobs([]);
      setAvailable(false);
    }
    setLastUpdated(new Date());
    setDataLoaded(true);
    setLoading(false);
  };

  useEffect(() => {
    if (isOpen && !dataLoaded && !loading) loadJobs();
  }, [isOpen, dataLoaded, loading]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (messageListRef.current) messageListRef.current.scrollTop = messageListRef.current.scrollHeight;
  }, [messages, loading]);

  useEffect(() => {
    if (!isOpen) return undefined;
    const closeOnEscape = (event) => { if (event.key === 'Escape') setIsOpen(false); };
    document.addEventListener('keydown', closeOnEscape);
    return () => document.removeEventListener('keydown', closeOnEscape);
  }, [isOpen]);

  const askQuestion = (question) => {
    const text = String(question || '').trim();
    if (!text || loading || !dataLoaded) return;
    const answer = buildTechnicianAnswer(text, jobs, available);
    setMessages((current) => [...current, { sender: 'user', text }, { sender: 'assistant', ...answer }].slice(-20));
    setInput('');
  };

  const followAction = (path) => { setIsOpen(false); navigate(path); };
  const resetConversation = () => {
    setMessages(initialMessages);
    setInput('');
    window.requestAnimationFrame(() => inputRef.current?.focus());
  };

  if (!isOpen) {
    return <DraggableAssistantButton ariaLabel="Open job helper" storageKey="afn:technician-assistant-position" onOpen={() => setIsOpen(true)}><FiMessageCircle size={24} /></DraggableAssistantButton>;
  }

  return (
    <section role="dialog" aria-modal="false" aria-labelledby="technician-assistant-title" className="fixed bottom-3 right-3 z-40 flex h-[min(540px,calc(100dvh-1.5rem))] w-[calc(100vw-1.5rem)] max-w-[31rem] flex-col rounded-2xl border border-slate-200 bg-white shadow-2xl shadow-slate-950/20 sm:bottom-6 sm:right-5 sm:h-[min(540px,calc(100dvh-3rem))] sm:w-[31rem] lg:bottom-8 lg:right-8">
      <div className="flex items-start gap-2 border-b border-slate-100 p-3 sm:gap-3 sm:p-4">
        <div className="grid h-11 w-11 flex-none place-items-center rounded-xl bg-brand-50 text-brand-600"><FiMessageCircle /></div>
        <div className="min-w-0 flex-1">
          <h2 id="technician-assistant-title" className="text-base font-semibold text-slate-900">Job Helper</h2>
          <p className="mt-0.5 truncate text-xs text-slate-500">Helping with {pageContext.label} · your jobs only</p>
          <p className={`mt-1 text-[0.7rem] font-medium ${dataLoaded && !available ? 'text-amber-700' : 'text-emerald-700'}`} role="status">{loading ? 'Loading your jobs…' : dataLoaded && !available ? 'Your jobs could not be loaded' : lastUpdated ? `Jobs checked ${lastUpdated.toLocaleTimeString('en-PH', { hour: 'numeric', minute: '2-digit' })}` : 'Preparing your jobs…'}</p>
        </div>
        <button type="button" onClick={resetConversation} className="grid h-11 w-11 flex-none place-items-center rounded-lg border border-slate-200 text-slate-500 transition hover:bg-slate-50 hover:text-slate-900" aria-label="Start a new job helper conversation"><FiRotateCcw /></button>
        <button type="button" onClick={loadJobs} disabled={loading} className="grid h-11 w-11 flex-none place-items-center rounded-lg border border-slate-200 text-slate-500 transition hover:bg-slate-50 hover:text-slate-900 disabled:opacity-60" aria-label="Refresh job helper data"><FiRefreshCw className={loading ? 'animate-spin' : ''} /></button>
        <button type="button" onClick={() => setIsOpen(false)} className="grid h-11 w-11 flex-none place-items-center rounded-lg border border-slate-200 text-slate-500 transition hover:bg-slate-50 hover:text-slate-900" aria-label="Close job helper"><FiX /></button>
      </div>

      <div className="flex min-h-0 flex-1 flex-col p-3 sm:p-4">
        <div className="flex shrink-0 gap-2 overflow-x-auto pb-1" aria-label="Suggested questions">
          {quickQuestions.map((question) => <button key={question} type="button" onClick={() => askQuestion(question)} disabled={!dataLoaded || loading} className="min-h-11 shrink-0 whitespace-nowrap rounded-full border border-slate-200 bg-slate-50 px-3 py-1.5 text-left text-xs font-semibold text-slate-700 transition hover:border-brand-200 hover:bg-brand-50 hover:text-brand-700 disabled:cursor-wait disabled:opacity-60">{question}</button>)}
        </div>

        <div ref={messageListRef} role="log" aria-live="polite" aria-relevant="additions text" className="mt-3 min-h-0 flex-1 space-y-4 overflow-y-auto rounded-xl bg-slate-50 p-3">
          {messages.map((message, index) => (
            <div key={`${message.sender}-${index}`} className={`flex ${message.sender === 'user' ? 'justify-end' : 'justify-start'}`}>
              <div className={`max-w-[94%] rounded-2xl px-4 py-3 text-sm leading-6 ${message.sender === 'user' ? 'bg-brand-600 text-white' : 'border border-slate-200 bg-white text-slate-700'}`}>
                <p className="whitespace-pre-line break-words [overflow-wrap:anywhere]">{message.text}</p>
                {message.actions?.length ? <div className="mt-3 flex flex-wrap gap-2">{message.actions.map((action) => <button key={`${action.label}-${action.path}`} type="button" onClick={() => followAction(action.path)} className="min-h-11 rounded-lg bg-brand-50 px-3 py-1.5 text-xs font-semibold text-brand-700 transition hover:bg-brand-100">{action.label}</button>)}</div> : null}
              </div>
            </div>
          ))}
          {loading ? <p className="text-center text-xs font-medium text-slate-500" role="status">Loading your assigned jobs…</p> : null}
        </div>

        <form className="mt-3 flex gap-2" onSubmit={(event) => { event.preventDefault(); askQuestion(input); }}>
          <input ref={inputRef} value={input} onChange={(event) => setInput(event.target.value)} maxLength={500} className="min-h-11 min-w-0 flex-1 rounded-xl border border-slate-200 bg-white px-3 py-2 text-base outline-none transition focus:border-brand-300 focus:ring-2 focus:ring-brand-100 sm:text-sm" placeholder="Ask about your jobs or field steps…" aria-label="Ask the job helper" disabled={!dataLoaded || loading} />
          <button type="submit" disabled={!dataLoaded || loading || !input.trim()} className="grid h-11 w-11 flex-none place-items-center rounded-xl bg-brand-600 text-white transition hover:bg-brand-700 disabled:cursor-not-allowed disabled:bg-slate-300" aria-label="Send question to job helper"><FiSend /></button>
        </form>
        <p className="mt-2 text-center text-[0.68rem] text-slate-500">Guidance only · it cannot change jobs · confirm safety and schedule decisions with the office.</p>
      </div>
    </section>
  );
}
