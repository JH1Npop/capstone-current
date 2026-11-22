import { useEffect, useRef, useState } from 'react';
import { FiAlertTriangle, FiCheckCircle, FiDownload, FiFileText, FiUpload, FiX } from 'react-icons/fi';
import { applyDatasetImport, downloadDatasetExcel, previewDatasetImport } from '../../api/api';

const ACTION_STYLES = {
  create: { label: 'New', className: 'bg-emerald-100 text-emerald-800' },
  update: { label: 'Changed', className: 'bg-blue-100 text-blue-800' },
  conflict: { label: 'Changed by someone else', className: 'bg-amber-100 text-amber-800' },
  error: { label: 'Needs fixing', className: 'bg-red-100 text-red-800' },
};

const COUNT_LABELS = [
  ['create', 'new'],
  ['update', 'changed'],
  ['unchanged', 'unchanged'],
  ['conflict', 'conflicts'],
  ['error', 'need fixing'],
];

/**
 * Export to Excel / Import from Excel buttons with a preview-first import dialog.
 * The server decides permissions; these props only hide buttons the user cannot use.
 */
export default function ExcelImportExport({ dataset, label, canExport, canImport, onImported }) {
  const [open, setOpen] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [message, setMessage] = useState('');

  const exportFile = async () => {
    setExporting(true);
    setMessage('');
    try {
      await downloadDatasetExcel(dataset);
    } catch (error) {
      setMessage(error.message);
    } finally {
      setExporting(false);
    }
  };

  if (!canExport && !canImport) return null;

  return (
    <>
      {canExport ? (
        <button
          type="button"
          onClick={exportFile}
          disabled={exporting}
          className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-60"
        >
          <FiDownload size={16} /> {exporting ? 'Exporting…' : 'Export to Excel'}
        </button>
      ) : null}
      {canImport ? (
        <button
          type="button"
          onClick={() => { setMessage(''); setOpen(true); }}
          className="inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50"
        >
          <FiUpload size={16} /> Import from Excel
        </button>
      ) : null}
      {message ? <p role="alert" className="w-full text-sm text-red-700">{message}</p> : null}
      {open ? (
        <ImportDialog
          dataset={dataset}
          label={label}
          canExport={canExport}
          onClose={() => setOpen(false)}
          onImported={onImported}
        />
      ) : null}
    </>
  );
}

