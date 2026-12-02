# Auto-split from services/views.py
from decimal import Decimal

from services.views.document_locks import KeepFinishedDocumentsMixin, TechniciansLeaveCancelledJobsMixin
from django.http import FileResponse
from django.db.models import Subquery
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from services.business_time import business_timezone, business_today
from services.quotation_validity import quotation_is_expired, quotation_valid_until
from services.dynamic_document_generation import DOCX_CONTENT_TYPE, generate_archived_document
from services.views.helpers import (
    AFTER_SALES_VIEW_CAPABILITIES,
    ASSIGNABLE_TICKET_STATUSES,
    CanAccessServiceTickets,
    CanAccessDocuments,
    CanViewDocuments,
    CanManageDocuments,
    CanManageServiceTickets,
    CanViewReports,
    CLIENT_RESCHEDULABLE_TICKET_STATUSES,
    CONTACTABLE_TICKET_STATUSES,
    CanViewSupervisorDispatch,
    CanViewSupervisorTickets,
    CanViewTechnicianChecklist,
    CanViewTechnicianJobs,
    InspectionChecklist,
    IsAdmin,
    IsAdminOrSupervisor,
    IsAdminOrSupervisorOrTechnician,
    PARTS_REQUEST_TICKET_STATUSES,
    TECHNICIAN_HOLDABLE_TICKET_STATUSES,
    PermissionDenied,
    Q,
    Response,
    ServiceLocation,
    ServiceLocationSerializer,
    ServiceStatusHistory,
    ServiceTicket,
    ServiceTicketSerializer,
    Thread,
    User,
    _calculate_route_async,
    _default_ticket_admin_for_actor,
    _notify_ticket_assignment_recipients,
    _notify_ticket_completion_recipients,
    action,
    apply_schedule_fields,
    apply_ticket_status_change,
    hold_ticket_for_technician,
    preserve_inspection_evidence,
    build_ticket_search_query,
    clear_reschedule_request,
    record_arrival_validation_log,
    create_notification,
    ensure_ticket_checklist_completed,
    ensure_ticket_completion_proof,
    collect_completion_proof,
    cleanup_failed_completion_uploads,
    parse_inventory_usage,
    get_eligible_technician_ids_for_service,
    get_technician_service_skill,
    get_technician_ticket_queryset,
    get_default_time_for_slot,
    get_ticket_team_members,
    get_ticket_team_member_ids,
    get_visible_service_requests_queryset,
    get_visible_service_tickets_queryset,
    is_admin_workspace_role,
    logger,
    normalize_proof_media_payload,
    normalize_ticket_status,
    normalize_time_slot,
    parse_date,
    parse_technician_id_list,
    parse_time,
    permissions,
    save_uploaded_proof_media,
    validate_proof_upload_batch,
    score_technician_fit,
    send_notification_email,
    send_user_notification,
    serialize_ticket_crew_members,
    serialize_ticket_inventory,
    status,
    sync_request_status_from_ticket,
    sync_technician_availability,
    sync_ticket_crew_assignments,
    sync_ticket_reservations,
    sync_ticket_team_availability,
    ticket_has_technician_access,
    ticket_requires_inspection_visit,
    timezone,
    transaction,
    user_can_manage_service_requests,
    user_has_any_capability,
    validate_technician_daily_capacity,
    validate_technician_schedule_overlap,
    validate_ticket_transition,
    viewsets,
)
from services.serializers import (
    GeneratedDocumentSerializer,
    InspectionChecklistSerializer,
    SalesPaymentSerializer,
    ServiceTicketReportSerializer,
    SolarCommissioningChecklistSerializer,
)
from services.models import GeneratedDocument, SalesPayment, ServiceRequest, TurnoverAcceptance
from services.deposits import decimal_from_money, quotation_deposit_summary, ticket_deposit_gate
from services.sla import evaluate_service_ticket_sla, get_ticket_dispatch_state
from services.scheduling_policy import (
    BUSINESS_HOURS_ERROR,
    get_calendar_closure_error,
    lock_appointment_capacity_policy,
    is_bookable_time_slot,
    is_business_start_time,
)
from inventory.automation import apply_ticket_equipment_plan, create_pending_reservation
from inventory.models import (
    EquipmentReturnRequest,
    EquipmentReturnRequestItem,
    InventoryItem,
    InventoryTransaction,
)
from services.user_display import client_technician_label
from services.ticket_status import CLOSED_TICKET_STATUSES, COMPLETED_TICKET_STATUSES
from services.views.helpers import _display_name, _notify_admin_superadmin, create_notification, quotation_acceptance_required


RESCHEDULE_HISTORY_PREFIX = 'Rescheduled to'


def _notify_admin_ticket_progress(*, ticket, actor, title, body, notification_type='info'):
    recipients = User.objects.filter(role__in=['superadmin', 'admin'], is_active=True)
    if ticket.assigned_admin_id:
        recipients = recipients | User.objects.filter(pk=ticket.assigned_admin_id)
    if actor and actor.role in {'superadmin', 'admin'}:
        recipients = recipients.exclude(pk=actor.pk)

    for recipient in recipients.distinct():
        send_user_notification(
            user=recipient,
            title=title,
            body=body,
            notification_type=notification_type,
            ticket=ticket,
            request=ticket.request,
            send_email=False,
        )


def _serialize_equipment_reconciliation(ticket):
    item_totals = {}
    movements = InventoryTransaction.objects.filter(
        service_ticket=ticket,
        transaction_type__in=['issue', 'return'],
    ).select_related('item').order_by('id')

    for movement in movements:
        item = item_totals.setdefault(movement.item_id, {
            'item_id': movement.item_id,
            'item_name': movement.item.name,
            'item_sku': movement.item.sku,
            'issued_quantity': 0,
            'returned_quantity': 0,
        })
        if movement.transaction_type == 'issue':
            item['issued_quantity'] += movement.quantity
        else:
            item['returned_quantity'] += movement.quantity

    pending_quantities = {}
    pending_lines = EquipmentReturnRequestItem.objects.filter(
        return_request__service_ticket=ticket,
        return_request__status='pending',
    )
    for line in pending_lines:
        pending_quantities[line.item_id] = pending_quantities.get(line.item_id, 0) + line.quantity

    items = []
    for item in item_totals.values():
        item['pending_quantity'] = pending_quantities.get(item['item_id'], 0)
        item['outstanding_quantity'] = max(item['issued_quantity'] - item['returned_quantity'], 0)
        item['returnable_quantity'] = max(
            item['outstanding_quantity'] - item['pending_quantity'],
            0,
        )
        if item['issued_quantity'] > 0:
            items.append(item)

    technician_name = ''
    if ticket.technician:
        technician_name = ticket.technician.get_full_name().strip() or ticket.technician.username

    return_requests = []
    requests = EquipmentReturnRequest.objects.filter(service_ticket=ticket).select_related(
        'technician',
        'submitted_by',
        'reviewed_by',
    ).prefetch_related('items__item')
    for return_request in requests:
        submitted_name = ''
        if return_request.submitted_by:
            submitted_name = return_request.submitted_by.get_full_name().strip() or return_request.submitted_by.username
        reviewed_name = ''
        if return_request.reviewed_by:
            reviewed_name = return_request.reviewed_by.get_full_name().strip() or return_request.reviewed_by.username
        return_requests.append({
            'id': return_request.id,
            'return_code': f'RET-{return_request.id:06d}',
            'status': return_request.status,
            'condition': return_request.condition,
            'notes': return_request.notes,
            'created_at': return_request.created_at,
            'submitted_by_id': return_request.submitted_by_id,
            'submitted_by_name': submitted_name,
            'reviewed_by_id': return_request.reviewed_by_id,
            'reviewed_by_name': reviewed_name,
            'reviewed_at': return_request.reviewed_at,
            'reviewed_condition': return_request.reviewed_condition,
            'review_notes': return_request.review_notes,
            'items': [
                {
                    'item_id': line.item_id,
                    'item_name': line.item.name,
                    'item_sku': line.item.sku,
                    'quantity': line.quantity,
                }
                for line in return_request.items.all()
            ],
        })

    return {
        'ticket_id': ticket.id,
        'technician_id': ticket.technician_id,
        'technician_name': technician_name,
        'items': sorted(items, key=lambda item: (item['item_name'].lower(), item['item_id'])),
        'total_returnable_quantity': sum(item['returnable_quantity'] for item in items),
        'return_requests': return_requests,
    }


class ServiceLocationViewSet(viewsets.ModelViewSet):
    queryset = ServiceLocation.objects.select_related('request__client', 'request__service_type')
    serializer_class = ServiceLocationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [CanManageServiceTickets()]
        return [permissions.IsAuthenticated()]

    def get_queryset(self):
        visible_requests = get_visible_service_requests_queryset(
            self.request.user,
            include_follow_up=True,
        )
        return self.queryset.filter(request__in=visible_requests)


