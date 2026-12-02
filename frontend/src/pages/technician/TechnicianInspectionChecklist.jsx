import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { FiCheck, FiCheckSquare, FiImage, FiSend, FiTrash2 } from 'react-icons/fi';
import Layout from '../../components/layout/Layout';
import { PanelSkeleton } from '../../components/ui/LoadingSkeleton';
import TechnicalDataSheetForm from '../../components/documents/TechnicalDataSheetForm';
import ConfirmationDialog from '../../components/shared/ConfirmationDialog';
import { fetchTechnicianJob, submitInspectionChecklist } from '../../api/technician';
import { formatTicketId } from '../../utils/roleIds';

const RECOMMENDATIONS = [
  { value: 'Approved', label: 'Ready for service', description: 'The work can proceed without site preparation.' },
  { value: 'Conditional', label: 'Proceed after setup', description: 'Resolve the recorded conditions before work starts.' },
  { value: 'Rejected', label: 'Cannot proceed', description: 'The site is currently unsuitable for the requested work.' },
];

const SUPPORTED_PHOTO_TYPES = new Set([
  'image/jpeg',
  'image/jpg',
  'image/pjpeg',
  'image/png',
  'image/x-png',
  'image/webp',
]);
const SUPPORTED_PHOTO_EXTENSIONS = new Set(['jpg', 'jpeg', 'png', 'webp']);
const MAX_PHOTO_BYTES = 10 * 1024 * 1024;
const MAX_PHOTO_COUNT = 20;

const fileExtension = (file) => String(file?.name || '').split('.').pop()?.toLowerCase() || '';
const isSupportedPhoto = (file) => {
  const contentType = String(file?.type || '').toLowerCase();
  return contentType
    ? SUPPORTED_PHOTO_TYPES.has(contentType)
    : SUPPORTED_PHOTO_EXTENSIONS.has(fileExtension(file));
};

const draftKey = (ticketId) => `technician-inspection-draft:${ticketId}`;

function AnswerButtons({ value, onChange, label }) {
  return (
    <div className="grid grid-cols-2 gap-2" role="group" aria-label={label}>
      {[
        { answer: true, text: 'Yes' },
        { answer: false, text: 'No' },
      ].map(({ answer, text }) => {
        const selected = value === answer;
        return (
          <button
            key={text}
            type="button"
            aria-pressed={selected}
            onClick={() => onChange(answer)}
            className={`min-h-11 rounded-xl border px-5 py-2.5 text-sm font-semibold transition ${selected
              ? answer
                ? 'border-emerald-600 bg-emerald-600 text-white'
                : 'border-rose-600 bg-rose-600 text-white'
              : 'border-slate-300 bg-white text-slate-700 hover:border-slate-400 hover:bg-slate-50'
            }`}
          >
            {selected && <FiCheck className="mr-1 inline" />} {text}
          </button>
        );
      })}
    </div>
  );
}

