import { useEffect, useId, useRef, useState } from 'react';
import { FiInfo } from 'react-icons/fi';

// The explanation behind a chart or number, one tap away instead of always on screen.
export default function InfoTip({ text, label = 'What this shows', align = 'left' }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const ref = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const close = (event) => {
      if (event.type === 'keydown' ? event.key === 'Escape' : !ref.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
    };
  }, [open]);

  if (!text) return null;
  return (
    <span ref={ref} className="relative inline-flex align-middle">
      <button
        type="button"
        aria-label={label}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((value) => !value)}
        className={`inline-flex h-6 w-6 items-center justify-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 ${open ? 'bg-slate-100 text-slate-700' : ''}`}
      >
        <FiInfo className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      {open ? (
        <span
          id={id}
          role="note"
          className={`absolute top-7 z-30 w-64 max-w-[75vw] rounded-xl border border-slate-200 bg-white p-3 text-left text-xs font-normal normal-case leading-5 tracking-normal text-slate-600 shadow-lg ${align === 'right' ? 'right-0' : 'left-0'}`}
        >
          {text}
        </span>
      ) : null}
    </span>
  );
}

// Notes that carry a number stay visible; prose moves behind the info button.
export function hasNumber(text) {
  return /\d/.test(String(text || ''));
}

// "follow_up" → "Follow-up", "completion_flow" → "Completion flow", "closed" → "Closed".
export function prettyLabel(value) {
  const text = String(value ?? '');
  if (!/^[a-z][a-z0-9_]*$/.test(text)) return text;
  const words = text.replace(/_/g, ' ');
  const spaced = words === 'follow up' ? 'follow-up' : words;
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}
