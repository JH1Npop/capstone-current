"""Preview and apply rules shared by every Excel dataset.

- A row with an ID updates that record; an unknown ID is an error, never a create.
- A row without an ID creates a record; a natural-key match (SKU, email, name)
  is an error so the same thing cannot be added twice.
- If the record changed in the system after the file was exported (row version
  differs), the row is a conflict.
- Rows missing from the file are left alone; an import never deletes.
- Preview writes nothing. Apply only runs when the uploaded file is the one that
  was previewed and the preview had no errors or conflicts; it then saves every
  row in one database transaction, so either all rows are saved or none.
"""

from dataclasses import dataclass, field

from django.db import transaction

from .workbook import _canonical, file_fingerprint, read_rows, row_version


class ImportRefused(Exception):
    def __init__(self, message, preview=None):
        super().__init__(message)
        self.message = message
        self.preview = preview


@dataclass
class RowPlan:
    number: int
    action: str                      # create | update | unchanged | conflict | error
    key: str = ''
    obj: object = None
    values: dict = field(default_factory=dict)
    changes: list = field(default_factory=list)   # [(column, old, new)]
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    needs_reason: bool = False


class Dataset:
    """Subclasses describe one kind of record."""

    name = ''
    label = ''
    columns = ()
    id_key = 'id'
    natural_key = None              # column key used to stop duplicates
    allow_update = True
    activity_category = 'system'
    reason_label = ''               # when set, some changes need a typed reason
    view_capabilities = ()          # export
    manage_capabilities = ()        # preview/apply (None: decided by import_roles alone)
    import_roles = None             # e.g. ('superadmin',) to restrict import to those roles

    # --- to implement
    def queryset(self):
        raise NotImplementedError

    def export_values(self, obj):
        """All column values for one record (choices as stored values)."""
        raise NotImplementedError

    def find_by_natural_key(self, value):
        return None

    def check_create(self, plan, ctx):
        """Fill plan.errors / plan.warnings for a new row. Must not write."""

    def check_update(self, plan, ctx):
        """Fill plan.errors / plan.warnings for a changed row. Must not write."""

    def save_create(self, plan, ctx):
        raise NotImplementedError

    def save_update(self, plan, ctx):
        raise NotImplementedError

    # --- shared helpers
    @property
    def editable_keys(self):
        return [column.key for column in self.columns if column.editable]

    def comparable(self, key, value):
        """Normalise a value before comparing file and database."""
        return _canonical(value)

    def version_of(self, obj):
        values = self.export_values(obj)
        return row_version({key: self.comparable(key, values.get(key)) for key in self.editable_keys})

    def export_records(self):
        records = []
        for obj in self.queryset():
            values = self.export_values(obj)
            values['row_version'] = self.version_of(obj)
            records.append(values)
        return records


def build_preview(dataset, raw, ctx, *, lock=False):
    rows, present = read_rows(raw, dataset.columns)
    plans = []
    seen_ids, seen_keys = {}, {}
    ids = [row.values.get(dataset.id_key) for row in rows if row.values.get(dataset.id_key) is not None]
    queryset = dataset.queryset().filter(pk__in=ids)
    if lock:
        # Apply: lock the rows before the version check, so nothing can change them
        # between that check and the save (matters on PostgreSQL).
        queryset = queryset.select_for_update(of=('self',))
    existing = {obj.pk: obj for obj in queryset} if ids else {}
    compare_keys = [key for key in dataset.editable_keys if key in present]

    for row in rows:
        record_id = row.values.get(dataset.id_key)
        natural = row.values.get(dataset.natural_key) if dataset.natural_key else None
        plan = RowPlan(number=row.number, action='error', values=row.values, errors=list(row.errors))
        plan.key = str(natural or record_id or '')

        if record_id is not None:
            if record_id in seen_ids:
                plan.errors.append(f'ID {record_id} is also on row {seen_ids[record_id]}.')
            seen_ids.setdefault(record_id, row.number)
        if natural:
            folded = str(natural).strip().lower()
            if folded in seen_keys:
                plan.errors.append(f'{_label(dataset, dataset.natural_key)} "{natural}" is also on row {seen_keys[folded]}.')
            seen_keys.setdefault(folded, row.number)

        if plan.errors:
            plans.append(plan)
            continue

        if record_id is None:
            match = dataset.find_by_natural_key(natural) if natural else None
            if match is not None:
                plan.errors.append(
                    f'{_label(dataset, dataset.natural_key)} "{natural}" already exists (ID {match.pk}). '
                    'Export again so the row has its ID, or use a different value.'
                )
            else:
                plan.action = 'create'
                dataset.check_create(plan, ctx)
        else:
            obj = existing.get(record_id)
            if obj is None:
                plan.errors.append(f'ID {record_id} does not exist. Leave the ID empty to add a new record.')
            else:
                plan.obj = obj
                current = dataset.export_values(obj)
                plan.changes = [
                    (key, current.get(key), row.values.get(key))
                    for key in compare_keys
                    if dataset.comparable(key, current.get(key)) != dataset.comparable(key, row.values.get(key))
                ]
                exported_version = row.values.get('row_version')
                if not plan.changes:
                    plan.action = 'unchanged'
                elif not dataset.allow_update:
                    plan.errors.append('Existing records cannot be changed by import. Make the change in the app.')
                elif exported_version and exported_version != dataset.version_of(obj):
                    plan.action = 'conflict'
                    plan.errors.append('Someone changed this record after the file was exported. Export again and redo this row.')
                else:
                    plan.action = 'update'
                    dataset.check_update(plan, ctx)

        if plan.errors and plan.action != 'conflict':
            plan.action = 'error'
        plans.append(plan)

    return plans