export default function TechnicianInspectionChecklist() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const ticketId = searchParams.get('ticketId') || searchParams.get('jobId');
  const photoInputRef = useRef(null);

  const [job, setJob] = useState(null);
  const [loading, setLoading] = useState(Boolean(ticketId));
  const [error, setError] = useState(ticketId ? '' : 'Open an inspection job first.');
  const [siteAccessible, setSiteAccessible] = useState(null);
  const [siteAccessibleNotes, setSiteAccessibleNotes] = useState('');
  const [electricalAdequate, setElectricalAdequate] = useState(null);
  const [electricalNotes, setElectricalNotes] = useState('');
  const [safetyEquipment, setSafetyEquipment] = useState(null);
  const [safetyHazards, setSafetyHazards] = useState('');
  const [recommendation, setRecommendation] = useState('');
  const [techNotes, setTechNotes] = useState('');
  const [photos, setPhotos] = useState([]);
  const [submitting, setSubmitting] = useState(false);
  const [message, setMessageText] = useState('');
  // The message colour is stated, not guessed from its words.
  const [messageTone, setMessageTone] = useState('error');
  const setMessage = (text, tone = 'error') => {
    setMessageText(text);
    setMessageTone(tone);
  };
  const [reviewOpen, setReviewOpen] = useState(false);
  const [leaveOpen, setLeaveOpen] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  // Photos already on the ticket (a later step failed); a retry sends only the others.
  const uploadedPhotosRef = useRef(new Set());
  const [fieldErrors, setFieldErrors] = useState({});
  const [activeTab, setActiveTab] = useState('inspection');
  const [draftLoaded, setDraftLoaded] = useState(false);
  // Answers to the checks each requested service adds after the general ones, keyed by service + check.
  const [serviceAnswers, setServiceAnswers] = useState({});

  const serviceChecks = useMemo(() => (job?.serviceTypes || []).flatMap((serviceType) => (
    (serviceType.inspectionProcedures || [])
      .map((check) => ({
        serviceTypeId: serviceType.id,
        serviceName: serviceType.name,
        title: String((typeof check === 'string' ? check : check?.title) || '').trim(),
        description: typeof check === 'string' ? '' : String(check?.description || ''),
      }))
      .filter((check) => check.title)
      .map((check) => ({ ...check, key: `${check.serviceTypeId}::${check.title}` }))
  )), [job]);

  useEffect(() => {
    if (!ticketId) return;
    const loadJob = async () => {
      setLoading(true);
      try {
        const jobData = await fetchTechnicianJob(ticketId);
        setJob(jobData);
        setError('');
      } catch (loadError) {
        setError(loadError.message || 'Unable to load the inspection job.');
      } finally {
        setLoading(false);
      }
    };
    loadJob();
  }, [ticketId]);

  useEffect(() => {
    if (!ticketId) return;
    try {
      const savedDraft = JSON.parse(localStorage.getItem(draftKey(ticketId)) || 'null');
      if (savedDraft) {
        setSiteAccessible(savedDraft.siteAccessible ?? null);
        setSiteAccessibleNotes(savedDraft.siteAccessibleNotes || '');
        setElectricalAdequate(savedDraft.electricalAdequate ?? null);
        setElectricalNotes(savedDraft.electricalNotes || '');
        setSafetyEquipment(savedDraft.safetyEquipment ?? null);
        setSafetyHazards(savedDraft.safetyHazards || '');
        setRecommendation(savedDraft.recommendation || '');
        setTechNotes(savedDraft.techNotes || '');
        setServiceAnswers(savedDraft.serviceAnswers && typeof savedDraft.serviceAnswers === 'object' ? savedDraft.serviceAnswers : {});
      }
    } catch {
      localStorage.removeItem(draftKey(ticketId));
    }
    setDraftLoaded(true);
  }, [ticketId]);

  useEffect(() => {
    if (!ticketId || !draftLoaded) return;
    localStorage.setItem(draftKey(ticketId), JSON.stringify({
      siteAccessible,
      siteAccessibleNotes,
      electricalAdequate,
      electricalNotes,
      safetyEquipment,
      safetyHazards,
      recommendation,
      techNotes,
      serviceAnswers,
    }));
  }, [ticketId, draftLoaded, siteAccessible, siteAccessibleNotes, electricalAdequate, electricalNotes, safetyEquipment, safetyHazards, recommendation, techNotes, serviceAnswers]);

  const answeredCount = [siteAccessible, electricalAdequate, safetyEquipment]
    .filter((value) => typeof value === 'boolean').length;
  const answeredServiceChecks = serviceChecks
    .filter((check) => typeof serviceAnswers[check.key]?.answer === 'boolean').length;
  const totalParts = 5 + serviceChecks.length;
  const completionCount = answeredCount + answeredServiceChecks + (recommendation ? 1 : 0) + (photos.length > 0 ? 1 : 0);
  const completionPercent = (completionCount / totalParts) * 100;

  const chooseServiceAnswer = (key, answer) => {
    setServiceAnswers((previous) => ({
      ...previous,
      [key]: { answer, notes: answer ? '' : previous[key]?.notes || '' },
    }));
    setFieldErrors((previous) => ({ ...previous, [`service:${key}`]: '', [`serviceNotes:${key}`]: '' }));
    setMessage('');
  };

  const setServiceNotes = (key, notes) => {
    setServiceAnswers((previous) => ({ ...previous, [key]: { ...previous[key], notes } }));
    setFieldErrors((previous) => ({ ...previous, [`serviceNotes:${key}`]: '' }));
  };
  // Thumbnails so the technician can see which photos are attached.
  const photoPreviews = useMemo(() => photos.map((file) => URL.createObjectURL(file)), [photos]);
  useEffect(() => () => photoPreviews.forEach((url) => URL.revokeObjectURL(url)), [photoPreviews]);

  // Photos are not kept in the draft: warn before the page is closed while some are selected.
  useEffect(() => {
    if (!photos.length || submitted) return undefined;
    const warn = (event) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [photos.length, submitted]);

  const photoSummary = useMemo(
    () => photos.length === 1 ? '1 site photo selected' : `${photos.length} site photos selected`,
    [photos.length],
  );

  const handlePhotoSelection = (event) => {
    const selectedFiles = Array.from(event.target.files || []);
    const unsupportedPhoto = selectedFiles.find((file) => !isSupportedPhoto(file));
    const oversizedPhoto = selectedFiles.find((file) => file.size > MAX_PHOTO_BYTES);

    if (unsupportedPhoto) {
      setFieldErrors((previous) => ({
        ...previous,
        photos: `${unsupportedPhoto.name} is not supported. Use a JPG, PNG, or WebP photo. HEIC photos must be converted first.`,
      }));
      setMessage('Choose a supported site photo before submitting the inspection.');
      event.target.value = '';
      return;
    }
    if (oversizedPhoto) {
      setFieldErrors((previous) => ({
        ...previous,
        photos: `${oversizedPhoto.name} is larger than 10 MB. Choose a smaller photo.`,
      }));
      setMessage('One of the selected site photos is too large.');
      event.target.value = '';
      return;
    }
    if (photos.length + selectedFiles.length > MAX_PHOTO_COUNT) {
      setFieldErrors((previous) => ({
        ...previous,
        photos: `Upload no more than ${MAX_PHOTO_COUNT} site photos at a time.`,
      }));
      setMessage('Too many site photos were selected.');
      event.target.value = '';
      return;
    }
    if (selectedFiles.length > 0) {
      setPhotos((previous) => [...previous, ...selectedFiles]);
      setFieldErrors((previous) => ({ ...previous, photos: '' }));
      setMessage('');
    }
    event.target.value = '';
  };

  const chooseAnswer = (field, value) => {
    setFieldErrors((previous) => ({ ...previous, [field]: '' }));
    setMessage('');
    if (field === 'siteAccessible') {
      setSiteAccessible(value);
      if (value) setSiteAccessibleNotes('');
    } else if (field === 'electricalAdequate') {
      setElectricalAdequate(value);
      if (value) setElectricalNotes('');
    } else {
      setSafetyEquipment(value);
      if (value) setSafetyHazards('');
    }
  };

  const validate = () => {
    const errors = {};
    if (siteAccessible === null) errors.siteAccessible = 'Choose Yes or No.';
    if (siteAccessible === false && !siteAccessibleNotes.trim()) errors.siteAccessibleNotes = 'Explain the access problem.';
    if (electricalAdequate === null) errors.electricalAdequate = 'Choose Yes or No.';
    if (electricalAdequate === false && !electricalNotes.trim()) errors.electricalNotes = 'Describe the electrical issue.';
    if (safetyEquipment === null) errors.safetyEquipment = 'Choose Yes or No.';
    if (safetyEquipment === false && !safetyHazards.trim()) errors.safetyHazards = 'Describe the safety issue or missing equipment.';
    serviceChecks.forEach((check) => {
      const answer = serviceAnswers[check.key]?.answer;
      if (typeof answer !== 'boolean') errors[`service:${check.key}`] = 'Choose Yes or No.';
      if (answer === false && !String(serviceAnswers[check.key]?.notes || '').trim()) {
        errors[`serviceNotes:${check.key}`] = 'Explain the problem.';
      }
    });
    if (!recommendation) errors.recommendation = 'Choose an overall recommendation.';
    if (photos.length === 0) errors.photos = 'Add at least one site photo.';
    setFieldErrors(errors);
    return Object.keys(errors).length === 0;
  };

  // First check everything, then show a short review before the report is sent (it ends the visit).
  const requestSubmit = () => {
    if (!ticketId || submitting) return;
    if (!validate()) {
      setMessage('Review the highlighted items before completing the inspection.');
      // Go to the first item that needs attention, not the top of the page.
      window.requestAnimationFrame(() => {
        document.querySelector('[data-has-error="true"]')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      });
      return;
    }
    setMessage('');
    setReviewOpen(true);
  };

  const requestLeave = () => {
    if (photos.length && !submitted) setLeaveOpen(true);
    else navigate('/technician/my-jobs');
  };

  const handleSubmit = async () => {
    if (!ticketId || submitting) return;
    setReviewOpen(false);
    setSubmitting(true);
    setMessage('Submitting inspection and site evidence…', 'info');
    const pendingPhotos = photos.filter((photo) => !uploadedPhotosRef.current.has(photo));
    try {
      const submittedResult = await submitInspectionChecklist(ticketId, {
        notes: techNotes.trim(),
        photos: pendingPhotos,
        onPhotosUploaded: () => pendingPhotos.forEach((photo) => uploadedPhotosRef.current.add(photo)),
        siteAccessible,
        siteAccessibleNotes: siteAccessible ? '' : siteAccessibleNotes.trim(),
        electricalAdequate,
        electricalNotes: electricalAdequate ? '' : electricalNotes.trim(),
        safetyEquipmentPresent: safetyEquipment,
        safetyHazards: safetyEquipment ? '' : safetyHazards.trim(),
        recommendation,
        serviceChecks: serviceChecks.map((check) => ({
          serviceTypeId: check.serviceTypeId,
          title: check.title,
          answer: serviceAnswers[check.key]?.answer,
          notes: serviceAnswers[check.key]?.notes || '',
        })),
      });
      localStorage.removeItem(draftKey(ticketId));
      setSubmitted(true);
      setMessage(submittedResult?.queued
        ? 'No signal: the inspection report and its photos are saved on this phone and sent when you have signal.'
        : 'Inspection submitted. The office will review it and plan the work.', 'success');
      setTimeout(() => navigate('/technician/dashboard'), 1500);
    } catch (submitError) {
      const errorMessage = submitError.message || 'Failed to submit inspection.';
      setMessage(errorMessage);
      // The message sits above the form; bring it into view from the submit bar.
      window.scrollTo({ top: 0, behavior: 'smooth' });
      if (/photo|image|proof|file/i.test(errorMessage)) {
        setFieldErrors((previous) => ({ ...previous, photos: errorMessage }));
      }
      setSubmitting(false);
    }
  };

  if (loading) return <Layout><PanelSkeleton rows={5} /></Layout>;

  if (!ticketId || error || !job) {
    return (
      <Layout>
        <div className="rounded-2xl border border-red-200 bg-red-50 p-6 text-red-900">
          <h2 className="text-xl font-semibold">Unable to open inspection</h2>
          <p className="mt-2 text-sm">{error || 'Job not found.'}</p>
          <Link to="/technician/my-jobs" className="mt-4 inline-block rounded-lg bg-slate-900 px-4 py-2 text-white">Back to My Jobs</Link>
        </div>
      </Layout>
    );
  }

  if (job?.checklistCompleted || job?.status === 'inspection_completed') {
    return (
      <Layout>
        <div className="max-w-2xl rounded-2xl border border-green-200 bg-green-50 p-6 text-green-900">
          <h2 className="flex items-center gap-2 text-xl font-semibold"><FiCheckSquare /> Inspection Already Completed</h2>
          <p className="mt-2 text-sm">The inspection checklist for this job has already been submitted.</p>
          <Link to="/technician/dashboard" className="mt-4 inline-block rounded-lg bg-green-700 px-4 py-2 font-medium text-white hover:bg-green-800">Back to Dashboard</Link>
        </div>
      </Layout>
    );
  }

  // A service visit is reported on the work checklist, not here.
  if (job?.ticketType && job.ticketType !== 'inspection') {
    return (
      <Layout>
        <div className="max-w-2xl rounded-2xl border border-slate-200 bg-white p-6 text-slate-800">
          <h2 className="flex items-center gap-2 text-xl font-semibold"><FiCheckSquare /> This is a service job</h2>
          <p className="mt-2 text-sm">Service work is reported on the work checklist, not the site inspection form.</p>
          <Link to={`/technician/checklist?ticketId=${ticketId}`} className="mt-4 inline-block rounded-lg bg-purple-600 px-4 py-2 font-medium text-white hover:bg-purple-700">Open Work Checklist</Link>
        </div>
      </Layout>
    );
  }

  if (job?.status === 'on_hold') {
    return (
      <Layout>
        <div className="max-w-2xl rounded-2xl border border-amber-200 bg-amber-50 p-6 text-amber-900">
          <h2 className="flex items-center gap-2 text-xl font-semibold"><FiCheckSquare /> This inspection is on hold</h2>
          <p className="mt-2 text-sm">Resume the job from My Jobs before you file the inspection report.</p>
          <Link to={`/technician/my-jobs?ticketId=${ticketId}`} className="mt-4 inline-block rounded-lg bg-amber-600 px-4 py-2 font-medium text-white hover:bg-amber-700">Open Job in My Jobs</Link>
        </div>
      </Layout>
    );
  }

  // Same order as My Jobs and the server: navigate, arrive, start, then report on the site.
  if (!['arrived_on_site', 'in_progress'].includes(job?.status)) {
    return (
      <Layout>
        <div className="max-w-2xl rounded-2xl border border-amber-200 bg-amber-50 p-6 text-amber-900">
          <h2 className="flex items-center gap-2 text-xl font-semibold"><FiCheckSquare /> Arrive on site first</h2>
          <p className="mt-2 text-sm">
            The inspection report opens after you navigate to the site, mark your arrival, and start the job.
          </p>
          <Link
            to={`/technician/my-jobs?ticketId=${ticketId}`}
            className="mt-4 inline-block rounded-lg bg-amber-600 px-4 py-2 font-medium text-white hover:bg-amber-700"
          >
            Open Job in My Jobs
          </Link>
        </div>
      </Layout>
    );
  }

  const questions = [
    { key: 'siteAccessible', label: 'Is the site accessible?', hint: 'Confirm that the team and equipment can safely reach the work area.', value: siteAccessible, notes: siteAccessibleNotes, setNotes: setSiteAccessibleNotes, notesKey: 'siteAccessibleNotes', placeholder: 'Explain the access problem and what is needed...' },
    { key: 'electricalAdequate', label: 'Is the electrical supply adequate?', hint: 'Check the available supply against the expected service requirements.', value: electricalAdequate, notes: electricalNotes, setNotes: setElectricalNotes, notesKey: 'electricalNotes', placeholder: 'Describe the electrical issue and required correction...' },
    { key: 'safetyEquipment', label: 'Is required safety equipment present?', hint: 'Confirm PPE, barriers, isolation equipment, and site controls.', value: safetyEquipment, notes: safetyHazards, setNotes: setSafetyHazards, notesKey: 'safetyHazards', placeholder: 'Describe missing equipment or hazards...' },
  ];

  return (
    <Layout>
      <input
        ref={photoInputRef}
        type="file"
        accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp"
        multiple
        className="hidden"
        onChange={handlePhotoSelection}
      />
      <div className="mx-auto max-w-3xl pb-28 sm:pb-8">
        <div className="mb-6 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
          <div className="p-4 sm:p-5">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
              <div className="flex items-start gap-3">
                <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-purple-50 text-purple-600">
                  <FiCheckSquare size={22} aria-hidden="true" />
                </span>
                <div>
                  <h2 className="text-2xl font-semibold text-slate-800">Site Inspection</h2>
                  <p className="mt-0.5 text-sm text-slate-600">{formatTicketId(ticketId)} for {job.client?.full_name || job.client}</p>
                </div>
              </div>
              <div className="self-start rounded-full bg-slate-100 px-3 py-1.5 text-xs font-medium text-slate-600">Answers save on this device</div>
            </div>

            <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm leading-6 text-amber-900">
              <span className="font-semibold">Draft reminder:</span> answers and notes are saved on this device.
              Selected site photos are not saved after a refresh, so attach them again before completing the inspection.
            </div>
          </div>

          <div className="flex gap-5 overflow-x-auto border-t border-slate-200 bg-slate-50/70 px-4 sm:px-5">
            <button type="button" aria-pressed={activeTab === 'inspection'} onClick={() => setActiveTab('inspection')} className={`min-h-11 whitespace-nowrap border-b-2 px-1 py-3 text-sm font-medium ${activeTab === 'inspection' ? 'border-purple-500 text-purple-700' : 'border-transparent text-slate-500 hover:text-slate-700'}`}>Site Inspection</button>
            <button type="button" aria-pressed={activeTab === 'tds'} onClick={() => setActiveTab('tds')} className={`min-h-11 whitespace-nowrap border-b-2 px-1 py-3 text-sm font-medium ${activeTab === 'tds' ? 'border-purple-500 text-purple-700' : 'border-transparent text-slate-500 hover:text-slate-700'}`}>TDS / Assessment</button>
          </div>
        </div>

        {activeTab === 'tds' ? <TechnicalDataSheetForm ticketId={ticketId} userRole="technician" /> : (
          <>
            <div className="mb-6 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
              <div className="flex items-center justify-between gap-3 text-sm"><span className="font-semibold text-slate-700">Inspection readiness</span><span className="font-bold text-purple-700">{completionCount} of {totalParts} required parts</span></div>
              <div className="mt-3 h-2 overflow-hidden rounded-full bg-slate-100"><div className="h-full rounded-full bg-purple-600 transition-all" style={{ width: `${completionPercent}%` }} /></div>
            </div>

            {message && <div role={messageTone === 'error' ? 'alert' : 'status'} className={`mb-6 rounded-xl border p-4 text-sm font-medium ${messageTone === 'success' ? 'border-emerald-200 bg-emerald-50 text-emerald-800' : messageTone === 'info' ? 'border-blue-200 bg-blue-50 text-blue-800' : 'border-rose-200 bg-rose-50 text-rose-800'}`}>{message}</div>}

            <section className="space-y-4" aria-labelledby="assessment-heading">
              <div><p className="text-xs font-semibold uppercase tracking-[0.2em] text-slate-400">1. Site checks</p><h3 id="assessment-heading" className="mt-1 text-xl font-semibold text-slate-900">Answer every check</h3><p className="mt-1 text-sm text-slate-600">Nothing is preselected. A “No” answer needs a short field note.</p></div>
              {questions.map((question, index) => (
                <div key={question.key} data-has-error={Boolean(fieldErrors[question.key] || fieldErrors[question.notesKey])} className={`rounded-2xl border bg-white p-4 shadow-sm sm:p-5 ${fieldErrors[question.key] || fieldErrors[question.notesKey] ? 'border-rose-300' : 'border-slate-200'}`}>
                  <div className="grid gap-4 sm:grid-cols-[1fr_190px] sm:items-center">
                    <div><p className="font-semibold text-slate-900">{index + 1}. {question.label}</p><p className="mt-1 text-sm leading-5 text-slate-500">{question.hint}</p></div>
                    <AnswerButtons value={question.value} onChange={(value) => chooseAnswer(question.key, value)} label={question.label} />
                  </div>
                  {fieldErrors[question.key] && <p className="mt-2 text-sm font-medium text-rose-700">{fieldErrors[question.key]}</p>}
                  {question.value === false && (
                    <div className="mt-4">
                      <label className="mb-2 block text-sm font-semibold text-rose-900" htmlFor={`site-notes-${question.key}`}>Required explanation</label>
                      <textarea id={`site-notes-${question.key}`} value={question.notes} onChange={(event) => { question.setNotes(event.target.value); setFieldErrors((previous) => ({ ...previous, [question.notesKey]: '' })); }} rows={3} placeholder={question.placeholder} className={`w-full rounded-xl border bg-rose-50 p-3 text-sm text-rose-950 focus:outline-none focus:ring-2 focus:ring-rose-300 ${fieldErrors[question.notesKey] ? 'border-rose-500' : 'border-rose-200'}`} />
                      {fieldErrors[question.notesKey] && <p className="mt-2 text-sm font-medium text-rose-700">{fieldErrors[question.notesKey]}</p>}
                    </div>
                  )}
                </div>
              ))}
            </section>

            {serviceChecks.length > 0 && (
              <section className="mt-8 space-y-4" aria-labelledby="service-checks-heading">
                <div><p className="text-xs font-semibold uppercase tracking-[0.2em] text-slate-400">2. Service checks</p><h3 id="service-checks-heading" className="mt-1 text-xl font-semibold text-slate-900">Checks for the requested service</h3><p className="mt-1 text-sm text-slate-600">Set by the office for each service. A “No” answer needs a short field note.</p></div>
                {serviceChecks.map((check, index) => {
                  const answer = serviceAnswers[check.key]?.answer;
                  const answerError = fieldErrors[`service:${check.key}`];
                  const notesError = fieldErrors[`serviceNotes:${check.key}`];
                  return (
                    <div key={check.key} data-has-error={Boolean(answerError || notesError)} className={`rounded-2xl border bg-white p-4 shadow-sm sm:p-5 ${answerError || notesError ? 'border-rose-300' : 'border-slate-200'}`}>
                      <div className="grid gap-4 sm:grid-cols-[1fr_190px] sm:items-center">
                        <div>
                          <p className="text-xs font-semibold text-purple-700">{check.serviceName}</p>
                          <p className="font-semibold text-slate-900">{index + 1}. {check.title}</p>
                          {check.description && <p className="mt-1 text-sm leading-5 text-slate-500">{check.description}</p>}
                        </div>
                        <AnswerButtons value={typeof answer === 'boolean' ? answer : null} onChange={(value) => chooseServiceAnswer(check.key, value)} label={check.title} />
                      </div>
                      {answerError && <p className="mt-2 text-sm font-medium text-rose-700">{answerError}</p>}
                      {answer === false && (
                        <div className="mt-4">
                          <label className="mb-2 block text-sm font-semibold text-rose-900" htmlFor={`service-notes-${index}`}>Required explanation</label>
                          <textarea id={`service-notes-${index}`} value={serviceAnswers[check.key]?.notes || ''} onChange={(event) => setServiceNotes(check.key, event.target.value)} rows={3} placeholder="Describe the problem and what is needed..." className={`w-full rounded-xl border bg-rose-50 p-3 text-sm text-rose-950 focus:outline-none focus:ring-2 focus:ring-rose-300 ${notesError ? 'border-rose-500' : 'border-rose-200'}`} />
                          {notesError && <p className="mt-2 text-sm font-medium text-rose-700">{notesError}</p>}
                        </div>
                      )}
                    </div>
                  );
                })}
              </section>
            )}

            <section className="mt-8" aria-labelledby="recommendation-heading" data-has-error={Boolean(fieldErrors.recommendation)}>
              <p className="text-xs font-semibold uppercase tracking-[0.2em] text-slate-400">{serviceChecks.length > 0 ? 3 : 2}. Decision</p><h3 id="recommendation-heading" className="mt-1 text-xl font-semibold text-slate-900">Overall recommendation</h3>
              <div className="mt-4 grid gap-3 sm:grid-cols-3">
                {RECOMMENDATIONS.map((option) => (
                  <button key={option.value} type="button" aria-pressed={recommendation === option.value} onClick={() => { setRecommendation(option.value); setFieldErrors((previous) => ({ ...previous, recommendation: '' })); }} className={`rounded-2xl border p-4 text-left transition ${recommendation === option.value ? 'border-purple-600 bg-purple-50 ring-2 ring-purple-100' : 'border-slate-200 bg-white hover:border-slate-400'}`}>
                    <span className="block text-sm font-semibold text-slate-900">{option.label}</span><span className="mt-2 block text-xs leading-5 text-slate-500">{option.description}</span>
                  </button>
                ))}
              </div>
              {fieldErrors.recommendation && <p className="mt-2 text-sm font-medium text-rose-700">{fieldErrors.recommendation}</p>}
            </section>

            <section className="mt-8 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5" aria-labelledby="evidence-heading" data-has-error={Boolean(fieldErrors.photos)}>
              <p className="text-xs font-semibold uppercase tracking-[0.2em] text-slate-400">{serviceChecks.length > 0 ? 4 : 3}. Findings and evidence</p><h3 id="evidence-heading" className="mt-1 text-xl font-semibold text-slate-900">Record what the next team needs</h3>
              <label className="mt-5 block text-sm font-semibold text-slate-800" htmlFor="inspection-notes">Inspection notes</label>
              <textarea id="inspection-notes" value={techNotes} onChange={(event) => setTechNotes(event.target.value)} rows={5} className="mt-2 w-full rounded-xl border border-slate-300 p-3 text-sm focus:outline-none focus:ring-2 focus:ring-purple-300" placeholder="Describe site conditions, measurements, obstacles, and special requirements..." />
              <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div><p className="text-sm font-semibold text-slate-800">Site photos <span className="text-rose-600">(required)</span></p><p className="mt-1 text-xs text-slate-500">{photoSummary}. JPG, PNG, or WebP; up to 10 MB each and 20 photos.</p></div>
                <button type="button" onClick={() => photoInputRef.current?.click()} className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border-2 border-dashed border-purple-300 bg-purple-50 px-5 py-2.5 text-sm font-semibold text-purple-800 hover:bg-purple-100"><FiImage /> Add site photos</button>
              </div>
              {fieldErrors.photos && <p className="mt-2 text-sm font-medium text-rose-700">{fieldErrors.photos}</p>}
              {photos.length > 0 && <div className="mt-4 space-y-2">{photos.map((photo, index) => (
                <div key={`${photo.name}-${photo.lastModified}-${index}`} className="flex items-center justify-between gap-3 rounded-xl bg-slate-50 px-2 py-2 text-sm ring-1 ring-slate-200"><span className="flex min-w-0 items-center gap-2"><img src={photoPreviews[index]} alt={`Site photo ${index + 1}`} className="h-12 w-12 shrink-0 rounded-lg object-cover" /><span className="min-w-0 truncate text-slate-700">{photo.name}</span></span><button type="button" aria-label={`Remove ${photo.name}`} onClick={() => setPhotos((previous) => previous.filter((_, photoIndex) => photoIndex !== index))} className="shrink-0 rounded-lg p-2 text-rose-600 hover:bg-rose-50"><FiTrash2 /></button></div>
              ))}</div>}
            </section>

            <div className="fixed inset-x-0 bottom-0 z-20 border-t border-slate-200 bg-white/95 p-3 shadow-[0_-8px_30px_rgba(15,23,42,0.08)] backdrop-blur sm:static sm:mt-8 sm:border-0 sm:bg-transparent sm:p-0 sm:shadow-none">
              <div className="mx-auto flex max-w-3xl gap-3">
                <button type="button" onClick={requestLeave} className="inline-flex min-h-12 items-center justify-center rounded-xl border border-slate-300 bg-white px-5 font-semibold text-slate-700 hover:bg-slate-50">Back</button>
                <button type="button" onClick={requestSubmit} disabled={submitting || submitted} className="inline-flex min-h-12 flex-1 items-center justify-center gap-2 rounded-xl bg-purple-600 px-5 font-semibold text-white hover:bg-purple-700 disabled:cursor-not-allowed disabled:opacity-50"><FiSend /> {submitting ? 'Submitting inspection...' : 'Review and complete inspection'}</button>
              </div>
            </div>
          </>
        )}
      </div>

      {reviewOpen ? (
        <ConfirmationDialog
          title="Complete the inspection?"
          message="This sends the report to the office and ends the inspection visit."
          tone="brand"
          icon="info"
          confirmLabel="Complete inspection"
          cancelLabel="Keep editing"
          onCancel={() => setReviewOpen(false)}
          onConfirm={handleSubmit}
        >
          <ul className="space-y-1 rounded-lg bg-slate-50 p-3 text-sm text-slate-700">
            <li><span className="font-semibold">Recommendation:</span> {RECOMMENDATIONS.find((option) => option.value === recommendation)?.label}</li>
            <li><span className="font-semibold">Checks answered “No”:</span> {[siteAccessible, electricalAdequate, safetyEquipment].filter((value) => value === false).length + serviceChecks.filter((check) => serviceAnswers[check.key]?.answer === false).length} of {3 + serviceChecks.length}</li>
            <li><span className="font-semibold">Site photos:</span> {photos.length}</li>
          </ul>
        </ConfirmationDialog>
      ) : null}

      {leaveOpen ? (
        <ConfirmationDialog
          title="Leave the inspection?"
          message="Your answers stay saved on this device, but the selected site photos will be removed. Attach them again when you come back."
          tone="warning"
          icon="warning"
          confirmLabel="Leave"
          cancelLabel="Stay"
          onCancel={() => setLeaveOpen(false)}
          onConfirm={() => { setLeaveOpen(false); setPhotos([]); navigate('/technician/my-jobs'); }}
        />
      ) : null}
    </Layout>
  );
}