function ImportDialog({ dataset, label, canExport, onClose, onImported }) {
  const closeRef = useRef(null);
  const [file, setFile] = useState(null);
  const [reason, setReason] = useState('');
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(null);

  useEffect(() => {
    closeRef.current?.focus();
    const onKey = (event) => { if (event.key === 'Escape' && !busy) onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, onClose]);

  const chooseFile = (event) => {
    setFile(event.target.files?.[0] || null);
    setPreview(null);
    setDone(null);
    setError('');
  };

  const runPreview = async () => {
    if (!file) return;
    setBusy(true);
    setError('');
    const result = await previewDatasetImport(dataset, file);
    setBusy(false);
    if (result.ok) setPreview(result.data);
    else { setPreview(null); setError(result.message); }
  };

  const runApply = async () => {
    setBusy(true);
    setError('');
    const result = await applyDatasetImport(dataset, file, preview.file_hash, reason);
    setBusy(false);
    if (result.ok) {
      setDone(result.data);
      onImported?.(result.data);
    } else {
      setError(result.message);
      if (result.data) setPreview(result.data);
    }
  };

  const counts = preview?.counts || {};
  const reasonMissing = preview?.needs_reason && !reason.trim();

  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center bg-slate-950/45 px-4 py-6 backdrop-blur-sm" onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
      <div role="dialog" aria-modal="true" aria-labelledby="excel-import-title" className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 px-5 py-4">
          <div className="flex items-start gap-3">
            <span className="grid h-10 w-10 flex-none place-items-center rounded-xl bg-emerald-100 text-emerald-700"><FiFileText /></span>
            <div>
              <h2 id="excel-import-title" className="text-lg font-semibold text-slate-950">Import {label} from Excel</h2>
              <p className="text-sm text-slate-600">You will see every change before anything is saved. Nothing is ever deleted.</p>
            </div>
          </div>
          <button ref={closeRef} type="button" onClick={onClose} disabled={busy} aria-label="Close" className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 disabled:opacity-50"><FiX /></button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {done ? (
            <div role="status" className="flex items-start gap-3 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900">
              <FiCheckCircle className="mt-0.5 flex-none" />
              <p>Imported: {done.counts.create} new, {done.counts.update} changed. Reference {done.reference} is in the Activity Logs.</p>
            </div>
          ) : (
            <>
              <ol className="list-decimal space-y-1 pl-5 text-sm text-slate-600">
                <li>{canExport ? 'Export to Excel first, or use your own file with the same column names.' : 'Use a file with the same column names as the export.'}</li>
                <li>Edit the rows. Leave ID empty for new {label.toLowerCase()}.</li>
                <li>Choose the file and press Check file.</li>
              </ol>
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <label className="flex-1 text-sm font-medium text-slate-700">
                  Excel file (.xlsx)
                  <input type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" onChange={chooseFile} disabled={busy} className="mt-1 block w-full text-sm text-slate-700 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-100 file:px-3 file:py-2 file:text-sm file:font-semibold" />
                </label>
                <button type="button" onClick={runPreview} disabled={!file || busy} className="inline-flex min-h-10 items-center justify-center rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">
                  {busy && !preview ? 'Checking…' : 'Check file'}
                </button>
              </div>
            </>
          )}

          {error ? (
            <div role="alert" className="flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              <FiAlertTriangle className="mt-0.5 flex-none" /> <span>{error}</span>
            </div>
          ) : null}

          {preview && !done ? (
            <section aria-label="Import preview" className="space-y-3">
              <p data-testid="excel-import-counts" className="text-sm font-semibold text-slate-800">
                {COUNT_LABELS.map(([key, text]) => `${counts[key] || 0} ${text}`).join(' · ')}
              </p>
              {preview.can_apply ? null : (
                <p className="text-sm text-slate-600">
                  {(counts.error || counts.conflict)
                    ? 'Fix the rows below in Excel, save, and check the file again. Nothing has been saved.'
                    : 'There is nothing to import: every row matches what is already in the system.'}
                </p>
              )}
              <ul className="divide-y divide-slate-100 rounded-xl border border-slate-200">
                {preview.rows.map((row) => {
                  const style = ACTION_STYLES[row.action] || ACTION_STYLES.error;
                  return (
                    <li key={`${row.row}-${row.key}`} className="space-y-1 px-3 py-2 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-slate-900">Row {row.row}</span>
                        {row.key ? <span className="text-slate-600">{row.key}</span> : null}
                        <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${style.className}`}>{style.label}</span>
                      </div>
                      {row.changes.map((change) => (
                        <p key={change.column} className="break-words text-slate-700">
                          {change.column}: <span className="text-slate-500 line-through">{change.old || '(empty)'}</span> → <span className="font-medium">{change.new || '(empty)'}</span>
                        </p>
                      ))}
                      {row.errors.map((text) => <p key={text} className="text-red-700">{text}</p>)}
                      {row.warnings.map((text) => <p key={text} className="text-amber-700">{text}</p>)}
                    </li>
                  );
                })}
              </ul>
              {preview.needs_reason ? (
                <label className="block text-sm font-medium text-slate-700">
                  {preview.reason_label || 'Reason'}
                  <input type="text" value={reason} maxLength={200} onChange={(event) => setReason(event.target.value)} placeholder="For example: year-end stock count" className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" />
                </label>
              ) : null}
            </section>
          ) : null}
        </div>

        <div className="flex justify-end gap-2 border-t border-slate-200 px-5 py-3">
          <button type="button" onClick={onClose} disabled={busy} className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50">
            {done ? 'Close' : 'Cancel'}
          </button>
          {!done && preview?.can_apply ? (
            <button type="button" onClick={runApply} disabled={busy || reasonMissing} className="rounded-lg bg-brand-500 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-600 disabled:opacity-50">
              {busy ? 'Importing…' : `Import ${(counts.create || 0) + (counts.update || 0)} row(s)`}
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
