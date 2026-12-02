import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { FiCheckCircle, FiClock, FiSlash, FiTarget, FiTrendingUp } from 'react-icons/fi';
import InfoTip from './InfoTip';

const tooltipStyle = {
  border: '1px solid #e2e8f0',
  borderRadius: 12,
  boxShadow: '0 12px 30px rgba(15, 23, 42, 0.12)',
  fontSize: 12,
};

const MIN_TEST_REQUESTS = 10;
const MAX_MISS_PERCENT = 60;
const MIN_SERVICE_REQUESTS = 24;

// WAPE in words: how far the test-month guesses were from what really happened.
export function accuracyGrade(wape) {
  const value = Number(wape);
  if (!Number.isFinite(value)) return null;
  if (value <= 25) return { label: 'Strong', tone: 'bg-emerald-100 text-emerald-800 border-emerald-200' };
  if (value <= 40) return { label: 'Good', tone: 'bg-blue-100 text-blue-800 border-blue-200' };
  return { label: 'Fair', tone: 'bg-amber-100 text-amber-800 border-amber-200' };
}

function round(value, digits = 0) {
  return Number(value || 0).toLocaleString('en-PH', { maximumFractionDigits: digits });
}

// The model's stored reason, said plainly.
function plainReasons(reason) {
  const text = String(reason || '');
  const out = [];
  const tested = text.match(/needs at least (\d+) actual requests; it contains (\d+)/);
  if (tested) out.push(`${tested[2]} / ${tested[1]} test requests`);
  const miss = text.match(/WAPE is ([\d.]+)%/);
  if (miss) out.push(`Miss ${round(miss[1])}% (max ${MAX_MISS_PERCENT}%)`);
  if (/seasonal-naive baseline/.test(text)) out.push('Last-year guess did better');
  const more = text.match(/(\d+) more genuine requests are needed/);
  if (more) out.push(`${more[1]} more requests needed`);
  if (!out.length && text) out.push(text);
  return out;
}

function Step({ icon: Icon, number, title, text }) {
  return (
    <li className="flex min-w-0 gap-3 rounded-2xl border border-slate-200 bg-white p-4">
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-violet-100 text-violet-700"><Icon aria-hidden="true" /></span>
      <div className="min-w-0">
        <p className="text-sm font-bold text-slate-900"><span className="text-violet-700">{number}.</span> {title}</p>
        <p className="mt-1 text-xs leading-5 text-slate-600">{text}</p>
      </div>
    </li>
  );
}

