import { api, getApiErrorMessage } from './core';

// Excel (.xlsx) import/export: /api/data-exchange/<dataset>/{export,preview,apply}/

export const downloadDatasetExcel = async (dataset) => {
  try {
    const response = await api.get(`/data-exchange/${dataset}/export/`, { responseType: 'blob' });
    const disposition = response.headers?.['content-disposition'] || '';
    const filename = disposition.match(/filename="?([^";]+)"?/i)?.[1] || `afn-${dataset}.xlsx`;
    const url = window.URL.createObjectURL(response.data);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.URL.revokeObjectURL(url);
    return filename;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to export to Excel.'));
  }
};

const importForm = (file, extra = {}) => {
  const form = new FormData();
  form.append('file', file);
  Object.entries(extra).forEach(([key, value]) => {
    if (value !== undefined && value !== null) form.append(key, value);
  });
  return form;
};

// Returns { ok, data, message }; a refused import still carries the preview so rows can be shown.
const postImport = async (url, form, fallback) => {
  try {
    const response = await api.post(url, form);
    return { ok: true, data: response.data, message: '' };
  } catch (error) {
    const body = error?.response?.data;
    return {
      ok: false,
      data: body?.preview || null,
      message: body?.detail || getApiErrorMessage(error, fallback),
    };
  }
};

export const previewDatasetImport = (dataset, file, reason = '') => postImport(
  `/data-exchange/${dataset}/preview/`,
  importForm(file, { reason }),
  'Unable to read the Excel file.',
);

export const applyDatasetImport = (dataset, file, fileHash, reason = '') => postImport(
  `/data-exchange/${dataset}/apply/`,
  importForm(file, { file_hash: fileHash, reason }),
  'Unable to import the Excel file.',
);
