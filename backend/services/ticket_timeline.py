"""One job's full timeline: status changes, progress reports and the business events around them.

Each source is collected separately and filtered by who is looking (see ``TimelineViewer``):

* client: their own job; quotations the office sent (never drafts), deposit and schedule payments
  (date, method, amount only), the confirmed sales record and when it was fully paid (no individual
  sale payments, per the route matrix), handover, inspection done, maintenance plan, reschedules.
* technician: the job's work only, no money; equipment for the job; their own arrival attempts.
* office: everything their capabilities allow (documents for money, inventory for equipment,
  after-sales for cases and maintenance).

Staff-only fields (who recorded a payment, references, notes, void reasons) never reach a client or
technician. A source that fails is logged and skipped, so one bad row never blanks the timeline.
"""
import logging
from datetime import datetime, time
from decimal import Decimal

from django.utils import timezone

logger = logging.getLogger(__name__)

METHOD_LABELS = {
    'cash': 'cash', 'bank_transfer': 'bank transfer', 'gcash': 'GCash', 'maya': 'Maya',
    'check': 'check', 'card': 'card', 'other': 'other',
}


def _name(user, fallback='System'):
    from services.user_display import client_technician_label

    return client_technician_label(user) or fallback


def _money(amount):
    try:
        return f'PHP {Decimal(amount):,.2f}'
    except Exception:  # noqa: BLE001 - display only
        return str(amount)