function ServiceForecastCard({ model, outlook, validationPoints }) {
  const grade = accuracyGrade(model.metrics?.wape_percent);
  const tested = validationPoints.filter((row) => row.service_type === model.service_type);
  const future = outlook?.months || [];
  const firstFuture = future[0]?.label;
  const chart = [
    ...tested.map((row) => ({ label: row.label, actual: row.actual, guess: Number(row.predicted.toFixed(1)) })),
    ...future.map((row) => ({ label: row.label, actual: null, guess: row.predicted_requests })),
  ];
  const sixMonths = future.reduce((total, row) => total + Number(row.predicted_requests || 0), 0);
  const testedActual = model.metrics?.actual_requests;
  const testedGuess = model.metrics?.predicted_requests;
  return (
    <article className="flex min-w-0 flex-col rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="break-words text-base font-bold text-slate-900">{model.service_type}</h3>
          <p className="mt-0.5 text-xs text-slate-500">Next 6 months: <strong className="text-slate-800">{round(sixMonths)}</strong></p>
        </div>
        {grade ? <span className={`shrink-0 rounded-full border px-2.5 py-1 text-xs font-bold ${grade.tone}`}>{grade.label} accuracy</span> : null}
      </div>
      <div role="img" aria-label={`${model.service_type}: recorded requests, the forecast's test guesses and the next six months`} className="mt-3 h-56">
        <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 520, height: 224 }}>
          <LineChart data={chart} margin={{ left: -22, right: 12, top: 10 }}>
            <CartesianGrid strokeDasharray="3 5" stroke="#e2e8f0" vertical={false} />
            <XAxis dataKey="label" tick={{ fontSize: 10, fill: '#64748b' }} tickLine={false} axisLine={false} interval="preserveStartEnd" minTickGap={18} />
            <YAxis allowDecimals={false} tick={{ fontSize: 10, fill: '#64748b' }} tickLine={false} axisLine={false} />
            <Tooltip contentStyle={tooltipStyle} />
            <Legend wrapperStyle={{ fontSize: 11 }} iconType="plainline" />
            {firstFuture ? <ReferenceLine x={firstFuture} stroke="#94a3b8" strokeDasharray="4 4" label={{ value: 'Forecast starts', position: 'insideTopLeft', fontSize: 10, fill: '#64748b' }} /> : null}
            <Line type="monotone" dataKey="actual" name="What happened" stroke="#2563eb" strokeWidth={3} dot={{ r: 3 }} connectNulls={false} isAnimationActive={false} />
            <Line type="monotone" dataKey="guess" name="Forecast" stroke="#7c3aed" strokeWidth={2.5} strokeDasharray="7 5" dot={{ r: 3, fill: '#fff', strokeWidth: 2 }} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      {future.length ? (
        <ul className="mt-3 flex flex-wrap gap-1.5" aria-label={`${model.service_type} next six months`}>
          {future.map((row) => <li key={row.month} className="rounded-lg bg-violet-50 px-2 py-1 text-xs font-semibold text-violet-800">{row.label}: {round(row.predicted_requests)}</li>)}
        </ul>
      ) : null}
      {testedActual != null ? (
        <dl className="mt-3 grid grid-cols-3 gap-2 rounded-xl bg-slate-50 p-3 text-center">
          <div><dt className="text-[11px] text-slate-500">Test guess</dt><dd className="text-base font-bold tabular-nums text-violet-700">{round(testedGuess, 1)}</dd></div>
          <div><dt className="text-[11px] text-slate-500">Actual</dt><dd className="text-base font-bold tabular-nums text-blue-700">{round(testedActual)}</dd></div>
          <div><dt className="text-[11px] text-slate-500">Miss</dt><dd className="text-base font-bold tabular-nums text-slate-900">{round(model.metrics?.wape_percent)}%</dd></div>
        </dl>
      ) : null}
    </article>
  );
}

