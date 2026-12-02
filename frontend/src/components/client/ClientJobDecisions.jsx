import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import BillingPlanPanel from '../sales/BillingPlanPanel';
import { FiCheckCircle, FiFileText, FiHome, FiXCircle } from 'react-icons/fi';
import { confirmTurnover, fetchTicketQuotation, fetchTicketTurnover, respondToQuotation } from '../../api/api';

const formatDate = (value) => (value
  ? new Date(value).toLocaleDateString('en-PH', { month: 'short', day: 'numeric', year: 'numeric' })
  : '');

// valid_until is a calendar date ("2026-12-08"): read it as a local date so it never shifts a day.
const formatDay = (value) => {
  const match = String(value || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!match) return formatDate(value);
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
    .toLocaleDateString('en-PH', { month: 'short', day: 'numeric', year: 'numeric' });
};

const formatMoney = (value) => Number(value || 0).toLocaleString('en-PH', {
  style: 'currency',
  currency: 'PHP',
});

// Amounts are stored as text ("PHP 1,500.00", "1500"); read the number so every amount looks the same.
const parseMoneyText = (value) => {
  const cleaned = String(value ?? '').replace(/[^0-9.-]/g, '');
  if (!cleaned) return null;
  const number = Number(cleaned);
  return Number.isFinite(number) ? number : null;
};
const formatMoneyText = (value) => {
  const number = parseMoneyText(value);
  return number === null ? (value || '') : formatMoney(number);
};

// The terms text often starts with its own "Terms of Payment:" heading; the card already labels it.
const stripTermsLabel = (text) => String(text || '').replace(/^\s*(terms of payment|payment terms)\s*:\s*/i, '').trim();

const hasMaterialContent = (row) => Boolean(
  row && [row.description, row.name, row.qty, row.quantity, row.amount, row.unitPrice].some((value) => String(value ?? '').trim())
);

function Field({ label, value }) {
  if (!value) return null;
  return (
    <div>
      <p className="text-xs font-medium text-slate-500">{label}</p>
      <p className="text-sm font-semibold text-slate-900">{value}</p>
    </div>
  );
}