def _as_datetime(value):
    """Dates and datetimes sort together: a plain date counts as noon local time."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if timezone.is_aware(value) else timezone.make_aware(value)
    return timezone.make_aware(datetime.combine(value, time(12, 0)))


class TimelineViewer:
    def __init__(self, user, ticket):
        from users.rbac import (
            AFTER_SALES_VIEW_CAPABILITIES,
            DOCUMENTS_VIEW_CAPABILITIES,
            INVENTORY_VIEW_CAPABILITIES,
            is_admin_workspace_role,
            user_has_any_capability,
        )

        self.user = user
        role = str(getattr(user, 'role', '') or '').lower()
        self.is_staff = is_admin_workspace_role(role)
        self.is_client = role == 'client'
        self.is_technician = role == 'technician'
        self.sees_money = self.is_client or (self.is_staff and user_has_any_capability(user, DOCUMENTS_VIEW_CAPABILITIES))
        self.sees_equipment = self.is_technician or (self.is_staff and user_has_any_capability(user, INVENTORY_VIEW_CAPABILITIES))
        self.sees_after_sales = self.is_staff and user_has_any_capability(user, AFTER_SALES_VIEW_CAPABILITIES)
        self.sees_maintenance = self.is_client or self.sees_after_sales


def _event(event_id, kind, title, when, *, actor='', notes='', **extra):
    return {
        'id': event_id,
        'kind': kind,
        'title': title,
        'timestamp': _as_datetime(when),
        'actor': actor,
        'notes': notes or '',
        **extra,
    }


# ── Sources ──────────────────────────────────────────────────────────────────

def _request_events(ticket, viewer):
    request = ticket.request
    if not request or not request.request_date:
        return []
    source = {'walk_in': 'at the office', 'phone': 'by phone'}.get(str(request.request_source or ''), '')
    title = f'Service requested {source}'.strip()
    return [_event(f'request-{request.id}', 'request', title, request.request_date, actor=_name(request.client, 'Client'))]


def _status_events(ticket, viewer):
    from services.models import ServiceStatusHistory

    rows = ServiceStatusHistory.objects.filter(ticket=ticket).select_related('changed_by').order_by('timestamp', 'id')
    return [
        _event(
            f'status-{row.id}', 'status', row.status, row.timestamp,
            actor=_name(row.changed_by), notes=row.notes or '', status=row.status,
        )
        for row in rows
    ]


def _progress_events(ticket, viewer):
    from progress.models import TicketProgress

    rows = TicketProgress.objects.filter(ticket=ticket).select_related('updated_by').order_by('updated_at', 'id')
    return [
        _event(
            f'progress-{row.id}', 'progress', 'Progress update', row.updated_at,
            actor=_name(row.updated_by), notes=row.comment or '',
            percent=row.percent_complete, photos=list(row.photo_urls or []),
        )
        for row in rows
    ]


def _quotation_events(ticket, viewer):
    from services.models import QuotationRecord
    from users.models import ActivityLog

    if not viewer.sees_money:
        return []
    events = []
    for quotation in QuotationRecord.objects.filter(ticket=ticket).order_by('created_at', 'id'):
        number = quotation.quotation_number or f'#{quotation.id}'
        if quotation.status == 'Draft':
            if viewer.is_staff:
                events.append(_event(f'quotation-{quotation.id}-draft', 'quotation', f'Quotation {number} drafted', quotation.created_at))
            continue
        # ActivityLog.metadata is a text-backed field, so the "status became Sent" entry is found in Python.
        sent = next(
            (
                entry for entry in ActivityLog.objects.filter(
                    target_model='quotationrecord', target_id=quotation.id,
                ).order_by('created_at', 'id')
                if isinstance(entry.metadata, dict)
                and entry.metadata.get('field_name') == 'status'
                and str(entry.metadata.get('new_value')) == 'Sent'
            ),
            None,
        )
        events.append(_event(
            f'quotation-{quotation.id}-sent', 'quotation', f'Quotation {number} sent',
            sent.created_at if sent else quotation.created_at,
            actor=(sent.actor_display_name if sent and viewer.is_staff else 'Office'),
            notes=f'Total {_money_text(quotation.total_amount)}' if quotation.total_amount else '',
        ))
        if quotation.client_responded_at and quotation.status in ('Accepted', 'Rejected'):
            accepted = quotation.status == 'Accepted'
            events.append(_event(
                f'quotation-{quotation.id}-{"accepted" if accepted else "declined"}', 'quotation',
                f'Quotation {number} {"accepted" if accepted else "declined"} by the client',
                quotation.client_responded_at, actor=_name(quotation.client, 'Client'),
                notes='' if accepted else (quotation.client_response_note or ''), tone='good' if accepted else 'bad',
            ))
    return events


def _money_text(value):
    from services.deposits import decimal_from_money

    number = decimal_from_money(value)
    return _money(number) if number is not None else str(value)


def _payment_events(ticket, viewer):
    from services.models import SalesPayment, SalesRecord
    from services.serializers.commercial_records import sales_payment_summary

    if not viewer.sees_money:
        return []
    events = []
    quotation_payments = SalesPayment.objects.filter(
        quotation__ticket=ticket, kind__in=['deposit', 'progress'], is_voided=False,
    ).select_related('recorded_by').order_by('recorded_at', 'id')
    for payment in quotation_payments:
        label = 'Deposit' if payment.kind == 'deposit' else 'Scheduled payment'
        method = METHOD_LABELS.get(payment.method, payment.method or '')
        notes = f'Paid on {payment.paid_on:%b %d, %Y}' + (f' by {method}' if method else '') + '.'
        events.append(_event(
            f'payment-{payment.id}', 'payment', f'{label} of {_money(payment.amount)} recorded',
            payment.recorded_at or payment.paid_on,
            actor=_name(payment.recorded_by, 'Office') if viewer.is_staff else 'Office', notes=notes, tone='good',
        ))

    records = SalesRecord.objects.filter(ticket=ticket).prefetch_related('payments').select_related('confirmed_by', 'voided_by')
    for record in records:
        if record.status != 'confirmed' and not viewer.is_staff:
            continue  # clients read confirmed records only (route matrix)
        if record.confirmed_at:
            events.append(_event(
                f'sales-{record.id}-confirmed', 'sales', f'Purchase record {record.record_number} confirmed', record.confirmed_at,
                actor=_name(record.confirmed_by, 'Office') if viewer.is_staff else 'Office',
                notes=f'Agreed total {_money(record.agreed_total)}' if record.agreed_total is not None else '',
            ))
        payments = [payment for payment in record.payments.all() if not payment.is_voided]
        if viewer.is_staff:
            for payment in payments:
                method = METHOD_LABELS.get(payment.method, payment.method or '')
                events.append(_event(
                    f'payment-{payment.id}', 'payment', f'Payment of {_money(payment.amount)} recorded',
                    payment.recorded_at or payment.paid_on, actor=_name(payment.recorded_by, 'Office'),
                    notes=f'Paid on {payment.paid_on:%b %d, %Y}' + (f' by {method}' if method else '') + '.', tone='good',
                ))
            if record.status == 'voided' and record.voided_at:
                events.append(_event(
                    f'sales-{record.id}-voided', 'sales', f'Purchase record {record.record_number} voided', record.voided_at,
                    actor=_name(record.voided_by, 'Office'), notes=record.void_reason or '', tone='bad',
                ))
        if record.status == 'confirmed' and payments and sales_payment_summary(record)['payment_status'] == 'paid':
            last = max(payments, key=lambda payment: _as_datetime(payment.recorded_at or payment.paid_on))
            events.append(_event(
                f'sales-{record.id}-paid', 'sales', f'{record.record_number} fully paid',
                last.recorded_at or last.paid_on, actor='Office', tone='good',
            ))
    return events


def _handover_events(ticket, viewer):
    from services.models import TurnoverAcceptance

    events = []
    for turnover in TurnoverAcceptance.objects.filter(ticket=ticket).select_related('finalized_by', 'client_confirmed_by'):
        if turnover.finalized_at:
            events.append(_event(
                f'turnover-{turnover.id}-finalized', 'handover', 'Turnover form ready for the client', turnover.finalized_at,
                actor=_name(turnover.finalized_by, 'Office') if viewer.is_staff else 'Office',
            ))
        if turnover.client_confirmed_at:
            events.append(_event(
                f'turnover-{turnover.id}-confirmed', 'handover', 'Client confirmed the handover', turnover.client_confirmed_at,
                actor=_name(turnover.client_confirmed_by, 'Client'), notes=turnover.client_confirmation_note or '', tone='good',
            ))
    return events


def _inspection_events(ticket, viewer):
    from services.models import InspectionChecklist

    events = []
    for checklist in InspectionChecklist.objects.filter(ticket=ticket).select_related('submitted_by', 'completed_by'):
        when = checklist.submitted_at or checklist.completed_at
        if not when:
            continue
        recommendation = str(checklist.recommendation or '').replace('_', ' ')
        events.append(_event(
            f'inspection-{checklist.id}', 'inspection', 'Site inspection report submitted', when,
            actor=_name(checklist.submitted_by or checklist.completed_by, 'Technician'),
            notes=f'Recommendation: {recommendation}.' if recommendation and not viewer.is_client else '',
        ))
    return events


def _reschedule_events(ticket, viewer):
    if not ticket.reschedule_requested_at:
        return []
    return [_event(
        f'reschedule-{ticket.id}', 'reschedule', 'Client asked to reschedule', ticket.reschedule_requested_at,
        actor=_name(ticket.request.client if ticket.request else None, 'Client'), notes=ticket.reschedule_reason or '',
    )]


def _equipment_events(ticket, viewer):
    from inventory.models import EquipmentReturnRequest, InventoryTransaction

    if not viewer.sees_equipment:
        return []
    titles = {
        'reservation': 'Equipment reserved',
        'issue': 'Equipment issued',
        'return': 'Equipment returned',
        'cancellation': 'Equipment reservation released',
    }
    events = []
    transactions = InventoryTransaction.objects.filter(
        service_ticket=ticket, transaction_type__in=list(titles),
    ).select_related('item', 'performed_by').order_by('transaction_date', 'id')
    for row in transactions:
        item = row.item.name if row.item_id else 'Item'
        events.append(_event(
            f'equipment-{row.id}', 'equipment', titles[row.transaction_type], row.transaction_date,
            actor=_name(row.performed_by), notes=f'{item} × {abs(row.quantity)}',
        ))
    for request in EquipmentReturnRequest.objects.filter(service_ticket=ticket).select_related('submitted_by', 'reviewed_by'):
        events.append(_event(
            f'equipment-return-{request.id}', 'equipment', 'Equipment return submitted', request.created_at,
            actor=_name(request.submitted_by, 'Technician'), notes=f'Condition: {request.condition}.' if request.condition else '',
        ))
        if request.reviewed_at:
            events.append(_event(
                f'equipment-return-{request.id}-reviewed', 'equipment', f'Equipment return {request.status}', request.reviewed_at,
                actor=_name(request.reviewed_by, 'Office'),
            ))
    return events


def _arrival_events(ticket, viewer):
    from services.models import ArrivalValidationLog

    if not (viewer.is_staff or viewer.is_technician):
        return []
    rows = ArrivalValidationLog.objects.filter(ticket=ticket, validation_result='failed').select_related('technician')
    if viewer.is_technician:
        rows = rows.filter(technician=viewer.user)
    events = []
    for row in rows:
        distance = row.distance_meters
        far = f'{distance / 1000:.1f} km' if distance and distance >= 1000 else f'{round(distance or 0)} m'
        events.append(_event(
            f'arrival-{row.id}', 'arrival', 'Arrival refused: too far from the site', row.created_at,
            actor=_name(row.technician, 'Technician'), notes=f'{far} away; allowed {row.radius_meters} m.', tone='bad',
        ))
    return events


def _after_sales_events(ticket, viewer):
    from services.models import AfterSalesCase, MaintenanceSchedule

    events = []
    if viewer.sees_after_sales:
        for case in AfterSalesCase.objects.filter(service_ticket=ticket).select_related('created_by'):
            kind = case.get_case_type_display()
            events.append(_event(
                f'case-{case.id}-opened', 'after_sales', f'After-sales case opened ({kind})', case.created_at,
                actor=_name(case.created_by), notes=case.summary or '',
            ))
            if case.resolved_at:
                events.append(_event(
                    f'case-{case.id}-resolved', 'after_sales', f'After-sales case resolved ({kind})', case.resolved_at,
                    notes=case.resolution_notes or '', tone='good',
                ))
    if viewer.sees_maintenance:
        for plan in MaintenanceSchedule.objects.filter(service_ticket=ticket):
            due = f'Next visit due {plan.next_due_date:%b %d, %Y}.' if plan.next_due_date else ''
            events.append(_event(f'maintenance-{plan.id}', 'maintenance', 'Maintenance plan started', plan.created_at, notes=due))
    return events


SOURCES = (
    _request_events,
    _status_events,
    _progress_events,
    _quotation_events,
    _payment_events,
    _handover_events,
    _inspection_events,
    _reschedule_events,
    _equipment_events,
    _arrival_events,
    _after_sales_events,
)


def build_ticket_timeline(ticket, user):
    """All events for ``ticket`` that ``user`` may see, newest first."""
    viewer = TimelineViewer(user, ticket)
    events = []
    for source in SOURCES:
        try:
            events.extend(source(ticket, viewer))
        except Exception:  # noqa: BLE001 - one broken source must not blank the timeline
            logger.exception('Timeline source %s failed for ticket %s', source.__name__, ticket.id)
    events = [event for event in events if event['timestamp'] is not None]
    events.sort(key=lambda event: (event['timestamp'], event['id']), reverse=True)
    for event in events:
        event['timestamp'] = event['timestamp'].isoformat()
    return events