export default function ForecastStory({ demandForecast, forecast, serviceMix }) {
  const models = demandForecast.service_models || [];
  const published = models.filter((row) => row.published);
  const withheld = models.filter((row) => !row.published);
  const evaluatedNames = new Set(models.map((row) => row.service_type));
  const notEvaluated = serviceMix.filter((row) => row.service && !evaluatedNames.has(row.service));
  const byService = Object.fromEntries((demandForecast.by_service || []).map((row) => [row.service_type, row]));
  const monthly = demandForecast.monthly || [];
  const thisMonth = monthly[0];
  const sixMonths = monthly.reduce((total, row) => total + Number(row.predicted_requests || 0), 0);
  const wapes = published.map((row) => Number(row.metrics?.wape_percent)).filter(Number.isFinite);
  const averageWape = wapes.length ? wapes.reduce((total, value) => total + value, 0) / wapes.length : null;
  const grade = accuracyGrade(averageWape);
  const totalServices = published.length + withheld.length + notEvaluated.length;
  const names = published.map((row) => row.service_type);

  return (
    <div className="space-y-4">
      <section aria-label="What to expect" className="overflow-hidden rounded-2xl border border-violet-200 bg-gradient-to-br from-violet-50 via-white to-blue-50 p-5 shadow-sm sm:p-6">
        <p className="text-xs font-bold uppercase tracking-wide text-violet-700">What to expect</p>
        {demandForecast.available ? <>
          <h2 className="mt-1 text-2xl font-bold leading-tight text-slate-900 sm:text-3xl">
            About {round(thisMonth?.predicted_requests)} requests in {thisMonth?.label || 'the coming month'}
          </h2>
          <p className="mt-1 text-sm text-slate-600">{names.join(' · ')}</p>
          <dl className="mt-4 grid gap-3 sm:grid-cols-3">
            <div className="rounded-xl border border-white bg-white/80 p-3">
              <dt className="text-xs font-semibold text-slate-500">Next 6 months</dt>
              <dd className="mt-1 text-xl font-bold tabular-nums text-slate-900">About {round(sixMonths)} requests</dd>
            </div>
            <div className="rounded-xl border border-white bg-white/80 p-3">
              <dt className="text-xs font-semibold text-slate-500">Services forecast</dt>
              <dd className="mt-1 text-xl font-bold tabular-nums text-slate-900">{published.length} of {totalServices}</dd>
            </div>
            <div className="rounded-xl border border-white bg-white/80 p-3">
              <dt className="text-xs font-semibold text-slate-500">Accuracy on past months</dt>
              <dd className="mt-1 flex flex-wrap items-center gap-2 text-xl font-bold text-slate-900">
                {grade ? grade.label : '—'}
                {averageWape != null ? <span className="text-xs font-semibold text-slate-500">off by about {round(averageWape)}%</span> : null}
              </dd>
            </div>
          </dl>
        </> : <>
          <h2 className="mt-1 text-2xl font-bold leading-tight text-slate-900">No forecast yet</h2>
          <p className="mt-1 flex items-center gap-1 text-sm text-slate-600">Not enough tested history yet. <InfoTip text={forecast.reason} label="Why there is no forecast" /></p>
        </>}
      </section>

      <section aria-label="How the forecast is made">
        <ol className="grid gap-3 md:grid-cols-3">
          <Step icon={FiTrendingUp} number={1} title="Learn" text="Monthly requests · season · trend" />
          <Step icon={FiTarget} number={2} title="Test" text="Predict 6 hidden months" />
          <Step icon={FiCheckCircle} number={3} title="Publish" text={`≥ ${MIN_TEST_REQUESTS} test requests · miss < ${MAX_MISS_PERCENT}%`} />
        </ol>
      </section>

      {published.length ? (
        <div className="grid gap-4 xl:grid-cols-2">
          {published.map((model) => (
            <ServiceForecastCard key={model.service_type_id} model={model} outlook={byService[model.service_type]} validationPoints={demandForecast.validation_points || []} />
          ))}
        </div>
      ) : null}

      {withheld.length || notEvaluated.length ? (
        <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
          <h2 className="text-base font-bold text-slate-900">Not forecast yet</h2>
          <p className="mt-0.5 text-xs text-slate-500">No number yet — not zero.</p>
          <ul className="mt-4 grid gap-2 md:grid-cols-2">
            {withheld.map((model) => (
              <li key={model.service_type_id} className="flex min-w-0 gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3">
                <FiSlash className="mt-0.5 shrink-0 text-amber-600" aria-hidden="true" />
                <div className="min-w-0">
                  <p className="break-words text-sm font-bold text-slate-900">{model.service_type}</p>
                  <p className="mt-0.5 text-xs leading-5 text-slate-600">{plainReasons(model.reason).join(' · ')}</p>
                </div>
              </li>
            ))}
            {notEvaluated.map((row) => (
              <li key={row.service} className="flex min-w-0 gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3">
                <FiClock className="mt-0.5 shrink-0 text-slate-500" aria-hidden="true" />
                <div className="min-w-0">
                  <p className="break-words text-sm font-bold text-slate-900">{row.service}</p>
                  <p className="mt-0.5 text-xs leading-5 text-slate-600">{Number(row.requests) < MIN_SERVICE_REQUESTS
                    ? `${row.requests} / ${MIN_SERVICE_REQUESTS} requests`
                    : 'Checked on the next run'}</p>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
