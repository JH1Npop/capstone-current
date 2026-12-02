"""Office notifications that say what to do next on a job's commercial steps.

Inspection done → send a quotation; client accepted → record the deposit (or approve the service);
client declined → revise the quotation; deposit fully recorded → approve the service and dispatch.
Each one links to its ticket; the frontend routes the titles below (see
``frontend/src/utils/notificationNavigation.js``): "Send a quotation", "Quotation accepted",
"Quotation declined" open the ticket's quotation in Documents; "Deposit paid" opens the ticket.
"""
from decimal import Decimal


def _code(ticket):
    return f'TKT-{ticket.id:04d}'


def _notify_office(ticket, *, title, message, notification_type='info'):
    from services.views.helpers import _notify_admin_superadmin

    _notify_admin_superadmin(
        message=message,
        notification_type=notification_type,
        include_user=ticket.assigned_admin if ticket.assigned_admin_id else None,
        title=title,
        ticket=ticket,
    )


def notify_quotation_needed(ticket):
    """After a site inspection: the office must send a quotation before service can be approved."""
    from services.models import QuotationRecord

    quotation = QuotationRecord.objects.filter(ticket=ticket).first()
    if quotation and quotation.status in ('Sent', 'Accepted'):
        return False
    action = 'send the drafted quotation' if quotation else 'prepare and send the quotation'
    _notify_office(
        ticket,
        title=f'Send a quotation for {_code(ticket)}',
        message=(
            f'The site inspection for {_code(ticket)} is done. Review the report, then {action} in Documents. '
            'Service can be approved only after the client accepts it.'
        ),
        notification_type='warning',
    )
    return True


def notify_quotation_answered(quotation, *, accepted, client_name, note=''):
    """The client answered: say what the office does next."""
    from services.deposits import quotation_deposit_summary

    ticket = quotation.ticket
    number = quotation.quotation_number or f'#{quotation.id}'
    if not accepted:
        _notify_office(
            ticket,
            title=f'Quotation declined for {_code(ticket)}',
            message=(
                f'{client_name} declined quotation {number}.'
                + (f' Reason: {note}' if note else '')
                + ' Revise it and send it again, or close the request.'
            ),
            notification_type='warning',
        )
        return
    summary = quotation_deposit_summary(quotation)
    remaining = Decimal(summary.get('deposit_remaining_amount') or 0)
    if quotation.deposit_policy != 'none' and remaining > 0:
        next_step = f'Record the PHP {remaining:,.2f} deposit in Documents before approving the service.'
    else:
        next_step = 'No deposit is needed: you can approve the service and dispatch it.'
    _notify_office(
        ticket,
        title=f'Quotation accepted for {_code(ticket)}',
        message=f'{client_name} accepted quotation {number}. {next_step}',
        notification_type='success',
    )


def notify_deposit_settled(quotation):
    """The whole required deposit is recorded: service can go ahead."""
    ticket = quotation.ticket
    _notify_office(
        ticket,
        title=f'Deposit paid for {_code(ticket)}',
        message=(
            f'The required deposit for quotation {quotation.quotation_number or quotation.id} is fully recorded. '
            'Approve the service and dispatch the job.'
        ),
        notification_type='success',
    )
