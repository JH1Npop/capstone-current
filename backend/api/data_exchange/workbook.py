"""Safe .xlsx reading and writing for the Excel import/export feature.

The rules every dataset shares live here:
- export writes a "Data" sheet plus a "Read me" sheet; text cells are stored as
  text, so a value such as "=1+1" or "0917..." comes back exactly as exported;
- import accepts only small, macro-free .xlsx files (zip-bomb and row caps),
  refuses formula cells, and maps the header row by column label.
"""

import hashlib
import io
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 60 * 1024 * 1024
MAX_ZIP_ENTRIES = 200
MAX_DATA_ROWS = 5000
BLANK_TEXT_ROWS = 1000
DATA_SHEET = 'Data'
README_SHEET = 'Read me'
XLSX_CONTENT_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

LOCKED_FILL = PatternFill('solid', fgColor='E5E7EB')
HEADER_FILL = PatternFill('solid', fgColor='1F2937')


class WorkbookError(Exception):
    """The file as a whole cannot be read; nothing in it is used."""


@dataclass
class Column:
    key: str
    label: str
    kind: str = 'text'          # text | int | decimal | date | choice
    editable: bool = True       # False: shown for reference, changes are ignored
    required: bool = False      # must have a value on a new row
    choices: tuple = ()         # (value, label) pairs for kind == 'choice'
    help: str = ''
    width: int = 18

    def choice_label(self, value):
        return dict(self.choices).get(value, value or '')


@dataclass
class ParsedRow:
    number: int                 # Excel row number, for messages
    values: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)


def file_fingerprint(raw_bytes):
    return hashlib.sha256(raw_bytes).hexdigest()


def row_version(values):
    """A short, stable hash of a record's editable values at export time."""
    text = '\x1f'.join(f'{key}={_canonical(value)}' for key, value in sorted(values.items()))
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]


def _canonical(value):
    if value is None:
        return ''
    if isinstance(value, Decimal):
        return format(value.normalize(), 'f') if value == value.to_integral() else format(value, 'f')
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


# ---------------------------------------------------------------- export