// Client decisions on a job: accept/decline a sent quotation and confirm the finished handover.
// `jobCancelled`: the request was cancelled, so a quotation still marked Sent needs no answer.
export default function ClientJobDecisions({ ticketId, onChanged, jobCancelled = false }) {
  const [quotation, setQuotation] = useState(null);
  const [turnover, setTurnover] = useState(null);
  const [declining, setDeclining] = useState(false);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState(null);

  useEffect(() => {
    if (!ticketId) return;
    let active = true;
    Promise.allSettled([fetchTicketQuotation(ticketId), fetchTicketTurnover(ticketId)]).then(([quotationResult, turnoverResult]) => {
      if (!active) return;
      setQuotation(quotationResult.status === 'fulfilled' ? quotationResult.value : null);
      setTurnover(turnoverResult.status === 'fulfilled' ? turnoverResult.value : null);
    });
    return () => { active = false; };
  }, [ticketId]);

  const visibleQuotation = quotation && quotation.status !== 'Draft' ? quotation : null;
  const visibleTurnover = turnover && ['finalized', 'accepted'].includes(turnover.status) ? turnover : null;
  if (!visibleQuotation && !visibleTurnover) return null;

  const respond = async (decision) => {
    if (decision === 'decline' && !note.trim()) {
      setMessage({ tone: 'error', text: 'Please tell us why you are declining.' });
      return;
    }
    setBusy(decision);
    setMessage(null);
    try {
      const updated = await respondToQuotation(quotation.id, decision, note.trim());
      setQuotation(updated);
      setDeclining(false);
      setNote('');
      setMessage({
        tone: 'success',
        text: decision === 'accept'
          ? (Number(updated.deposit_remaining_amount || 0) > 0
            ? 'Quotation accepted. Please arrange the required deposit with our office before service is scheduled.'
            : 'Thank you. We can now schedule your service.')
          : 'Your response was sent to our office.',
      });
      onChanged?.();
    } catch (error) {
      setMessage({ tone: 'error', text: error.message });
    } finally {
      setBusy('');
    }
  };

  const confirmHandover = async () => {
    setBusy('handover');
    setMessage(null);
    try {
      setTurnover(await confirmTurnover(turnover.id));
      setMessage({ tone: 'success', text: 'Thank you for confirming the handover.' });
      onChanged?.();
    } catch (error) {
      setMessage({ tone: 'error', text: error.message });
    } finally {
      setBusy('');
    }
  };

  const materials = Array.isArray(visibleQuotation?.bill_of_materials) ? visibleQuotation.bill_of_materials.filter(hasMaterialContent) : [];
  // The server refuses acceptance after the validity period; the office then sends an updated quotation.
  const expired = visibleQuotation?.status === 'Sent' && Boolean(visibleQuotation.is_expired);

  return (
    <div className="space-y-4">
      {message ? (
        <p role="status" className={`rounded-xl border px-4 py-3 text-sm font-medium ${message.tone === 'success' ? 'border-emerald-200 bg-emerald-50 text-emerald-800' : 'border-red-200 bg-red-50 text-red-800'}`}>
          {message.text}
        </p>
      ) : null}

      {visibleQuotation ? (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm" aria-labelledby="client-quotation-title">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-center gap-3">
              <span className="grid h-10 w-10 place-items-center rounded-lg bg-brand-50 text-brand-700"><FiFileText aria-hidden="true" /></span>
              <div>
                <h3 id="client-quotation-title" className="text-base font-semibold text-slate-900">Quotation {visibleQuotation.quotation_number}</h3>
                <p className="text-xs text-slate-500">
                  {visibleQuotation.status === 'Sent' && visibleQuotation.valid_until
                    ? `${expired ? 'Expired on' : 'Valid until'} ${formatDay(visibleQuotation.valid_until)}`
                    : `Valid for ${visibleQuotation.validity_days} days`}
                </p>
              </div>
            </div>
            <span className={`rounded-full px-3 py-1 text-xs font-semibold ${expired ? 'bg-slate-100 text-slate-700' : {
              Sent: 'bg-amber-50 text-amber-700',
              Accepted: 'bg-emerald-50 text-emerald-700',
              Rejected: 'bg-red-50 text-red-700',
            }[visibleQuotation.status] || 'bg-slate-100 text-slate-600'}`}>
              {expired ? 'Expired' : visibleQuotation.status === 'Sent' ? 'Waiting for your decision' : visibleQuotation.status === 'Rejected' ? 'Declined' : visibleQuotation.status}
            </span>
          </div>

          <div className="mt-4 grid gap-4 sm:grid-cols-3">
            <Field label="Total" value={formatMoneyText(visibleQuotation.total_amount)} />
            <Field label="Required deposit" value={visibleQuotation.deposit_policy !== 'none' ? formatMoney(visibleQuotation.required_deposit_amount) : 'None'} />
            <Field label="Balance" value={formatMoneyText(visibleQuotation.balance_amount)} />
          </div>
          {visibleQuotation.deposit_policy !== 'none' ? (
            <div className="mt-4 rounded-xl border border-blue-200 bg-blue-50 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm font-semibold text-slate-900">Deposit progress</p>
                <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${visibleQuotation.deposit_status === 'paid' ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'}`}>
                  {visibleQuotation.deposit_status === 'paid' ? 'Paid' : visibleQuotation.deposit_status === 'partial' ? 'Partially paid' : 'Payment needed'}
                </span>
              </div>
              <div className="mt-3 grid grid-cols-3 gap-3 text-xs">
                <div><p className="text-slate-500">Required</p><p className="font-semibold text-slate-900">{formatMoney(visibleQuotation.required_deposit_amount)}</p></div>
                <div><p className="text-slate-500">Received</p><p className="font-semibold text-slate-900">{formatMoney(visibleQuotation.deposit_paid_amount)}</p></div>
                <div><p className="text-slate-500">Remaining</p><p className="font-semibold text-slate-900">{formatMoney(visibleQuotation.deposit_remaining_amount)}</p></div>
              </div>
              {visibleQuotation.deposit_outcome ? (
                <p role="status" className="mt-3 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  Your deposit of {formatMoney(visibleQuotation.deposit_outcome.amount)} was {visibleQuotation.deposit_outcome.outcome === 'refunded' ? 'refunded' : 'kept after the job was cancelled'}{visibleQuotation.deposit_outcome.note ? `: ${visibleQuotation.deposit_outcome.note}` : '.'}
                </p>
              ) : (
                <p className="mt-3 text-xs text-slate-600">
                  Payments are arranged outside this portal and recorded by the office. Service begins after the full required deposit is recorded.
                </p>
              )}
              {Array.isArray(visibleQuotation.deposit_payments) && visibleQuotation.deposit_payments.some((payment) => !payment.is_voided) ? (
                <ul className="mt-3 space-y-1 border-t border-blue-200 pt-3 text-xs text-slate-600">
                  {visibleQuotation.deposit_payments.filter((payment) => !payment.is_voided && (!payment.kind || payment.kind === 'deposit')).map((payment) => (
                    <li key={payment.id}>{formatDate(payment.paid_on)} · {payment.method_label} · {formatMoney(payment.amount)}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
          <BillingPlanPanel quotation={visibleQuotation} />
          {stripTermsLabel(visibleQuotation.payment_terms) ? (
            <div className="mt-4 rounded-lg bg-slate-50 px-3 py-2.5 text-sm text-slate-600">
              <p className="text-xs font-medium text-slate-500">Payment terms</p>
              <p className="mt-0.5 whitespace-pre-line text-slate-800">{stripTermsLabel(visibleQuotation.payment_terms)}</p>
            </div>
          ) : null}
          {visibleQuotation.warranty_terms ? <p className="mt-1 text-sm text-slate-600"><span className="font-medium text-slate-800">Warranty:</span> {visibleQuotation.warranty_terms}</p> : null}

          {materials.length ? (
            <div className="mt-4 overflow-x-auto rounded-lg border border-slate-200">
              <table className="w-full min-w-[28rem] text-left text-sm">
                <thead className="bg-slate-50 text-xs text-slate-500">
                  <tr>
                    <th className="px-3 py-2 font-semibold">Item</th>
                    <th className="px-3 py-2 text-right font-semibold">Qty</th>
                    <th className="px-3 py-2 text-right font-semibold">Unit price</th>
                    <th className="px-3 py-2 text-right font-semibold">Amount</th>
                  </tr>
                </thead>
                <tbody>{materials.map((row, index) => {
                  const unitPrice = row.unitPrice ?? row.unit_price;
                  // Older rows may hold only the unit price and quantity: work the amount out.
                  const quantity = parseMoneyText(row.qty ?? row.quantity);
                  const amount = row.amount || (parseMoneyText(unitPrice) !== null && quantity ? parseMoneyText(unitPrice) * quantity : null);
                  return (
                    <tr key={`${row.description}-${index}`} className="border-t border-slate-100">
                      <td className="px-3 py-2 text-slate-800">{row.description || row.name || 'Item'}</td>
                      <td className="px-3 py-2 text-right tabular-nums text-slate-600">{row.qty || row.quantity || ''} {row.unit || ''}</td>
                      <td className="px-3 py-2 text-right tabular-nums text-slate-600">{unitPrice ? formatMoneyText(unitPrice) : '—'}</td>
                      <td className="px-3 py-2 text-right tabular-nums text-slate-900">{amount ? formatMoneyText(amount) : '—'}</td>
                    </tr>
                  );
                })}</tbody>
                {visibleQuotation.total_amount ? (
                  <tfoot>
                    <tr className="border-t border-slate-200 bg-slate-50">
                      <td colSpan={3} className="px-3 py-2 text-right text-xs font-semibold uppercase tracking-wide text-slate-500">Total</td>
                      <td className="px-3 py-2 text-right font-semibold tabular-nums text-slate-900">{formatMoneyText(visibleQuotation.total_amount)}</td>
                    </tr>
                  </tfoot>
                ) : null}
              </table>
            </div>
          ) : (
            <p className="mt-4 rounded-lg border border-dashed border-slate-200 px-3 py-2.5 text-sm text-slate-500">
              Only the total was quoted; the office did not list the items. Ask the office through Support if you want the item breakdown.
            </p>
          )}

          {visibleQuotation.status === 'Sent' && jobCancelled ? (
            <p role="status" className="mt-5 border-t border-slate-100 pt-4 text-sm text-slate-600">
              This job was cancelled, so this quotation no longer needs an answer.
            </p>
          ) : visibleQuotation.status === 'Sent' ? (
            <div className="mt-5 border-t border-slate-100 pt-4">
              {declining ? (
                <div className="space-y-3">
                  <label className="block">
                    <span className="text-sm font-medium text-slate-700">Why are you declining?</span>
                    <textarea value={note} onChange={(event) => setNote(event.target.value)} rows={3} maxLength={500} className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-base sm:text-sm focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-100" />
                  </label>
                  <div className="flex flex-wrap gap-2">
                    <button type="button" onClick={() => respond('decline')} disabled={Boolean(busy)} className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-sm font-semibold text-white hover:bg-red-700 disabled:opacity-60"><FiXCircle aria-hidden="true" /> {busy === 'decline' ? 'Sending...' : 'Send decline'}</button>
                    <button type="button" onClick={() => setDeclining(false)} disabled={Boolean(busy)} className="min-h-11 rounded-lg border border-slate-200 px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">Back</button>
                  </div>
                </div>
              ) : expired ? (
                <div className="space-y-3">
                  <p role="status" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
                    This quotation expired on {formatDay(visibleQuotation.valid_until)}, so its prices may have changed. Ask our office for an updated quotation; you will be notified when it is ready.
                  </p>
                  <button type="button" onClick={() => setDeclining(true)} disabled={Boolean(busy)} className="min-h-11 rounded-lg border border-slate-200 px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">Decline</button>
                </div>
              ) : (
                <div className="flex flex-wrap items-center gap-2">
                  <button type="button" onClick={() => respond('accept')} disabled={Boolean(busy)} className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"><FiCheckCircle aria-hidden="true" /> {busy === 'accept' ? 'Accepting...' : 'Accept quotation'}</button>
                  <button type="button" onClick={() => setDeclining(true)} disabled={Boolean(busy)} className="min-h-11 rounded-lg border border-slate-200 px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">Decline</button>
                  <p className="w-full text-xs text-slate-500 sm:w-auto">
                    {visibleQuotation.deposit_policy !== 'none'
                      ? 'Accepting confirms the quotation. Service is scheduled after the required deposit is recorded.'
                      : 'Accepting lets our office schedule your service.'}
                  </p>
                </div>
              )}
            </div>
          ) : null}
          {visibleQuotation.client_responded_at ? <p className="mt-3 text-xs text-slate-500">You responded on {formatDate(visibleQuotation.client_responded_at)}.</p> : null}
        </section>
      ) : null}

      {visibleTurnover ? (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm" aria-labelledby="client-handover-title">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <span className="grid h-10 w-10 place-items-center rounded-lg bg-emerald-50 text-emerald-700"><FiHome aria-hidden="true" /></span>
              <div>
                <h3 id="client-handover-title" className="text-base font-semibold text-slate-900">Job handover</h3>
                <p className="text-xs text-slate-500">
                  Handed over {formatDate(visibleTurnover.turnover_date || visibleTurnover.finalized_at)}
                  {visibleTurnover.warranty_start_date ? ` · warranty starts ${formatDate(visibleTurnover.warranty_start_date)}` : ''}
                </p>
              </div>
            </div>
            {visibleTurnover.status === 'accepted' ? (
              <span className="rounded-full bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-700">Confirmed {formatDate(visibleTurnover.client_confirmed_at)}</span>
            ) : (
              <button type="button" onClick={confirmHandover} disabled={Boolean(busy)} className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-60">
                <FiCheckCircle aria-hidden="true" /> {busy === 'handover' ? 'Confirming...' : 'Confirm handover'}
              </button>
            )}
          </div>
          {visibleTurnover.status !== 'accepted' ? <p className="mt-3 text-sm text-slate-600">Please confirm that the finished work was handed over to you. If something is wrong, report it to our office before confirming.</p> : null}
          <Link
            to={`/client/support?ticket=${ticketId}&category=complaint&subject=${encodeURIComponent('Problem with the finished work')}`}
            className="mt-3 inline-flex min-h-11 items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
          >
            Report a problem
          </Link>
        </section>
      ) : null}
    </div>
  );
}
