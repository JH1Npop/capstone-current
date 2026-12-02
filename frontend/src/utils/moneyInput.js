// Money typed by staff: shown with thousands separators ("150,000.50"), stored without them
// ("150000.50") so the server always reads the amount the person sees.

/**
 * Clean what was typed. Returns the plain amount ("150000.5"), '' for an empty box, or null when
 * the text is not an amount (the input then keeps its previous value).
 */
export const normalizeMoneyInput = (rawValue, { maxWholeDigits = 12 } = {}) => {
  const ungrouped = String(rawValue ?? '').trim().replace(/[,\s₱]/g, '').replace(/^PHP/i, '');
  if (ungrouped === '') return '';
  const pattern = new RegExp(`^\\d{0,${maxWholeDigits}}(?:\\.\\d{0,2})?$`);
  if (!pattern.test(ungrouped)) return null;
  const [whole = '', fraction] = ungrouped.split('.');
  const normalizedWhole = whole.replace(/^0+(?=\d)/, '') || '0';
  return fraction === undefined ? normalizedWhole : `${normalizedWhole}.${fraction}`;
};

/** Show an amount with thousands separators. Saved text such as "PHP 1,500" is shown by its digits. */
export const formatMoneyInput = (value) => {
  if (value === null || value === undefined || value === '') return '';
  const digits = String(value).replace(/[^0-9.]/g, '');
  if (digits === '') return '';
  const [whole = '', ...rest] = digits.split('.');
  const fraction = rest.length ? rest.join('').slice(0, 2) : undefined;
  const groupedWhole = (whole.replace(/^0+(?=\d)/, '') || '0').replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return fraction === undefined ? groupedWhole : `${groupedWhole}.${fraction}`;
};

/** A complete amount: digits with up to two decimals ("1500", "1500.5"). */
export const isCompleteMoneyInput = (value, { maxWholeDigits = 12 } = {}) => (
  new RegExp(`^\\d{1,${maxWholeDigits}}(?:\\.\\d{1,2})?$`).test(String(value ?? ''))
);
