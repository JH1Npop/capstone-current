import { formatMoneyInput, normalizeMoneyInput } from '../../utils/moneyInput';

// A money box: shows "150,000.50" while typing and hands back the plain amount ("150000.50").
// `onValueChange(amount)` receives the plain amount; other props go to the <input>.
export default function MoneyInput({ value, onValueChange, className = '', maxWholeDigits = 12, ...props }) {
  return (
    <input
      type="text"
      inputMode="decimal"
      autoComplete="off"
      maxLength={maxWholeDigits + Math.floor((maxWholeDigits - 1) / 3) + 3}
      {...props}
      value={formatMoneyInput(value)}
      onChange={(event) => {
        const next = normalizeMoneyInput(event.target.value, { maxWholeDigits });
        if (next !== null) onValueChange(next);
      }}
      className={`tabular-nums ${className}`}
    />
  );
}