def summarize(dataset, plans, raw, ctx):
    counts = {name: 0 for name in ('create', 'update', 'unchanged', 'conflict', 'error')}
    for plan in plans:
        counts[plan.action] += 1
    needs_reason = any(plan.needs_reason for plan in plans if plan.action in ('create', 'update'))
    reason_missing = needs_reason and not (ctx.get('reason') or '').strip()
    return {
        'dataset': dataset.name,
        'file_hash': file_fingerprint(raw),
        'counts': counts,
        'needs_reason': needs_reason,
        'reason_label': dataset.reason_label,
        'can_apply': counts['error'] == 0 and counts['conflict'] == 0 and (counts['create'] + counts['update']) > 0,
        'rows': [_row_json(dataset, plan) for plan in plans if plan.action != 'unchanged'][:500],
    }


def preview(dataset, raw, ctx):
    plans = build_preview(dataset, raw, ctx)
    return summarize(dataset, plans, raw, ctx)


def apply(dataset, raw, ctx, *, expected_hash):
    if not expected_hash or expected_hash != file_fingerprint(raw):
        raise ImportRefused('This is not the file you previewed. Preview it again before importing.')
    with transaction.atomic():
        plans = build_preview(dataset, raw, ctx, lock=True)
        result = summarize(dataset, plans, raw, ctx)
        if not result['can_apply']:
            raise ImportRefused('The file has rows that need fixing. Nothing was imported.', result)
        if result['needs_reason'] and not (ctx.get('reason') or '').strip():
            raise ImportRefused(f'{dataset.reason_label or "A reason"} is required. Nothing was imported.', result)
        for plan in plans:
            try:
                if plan.action == 'create':
                    dataset.save_create(plan, ctx)
                elif plan.action == 'update':
                    dataset.save_update(plan, ctx)
            except ImportRefused:
                raise
            except Exception as exc:  # any failure undoes the whole import
                message = _error_text(exc)
                raise ImportRefused(f'Row {plan.number}: {message} Nothing was imported.', result) from exc
        return result


def _label(dataset, key):
    for column in dataset.columns:
        if column.key == key:
            return column.label
    return key


def _row_json(dataset, plan):
    return {
        'row': plan.number,
        'action': plan.action,
        'key': plan.key,
        'changes': [
            {'column': _label(dataset, key), 'old': _display(dataset, key, old), 'new': _display(dataset, key, new)}
            for key, old, new in plan.changes
        ][:30],
        'errors': plan.errors,
        'warnings': plan.warnings,
    }


def _display(dataset, key, value):
    for column in dataset.columns:
        if column.key == key and column.kind == 'choice':
            return column.choice_label(value)
    return _canonical(value)


def _error_text(exc):
    detail = getattr(exc, 'detail', None) or getattr(exc, 'message_dict', None) or getattr(exc, 'messages', None)
    if detail is None:
        return str(exc)
    return flatten_errors(detail)


def flatten_errors(detail):
    if isinstance(detail, dict):
        return ' '.join(f'{key}: {flatten_errors(value)}' if key not in ('non_field_errors', 'detail', '__all__') else flatten_errors(value)
                        for key, value in detail.items())
    if isinstance(detail, (list, tuple)):
        return ' '.join(flatten_errors(item) for item in detail)
    return str(detail)