class ServiceTicketViewSet(TechniciansLeaveCancelledJobsMixin, viewsets.ModelViewSet):
    DOCUMENT_TITLES = {
        'field_service_report': 'Field Service Report',
        'turnover_acceptance': 'Turnover / Acceptance Form',
        'commissioning_checklist': 'PV Solar Site Commissioning Checklist',
        'technical_data_sheet': 'TDS - Technical Data Sheet',
        'installation_contract': 'Solar Installation Contract',
        'quotation_proposal': 'Quotation Proposal',
    }

    queryset = ServiceTicket.objects.all()
    serializer_class = ServiceTicketSerializer
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        lock_appointment_capacity_policy()
        return super().create(request, *args, **kwargs)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        lock_appointment_capacity_policy()
        return super().update(request, *args, **kwargs)

    def get_permissions(self):
        """Return appropriate permissions based on action"""
        if self.action in ['assign', 'auto_assign']:
            return [CanViewSupervisorDispatch()]
        if self.action == 'equipment_reconciliation':
            return [permissions.IsAuthenticated()]
        if self.action == 'document_draft':
            return [CanManageDocuments()] if self.request.method == 'POST' else [CanViewDocuments()]
        if self.action == 'document_prefill':
            return [CanViewDocuments()]
        if self.action in ['generate_document', 'update_project_details', 'promote_to_project_profile']:
            return [CanManageDocuments()]
        if self.action in ['create', 'update', 'partial_update', 'destroy', 'update_status', 'reschedule', 'decline_reschedule', 'inspection_decision']:
            return [CanManageServiceTickets()]
        elif self.action in ['start_work', 'complete_work', 'add_progress', 'add_notes', 'upload_photos', 'request_parts', 'contact_client']:
            return [CanViewTechnicianJobs()]
        elif self.action in ['request_reschedule', 'submit_feedback']:
            return [permissions.IsAuthenticated()]
        elif self.action == 'report':
            return [CanViewReports()]
        return [CanAccessServiceTickets()]

    def perform_update(self, serializer):
        requested_status = serializer.validated_data.get('status')
        if requested_status and requested_status != serializer.instance.status:
            raise ValidationError({
                'status': 'Use the update-status action to change ticket status.'
            })
        if 'technician' in serializer.validated_data and (
            serializer.validated_data['technician'] != serializer.instance.technician
        ):
            raise ValidationError({
                'technician': 'Use the assign action so skill, capacity, and schedule checks run.'
            })
        serializer.save()

    def destroy(self, request, *args, **kwargs):
        return Response(
            {'error': 'Service tickets cannot be deleted. Use the status action to cancel the ticket.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def get_locked_ticket(self):
        """Lock one ticket before assignment or workflow-state mutation."""
        # Keep the permission-scoped queryset in a subquery and lock a clean
        # outer ServiceTicket query. Technician visibility needs DISTINCT for
        # the lead-or-crew join, but PostgreSQL rejects DISTINCT on the same
        # SELECT that carries FOR UPDATE. This shape preserves authorization
        # in the locking statement without locking nullable related joins.
        authorized_ticket_ids = (
            self.filter_queryset(self.get_queryset())
            .order_by()
            .values('pk')
        )
        queryset = ServiceTicket.objects.filter(
            pk__in=Subquery(authorized_ticket_ids),
        ).select_for_update(of=('self',))
        ticket = get_object_or_404(queryset, pk=self.kwargs.get(self.lookup_field))
        self.check_object_permissions(self.request, ticket)
        return ticket

    def get_queryset(self):
        """Filter queryset based on user role with optimized queries"""
        # Optimize by selecting all related objects at once to avoid N+1 queries
        base_queryset = ServiceTicket.objects.select_related(
            'technician',
            'assigned_admin',
            'request',
            'request__service_type',
            'request__client',
            'request__location',
            'inspection',
            'maintenance_schedule'
        ).prefetch_related(
            'request__service_items__service_type',
            'crew_assignments__technician',
            'inventory_reservations__item',
            'inventory_reservations__technician',
            'status_history__changed_by',
            'after_sales_cases',
            'installed_equipment',
            'field_service_reports',
        )

        workspace = str(self.request.query_params.get('workspace') or '').strip()
        queue_param = str(self.request.query_params.get('queue') or '').strip()

        if (
            workspace == 'after_sales' and
            (
                is_admin_workspace_role(self.request.user.role) or
                user_has_any_capability(self.request.user, AFTER_SALES_VIEW_CAPABILITIES)
            )
        ):
            return base_queryset.filter(
                status__in=COMPLETED_TICKET_STATUSES,
            ).order_by('-completed_date', '-id')

        qs = get_visible_service_tickets_queryset(self.request.user, base_queryset=base_queryset)
        
        search_query = self.request.query_params.get('search')
        if search_query:
            qs = qs.filter(build_ticket_search_query(search_query))

        if queue_param == 'active':
            qs = qs.exclude(status__in=CLOSED_TICKET_STATUSES)
            
        return qs

    @action(detail=False, methods=['get'])
    def summary(self, request):
        """Return stable ticket counts for cards that must not depend on paginated rows."""
        from django.db.models import Count, Prefetch, Q
        from services.models import ServiceStatusHistory
        from services.sla import sla_batch_calendar

        # Counts come from the database; loading every ticket (with all its related rows) to count it
        # took most of a minute on a few years of jobs.
        visible = self.get_queryset().order_by().values('pk')
        tickets = ServiceTicket.objects.filter(pk__in=visible)
        open_q = ~Q(status__in=CLOSED_TICKET_STATUSES)
        counts = tickets.aggregate(
            total=Count('pk'),
            active=Count('pk', filter=open_q),
            completed=Count('pk', filter=Q(status='Completed')),
            cancelled=Count('pk', filter=Q(status='Cancelled')),
            unassigned_active=Count('pk', filter=open_q & Q(technician__isnull=True)),
            dispatchable=Count('pk', filter=open_q & Q(technician__isnull=True) & Q(status__in=['Not Started', 'For Inspection', 'Ready for Service', 'Awaiting Materials', 'On Hold'])),
            assigned_active=Count('pk', filter=open_q & Q(technician__isnull=False)),
        )
        active_tickets = tickets.filter(open_q).select_related('request__service_type', 'technician').prefetch_related(
            Prefetch('status_history', queryset=ServiceStatusHistory.objects.only('pk', 'ticket_id', 'status', 'timestamp')),
        )

        missed_dispatch_count = 0
        warning_count = 0
        overdue_count = 0

        now = timezone.now()
        calendar = sla_batch_calendar()
        for ticket in active_tickets:
            try:
                if get_ticket_dispatch_state(ticket).get('is_missed_dispatch'):
                    missed_dispatch_count += 1
            except Exception:
                logger.exception('Failed to evaluate dispatch state for ticket %s', ticket.id)

            try:
                sla_state = evaluate_service_ticket_sla(ticket, now=now, calendar=calendar).get('state')
                if sla_state == 'warning':
                    warning_count += 1
                elif sla_state == 'overdue':
                    overdue_count += 1
            except Exception:
                logger.exception('Failed to evaluate SLA state for ticket %s', ticket.id)

        return Response({
            'total_tickets': counts['total'],
            'active_queue': counts['active'],
            'completed': counts['completed'],
            'cancelled': counts['cancelled'],
            'unassigned_active': counts['unassigned_active'],
            'dispatchable': counts['dispatchable'],
            'assigned_active': counts['assigned_active'],
            'missed_dispatch': missed_dispatch_count,
            'sla_warning': warning_count,
            'sla_overdue': overdue_count,
            'sla_risk': warning_count + overdue_count,
        })

    @action(detail=True, methods=['get', 'post'], url_path='equipment-reconciliation')
    def equipment_reconciliation(self, request, pk=None):
        """Submit and verify ticket equipment returns without self-approval."""
        ticket = self.get_object()
        can_review = CanViewSupervisorDispatch().has_permission(request, self)
        is_ticket_technician = (
            request.user.role == 'technician'
            and ticket.technician_id == request.user.id
        )
        if not can_review and not is_ticket_technician:
            raise PermissionDenied('You cannot access equipment returns for this ticket.')

        if request.method == 'GET':
            return Response(_serialize_equipment_reconciliation(ticket))

        requested_action = str(request.data.get('action') or 'submit').strip().lower()
        if requested_action in {'verify', 'reject'}:
            if not can_review:
                raise PermissionDenied('Dispatch authority is required to review equipment returns.')

            try:
                return_request_id = int(request.data.get('return_request_id'))
            except (TypeError, ValueError):
                return Response(
                    {'return_request_id': 'Select a pending return request.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            review_notes = str(request.data.get('review_notes') or '').strip()
            reviewed_condition = str(request.data.get('reviewed_condition') or '').strip().lower()
            valid_conditions = {value for value, _label in EquipmentReturnRequest.CONDITION_CHOICES}
            if reviewed_condition not in valid_conditions:
                return Response(
                    {'reviewed_condition': 'Record the condition observed by the receiving staff member.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if len(review_notes) < 3:
                return Response(
                    {'review_notes': 'Record the receiving decision and any discrepancy.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if requested_action == 'verify' and reviewed_condition not in {'sealed', 'usable'}:
                return Response(
                    {'reviewed_condition': 'Damaged or incomplete equipment cannot be restored to available stock. Reject it and record the discrepancy.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            with transaction.atomic():
                locked_ticket = self.get_locked_ticket()
                return_request = get_object_or_404(
                    EquipmentReturnRequest.objects.select_for_update().prefetch_related('items__item'),
                    pk=return_request_id,
                    service_ticket=locked_ticket,
                )
                if return_request.status != 'pending':
                    return Response(
                        {'return_request_id': 'This return request has already been reviewed.'},
                        status=status.HTTP_409_CONFLICT,
                    )
                if return_request.submitted_by_id == request.user.id:
                    raise PermissionDenied('The person who submitted a return cannot verify it.')

                if requested_action == 'verify':
                    reconciliation = _serialize_equipment_reconciliation(locked_ticket)
                    outstanding_by_item = {
                        item['item_id']: item['outstanding_quantity']
                        for item in reconciliation['items']
                    }
                    request_lines = list(return_request.items.all())
                    inventory_items = InventoryItem.objects.select_for_update().in_bulk(
                        line.item_id for line in request_lines
                    )
                    for line in request_lines:
                        if line.quantity > outstanding_by_item.get(line.item_id, 0):
                            return Response(
                                {'return_request_id': f'{line.item.name} no longer has enough outstanding issued quantity.'},
                                status=status.HTTP_409_CONFLICT,
                            )
                    reference = f'RET-{return_request.id:06d}'
                    for line in request_lines:
                        InventoryTransaction.objects.create(
                            item=inventory_items[line.item_id],
                            transaction_type='return',
                            quantity=line.quantity,
                            technician=return_request.technician,
                            service_ticket=locked_ticket,
                            reference_number=reference,
                            notes=f'Warehouse-verified unused equipment return: {review_notes}',
                            performed_by=request.user,
                        )
                    return_request.status = 'verified'
                else:
                    return_request.status = 'rejected'

                return_request.reviewed_by = request.user
                return_request.reviewed_at = timezone.now()
                return_request.reviewed_condition = reviewed_condition
                return_request.review_notes = review_notes
                return_request.save(update_fields=[
                    'status',
                    'reviewed_by',
                    'reviewed_at',
                    'reviewed_condition',
                    'review_notes',
                ])

            send_user_notification(
                user=return_request.technician,
                title=f'Equipment return {return_request.status}',
                body=f'RET-{return_request.id:06d} for ticket #{ticket.id} was {return_request.status}.',
                notification_type='success' if return_request.status == 'verified' else 'warning',
                ticket=ticket,
                request=ticket.request,
                send_email=False,
            )
            return Response(_serialize_equipment_reconciliation(ticket))

        if requested_action != 'submit':
            return Response({'action': 'Use submit, verify, or reject.'}, status=status.HTTP_400_BAD_REQUEST)
        if not is_ticket_technician:
            raise PermissionDenied('Only the assigned technician can submit this equipment return.')
        if ticket.status not in COMPLETED_TICKET_STATUSES:
            return Response(
                {'ticket': 'Equipment returns can be submitted after the job is completed.'},
                status=status.HTTP_409_CONFLICT,
            )

        return_rows = request.data.get('returns')
        notes = str(request.data.get('notes') or '').strip()
        condition = str(request.data.get('condition') or '').strip().lower()
        if not isinstance(return_rows, list) or not return_rows:
            return Response(
                {'returns': 'Provide at least one equipment item to return.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(notes) < 3:
            return Response(
                {'notes': 'Record where the unused equipment came from and its condition.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        valid_conditions = {value for value, _label in EquipmentReturnRequest.CONDITION_CHOICES}
        if condition not in valid_conditions:
            return Response(
                {'condition': 'Record the equipment condition before submitting the return.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        requested_quantities = {}
        for row in return_rows:
            try:
                item_id = int(row.get('item_id') or row.get('item'))
                quantity = int(row.get('quantity'))
            except (AttributeError, TypeError, ValueError):
                return Response(
                    {'returns': 'Each return needs a valid inventory item and quantity.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if quantity <= 0:
                return Response(
                    {'returns': 'Returned quantities must be greater than zero.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            requested_quantities[item_id] = requested_quantities.get(item_id, 0) + quantity

        with transaction.atomic():
            ticket = self.get_locked_ticket()
            if ticket.technician_id != request.user.id:
                raise PermissionDenied('Only the assigned technician can submit this equipment return.')
            reconciliation = _serialize_equipment_reconciliation(ticket)
            returnable_by_item = {
                item['item_id']: item['returnable_quantity']
                for item in reconciliation['items']
            }
            inventory_items = InventoryItem.objects.in_bulk(requested_quantities.keys())

            for item_id, quantity in requested_quantities.items():
                if item_id not in inventory_items or item_id not in returnable_by_item:
                    return Response(
                        {'returns': 'One or more items were not issued for this ticket.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if quantity > returnable_by_item[item_id]:
                    return Response(
                        {
                            'returns': (
                                f"Only {returnable_by_item[item_id]} unit(s) of "
                                f"{inventory_items[item_id].name} remain returnable for this ticket."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            return_request = EquipmentReturnRequest.objects.create(
                service_ticket=ticket,
                technician=request.user,
                submitted_by=request.user,
                condition=condition,
                notes=notes,
            )
            EquipmentReturnRequestItem.objects.bulk_create([
                EquipmentReturnRequestItem(
                    return_request=return_request,
                    item=inventory_items[item_id],
                    quantity=quantity,
                )
                for item_id, quantity in requested_quantities.items()
            ])

        _notify_admin_ticket_progress(
            ticket=ticket,
            actor=request.user,
            title='Equipment return awaiting verification',
            body=f'{request.user.get_full_name().strip() or request.user.username} submitted RET-{return_request.id:06d} for ticket #{ticket.id}.',
            notification_type='warning',
        )
        return Response(
            _serialize_equipment_reconciliation(ticket),
            status=status.HTTP_201_CREATED,
        )

    def _build_document_defaults(self):
        from users.models import AdminSettings

        settings_row = AdminSettings.objects.order_by('id').first()
        return {
            'company_name': getattr(settings_row, 'company_name', '') or 'AFN Solar Power Engineering Services',
            'company_address': getattr(settings_row, 'company_address', '') or 'Lot2a9, Brgy. Bigo, Pagbilao, Quezon',
            'company_contact': '09171460224 / (042)9111107 | afnsunenergyserv@gmail.com',
            'prepared_by': 'C/ENGR. ARVIN F. NAPENAS',
            'prepared_title': 'General Manager',
            'currency': 'Philippine Peso',
            'payment_method': 'bank transfer',
            'governing_law_jurisdiction': 'Republic of the Philippines',
            'termination_notice_period': '30',
        }

    def _build_missing_fields(self, *, ticket, request_details, location, inspection, solar_commissioning):
        missing = {
            'field_service_report': [],
            'quotation_proposal': [],
            'installation_contract': [],
            'technical_data_sheet': [],
            'commissioning_checklist': [],
            'turnover_acceptance': [],
        }

        client = ticket.request.client if ticket.request_id and ticket.request else None

        if not request_details.get('client_phone') and not getattr(client, 'phone', None):
            missing['field_service_report'].append('contact_number')
            missing['turnover_acceptance'].append('contact_number')
            missing['technical_data_sheet'].append('mobile_number')

        if not location.get('address'):
            missing['field_service_report'].append('address')
            missing['quotation_proposal'].append('location')
            missing['installation_contract'].append('property_address')
            missing['technical_data_sheet'].append('complete_site_address')
            missing['turnover_acceptance'].append('location_address')

        if not request_details.get('client_email'):
            missing['technical_data_sheet'].append('email_address')


        return {
            template: sorted(set(values))
            for template, values in missing.items()
        }

    @action(detail=True, methods=['get'], url_path='document-prefill')
    def document_prefill(self, request, pk=None):
        ticket = self.get_object()
        ticket_data = ServiceTicketSerializer(ticket, context={'request': request}).data
        request_details = ticket_data.get('request_details') or {}
        location = request_details.get('location') or {}

        try:
            inspection_obj = ticket.inspection
            inspection = InspectionChecklistSerializer(inspection_obj, context={'request': request}).data
        except InspectionChecklist.DoesNotExist:
            inspection = None

        try:
            solar_obj = ticket.solar_commissioning_checklist
            solar_commissioning = SolarCommissioningChecklistSerializer(solar_obj, context={'request': request}).data
        except Exception:
            solar_commissioning = None

        try:
            turnover_obj = ticket.turnover_acceptance
            from services.serializers import TurnoverAcceptanceSerializer
            turnover_acceptance = TurnoverAcceptanceSerializer(turnover_obj, context={'request': request}).data
        except Exception:
            turnover_acceptance = None

        try:
            tds_obj = ticket.technical_data_sheet
            from services.serializers import TechnicalDataSheetSerializer
            technical_data_sheet = TechnicalDataSheetSerializer(tds_obj, context={'request': request}).data
        except Exception:
            technical_data_sheet = None

        try:
            fsr_objs = ticket.field_service_reports.all()
            from services.serializers import FieldServiceReportSerializer
            field_service_reports = FieldServiceReportSerializer(fsr_objs, many=True, context={'request': request}).data
        except Exception:
            field_service_reports = []
        latest_field_service_report = field_service_reports[-1] if field_service_reports else None

        try:
            quotation_obj = ticket.quotation
            from services.serializers import QuotationRecordSerializer
            quotation_record = QuotationRecordSerializer(quotation_obj, context={'request': request}).data
        except Exception:
            quotation_record = None

        try:
            contract_obj = ticket.installation_contract
            from services.serializers import InstallationContractSerializer
            installation_contract = InstallationContractSerializer(contract_obj, context={'request': request}).data
        except Exception:
            installation_contract = None

        try:
            solar_project_profile_obj = getattr(ticket.request.location, 'solar_project_profile', None) if ticket.request_id and ticket.request and ticket.request.location_id else None
            from services.serializers import SolarProjectProfileSerializer
            solar_project_profile = (
                SolarProjectProfileSerializer(solar_project_profile_obj, context={'request': request}).data
                if solar_project_profile_obj else None
            )
        except Exception:
            solar_project_profile = None

        client = ticket.request.client if ticket.request_id and ticket.request else None
        technician = ticket.technician if ticket.technician_id else None

        client_payload = {
            'id': getattr(client, 'id', None),
            'first_name': getattr(client, 'first_name', '') or '',
            'middle_name': getattr(client, 'middle_name', '') or '',
            'last_name': getattr(client, 'last_name', '') or '',
            'full_name': request_details.get('client_fullname') or request_details.get('client_name') or '',
            'email': request_details.get('client_email') or '',
            'phone': request_details.get('client_phone') or '',
            'landline': getattr(client, 'landline', '') or '',
            'company_name': getattr(getattr(client, 'client_profile', None), 'company_name', '') or '',
            'address': request_details.get('client_address') or '',
        }

        technician_payload = {
            'id': getattr(technician, 'id', None),
            'name': client_technician_label(technician) or '',
            'username': getattr(technician, 'username', '') or '',
            'phone': getattr(technician, 'phone', '') or '',
        }

        service_request_payload = {
            'id': request_details.get('id'),
            'service_type_id': request_details.get('service_type'),
            'service_type_name': request_details.get('service_type_name') or ticket_data.get('service') or '',
            'service_summary': request_details.get('service_summary') or ticket_data.get('service') or '',
            'description': request_details.get('description') or '',
            'preferred_date': request_details.get('preferred_date'),
            'preferred_time_slot': request_details.get('preferred_time_slot') or '',
            'scheduling_notes': request_details.get('scheduling_notes') or '',
            'request_source': request_details.get('request_source') or '',
        }

        service_location_payload = {
            'address': location.get('address') or '',
            'city': location.get('city') or '',
            'province': location.get('province') or '',
            'latitude': location.get('latitude'),
            'longitude': location.get('longitude'),
        }

        completion_payload = {
            'completed_date': ticket.completed_date,
            'completion_notes': ticket.completion_notes or '',
            'completion_proof_images': ticket.completion_proof_images or [],
        }

        warranty_payload = {
            'status': ticket.warranty_status,
            'period_days': ticket.warranty_period_days,
            'start_date': ticket.warranty_start_date,
            'end_date': ticket.warranty_end_date,
            'notes': ticket.warranty_notes or '',
            'inspection_warranty_provided': inspection.get('warranty_provided') if inspection else False,
            'inspection_warranty_period_days': inspection.get('warranty_period_days') if inspection else None,
        }

        payload = {
            'ticket': {
                'id': ticket.id,
                'ticket_code': ticket_data.get('ticket_code'),
                'status': ticket.status,
                'priority': ticket.priority,
                'scheduled_date': ticket.scheduled_date,
                'scheduled_time': ticket.scheduled_time,
                'scheduled_time_slot': ticket.scheduled_time_slot,
                'completed_date': ticket.completed_date,
                'service': ticket_data.get('service') or '',
                'technician_fullname': ticket_data.get('technician_fullname') or '',
                'project_details': ticket.project_details or {},
            },
            'client': client_payload,
            'service_request': service_request_payload,
            'service_location': service_location_payload,
            'technician': technician_payload,
            'inspection': inspection,
            'solar_commissioning': solar_commissioning,
            'solar_project_profile': solar_project_profile,
            'quotation_record': quotation_record,
            'turnover_acceptance': turnover_acceptance,
            'technical_data_sheet': technical_data_sheet,
            'installation_contract': installation_contract,
            'completion': completion_payload,
            'inventory': serialize_ticket_inventory(ticket),
            'warranty': warranty_payload,
            'after_sales': ticket_data.get('after_sales_cases') or [],
            'maintenance': ticket_data.get('maintenance_schedule'),
            'field_service_reports': field_service_reports,
            'latest_field_service_report': latest_field_service_report,
            'document_defaults': self._build_document_defaults(),
            'missing_fields': self._build_missing_fields(
                ticket=ticket,
                request_details=request_details,
                location=service_location_payload,
                inspection=inspection,
                solar_commissioning=solar_commissioning,
            ),
        }

        return Response(payload)

    @action(detail=True, methods=['get', 'post'], url_path='document-draft')
    def document_draft(self, request, pk=None):
        ticket = self.get_object()
        allowed_document_types = set(self.DOCUMENT_TITLES)

        if request.method.lower() == 'get':
            document_type = str(request.query_params.get('document_type') or '').strip()
            if not document_type:
                return Response(
                    {'detail': 'document_type is required.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if document_type not in allowed_document_types:
                return Response(
                    {'detail': 'Invalid document type.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            document = (
                ticket.generated_documents
                .filter(document_type=document_type)
                .select_related('generated_by')
                .first()
            )

            return Response({
                'document': GeneratedDocumentSerializer(document, context={'request': request}).data
                if document else None
            })

        document_type = str(request.data.get('document_type') or '').strip()
        if not document_type:
            return Response(
                {'detail': 'document_type is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if document_type not in allowed_document_types:
            return Response(
                {'detail': 'Invalid document type.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        data_json = request.data.get('data_json')
        if data_json is None:
            data_json = {}
        if not isinstance(data_json, dict):
            return Response(
                {'detail': 'data_json must be an object.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        source_snapshot_json = request.data.get('source_snapshot_json')
        if source_snapshot_json is None:
            source_snapshot_json = {}
        if not isinstance(source_snapshot_json, dict):
            return Response(
                {'detail': 'source_snapshot_json must be an object.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        status_value = str(request.data.get('status') or 'draft').strip() or 'draft'
        allowed_statuses = {choice[0] for choice in GeneratedDocument.STATUS_CHOICES}
        if status_value not in allowed_statuses:
            return Response(
                {'detail': 'Invalid document status.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            ticket = ServiceTicket.objects.select_for_update().get(pk=ticket.pk)
            document = GeneratedDocument.objects.select_for_update().filter(
                ticket=ticket,
                document_type=document_type,
            ).first()
            if document and document.status == 'finalized':
                return Response(
                    {'detail': 'Finalized documents are immutable.'},
                    status=status.HTTP_409_CONFLICT,
                )

            defaults = {
                'title': str(request.data.get('title') or self.DOCUMENT_TITLES.get(document_type, document_type)).strip(),
                'status': status_value,
                'data_json': data_json,
                'source_snapshot_json': source_snapshot_json,
                'generated_by': request.user,
            }
            if document:
                for field, value in defaults.items():
                    setattr(document, field, value)
                document.save(update_fields=[*defaults.keys(), 'updated_at'])
            else:
                document = GeneratedDocument.objects.create(
                    ticket=ticket,
                    document_type=document_type,
                    **defaults,
                )
            if document_type == 'turnover_acceptance':
                TurnoverAcceptance.objects.filter(
                    ticket=ticket,
                    generated_document__isnull=True,
                ).update(generated_document=document)

        serializer = GeneratedDocumentSerializer(document, context={'request': request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='update-project-details')
    @transaction.atomic
    def update_project_details(self, request, pk=None):
        ticket = self.get_locked_ticket()
        project_details = request.data.get('project_details')
        if not isinstance(project_details, dict):
            return Response({'detail': 'project_details must be an object.'}, status=status.HTTP_400_BAD_REQUEST)

        existing_details = ticket.project_details or {}
        existing_details.update(project_details)
        ticket.project_details = existing_details
        ticket.save(update_fields=['project_details'])
        
        return Response({'status': 'Project details updated.', 'project_details': ticket.project_details})

    @action(detail=True, methods=['post'], url_path='generate-document')
    def generate_document(self, request, pk=None):
        ticket = self.get_object()
        document_type = str(request.data.get('document_type') or 'field_service_report').strip()
        report_id = request.data.get('report_id')
        if report_id in (None, ''):
            report_id = request.query_params.get('report_id')

        if report_id not in (None, ''):
            try:
                report_id = int(report_id)
            except (TypeError, ValueError):
                return Response(
                    {'error': 'report_id must be a valid integer.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            report_id = None

        template_id = request.data.get('template_id')
        if template_id not in (None, ''):
            try:
                template_id = int(template_id)
            except (TypeError, ValueError):
                return Response({'error': 'template_id must be a valid integer.'}, status=status.HTTP_400_BAD_REQUEST)
        else:
            template_id = None

        try:
            output = generate_archived_document(
                ticket,
                document_type,
                generated_by=request.user,
                report_id=report_id,
                template_id=template_id,
            )
        except FileNotFoundError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except (ValueError, ValidationError) as exc:
            detail = exc.detail if isinstance(exc, ValidationError) else str(exc)
            return Response(
                {'error': detail},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return FileResponse(
            output.file.open('rb'),
            as_attachment=True,
            filename=output.original_filename,
            content_type='application/pdf' if output.output_format == 'pdf' else DOCX_CONTENT_TYPE,
        )

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def assign(self, request, pk=None):
        """
        Unified assignment endpoint - replaces assign_technician and old assign.
        Accepts: technician_id (required), auto_assign (bool), calculate_route (bool)
        """
        lock_appointment_capacity_policy()
        ticket = self.get_locked_ticket()
        technician_id = request.data.get('technician_id')
        dispatch_stage = str(request.data.get('dispatch_stage') or 'service').strip().lower()
        crew_ids_value = (
            request.data.getlist('crew_ids')
            if hasattr(request.data, 'getlist') and request.data.getlist('crew_ids')
            else request.data.get('crew_ids')
        )

        if ticket.status not in ASSIGNABLE_TICKET_STATUSES:
            return Response(
                {'error': f'Only tickets in {" or ".join(sorted(ASSIGNABLE_TICKET_STATUSES))} can be assigned.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if dispatch_stage not in {'service', 'inspection'}:
            return Response(
                {'error': 'dispatch_stage must be either service or inspection.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        requires_inspection = ticket.request.requires_site_inspection
        if dispatch_stage == 'inspection' and not requires_inspection:
            return Response(
                {'error': 'This service does not require a site inspection.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        equipment_plan = request.data.get('equipment_reservations', None)
        if dispatch_stage == 'inspection' and equipment_plan:
            return Response(
                {
                    'error': 'Installation equipment cannot be reserved for an inspection visit.',
                    'code': 'inspection_equipment_not_allowed',
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Service dispatch needs a completed inspection. Awaiting Materials and a held installation
        # are past it, which the append-only status history proves even after the office decision
        # has moved the ticket on.
        if (
            dispatch_stage == 'service'
            and requires_inspection
            and ticket.status not in {'Inspection Completed', 'Ready for Service'}
            and not ServiceStatusHistory.objects.filter(ticket=ticket, status='Inspection Completed').exists()
        ):
            return Response(
                {'error': 'This service requires a site inspection before service dispatch.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if dispatch_stage == 'service':
            deposit_gate = ticket_deposit_gate(ticket)
            if not deposit_gate['ready']:
                return Response(
                    {'error': deposit_gate['message'], 'code': deposit_gate['code']},
                    status=status.HTTP_409_CONFLICT,
                )

        if not technician_id:
            return Response({'error': 'technician_id is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            crew_ids = parse_technician_id_list(crew_ids_value)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            try:
                primary_technician_id = int(technician_id)
            except (TypeError, ValueError):
                raise User.DoesNotExist

            locked_technicians = {
                team_member.id: team_member
                for team_member in User.objects.select_for_update().filter(
                    id__in=sorted(set(crew_ids + [primary_technician_id])),
                    role='technician',
                ).order_by('id')
            }
            technician = locked_technicians.get(primary_technician_id)
            if technician is None:
                raise User.DoesNotExist
            if technician.status != 'active' or not technician.is_active:
                return Response({'error': 'Technician must be active before assignment.'}, status=status.HTTP_400_BAD_REQUEST)

            scheduled_date = None
            if request.data.get('scheduled_date'):
                scheduled_date = parse_date(str(request.data.get('scheduled_date')))
                if scheduled_date is None:
                    return Response({'error': 'scheduled_date must be a valid date'}, status=status.HTTP_400_BAD_REQUEST)

            scheduled_time = None
            if request.data.get('scheduled_time'):
                scheduled_time = parse_time(str(request.data.get('scheduled_time')))
                if scheduled_time is None:
                    return Response({'error': 'scheduled_time must be a valid time'}, status=status.HTTP_400_BAD_REQUEST)

            requested_time_slot = request.data.get('scheduled_time_slot')
            normalized_requested_time_slot = None
            if requested_time_slot not in [None, '']:
                normalized_requested_time_slot = normalize_time_slot(requested_time_slot)
                if normalized_requested_time_slot is None:
                    return Response({'error': 'scheduled_time_slot must be a supported time slot'}, status=status.HTTP_400_BAD_REQUEST)
                if not is_bookable_time_slot(normalized_requested_time_slot):
                    return Response({'error': BUSINESS_HOURS_ERROR}, status=status.HTTP_400_BAD_REQUEST)

            effective_scheduled_date = scheduled_date or ticket.scheduled_date
            effective_scheduled_time = (
                scheduled_time
                or (get_default_time_for_slot(normalized_requested_time_slot) if normalized_requested_time_slot else None)
                or ticket.scheduled_time
            )
            if not is_business_start_time(effective_scheduled_time):
                return Response({'error': BUSINESS_HOURS_ERROR}, status=status.HTTP_400_BAD_REQUEST)

            schedule_submitted = any(
                field in request.data
                for field in ('scheduled_date', 'scheduled_time', 'scheduled_time_slot')
            )
            if schedule_submitted:
                effective_time_slot = normalized_requested_time_slot or ticket.scheduled_time_slot
                closure_error = get_calendar_closure_error(
                    effective_scheduled_date,
                    effective_time_slot,
                    effective_scheduled_time,
                    exclude_ticket_id=ticket.pk,
                )
                if closure_error:
                    return Response({'error': closure_error}, status=status.HTTP_400_BAD_REQUEST)

            # Enforce daily assignment limit per service type
            service_type = ticket.request.service_type
            if not get_technician_service_skill(technician, service_type):
                return Response(
                    {
                        'error': (
                            f'{technician.username} is not assigned to "{service_type.name}". '
                            'Add this service skill or General Services to the technician before dispatching the ticket.'
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            daily_count = get_technician_ticket_queryset(technician).filter(
                scheduled_date=effective_scheduled_date,
                request__service_type=service_type,
            ).exclude(pk=ticket.pk).exclude(status='Cancelled').count()
            if daily_count >= service_type.max_daily_assignments:
                return Response(
                    {'error': f'{technician.username} already has {daily_count} "{service_type.name}" job(s) on {effective_scheduled_date}. '
                              f'Limit is {service_type.max_daily_assignments}/day.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                validate_technician_daily_capacity(technician, effective_scheduled_date, ticket)
                validate_technician_schedule_overlap(
                    technician,
                    effective_scheduled_date,
                    effective_scheduled_time,
                    ticket,
                )
            except ValueError as exc:
                return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

            crew_ids = [crew_id for crew_id in crew_ids if crew_id != technician.id]
            crew_lookup = {
                crew_id: locked_technicians[crew_id]
                for crew_id in crew_ids
                if crew_id in locked_technicians
            }
            missing_crew_ids = [crew_id for crew_id in crew_ids if crew_id not in crew_lookup]
            if missing_crew_ids:
                return Response(
                    {'error': 'One or more crew members were not found.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            inactive_crew_members = [
                crew_member.username
                for crew_member in crew_lookup.values()
                if crew_member.status != 'active' or not crew_member.is_active
            ]
            if inactive_crew_members:
                return Response(
                    {
                        'error': (
                            'Crew members must be active before assignment: '
                            + ', '.join(inactive_crew_members)
                            + '.'
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            crew_members = [crew_lookup[crew_id] for crew_id in crew_ids]
            for crew_member in crew_members:
                try:
                    validate_technician_daily_capacity(crew_member, effective_scheduled_date, ticket)
                    validate_technician_schedule_overlap(
                        crew_member,
                        effective_scheduled_date,
                        effective_scheduled_time,
                        ticket,
                    )
                except ValueError as exc:
                    return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

            previous_team_ids = get_ticket_team_member_ids(ticket)
            previous_lead = ticket.technician
            if ticket.assigned_admin_id is None:
                ticket.assigned_admin = _default_ticket_admin_for_actor(request.user)
            ticket.technician = technician
            ticket.assigned_at = timezone.now()
            if dispatch_stage == 'inspection':
                ticket.ticket_type = 'inspection'
            apply_schedule_fields(
                ticket,
                scheduled_date=scheduled_date,
                scheduled_time=scheduled_time,
                scheduled_time_slot=normalized_requested_time_slot,
            )
            ticket.smart_assignment_score = None
            ticket.smart_assignment_summary = None
            ticket.save()
            sync_ticket_crew_assignments(ticket, crew_members)
            sync_ticket_team_availability(ticket, extra_technicians=previous_team_ids)
            assignment_status = None
            if dispatch_stage == 'inspection' and ticket.status != 'For Inspection':
                assignment_status = 'For Inspection'
            elif dispatch_stage == 'service' and ticket.status in {'Awaiting Materials', 'On Hold'}:
                assignment_status = 'Ready for Service'

            if assignment_status:
                if assignment_status == 'For Inspection':
                    dispatch_note = 'Dispatched for site inspection'
                elif ticket.status == 'On Hold' and previous_lead and previous_lead.pk != technician.pk:
                    # The office paused the job (for example its lead could not continue) and handed it on.
                    dispatch_note = (
                        f'Reassigned from {client_technician_label(previous_lead) or previous_lead.username} '
                        f'to {client_technician_label(technician) or technician.username}; dispatched for service'
                    )
                elif ticket.status == 'On Hold':
                    dispatch_note = 'Paused job dispatched again for service'
                else:
                    dispatch_note = 'Materials ready; dispatched for service'
                try:
                    apply_ticket_status_change(
                        ticket,
                        assignment_status,
                        changed_by=request.user,
                        notes=dispatch_note,
                    )
                except ValueError as exc:
                    transaction.set_rollback(True)
                    return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

            inventory_summary = sync_ticket_reservations(ticket, performed_by=request.user)
            if equipment_plan is not None:
                try:
                    inventory_summary = apply_ticket_equipment_plan(
                        ticket,
                        [] if dispatch_stage == 'inspection' else equipment_plan,
                        performed_by=request.user,
                    )
                except (InventoryItem.DoesNotExist, TypeError, ValueError) as exc:
                    transaction.set_rollback(True)
                    return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

            # Calculate routing information if coordinates available
            try:
                loc = ticket.request.location
                if loc.latitude and loc.longitude and technician.current_latitude and technician.current_longitude:
                    from services.ors_utils import get_route, is_road_route
                    # From the technician to the job site (the route the technician drives).
                    route = get_route(
                        (float(technician.current_longitude), float(technician.current_latitude)),
                        (float(loc.longitude), float(loc.latitude))
                    )
                    # Never save the straight-line stand-in as the ticket's road route.
                    if is_road_route(route):
                        geom = route['features'][0].get('geometry')
                        props = route['features'][0].get('properties', {}).get('segments', [{}])[0]
                        ticket.route_geometry = geom
                        ticket.route_distance = props.get('distance')
                        ticket.route_duration = props.get('duration')
                        ticket.save()
            except Exception as e:
                logger.warning(f"Route calculation failed for ticket {ticket.id}: {e}")

            crew_note = f" with crew: {', '.join(member.username for member in crew_members)}" if crew_members else ''

            # Create status history
            ServiceStatusHistory.objects.create(
                ticket=ticket,
                status=ticket.status,
                changed_by=request.user,
                notes=f"Technician {technician.username} assigned{crew_note}"
            )

            _notify_ticket_assignment_recipients(
                ticket=ticket,
                technician=technician,
                acting_user=request.user,
                crew_members=crew_members,
                auto_assigned=False,
            )
            send_user_notification(
                user=ticket.request.client,
                title=f"Technician Assigned for Ticket #{ticket.id}",
                body=(
                    f"Your service ticket #{ticket.id} is now assigned to {technician.username}"
                    f"{f' with {len(crew_members)} additional technician(s)' if crew_members else ''}"
                    f"{f' for {ticket.scheduled_date}' if ticket.scheduled_date else ''}."
                ),
                notification_type='info',
                ticket=ticket,
                request=ticket.request,
            )

            return Response({
                'success': True,
                'message': 'Technician assigned' if not crew_members else 'Technician and crew assigned',
                'ticket_id': ticket.id,
                'technician': {
                    'id': technician.id,
                    'username': technician.username
                },
                'crew_members': serialize_ticket_crew_members(ticket),
                'route_distance': ticket.route_distance,
                'route_duration': ticket.route_duration,
                'inventory_summary': inventory_summary,
                'status': ticket.status,
            })
        except User.DoesNotExist:
            return Response(
                {'error': 'Technician not found', 'success': False},
                status=status.HTTP_400_BAD_REQUEST
            )

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def inspection_decision(self, request, pk=None):
        ticket = self.get_locked_ticket()
        decision = str(request.data.get('decision') or '').strip().lower()
        notes = str(request.data.get('notes') or '').strip()
        scheduled_date_value = str(request.data.get('scheduled_date') or '').strip()
        scheduled_time_value = str(request.data.get('scheduled_time') or '').strip()

        decision_map = {
            'approve_service': ('Ready for Service', 'Inspection approved. Ticket is ready for service.'),
            'ready_for_service': ('Ready for Service', 'Inspection approved. Ticket is ready for service.'),
            'awaiting_materials': ('Awaiting Materials', 'Inspection reviewed. Ticket is awaiting materials.'),
            'cancel': ('Cancelled', 'Inspection reviewed. Ticket was cancelled.'),
            'reject': ('Cancelled', 'Inspection reviewed. Ticket was rejected.'),
        }
        if decision not in decision_map:
            return Response(
                {'error': 'Choose approve_service, awaiting_materials, or cancel.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        target_status, default_note = decision_map[decision]

        if decision in ['awaiting_materials', 'cancel', 'reject'] and not notes:
            return Response(
                {'error': 'A reason (notes) is required when materials are pending or the ticket is cancelled after inspection.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        is_approval = decision in ['approve_service', 'ready_for_service']

        if ticket.status != 'Inspection Completed':
            return Response(
                {'error': 'Inspection decisions can only be made after inspection is completed.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if target_status in ['Ready for Service', 'Awaiting Materials'] and quotation_acceptance_required():
            from services.models import QuotationRecord

            if not QuotationRecord.objects.filter(ticket=ticket, status='Accepted').exists():
                return Response(
                    {
                        'error': (
                            'The client has not accepted a quotation for this job yet. Send the quotation and '
                            'wait for the client to accept it (or record their acceptance) before moving to service.'
                        ),
                        'code': 'quotation_not_accepted',
                    },
                    status=status.HTTP_409_CONFLICT,
                )

        scheduled_date = None
        scheduled_time = None
        if is_approval:
            if not scheduled_date_value:
                return Response(
                    {'error': 'Choose an installation date before marking the ticket ready for service.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            scheduled_date = parse_date(scheduled_date_value)
            if scheduled_date is None:
                return Response({'error': 'scheduled_date must be a valid date.'}, status=status.HTTP_400_BAD_REQUEST)
            if scheduled_date < business_today():
                return Response({'error': 'The installation date cannot be in the past.'}, status=status.HTTP_400_BAD_REQUEST)
            if scheduled_time_value:
                scheduled_time = parse_time(scheduled_time_value)
                if scheduled_time is None:
                    return Response({'error': 'scheduled_time must be a valid time.'}, status=status.HTTP_400_BAD_REQUEST)
                if not is_business_start_time(scheduled_time):
                    return Response({'error': BUSINESS_HOURS_ERROR}, status=status.HTTP_400_BAD_REQUEST)
            if scheduled_date == business_today() and scheduled_time is None:
                return Response(
                    {
                        'error': 'Choose an installation time for a same-day inspection and installation.',
                        'code': 'same_day_time_required',
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if (
                scheduled_date == business_today()
                and scheduled_time <= timezone.now().astimezone(business_timezone()).time().replace(tzinfo=None)
            ):
                return Response(
                    {
                        'error': 'Choose a later installation time for same-day service.',
                        'code': 'same_day_time_must_be_future',
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Remember who did the inspection before the service handoff clears the team.
        inspection_team = list(get_ticket_team_members(ticket))

        try:
            if target_status in ['Ready for Service', 'Awaiting Materials']:
                ticket.technician = None
                ticket.ticket_type = 'installation'
                ticket.start_time = None
                ticket.route_distance = None
                ticket.route_duration = None
                ticket.route_geometry = None
                ticket.assigned_at = None
                sync_ticket_crew_assignments(ticket, [])

                try:
                    checklist = ticket.inspection
                    # The same record becomes the service checklist; keep the inspection evidence
                    # by tagging its photos and copying its findings into the append-only history.
                    preserve_inspection_evidence(checklist, changed_by=request.user)
                    checklist.is_completed = False
                    checklist.completed_at = None
                    checklist.completed_by = None
                    checklist.save(update_fields=['is_completed', 'completed_at', 'completed_by', 'proof_media'])
                except InspectionChecklist.DoesNotExist:
                    pass

            if is_approval:
                ticket.scheduled_date = scheduled_date
                ticket.scheduled_time = scheduled_time
                ticket.scheduled_time_slot = None

            ticket._activity_reason = notes or default_note
            resolved_status = apply_ticket_status_change(
                ticket,
                target_status,
                changed_by=request.user,
                notes=notes or default_note,
            )
            # Make sure it saves
            ticket.save()
        except ValueError as exc:
            transaction.set_rollback(True)
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if is_approval:
            formatted_date = scheduled_date.strftime('%B %d, %Y').replace(' 0', ' ')
            formatted_time = scheduled_time.strftime('%I:%M %p').lstrip('0') if scheduled_time else ''
            schedule_label = f'{formatted_date} at {formatted_time}' if formatted_time else formatted_date
            client_title = "Service Approved"
            client_body = f"Inspection is complete. Your installation has been scheduled for {schedule_label}."
            notification_type = 'success'

        elif target_status == 'Awaiting Materials':
            client_title = f"Ticket #{ticket.id} Awaiting Materials"
            client_body = f"Inspection is complete. Ticket #{ticket.id} is waiting for required materials."
            notification_type = 'warning'
        else:
            client_title = f"Ticket #{ticket.id} Cancelled"
            client_body = f"After inspection review, ticket #{ticket.id} was cancelled."
            notification_type = 'warning'

        send_user_notification(
            user=ticket.request.client,
            title=client_title,
            body=client_body,
            notification_type=notification_type,
            ticket=ticket,
            request=ticket.request,
        )
        for inspector in inspection_team:
            send_user_notification(
                user=inspector,
                title=f"Inspection Decision for Ticket #{ticket.id}",
                body=f"Admin decision: {resolved_status}.",
                notification_type='info',
                ticket=ticket,
                request=ticket.request,
            )

        return Response({
            'success': True,
            'ticket_id': ticket.id,
            'status': resolved_status,
            'message': default_note,
            'scheduled_date': ticket.scheduled_date,
            'scheduled_time': ticket.scheduled_time,
        })

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def auto_assign(self, request, pk=None):
        """Auto-assign the best available technician using skill, distance, and workload."""
        from services.auto_dispatch import MIN_SCORE_THRESHOLD, rank_technician_candidates

        ticket = self.get_locked_ticket()
        current_tech_id = ticket.technician_id

        if ticket.status not in ASSIGNABLE_TICKET_STATUSES:
            return Response(
                {'error': f'Only tickets in {" or ".join(sorted(ASSIGNABLE_TICKET_STATUSES))} can be auto-assigned.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not is_business_start_time(ticket.scheduled_time):
            return Response({'error': BUSINESS_HOURS_ERROR}, status=status.HTTP_400_BAD_REQUEST)

        try:
            location = ticket.request.location
        except ServiceLocation.DoesNotExist:
            return Response({'error': 'Service location not found'}, status=status.HTTP_400_BAD_REQUEST)
        if location.latitude is None or location.longitude is None:
            return Response({'error': 'Service location coordinates are incomplete'}, status=status.HTTP_400_BAD_REQUEST)

        ranked_candidates = rank_technician_candidates(ticket)

        if not ranked_candidates:
            return Response(
                {
                    'error': (
                        'No available technician meets the skill, schedule, capacity, location, '
                        f'and minimum score ({MIN_SCORE_THRESHOLD:g}) requirements.'
                    ),
                    'success': False,
                },
                status=status.HTTP_409_CONFLICT
            )

        best_candidate = ranked_candidates[0]
        selected_technician = User.objects.select_for_update().get(
            pk=best_candidate['technician'].pk,
            role='technician',
        )
        if (
            selected_technician.status != 'active'
            or not selected_technician.is_active
            or not selected_technician.is_available
        ):
            return Response(
                {'error': 'The selected technician is no longer available. Refresh and try again.', 'success': False},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            validate_technician_daily_capacity(selected_technician, ticket.scheduled_date, ticket)
            validate_technician_schedule_overlap(
                selected_technician,
                ticket.scheduled_date,
                ticket.scheduled_time,
                ticket,
            )
        except ValueError as exc:
            return Response({'error': str(exc), 'success': False}, status=status.HTTP_409_CONFLICT)

        locked_fitness = score_technician_fit(
            ticket,
            selected_technician,
            float(location.latitude),
            float(location.longitude),
        )
        if locked_fitness is None or locked_fitness['score'] <= MIN_SCORE_THRESHOLD:
            return Response(
                {
                    'error': 'The selected technician no longer meets smart-assignment requirements. Refresh and try again.',
                    'success': False,
                },
                status=status.HTTP_409_CONFLICT,
            )
        best_candidate = {**locked_fitness, 'technician': selected_technician}

        if selected_technician:
            previous_team_ids = get_ticket_team_member_ids(ticket)
            if ticket.assigned_admin_id is None:
                ticket.assigned_admin = _default_ticket_admin_for_actor(request.user)
            ticket.technician = selected_technician
            ticket.auto_assigned = True
            ticket.assigned_at = timezone.now()
            ticket.smart_assignment_score = best_candidate['score']
            ticket.smart_assignment_summary = best_candidate['summary']
            ticket.save()
            sync_ticket_crew_assignments(ticket, [])

            sync_ticket_team_availability(ticket, extra_technicians=previous_team_ids)

            if ticket_requires_inspection_visit(ticket):
                ticket.ticket_type = 'inspection'
                ticket.save(update_fields=['ticket_type'])

            assignment_status = None
            if ticket.ticket_type == 'inspection' and ticket.status != 'For Inspection':
                assignment_status = 'For Inspection'
            elif ticket.ticket_type == 'installation' and ticket.status in {'Awaiting Materials', 'On Hold', 'Not Started'}:
                assignment_status = 'Ready for Service'

            if assignment_status:
                try:
                    apply_ticket_status_change(
                        ticket,
                        assignment_status,
                        changed_by=request.user,
                        notes=(
                            'Dispatched for site inspection'
                            if assignment_status == 'For Inspection'
                            else 'Materials ready; dispatched for service'
                        ),
                    )
                except ValueError as exc:
                    transaction.set_rollback(True)
                    return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

            inventory_summary = sync_ticket_reservations(ticket, performed_by=request.user)

            # compute route details asynchronously to avoid blocking response
            loc = ticket.request.location
            if loc.latitude and loc.longitude and selected_technician.current_latitude and selected_technician.current_longitude:
                # From the technician to the job site (the route the technician drives).
                start_coords = (float(selected_technician.current_longitude), float(selected_technician.current_latitude))
                end_coords = (float(loc.longitude), float(loc.latitude))
                # Start route calculation in background thread
                # Start only after commit: the worker re-saves the whole ticket and
                # must not read (and later overwrite with) the pre-assignment row.
                transaction.on_commit(lambda ticket_id=ticket.id: Thread(
                    target=_calculate_route_async,
                    args=(ticket_id, start_coords, end_coords),
                    daemon=True,
                ).start())

            # Create status history
            action = "re-assigned" if current_tech_id and current_tech_id != selected_technician.id else "auto-assigned"
            ServiceStatusHistory.objects.create(
                ticket=ticket,
                status=ticket.status,
                changed_by=request.user,
                notes=(
                    f"Smart-{action} to {selected_technician.username} "
                    f"(score {best_candidate['score']}, distance {best_candidate['distance_km']:.2f} km, "
                    f"{best_candidate['summary']})"
                )
            )

            _notify_ticket_assignment_recipients(
                ticket=ticket,
                technician=selected_technician,
                acting_user=request.user,
                crew_members=[],
                auto_assigned=True,
            )
            send_user_notification(
                user=ticket.request.client,
                title=f"Technician Assigned for Ticket #{ticket.id}",
                body=(
                    f"Your service ticket #{ticket.id} was auto-assigned to "
                    f"{client_technician_label(selected_technician) or selected_technician.username}."
                ),
                notification_type='info',
                ticket=ticket,
                request=ticket.request,
            )

            return Response({
                'success': True,
                'message': f'Technician auto-{action}',
                'ticket_id': ticket.id,
                'technician': {
                    'id': selected_technician.id,
                    'username': selected_technician.username
                },
                'crew_members': [],
                'distance_km': best_candidate['distance_km'],
                'assignment_score': best_candidate['score'],
                'assignment_summary': best_candidate['summary'],
                'candidate_ranking': [
                    {
                        'technician_id': item['technician'].id,
                        'technician_name': (
                            client_technician_label(item['technician']) or item['technician'].username
                        ),
                        'score': item['score'],
                        'distance_km': item['distance_km'],
                        'skill_level': item['skill_level'],
                    }
                    for item in ranked_candidates[:3]
                ],
                'route_distance': ticket.route_distance,
                'route_duration': ticket.route_duration,
                'inventory_summary': inventory_summary,
            })

        return Response(
            {'error': 'Could not find suitable technician', 'success': False},
            status=status.HTTP_409_CONFLICT
        )

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def update_status(self, request, pk=None):
        """Update ticket status with history tracking"""
        ticket = self.get_locked_ticket()
        new_status = request.data.get('status')
        notes = str(request.data.get('reason') or request.data.get('notes') or '').strip()

        if not new_status:
            return Response({'error': 'status is required'}, status=status.HTTP_400_BAD_REQUEST)
        normalized_requested_status = normalize_ticket_status(new_status)
        if not notes:
            return Response(
                {'error': 'A reason (notes) is required for a manual ticket status change.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if normalized_requested_status == 'Completed':
            try:
                ensure_ticket_checklist_completed(ticket)
            except ValueError as exc:
                return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            resolved_status = apply_ticket_status_change(
                ticket,
                new_status,
                changed_by=request.user,
                notes=notes,
            )
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if resolved_status == 'Completed':
            from ..maintenance import sync_completion_follow_up_case

            sync_completion_follow_up_case(ticket)
            _notify_ticket_completion_recipients(ticket=ticket, technician=request.user)

        if resolved_status == 'Cancelled':
            # Same wording as every other cancel path: the client is told plainly (the reason the office
            # typed is an internal note), and the whole team (lead and crew) is released.
            send_user_notification(
                user=ticket.request.client,
                title=f"Ticket #{ticket.id} Cancelled",
                body=f"Our office cancelled ticket #{ticket.id}. Please contact us if you have questions.",
                notification_type='warning',
                ticket=ticket,
                request=ticket.request,
            )
            for member in get_ticket_team_members(ticket):
                if member != request.user:
                    send_user_notification(
                        user=member,
                        title=f"Ticket #{ticket.id} Cancelled",
                        body=f"The office cancelled ticket #{ticket.id}. It is no longer on your job list.",
                        notification_type='warning',
                        ticket=ticket,
                        request=ticket.request,
                    )
            return Response({'success': True, 'message': 'Status updated', 'ticket_id': ticket.id, 'status': resolved_status})

        if resolved_status == 'On Hold':
            # The office paused started work (for example the lead can no longer continue), so the
            # job can be reassigned on the Dispatch Board. Everyone on the job hears it.
            send_user_notification(
                user=ticket.request.client,
                title=f"Ticket #{ticket.id} Paused",
                body=f"Work on ticket #{ticket.id} is paused for now. Our office will confirm when it continues.",
                notification_type='warning',
                ticket=ticket,
                request=ticket.request,
            )
            for member in get_ticket_team_members(ticket):
                if member != request.user:
                    send_user_notification(
                        user=member,
                        title=f"Ticket #{ticket.id} Paused by the Office",
                        body=f"The office paused ticket #{ticket.id}: {notes}",
                        notification_type='warning',
                        ticket=ticket,
                        request=ticket.request,
                    )
            return Response({'success': True, 'message': 'Status updated', 'ticket_id': ticket.id, 'status': resolved_status})

        if resolved_status == 'Arrived on Site':
            # Office override for a technician whose GPS arrival is blocked (wrong pin, weak signal).
            record_arrival_validation_log(
                ticket=ticket,
                technician=ticket.technician,
                performed_by=request.user,
                action='arrival_bypassed',
                validation_result='bypassed',
                validation_enabled=True,
                remarks=f'Office confirmed arrival: {notes}'[:2000],
            )

        send_user_notification(
            user=ticket.request.client,
            title=f"Service Ticket #{ticket.id} Status Updated",
            body=f"Service status updated to {resolved_status} for ticket #{ticket.id}.",
            notification_type='info',
            ticket=ticket,
            request=ticket.request,
        )
        if ticket.technician and ticket.technician != request.user:
            send_user_notification(
                user=ticket.technician,
                title=f"Ticket #{ticket.id} Status Updated",
                body=f"Ticket #{ticket.id} status was updated to {resolved_status}.",
                notification_type='info',
                ticket=ticket,
                request=ticket.request,
            )

        return Response({
            'success': True,
            'message': 'Status updated',
            'ticket_id': ticket.id,
            'status': resolved_status
        })

    def get_technician_active_job(self, technician):
        """Get the active job for a technician (if they have one)"""
        return ServiceTicket.objects.filter(
            Q(technician=technician) | Q(crew_assignments__technician=technician),
            status__in=['Navigating', 'Arrived on Site', 'In Progress', 'On Hold']
        ).select_related('technician', 'request__client', 'request__service_type').first()

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def start_work(self, request, pk=None):
        """Mark ticket as started - only if technician has no other active jobs"""
        ticket = self.get_locked_ticket()
        User.objects.select_for_update().get(pk=request.user.pk)
        if not ticket_has_technician_access(ticket, request.user):
            raise PermissionDenied('You can only start tickets assigned to you or your crew.')

        # Check if technician already has an active job
        active_job = self.get_technician_active_job(request.user)
        if active_job and active_job.id != ticket.id:
            return Response({
                'error': f'You already have an active job (Ticket #{active_job.id}). '
                         f'Please complete or hold it before starting a new one.',
                'active_job': {
                    'id': active_job.id,
                    'client': active_job.request.client.username,
                    'service': active_job.request.service_type.name,
                    'status': active_job.status,
                }
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            resolved_status = apply_ticket_status_change(
                ticket,
                'In Progress',
                changed_by=request.user,
                notes='Work started',
            )
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        send_user_notification(
            user=ticket.request.client,
            title=f"Work Started for Ticket #{ticket.id}",
            body=f"Work has started for ticket #{ticket.id}.",
            notification_type='info',
            ticket=ticket,
            request=ticket.request,
        )
        _notify_admin_ticket_progress(
            ticket=ticket,
            actor=request.user,
            title=f"Ticket #{ticket.id} In Progress",
            body=f"{client_technician_label(request.user) or request.user.username} started work on ticket #{ticket.id}.",
            notification_type='info',
        )

        return Response({'status': resolved_status, 'start_time': ticket.start_time})

    @action(detail=True, methods=['post'])
    @cleanup_failed_completion_uploads
    def complete_work(self, request, pk=None):
        """Mark ticket as completed with validated completion photo uploads."""
        # Validate and store evidence without holding a PostgreSQL row lock or
        # transaction open across the object-storage network request.
        ticket = self.get_object()
        if not ticket_has_technician_access(ticket, request.user):
            raise PermissionDenied('You can only complete tickets assigned to you or your crew.')
        if ticket.technician_id != request.user.id:
            raise PermissionDenied('Only the lead technician can complete this ticket.')

        # Check the job can close before storing any uploaded evidence.
        try:
            validate_ticket_transition(ticket, 'Completed')
            ensure_ticket_checklist_completed(ticket)
            inventory_usage = parse_inventory_usage(request.data.get('inventory_usage'))
            proof_images = collect_completion_proof(request, ticket)
            ensure_ticket_completion_proof(ticket, proof_images)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        completion_notes = request.data.get('completion_notes') or ''
        extra_update_fields = ['completion_proof_images', 'completion_notes']
        status_notes = completion_notes or 'Completed via complete_work.'

        with transaction.atomic():
            ticket = self.get_locked_ticket()
            if not ticket_has_technician_access(ticket, request.user):
                raise PermissionDenied('You can only complete tickets assigned to you or your crew.')
            if ticket.technician_id != request.user.id:
                raise PermissionDenied('Only the lead technician can complete this ticket.')
            try:
                # State and checklist can change while storage is running, so
                # revalidate them after acquiring the lock.
                validate_ticket_transition(ticket, 'Completed')
                ensure_ticket_checklist_completed(ticket)
                ticket.completion_proof_images = proof_images
                ticket.completion_notes = completion_notes
                resolved_status = apply_ticket_status_change(
                    ticket,
                    'Completed',
                    changed_by=request.user,
                    notes=status_notes,
                    extra_update_fields=extra_update_fields,
                    inventory_usage=inventory_usage,
                )
            except ValueError as exc:
                # The status save precedes stock issuing; undo it so a rejected request leaves no partial completion.
                transaction.set_rollback(True)
                return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

            if resolved_status == 'Completed':
                from .helpers import record_arrival_validation_log, sync_ticket_maintenance_schedule
                from ..maintenance import sync_completion_follow_up_case
                record_arrival_validation_log(
                    ticket=ticket,
                    technician=request.user,
                    performed_by=request.user,
                    action='job_completed',
                    validation_result='not_required',
                    remarks=status_notes,
                )
                sync_ticket_maintenance_schedule(ticket)
                sync_completion_follow_up_case(ticket)
                send_user_notification(
                    user=ticket.request.client,
                    title=f"Ticket #{ticket.id} Completed",
                    body=f"Your service ticket #{ticket.id} has been completed.",
                    notification_type='success',
                    ticket=ticket,
                    request=ticket.request,
                )
                _notify_ticket_completion_recipients(ticket=ticket, technician=request.user)

        return Response({
            'status': resolved_status,
            'ticket_id': ticket.id,
            'completion_proof_images': ticket.completion_proof_images,
            'completion_notes': ticket.completion_notes,
        })

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def submit_feedback(self, request, pk=None):
        """Allow clients to rate and provide feedback for completed tickets"""
        ticket = self.get_locked_ticket()
        if request.user.role != 'client' or ticket.request.client_id != request.user.id:
            raise PermissionDenied('You can only rate your own completed tickets.')
        if ticket.status not in COMPLETED_TICKET_STATUSES:
            return Response({'error': 'Feedback can only be submitted for completed tickets'}, status=status.HTTP_400_BAD_REQUEST)

        rating = request.data.get('rating', request.data.get('client_rating'))
        feedback = str(request.data.get('feedback', request.data.get('client_feedback', ''))).strip()

        try:
            rating = int(rating)
        except (TypeError, ValueError):
            return Response({'error': 'rating must be a number from 1 to 5'}, status=status.HTTP_400_BAD_REQUEST)

        if rating < 1 or rating > 5:
            return Response({'error': 'rating must be between 1 and 5'}, status=status.HTTP_400_BAD_REQUEST)

        ticket.client_rating = rating
        ticket.client_feedback = feedback or None
        ticket.save(update_fields=['client_rating', 'client_feedback', 'updated_at'])

        if ticket.technician:
            send_user_notification(
                user=ticket.technician,
                title=f"Feedback Received for Ticket #{ticket.id}",
                body=f"Client feedback received for ticket #{ticket.id}: {rating}/5.",
                notification_type='info',
                ticket=ticket,
                request=ticket.request,
            )

        return Response({
            'status': 'Feedback submitted',
            'client_rating': ticket.client_rating,
            'client_feedback': ticket.client_feedback,
        })

    @action(detail=True, methods=['post'])
    @cleanup_failed_completion_uploads
    def upload_photos(self, request, pk=None):
        # Authorize before accepting a potentially slow storage upload. The
        # permission scope is checked again when the ticket row is locked.
        ticket = self.get_object()
        photos = request.data.get('photos', []) or []
        videos = request.data.get('videos', []) or []
        media = request.data.get('media', []) or []
        proof_media = normalize_proof_media_payload(photos=photos, videos=videos, media=media)
        uploaded_media = []
        if hasattr(request.FILES, 'getlist'):
            photo_files = request.FILES.getlist('photo_files')
            video_files = request.FILES.getlist('video_files')
            validate_proof_upload_batch(photo_files, video_files)
            uploaded_media.extend(
                save_uploaded_proof_media(
                    ticket=ticket,
                    uploaded_files=photo_files,
                    request=request,
                    media_type='photo',
                    saved_names=request._proof_upload_names,
                )
            )
            uploaded_media.extend(
                save_uploaded_proof_media(
                    ticket=ticket,
                    uploaded_files=video_files,
                    request=request,
                    media_type='video',
                    saved_names=request._proof_upload_names,
                )
            )

        proof_media += uploaded_media
        if not proof_media:
            return Response({'error': 'At least one photo or video proof entry is required'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            ticket = self.get_locked_ticket()
            checklist, _ = InspectionChecklist.objects.get_or_create(ticket=ticket)
            checklist.proof_media = list(checklist.proof_media or []) + proof_media
            checklist.save(update_fields=['proof_media'])

            photo_count = sum(1 for item in proof_media if item['type'] == 'photo')
            video_count = sum(1 for item in proof_media if item['type'] == 'video')
            ServiceStatusHistory.objects.create(
                ticket=ticket,
                status=ticket.status,
                changed_by=request.user,
                notes=f"Proof uploaded: {photo_count} photo(s), {video_count} video(s)"
            )

        return Response({
            'status': 'Proof uploaded',
            'photos': [item for item in proof_media if item['type'] == 'photo'],
            'videos': [item for item in proof_media if item['type'] == 'video'],
            'media': proof_media,
        })

    @action(detail=True, methods=['post'])
    def request_parts(self, request, pk=None):
        ticket = self.get_object()
        if request.user.role == 'technician' and not ticket_has_technician_access(ticket, request.user):
            return Response({'error': 'You can only request equipment for assigned tickets.'}, status=status.HTTP_403_FORBIDDEN)

        notes = str(request.data.get('notes') or '').strip()
        requested_parts = str(request.data.get('parts') or '').strip()
        item_requests = request.data.get('items') or request.data.get('equipment') or []
        if not isinstance(item_requests, list):
            return Response({'error': 'Equipment items must be a list.'}, status=status.HTTP_400_BAD_REQUEST)
        item_requests = list(item_requests)

        item_id = request.data.get('item_id') or request.data.get('itemId')
        if item_id:
            item_requests.append({
                'item_id': item_id,
                'quantity': request.data.get('quantity', 1),
            })

        requested_items = []
        if item_requests:
            item_quantities = {}
            for entry in item_requests:
                entry_item_id = entry.get('item_id') or entry.get('itemId') or entry.get('id')
                quantity_value = entry.get('quantity', 1)
                if not entry_item_id:
                    return Response({'error': 'Each equipment item must include an item_id.'}, status=status.HTTP_400_BAD_REQUEST)
                try:
                    normalized_item_id = int(entry_item_id)
                    quantity = int(quantity_value)
                except (TypeError, ValueError):
                    return Response({'error': 'Equipment item and quantity must be valid numbers.'}, status=status.HTTP_400_BAD_REQUEST)
                if quantity <= 0:
                    return Response({'error': 'Quantity must be greater than zero.'}, status=status.HTTP_400_BAD_REQUEST)
                item_quantities[normalized_item_id] = item_quantities.get(normalized_item_id, 0) + quantity

            inventory_items = {
                item.id: item
                for item in InventoryItem.objects.filter(id__in=item_quantities.keys())
            }
            missing_item_ids = [item_id for item_id in item_quantities.keys() if item_id not in inventory_items]
            if missing_item_ids:
                return Response({'error': 'One or more equipment items were not found.'}, status=status.HTTP_404_NOT_FOUND)

            for entry_item_id, quantity in item_quantities.items():
                item = inventory_items[entry_item_id]
                if quantity > item.available_quantity:
                    return Response(
                        {'error': f'Only {item.available_quantity} unit(s) are available for {item.name}.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                requested_items.append({'item': item, 'quantity': quantity})

            requested_parts = ', '.join(
                f"{entry['item'].name} x{entry['quantity']}" for entry in requested_items
            )

        if not requested_parts:
            return Response({'error': 'Requested equipment must be provided'}, status=status.HTTP_400_BAD_REQUEST)
        if ticket.status not in PARTS_REQUEST_TICKET_STATUSES:
            return Response(
                {'error': 'Additional equipment can only be requested for assigned, inspection, or active tickets.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Asking for equipment never pauses the job by itself; the lead technician decides whether to wait.
        pause_job = str(request.data.get('pause_job', '')).strip().lower() in {'1', 'true', 'yes', 'on'}
        if pause_job:
            if ticket.technician_id != request.user.id:
                return Response({'error': 'Only the lead technician can put this job on hold.'}, status=status.HTTP_403_FORBIDDEN)
            if ticket.status not in TECHNICIAN_HOLDABLE_TICKET_STATUSES:
                return Response(
                    {'error': 'A job can only be put on hold while navigating, on site, or in progress.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        reservations = []
        try:
            with transaction.atomic():
                for entry in requested_items:
                    item = entry['item']
                    quantity = entry['quantity']
                    reservation_notes = f'Additional equipment requested by {request.user.username}'
                    if notes:
                        reservation_notes = f'{reservation_notes}: {notes}'
                    reservation = create_pending_reservation(
                        item=item,
                        quantity=quantity,
                        technician=request.user,
                        required_date=ticket.scheduled_date or business_today(),
                        service_ticket=ticket,
                        performed_by=request.user,
                        notes=reservation_notes,
                    )
                    if reservation:
                        reservations.append(reservation)

                status_notes = f"Additional equipment requested: {requested_parts}"
                if notes:
                    status_notes = f'{status_notes} - {notes}'
                ServiceStatusHistory.objects.create(
                    ticket=ticket,
                    status=ticket.status,
                    changed_by=request.user,
                    notes=status_notes,
                )
                if pause_job:
                    # Access was already checked; lock only the ticket row (PostgreSQL-safe).
                    ticket = ServiceTicket.objects.select_for_update(of=('self',)).select_related(
                        'request__client', 'assigned_admin',
                    ).get(pk=ticket.pk)
                    hold_ticket_for_technician(
                        ticket,
                        request.user,
                        f'Waiting for requested equipment: {requested_parts}' + (f' - {notes}' if notes else ''),
                        notify_client=False,
                    )
        except PermissionDenied as exc:
            return Response({'error': str(exc.detail)}, status=status.HTTP_403_FORBIDDEN)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        # Notify admin workspace users that equipment is requested
        admins = User.objects.filter(role__in=['superadmin', 'admin'])
        for u in list(admins):
            send_user_notification(
                user=u,
                title=f"Equipment Requested for Ticket #{ticket.id}",
                body=f"Additional equipment requested for ticket #{ticket.id}: {requested_parts}",
                notification_type='warning',
                ticket=ticket,
                request=ticket.request,
            )
        client_message = (
                f"Ticket #{ticket.id} is temporarily on hold while additional equipment is being arranged."
                if ticket.status == 'On Hold'
                else f"Additional equipment is being arranged for ticket #{ticket.id}."
        )
        send_user_notification(
            user=ticket.request.client,
            title=f"Equipment Update for Ticket #{ticket.id}",
            body=client_message,
            notification_type='info',
            ticket=ticket,
            request=ticket.request,
        )

        response_payload = {
            'status': 'Additional equipment requested',
            'parts': requested_parts,
            'ticket_status': ticket.status,
        }
        if reservations:
            response_payload['reservations'] = [
                {
                'id': reservation.id,
                'item_id': reservation.item_id,
                'item_name': reservation.item.name,
                'item_sku': reservation.item.sku,
                'quantity': reservation.quantity,
                'status': reservation.status,
                'required_date': reservation.required_date,
                'technician_id': reservation.technician_id,
                'technician_name': reservation.technician.username,
                'notes': reservation.notes,
                }
                for reservation in reservations
            ]
            response_payload['reservation'] = response_payload['reservations'][0]
            response_payload['inventory_reservations'] = serialize_ticket_inventory(ticket)
        return Response(response_payload)

    @action(detail=True, methods=['post'])
    def contact_client(self, request, pk=None):
        ticket = self.get_object()
        if ticket.status not in CONTACTABLE_TICKET_STATUSES:
            return Response(
                {'error': 'Clients can only be contacted while the ticket is active.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        method = request.data.get('method', 'phone')
        message = request.data.get('message', 'Technician needs to contact you regarding the service ticket.')

        # Notify client in-app and via email where available
        client = ticket.request.client
        send_user_notification(
            user=client,
            title='Technician Contact',
            body=f"{request.user.username} ({method}) says: {message}",
            notification_type='info',
            ticket=ticket,
            request=ticket.request,
        )

        ServiceStatusHistory.objects.create(
            ticket=ticket,
            status=ticket.status,
            changed_by=request.user,
            notes=f"Contact client via {method}: {message}"
        )

        return Response({'status': 'Client contacted', 'method': method})

    @action(detail=True, methods=['post'])
    def request_reschedule(self, request, pk=None):
        """Allow client to request rescheduling of their ticket"""
        with transaction.atomic():
            ticket = self.get_locked_ticket()
            if request.user.role != 'client' or ticket.request.client_id != request.user.id:
                raise PermissionDenied('Only the client can request a reschedule.')

            if ticket.status not in CLIENT_RESCHEDULABLE_TICKET_STATUSES or ticket.start_time:
                return Response(
                    {'error': 'Reschedule can only be requested before work has started.'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            preferred_date = request.data.get('preferred_date')
            preferred_time_slot = request.data.get('preferred_time_slot')
            reason = str(request.data.get('reason') or '').strip()

            if not reason:
                return Response(
                    {'error': 'Please provide a reason for rescheduling.'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            normalized_preferred_date = None
            if preferred_date not in [None, '']:
                normalized_preferred_date = parse_date(str(preferred_date))
                if normalized_preferred_date is None:
                    return Response(
                        {'error': 'preferred_date must be a valid date.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                # Business (UTC+8) day: before 08:00 local the UTC date is still yesterday.
                if normalized_preferred_date < business_today():
                    return Response(
                        {'error': 'Choose today or a later date.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            normalized_preferred_time_slot = None
            if preferred_time_slot not in [None, '']:
                normalized_preferred_time_slot = normalize_time_slot(preferred_time_slot)
                if normalized_preferred_time_slot is None:
                    return Response(
                        {'error': 'preferred_time_slot must be a supported time slot.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if not is_bookable_time_slot(normalized_preferred_time_slot):
                    return Response({'error': BUSINESS_HOURS_ERROR}, status=status.HTTP_400_BAD_REQUEST)

            ticket.reschedule_requested = True
            ticket.reschedule_reason = reason
            ticket.reschedule_requested_at = timezone.now()
            ticket.save(update_fields=['reschedule_requested', 'reschedule_reason', 'reschedule_requested_at', 'updated_at'])

            if normalized_preferred_date or normalized_preferred_time_slot:
                ServiceRequest.objects.select_for_update().get(pk=ticket.request_id)
                if normalized_preferred_date:
                    ticket.request.preferred_date = normalized_preferred_date
                if normalized_preferred_time_slot:
                    ticket.request.preferred_time_slot = normalized_preferred_time_slot
                ticket.request.save(update_fields=['preferred_date', 'preferred_time_slot', 'updated_at'])

            admins = User.objects.filter(role__in=['superadmin', 'admin'], is_active=True)
            for admin in admins:
                send_user_notification(
                    user=admin,
                    title=f"Reschedule Requested for Ticket #{ticket.id}",
                    body=f"Client requested reschedule: {reason}",
                    notification_type='warning',
                    ticket=ticket,
                    request=ticket.request,
                )

            return Response({
                'status': 'Reschedule requested',
                'reschedule_requested': True,
                'reschedule_reason': reason,
            })

    @action(detail=True, methods=['post'])
    def reschedule(self, request, pk=None):
        """Allow staff/admin to confirm rescheduling of a ticket"""
        with transaction.atomic():
            lock_appointment_capacity_policy()
            ticket = self.get_locked_ticket()
            if not user_can_manage_service_requests(request.user) and not CanManageServiceTickets().has_permission(request, self):
                raise PermissionDenied('You do not have permission to reschedule tickets.')

            if ticket.status in CLOSED_TICKET_STATUSES:
                return Response(
                    {'error': f'A {ticket.status.lower()} ticket cannot be rescheduled.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            scheduled_date = request.data.get('scheduled_date')
            scheduled_time_slot = request.data.get('scheduled_time_slot')
            scheduled_time = request.data.get('scheduled_time')
            notes = str(request.data.get('notes') or '').strip()

            if not notes:
                return Response(
                    {'error': 'A reason (notes) is required when rescheduling a ticket.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if scheduled_date in [None, ''] and scheduled_time_slot in [None, ''] and scheduled_time in [None, '']:
                return Response(
                    {'error': 'Provide a scheduled date, time slot, or time.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            normalized_scheduled_date = None
            if scheduled_date not in [None, '']:
                normalized_scheduled_date = parse_date(str(scheduled_date))
                if normalized_scheduled_date is None:
                    return Response({'error': 'scheduled_date must be a valid date.'}, status=status.HTTP_400_BAD_REQUEST)
                if normalized_scheduled_date < business_today():
                    return Response({'error': 'scheduled_date cannot be in the past.'}, status=status.HTTP_400_BAD_REQUEST)

            normalized_time_slot = None
            if scheduled_time_slot not in [None, '']:
                normalized_time_slot = normalize_time_slot(scheduled_time_slot)
                if normalized_time_slot is None:
                    return Response(
                        {'error': 'scheduled_time_slot must be a supported time slot.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if not is_bookable_time_slot(normalized_time_slot):
                    return Response({'error': BUSINESS_HOURS_ERROR}, status=status.HTTP_400_BAD_REQUEST)

            normalized_scheduled_time = None
            if scheduled_time not in [None, '']:
                normalized_scheduled_time = parse_time(str(scheduled_time))
                if normalized_scheduled_time is None:
                    return Response({'error': 'scheduled_time must be a valid time.'}, status=status.HTTP_400_BAD_REQUEST)

            effective_scheduled_date = normalized_scheduled_date or ticket.scheduled_date
            effective_scheduled_time = (
                normalized_scheduled_time
                or (get_default_time_for_slot(normalized_time_slot) if normalized_time_slot else None)
                or ticket.scheduled_time
            )
            if not is_business_start_time(effective_scheduled_time):
                return Response({'error': BUSINESS_HOURS_ERROR}, status=status.HTTP_400_BAD_REQUEST)
            effective_time_slot = normalized_time_slot or ticket.scheduled_time_slot
            closure_error = get_calendar_closure_error(
                effective_scheduled_date,
                effective_time_slot,
                effective_scheduled_time,
                exclude_ticket_id=ticket.pk,
            )
            if closure_error:
                return Response({'error': closure_error}, status=status.HTTP_400_BAD_REQUEST)
            for technician in get_ticket_team_members(ticket):
                try:
                    validate_technician_daily_capacity(technician, effective_scheduled_date, ticket)
                    validate_technician_schedule_overlap(
                        technician,
                        effective_scheduled_date,
                        effective_scheduled_time,
                        ticket,
                    )
                except ValueError as exc:
                    return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

            update_fields = ['updated_at']
            if normalized_scheduled_date:
                ticket.scheduled_date = normalized_scheduled_date
                update_fields.append('scheduled_date')
            if normalized_time_slot:
                ticket.scheduled_time_slot = normalized_time_slot
                update_fields.append('scheduled_time_slot')

            if normalized_scheduled_time:
                ticket.scheduled_time = normalized_scheduled_time
                update_fields.append('scheduled_time')
            elif normalized_time_slot:
                apply_schedule_fields(ticket, scheduled_time_slot=normalized_time_slot)
                update_fields.append('scheduled_time')

            clear_reschedule_request(ticket)
            update_fields.extend(['reschedule_requested', 'reschedule_reason', 'reschedule_requested_at'])

            ticket._activity_reason = notes

            ticket.save(update_fields=list(dict.fromkeys(update_fields)))
            sync_ticket_team_availability(ticket)

            slot_label = f' ({ticket.scheduled_time_slot})' if ticket.scheduled_time_slot else ''
            ServiceStatusHistory.objects.create(
                ticket=ticket,
                status=ticket.status,
                changed_by=request.user,
                notes=f'{RESCHEDULE_HISTORY_PREFIX} {ticket.scheduled_date}{slot_label}: {notes}',
            )

            send_user_notification(
                user=ticket.request.client,
                title=f"Ticket #{ticket.id} Rescheduled",
                body=f"Your ticket has been rescheduled to {ticket.scheduled_date} ({ticket.scheduled_time_slot}).",
                notification_type='info',
                ticket=ticket,
                request=ticket.request,
            )
            if ticket.technician:
                send_user_notification(
                    user=ticket.technician,
                    title=f"Ticket #{ticket.id} Rescheduled",
                    body=f"Ticket #{ticket.id} scheduled for {ticket.scheduled_date} ({ticket.scheduled_time_slot}).",
                    notification_type='info',
                    ticket=ticket,
                    request=ticket.request,
                )

            return Response({
                'status': 'Rescheduled',
                'scheduled_date': ticket.scheduled_date,
                'scheduled_time_slot': ticket.scheduled_time_slot,
            })

    @action(detail=True, methods=['post'])
    def decline_reschedule(self, request, pk=None):
        """Office answers a client's reschedule request with "keep the current date"."""
        with transaction.atomic():
            ticket = self.get_locked_ticket()
            if not user_can_manage_service_requests(request.user) and not CanManageServiceTickets().has_permission(request, self):
                raise PermissionDenied('You do not have permission to answer reschedule requests.')

            if not ticket.reschedule_requested:
                return Response(
                    {'error': 'This ticket has no open reschedule request.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            notes = str(request.data.get('notes') or '').strip()
            if not notes:
                return Response(
                    {'error': 'Tell the client why the current date stays.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            client_reason = ticket.reschedule_reason or ''
            clear_reschedule_request(ticket)
            ticket._activity_reason = notes
            ticket.save(update_fields=['reschedule_requested', 'reschedule_reason', 'reschedule_requested_at', 'updated_at'])

            # The client's request overwrote the preferred date; put it back in line
            # with the appointment that is being kept.
            if ticket.scheduled_date:
                service_request = ServiceRequest.objects.select_for_update().get(pk=ticket.request_id)
                service_request.preferred_date = ticket.scheduled_date
                service_request.preferred_time_slot = ticket.scheduled_time_slot or service_request.preferred_time_slot
                service_request.save(update_fields=['preferred_date', 'preferred_time_slot', 'updated_at'])

            when = ticket.scheduled_date.isoformat() if ticket.scheduled_date else 'the current date'
            slot_label = f' ({ticket.scheduled_time_slot})' if ticket.scheduled_time_slot else ''
            ServiceStatusHistory.objects.create(
                ticket=ticket,
                status=ticket.status,
                changed_by=request.user,
                notes=f'Reschedule request declined; kept {when}{slot_label}. Client asked: {client_reason or "no reason"}. Office: {notes}',
            )

            send_user_notification(
                user=ticket.request.client,
                title=f"Ticket #{ticket.id} Schedule Unchanged",
                body=f"Your appointment stays on {when}{slot_label}. {notes}",
                notification_type='warning',
                ticket=ticket,
                request=ticket.request,
            )

            return Response({
                'status': 'Reschedule declined',
                'scheduled_date': ticket.scheduled_date,
                'scheduled_time_slot': ticket.scheduled_time_slot,
            })

    @action(detail=True, methods=['get'])
    def inventory_summary(self, request, pk=None):
        ticket = self.get_object()
        return Response({
            'ticket_id': ticket.id,
            'inventory_reservations': serialize_ticket_inventory(ticket),
        })

    @action(detail=True, methods=['get'])
    def timeline(self, request, pk=None):
        """The job's full timeline for the caller: status, progress, quotations, payments, handover,
        inspection, equipment and after-sales, filtered by role and capability (services/ticket_timeline.py)."""
        from services.ticket_timeline import build_ticket_timeline

        ticket = self.get_object()
        return Response({'ticket_id': ticket.id, 'events': build_ticket_timeline(ticket, request.user)})

    @action(detail=True, methods=['get'])
    def proof_images(self, request, pk=None):
        """
        Secure proof image access with role-based permissions.

        Accessible by:
        - Client: Only their own service tickets
        - Admin/Superadmin: All tickets
        - Technician: Their assigned tickets
        """
        ticket = self.get_object()
        user = request.user
        user_role = str(user.role).strip().lower()

        # Check access permissions
        can_access = False

        # Admins and Superadmins can see all
        if user_role in ['admin', 'superadmin']:
            can_access = True
        # Technicians can see their assigned tickets
        elif user_role == 'technician':
            if ticket.technician == user or ticket.crew_assignments.filter(technician=user).exists():
                can_access = True
        # Clients can only see their own service tickets
        elif user_role == 'client':
            if ticket.request and ticket.request.client == user:
                can_access = True

        if not can_access:
            raise PermissionDenied('You do not have permission to view images for this ticket.')
        # Return proof images
        proof_images = ticket.completion_proof_images or []

        return Response({
            'ticket_id': ticket.id,
            'client': str(ticket.request.client) if ticket.request else None,
            'service_type': str(ticket.request.service_type.name) if ticket.request else None,
            'completion_proof_images': proof_images,
            'has_proof_images': len(proof_images) > 0,
            'image_count': len(proof_images),
        })

    @action(detail=False, methods=['get'])
    def report(self, request):
        """Service Ticket Report endpoint with proper field formatting"""
        # Use the report serializer for proper field names
        queryset = self.get_queryset().select_related(
            'request__client',
            'request__service_type',
            'technician'
        ).prefetch_related(
            'request__service_items__service_type'
        ).order_by('-created_at')

        serializer = ServiceTicketReportSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='promote-to-project-profile')
    def promote_to_project_profile(self, request, pk=None):
        ticket = self.get_object()
        from services.models import SolarEstimate
        from services.models.documents import SolarProjectProfile
        from services.serializers import SolarProjectProfileSerializer
        from services.views.solar_estimates import build_solar_profile_defaults

        location = getattr(ticket.request, 'location', None)
        if not location:
            return Response({'detail': 'A service location is required to create a project profile.'}, status=status.HTTP_400_BAD_REQUEST)

        estimate = SolarEstimate.objects.filter(service_request=ticket.request).first()

        profile, created = SolarProjectProfile.objects.update_or_create(
            location=location,
            defaults=build_solar_profile_defaults(estimate=estimate, ticket=ticket),
        )
        return Response(SolarProjectProfileSerializer(profile).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

class InstalledEquipmentViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    from services.models import InstalledEquipment
    from services.serializers import InstalledEquipmentSerializer
    queryset = InstalledEquipment.objects.all()
    serializer_class = InstalledEquipmentSerializer

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [CanManageDocuments()]
        return [CanAccessDocuments()]

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if user.role == 'client':
            queryset = queryset.filter(client=user)
        elif user.role == 'technician':
            visible_tickets = get_visible_service_tickets_queryset(user)
            queryset = queryset.filter(ticket__in=visible_tickets)
        elif not is_admin_workspace_role(user.role):
            queryset = queryset.none()
        client_id = self.request.query_params.get('client_id')
        if client_id:
            client_id = str(client_id).strip()
            if client_id.isdigit():
                queryset = queryset.filter(client_id=int(client_id))
            else:
                queryset = queryset.none()
        return queryset

    def perform_create(self, serializer):
        serializer.save()

class QuotationRecordViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    from services.models import QuotationRecord
    from services.serializers import QuotationRecordSerializer
    queryset = QuotationRecord.objects.select_related(
        'client',
        'ticket__request__service_type',
    ).prefetch_related('deposit_payments__recorded_by')
    serializer_class = QuotationRecordSerializer

    def get_permissions(self):
        if self.action == 'respond':
            return [permissions.IsAuthenticated()]
        if self.action in ['create', 'update', 'partial_update', 'destroy', 'payments', 'void_payment', 'settle_deposit', 'progress_payments', 'billing_overdue']:
            return [CanManageDocuments()]
        if self.action == 'billing_plan' and self.request.method != 'GET':
            return [CanManageDocuments()]
        return [CanAccessDocuments()]

    # ── Progress billing (services/billing.py) ──
    def _plan_response(self, quotation):
        """The schedule plus its progress payments: full details for the office, the safe fields for others."""
        from services.billing import billing_plan
        from services.models import SalesPayment

        plan = billing_plan(quotation)
        payments = SalesPayment.objects.filter(quotation=quotation, kind='progress').select_related('recorded_by').order_by('-paid_on', '-id')
        rows = SalesPaymentSerializer(payments, many=True).data
        if not is_admin_workspace_role(self.request.user.role):
            rows = [{key: row.get(key) for key in self.serializer_class.PUBLIC_PAYMENT_FIELDS} for row in rows]
        plan['payments'] = rows
        return plan

    @action(detail=True, methods=['get', 'put'], url_path='billing-plan')
    @transaction.atomic
    def billing_plan(self, request, pk=None):
        """The payment schedule: read it (office, the client, the job's technicians) or set it (office)."""
        from services.billing import billing_plan, plan_edit_refusal, validate_plan_rows
        from services.models import BillingMilestone
        from users.signals import log_activity

        if request.method == 'GET':
            return Response(self._plan_response(self.get_object()))
        quotation = get_object_or_404(self.get_queryset().select_for_update(of=('self',)), pk=pk)
        refusal = plan_edit_refusal(quotation)
        if refusal:
            return Response({'detail': refusal}, status=status.HTTP_409_CONFLICT)
        rows, error = validate_plan_rows(request.data.get('milestones'))
        if error:
            return Response({'milestones': [error]}, status=status.HTTP_400_BAD_REQUEST)
        quotation.billing_milestones.all().delete()
        BillingMilestone.objects.bulk_create([BillingMilestone(quotation=quotation, **row) for row in rows])
        log_activity(
            actor=request.user, category='documents', action='update', target=quotation,
            message='Payment schedule set: ' + ', '.join(f"{row['label']} {row['percent']}%" for row in rows) + '.',
        )
        return Response(self._plan_response(quotation))

    @action(detail=True, methods=['post'], url_path='progress-payments')
    @transaction.atomic
    def progress_payments(self, request, pk=None):
        """Record a payment toward the schedule before the sales record is confirmed."""
        from services.billing import billing_plan, progress_payment_refusal

        quotation = get_object_or_404(
            self.get_queryset().select_for_update(of=('self',)).select_related('ticket__request'), pk=pk,
        )
        serializer = SalesPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        refusal = progress_payment_refusal(quotation, serializer.validated_data['amount'])
        if refusal:
            return Response({'detail': refusal}, status=status.HTTP_409_CONFLICT)
        active_sale = quotation.sales_records.filter(status='draft').first()
        payment = serializer.save(quotation=quotation, sales_record=active_sale, recorded_by=request.user, kind='progress')
        plan = billing_plan(quotation)
        create_notification(
            quotation.client,
            (
                f"A payment of PHP {payment.amount:,.2f} was recorded for quotation "
                f"{quotation.quotation_number}. Remaining balance: PHP {Decimal(plan['balance']):,.2f}."
            ),
            'success',
            title='Payment recorded',
            ticket=quotation.ticket,
        )
        return Response(self._plan_response(quotation), status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='billing-overdue')
    def billing_overdue(self, request):
        """Jobs with an overdue payment stage, most overdue money first (office)."""
        from services.billing import billing_plan

        rows = []
        quotations = (
            self.get_queryset()
            .filter(status='Accepted', billing_milestones__isnull=False)
            .exclude(ticket__status='Cancelled')
            .distinct()
        )
        for quotation in quotations:
            plan = billing_plan(quotation)
            if Decimal(plan['overdue_amount']) <= 0:
                continue
            overdue = [row for row in plan['milestones'] if row['status'] == 'overdue']
            client = quotation.client
            rows.append({
                'quotation_id': quotation.id,
                'quotation_number': quotation.quotation_number,
                'ticket_id': quotation.ticket_id,
                'client_name': (client.get_full_name() or client.username) if client else '',
                'service': quotation.ticket.request.service_type.name if quotation.ticket.request.service_type else '',
                'overdue_amount': plan['overdue_amount'],
                'balance': plan['balance'],
                'oldest_due_on': min(row['due_on'] for row in overdue),
                'stages': [row['label'] for row in overdue],
            })
        rows.sort(key=lambda row: (-Decimal(row['overdue_amount']), row['oldest_due_on']))
        return Response(rows)

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if user.role == 'client':
            queryset = queryset.filter(client=user)
        elif user.role == 'technician':
            queryset = queryset.filter(ticket__in=get_visible_service_tickets_queryset(user))
        elif not is_admin_workspace_role(user.role):
            queryset = queryset.none()
        ticket_id = self.request.query_params.get('ticket_id')
        if ticket_id:
            queryset = queryset.filter(ticket_id=ticket_id)
        return queryset

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        ticket_id = request.data.get('ticket')
        try:
            ticket_id = int(ticket_id)
        except (TypeError, ValueError):
            return Response({'ticket': ['A valid ticket is required.']}, status=status.HTTP_400_BAD_REQUEST)

        try:
            ServiceTicket.objects.select_for_update().get(pk=ticket_id)
        except ServiceTicket.DoesNotExist:
            return Response({'ticket': ['Service ticket not found.']}, status=status.HTTP_404_NOT_FOUND)
        existing = self.get_queryset().filter(ticket_id=ticket_id).first()
        serializer = self.get_serializer(existing, data=request.data, partial=bool(existing))
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(
            serializer.data,
            status=status.HTTP_200_OK if existing else status.HTTP_201_CREATED,
        )

    def perform_create(self, serializer):
        previous_status = serializer.instance.status if serializer.instance else None
        quotation = serializer.save()
        self._notify_client_if_sent(quotation, previous_status)

    def perform_update(self, serializer):
        previous_status = serializer.instance.status
        quotation = serializer.save()
        self._notify_client_if_sent(quotation, previous_status)

    def destroy(self, request, *args, **kwargs):
        quotation = self.get_object()
        # A quotation the client has received (sent, accepted or declined) stays on record.
        if quotation.status != 'Draft':
            return Response(
                {'detail': 'Only a draft quotation can be deleted. A quotation the client has received stays on record.'},
                status=status.HTTP_409_CONFLICT,
            )
        if quotation.deposit_payments.exists():
            return Response(
                {'detail': 'This quotation has deposit payment history and cannot be deleted.'},
                status=status.HTTP_409_CONFLICT,
            )
        return super().destroy(request, *args, **kwargs)

    @staticmethod
    def _notify_client_if_sent(quotation, previous_status):
        if quotation.status == 'Sent' and previous_status != 'Sent':
            create_notification(
                quotation.client,
                f"Quotation {quotation.quotation_number} for ticket #{quotation.ticket_id} is ready. "
                "Please review it and accept or decline in your request details.",
                'info',
                title=f'Quotation {quotation.quotation_number} ready',
                ticket=quotation.ticket,
            )

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def respond(self, request, pk=None):
        """The client accepts or declines a quotation that was sent to them."""
        if request.user.role != 'client':
            return Response({'error': 'Only the client can respond to a quotation.'}, status=status.HTTP_403_FORBIDDEN)
        quotation = get_object_or_404(
            self.get_queryset().select_for_update(of=('self',)),
            pk=pk,
        )
        if quotation.status != 'Sent':
            return Response(
                {'error': 'Only a quotation that has been sent to you can be accepted or declined.'},
                status=status.HTTP_409_CONFLICT,
            )
        if quotation.ticket.status == 'Cancelled':
            return Response(
                {'error': 'This job was cancelled, so its quotation can no longer be accepted or declined.'},
                status=status.HTTP_409_CONFLICT,
            )
        decision = str(request.data.get('decision') or '').strip().lower()
        if decision not in {'accept', 'decline'}:
            return Response({'decision': ['Choose accept or decline.']}, status=status.HTTP_400_BAD_REQUEST)
        note = str(request.data.get('note') or '').strip()
        if decision == 'decline' and not note:
            return Response({'note': ['Please tell us why you are declining.']}, status=status.HTTP_400_BAD_REQUEST)
        if decision == 'accept':
            # The price is only promised for the validity period; after it the office must send an
            # updated quotation (declining stays possible so the office hears why).
            if quotation_is_expired(quotation):
                valid_until = quotation_valid_until(quotation)
                return Response(
                    {'error': f"This quotation expired on {valid_until:%B} {valid_until.day}, {valid_until.year}. "
                              'Ask our office for an updated quotation.'},
                    status=status.HTTP_409_CONFLICT,
                )
            total = decimal_from_money(quotation.total_amount)
            if total is None or total <= 0:
                return Response(
                    {'error': 'This quotation has no valid total. Ask the office to correct and resend it.'},
                    status=status.HTTP_409_CONFLICT,
                )
        quotation.status = 'Accepted' if decision == 'accept' else 'Rejected'
        quotation.client_responded_at = timezone.now()
        quotation.client_response_note = note
        quotation.save(update_fields=['status', 'client_responded_at', 'client_response_note', 'updated_at'])
        client_name = _display_name(request.user) or request.user.username
        # Tell the office the answer and the next step (record the deposit, approve, or revise).
        from services.office_next_steps import notify_quotation_answered

        notify_quotation_answered(quotation, accepted=decision == 'accept', client_name=client_name, note=note)
        return Response(self.get_serializer(quotation).data)

    @action(detail=True, methods=['post'], url_path='deposit-payments')
    @transaction.atomic
    def payments(self, request, pk=None):
        """Record money received toward the required pre-service deposit."""
        quotation = get_object_or_404(
            self.get_queryset().select_for_update(of=('self',)).select_related('ticket__request'), pk=pk,
        )
        if quotation.status != 'Accepted':
            return Response(
                {'detail': 'Deposit payments can only be recorded after the quotation is accepted.'},
                status=status.HTTP_409_CONFLICT,
            )
        if quotation.ticket.status == 'Cancelled':
            return Response(
                {'detail': 'This job was cancelled, so no new deposit can be recorded. Voiding an earlier payment is still possible.'},
                status=status.HTTP_409_CONFLICT,
            )
        summary = quotation_deposit_summary(quotation)
        if summary['required_deposit_amount'] <= 0:
            return Response(
                {'detail': 'This quotation does not require a deposit.'},
                status=status.HTTP_409_CONFLICT,
            )
        serializer = SalesPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data['amount'] > summary['deposit_remaining_amount']:
            return Response(
                {
                    'amount': [
                        f"This is more than the remaining required deposit of PHP "
                        f"{summary['deposit_remaining_amount']:,.2f}."
                    ]
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        active_sale = quotation.sales_records.filter(status__in=['draft', 'confirmed']).first()
        payment = serializer.save(
            quotation=quotation,
            sales_record=active_sale,
            recorded_by=request.user,
            kind='deposit',
        )
        quotation._prefetched_objects_cache.pop('deposit_payments', None)
        updated = quotation_deposit_summary(quotation)
        if summary['deposit_status'] != 'paid' and updated['deposit_status'] == 'paid':
            from services.office_next_steps import notify_deposit_settled

            notify_deposit_settled(quotation)
        create_notification(
            quotation.client,
            (
                f"A deposit payment of PHP {payment.amount:,.2f} was recorded for "
                f"quotation {quotation.quotation_number}. Remaining required deposit: "
                f"PHP {updated['deposit_remaining_amount']:,.2f}."
            ),
            'success',
            title='Deposit payment recorded',
            ticket=quotation.ticket,
        )
        return Response(self.get_serializer(quotation).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='void-deposit-payment')
    @transaction.atomic
    def void_payment(self, request, pk=None):
        quotation = get_object_or_404(
            self.get_queryset().select_for_update(of=('self',)),
            pk=pk,
        )
        payment = get_object_or_404(
            SalesPayment.objects.select_for_update(),
            pk=request.data.get('payment_id'),
            quotation=quotation,
        )
        if payment.is_voided:
            return Response({'detail': 'This payment is already voided.'}, status=status.HTTP_409_CONFLICT)
        reason = str(request.data.get('reason') or '').strip()
        if not reason:
            return Response({'reason': ['A reason is required to void a payment.']}, status=status.HTTP_400_BAD_REQUEST)
        payment.is_voided = True
        payment.voided_at = timezone.now()
        payment.voided_by = request.user
        payment.void_reason = reason
        payment.save(update_fields=['is_voided', 'voided_at', 'voided_by', 'void_reason'])
        quotation._prefetched_objects_cache.pop('deposit_payments', None)
        return Response(self.get_serializer(quotation).data)

    @action(detail=True, methods=['post'], url_path='settle-deposit')
    @transaction.atomic
    def settle_deposit(self, request, pk=None):
        """After a job is cancelled, record whether the received deposit was refunded or kept."""
        from services.deposits import DEPOSIT_OUTCOME_KIND, DEPOSIT_OUTCOMES, deposit_outcome, received_deposit_amount
        from users.signals import log_activity

        quotation = get_object_or_404(
            self.get_queryset().select_for_update(of=('self',)).select_related('ticket'), pk=pk,
        )
        if quotation.ticket.status != 'Cancelled':
            return Response(
                {'detail': 'Only the deposit of a cancelled job is settled here. While the job is open, void a payment instead.'},
                status=status.HTTP_409_CONFLICT,
            )
        if deposit_outcome(quotation) is not None:
            return Response({'detail': 'What happened to this deposit is already recorded.'}, status=status.HTTP_409_CONFLICT)
        quotation._prefetched_objects_cache.pop('deposit_payments', None)
        amount = received_deposit_amount(quotation)
        if amount <= 0:
            return Response({'detail': 'No deposit was received for this job.'}, status=status.HTTP_409_CONFLICT)
        outcome = str(request.data.get('outcome') or '').strip().lower()
        if outcome not in DEPOSIT_OUTCOMES:
            return Response({'outcome': ['Choose Refunded or Kept.']}, status=status.HTTP_400_BAD_REQUEST)
        note = str(request.data.get('note') or '').strip()
        if len(note) < 3:
            return Response(
                {'note': ['Add a short note, for example how the money was returned or why it was kept.']},
                status=status.HTTP_400_BAD_REQUEST,
            )

        now = timezone.now()
        for payment in SalesPayment.objects.select_for_update().filter(quotation=quotation, is_voided=False):
            if outcome == 'refunded':
                payment.is_voided = True
                payment.voided_at = now
                payment.voided_by = request.user
                payment.void_reason = f'Refunded after the job was cancelled: {note}'
                payment.save(update_fields=['is_voided', 'voided_at', 'voided_by', 'void_reason'])
            else:
                kept_line = f'Kept after the job was cancelled: {note}'
                payment.notes = f'{payment.notes}\n{kept_line}' if payment.notes else kept_line
                payment.save(update_fields=['notes'])

        log_activity(
            actor=request.user,
            category='tickets',
            action='update',
            target=quotation,
            message=f'Deposit of PHP {amount:,.2f} for {quotation.quotation_number} {outcome} after the job was cancelled',
            metadata={
                'kind': DEPOSIT_OUTCOME_KIND,
                'outcome': outcome,
                'amount': f'{amount:.2f}',
                'note': note,
                'ticket_id': quotation.ticket_id,
            },
        )
        create_notification(
            quotation.client,
            (
                f'Your deposit of PHP {amount:,.2f} for quotation {quotation.quotation_number} was refunded. {note}'
                if outcome == 'refunded' else
                f'Your deposit of PHP {amount:,.2f} for quotation {quotation.quotation_number} was kept after the job was cancelled. {note}'
            ),
            'info',
            title='Deposit refunded' if outcome == 'refunded' else 'Deposit kept after cancellation',
            ticket=quotation.ticket,
        )
        quotation._prefetched_objects_cache.pop('deposit_payments', None)
        return Response(self.get_serializer(quotation).data)



class SolarProjectProfileViewSet(viewsets.ModelViewSet):
    from services.models.documents import SolarProjectProfile
    queryset = SolarProjectProfile.objects.all()
    from services.serializers import SolarProjectProfileSerializer
    serializer_class = SolarProjectProfileSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy', 'promote_estimate']:
            return [CanManageDocuments()]
        return [CanAccessDocuments()]

    def get_queryset(self):
        queryset = self.queryset
        user = self.request.user
        if user.role == 'client':
            queryset = queryset.filter(original_ticket__request__client=user)
        elif user.role == 'technician':
            queryset = queryset.filter(original_ticket__in=get_visible_service_tickets_queryset(user))
        elif not is_admin_workspace_role(user.role):
            queryset = queryset.none()

        location_id = self.request.query_params.get('location')
        if location_id:
            queryset = queryset.filter(location_id=location_id)
        return queryset

    @action(detail=False, methods=['post'], url_path='promote-estimate')
    def promote_estimate(self, request):
        from services.models import ServiceTicket, SolarEstimate
        from services.models.documents import SolarProjectProfile
        from services.views.solar_estimates import build_solar_profile_defaults

        ticket_id = request.data.get('ticket_id') or request.data.get('ticket')
        estimate_id = request.data.get('estimate_id') or request.data.get('estimate')

        ticket = None
        estimate = None
        location = None

        if ticket_id:
            try:
                ticket = ServiceTicket.objects.select_related('request__location').get(pk=ticket_id)
                location = getattr(ticket.request, 'location', None)
            except ServiceTicket.DoesNotExist:
                return Response({'detail': 'Service ticket not found.'}, status=status.HTTP_404_NOT_FOUND)

        if estimate_id:
            try:
                estimate = SolarEstimate.objects.select_related('service_request__location').get(pk=estimate_id)
                if not location and getattr(estimate, 'service_request', None):
                    location = getattr(estimate.service_request, 'location', None)
            except SolarEstimate.DoesNotExist:
                return Response({'detail': 'Solar estimate not found.'}, status=status.HTTP_404_NOT_FOUND)

        if not estimate and ticket:
            estimate = SolarEstimate.objects.filter(service_request=ticket.request).first()

        if not location:
            return Response({'detail': 'A service location is required to promote into SolarProjectProfile.'}, status=status.HTTP_400_BAD_REQUEST)

        if ticket is None:
            ticket = location.request.serviceticket_set.order_by('-created_at', '-id').first()

        profile, created = SolarProjectProfile.objects.update_or_create(
            location=location,
            defaults=build_solar_profile_defaults(estimate=estimate, ticket=ticket),
        )
        return Response(self.get_serializer(profile).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

class FieldServiceReportViewSet(TechniciansLeaveCancelledJobsMixin, KeepFinishedDocumentsMixin, viewsets.ModelViewSet):
    def document_is_finished(self, instance):
        # A field service report has no status; the client's acknowledgement makes it final.
        return bool(instance.client_acknowledged)

    from services.models.documents import FieldServiceReport
    queryset = FieldServiceReport.objects.all()
    from services.serializers import FieldServiceReportSerializer
    serializer_class = FieldServiceReportSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_permissions(self):
        if self.request.user.role == 'technician' and self.action in ['list', 'retrieve', 'create', 'update', 'partial_update']:
            return [CanViewTechnicianChecklist()]
        if self.action in ['create', 'update', 'partial_update']:
            return [CanManageDocuments()]
        if self.action == 'destroy':
            return [CanManageDocuments()]
        return [CanAccessDocuments()]

    def get_queryset(self):
        queryset = self.queryset.order_by('created_at', 'id')
        user = self.request.user
        if user.role == 'client':
            queryset = queryset.filter(ticket__request__client=user)
        elif user.role == 'technician':
            queryset = queryset.filter(ticket__in=get_visible_service_tickets_queryset(user))
        elif not is_admin_workspace_role(user.role):
            queryset = queryset.none()

        ticket_id = self.request.query_params.get('ticket')
        if ticket_id:
            queryset = queryset.filter(ticket_id=ticket_id)
        return queryset

    def perform_create(self, serializer):
        ticket = serializer.validated_data['ticket']
        if self.request.user.role == 'technician' and not ticket_has_technician_access(ticket, self.request.user):
            raise PermissionDenied('You can only create reports for tickets assigned to you.')
        serializer.save()