def build_workbook(*, title, columns, records, notes=()):
    """records: list of dicts keyed by column key (raw values, choices as stored values)."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = DATA_SHEET

    for index, column in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=index, value=column.label)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = HEADER_FILL
        sheet.column_dimensions[get_column_letter(index)].width = column.width
    sheet.freeze_panes = 'A2'

    for row_index, record in enumerate(records, start=2):
        for col_index, column in enumerate(columns, start=1):
            _write_cell(sheet.cell(row=row_index, column=col_index), column, record.get(column.key))
            if not column.editable:
                sheet.cell(row=row_index, column=col_index).fill = LOCKED_FILL

    # Rows typed below the export keep text as text in Excel too (codes and phone
    # numbers such as 0917... would otherwise lose their leading zero).
    first_blank = len(records) + 2
    for col_index, column in enumerate(columns, start=1):
        if column.kind == 'text':
            for row_index in range(first_blank, first_blank + BLANK_TEXT_ROWS):
                sheet.cell(row=row_index, column=col_index).number_format = '@'

    readme = workbook.create_sheet(README_SHEET)
    readme.column_dimensions['A'].width = 28
    readme.column_dimensions['B'].width = 90
    lines = [
        (title, ''),
        ('', ''),
        ('How to use', 'Edit rows on the "Data" sheet, save as .xlsx, then use Import from Excel. You will see a preview before anything changes.'),
        ('New rows', 'Leave the ID cell empty to add a new record.'),
        ('Removing rows', 'Deleting a row from this file does NOT delete the record. Nothing is ever deleted by an import.'),
        ('Grey columns', 'Grey columns are for reference only. Changes to them are ignored.'),
        ('Row version', 'Do not edit. It tells the system if someone else changed the record after you exported it.'),
        ('Formulas', 'Type plain values. Cells with formulas are refused.'),
        *notes,
        ('', ''),
        ('Column', 'Meaning'),
    ]
    for column in columns:
        meaning = column.help or ''
        if column.kind == 'choice':
            meaning = f"{meaning} Allowed: {', '.join(label for _, label in column.choices)}.".strip()
        if not column.editable:
            meaning = f'{meaning} (reference only)'.strip()
        lines.append((column.label, meaning))
    for row_index, (left, right) in enumerate(lines, start=1):
        readme.cell(row=row_index, column=1, value=left).data_type = 's'
        readme.cell(row=row_index, column=2, value=right).data_type = 's'
    readme['A1'].font = Font(bold=True, size=14)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _write_cell(cell, column, value):
    if value is None or value == '':
        cell.value = None
        if column.kind == 'text':
            cell.number_format = '@'
        return
    if column.kind == 'choice':
        value = column.choice_label(value)
    if column.kind in ('text', 'choice'):
        cell.value = str(value)
        # Never let a stored text value become a formula in Excel.
        cell.data_type = 's'
        cell.number_format = '@'
    elif column.kind == 'int':
        cell.value = int(value)
    elif column.kind == 'decimal':
        cell.value = float(value)
        cell.number_format = '#,##0.00'
    elif column.kind == 'date':
        cell.value = value
        cell.number_format = 'yyyy-mm-dd'
    else:
        cell.value = str(value)
        cell.data_type = 's'


# ---------------------------------------------------------------- import

def check_upload(uploaded_file):
    """Return the raw bytes of a safe .xlsx upload or raise WorkbookError."""
    if uploaded_file is None:
        raise WorkbookError('Choose an Excel (.xlsx) file to import.')
    name = (getattr(uploaded_file, 'name', '') or '').lower()
    if not name.endswith('.xlsx'):
        raise WorkbookError('Only Excel .xlsx files can be imported. In Excel use File > Save As > Excel Workbook (.xlsx).')
    if uploaded_file.size > MAX_UPLOAD_BYTES:
        raise WorkbookError('The file is larger than 5 MB. Split it into smaller files.')
    raw = uploaded_file.read()
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ZIP_ENTRIES:
                raise WorkbookError('The file has an unexpected structure and was not read.')
            if sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_BYTES:
                raise WorkbookError('The file expands to too much data and was not read.')
            names = {entry.filename.lower() for entry in entries}
            if any(entry.endswith('vbaproject.bin') for entry in names):
                raise WorkbookError('Files with macros are not accepted. Save it as a plain .xlsx workbook.')
            if '[content_types].xml' not in names:
                raise WorkbookError('This is not a valid Excel workbook.')
    except zipfile.BadZipFile as exc:
        raise WorkbookError('This is not a valid Excel workbook.') from exc
    return raw


def read_rows(raw, columns):
    """Parse the Data sheet into ParsedRow objects (typed values, per-cell errors)."""
    try:
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False)
    except Exception as exc:  # openpyxl raises many types for damaged files
        raise WorkbookError('The workbook could not be opened. Save it again in Excel as .xlsx and retry.') from exc
    try:
        if DATA_SHEET not in workbook.sheetnames:
            raise WorkbookError(f'The workbook has no "{DATA_SHEET}" sheet. Start from an exported file.')
        sheet = workbook[DATA_SHEET]
        rows = sheet.iter_rows()
        header = next(rows, None)
        if not header:
            raise WorkbookError('The "Data" sheet is empty.')
        by_label = {column.label.strip().lower(): column for column in columns}
        positions = {}
        for index, cell in enumerate(header):
            label = str(cell.value or '').strip().lower()
            if label in by_label:
                if by_label[label].key in positions:
                    raise WorkbookError(f'The column "{by_label[label].label}" appears twice.')
                positions[by_label[label].key] = index
        missing = [column.label for column in columns if column.required and column.key not in positions]
        if missing:
            raise WorkbookError(f'Missing column(s): {", ".join(missing)}. Start from an exported file.')

        parsed = []
        for row_number, cells in enumerate(rows, start=2):
            cells = list(cells)
            if all(_is_blank(cell.value) for cell in cells):
                continue
            if len(parsed) >= MAX_DATA_ROWS:
                raise WorkbookError(f'The file has more than {MAX_DATA_ROWS} rows. Split it into smaller files.')
            row = ParsedRow(number=row_number)
            for column in columns:
                if column.key not in positions:
                    continue
                index = positions[column.key]
                cell = cells[index] if index < len(cells) else None
                if cell is not None and cell.data_type == 'f':
                    row.errors.append(f'{column.label}: formulas are not allowed, type the value.')
                    continue
                try:
                    row.values[column.key] = parse_value(column, cell.value if cell is not None else None)
                except ValueError as exc:
                    row.errors.append(f'{column.label}: {exc}')
            parsed.append(row)
        return parsed, set(positions)
    finally:
        workbook.close()


def _is_blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def parse_value(column, value):
    if _is_blank(value):
        return None
    if column.kind == 'text':
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return str(value).strip()
    if column.kind == 'int':
        if isinstance(value, bool):
            raise ValueError('must be a whole number.')
        try:
            number = Decimal(str(value).replace(',', '').strip())
        except InvalidOperation:
            raise ValueError('must be a whole number.')
        if number != number.to_integral():
            raise ValueError('must be a whole number.')
        return int(number)
    if column.kind == 'decimal':
        try:
            number = Decimal(str(value).replace(',', '').replace('PHP', '').replace('₱', '').strip())
        except InvalidOperation:
            raise ValueError('must be a number.')
        return number.quantize(Decimal('0.01'))
    if column.kind == 'date':
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = str(value).strip()
        for fmt in ('%Y-%m-%d', '%m/%d/%Y', '%d/%m/%Y'):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        raise ValueError('must be a date like 2026-11-23.')
    if column.kind == 'choice':
        text = str(value).strip().lower()
        for stored, label in column.choices:
            if text in (str(stored).lower(), str(label).lower()):
                return stored
        raise ValueError(f'"{value}" is not one of: {", ".join(label for _, label in column.choices)}.')
    return value
