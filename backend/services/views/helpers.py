from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.decorators import api_view
from rest_framework.exceptions import MethodNotAllowed, PermissionDenied, ValidationError
from django.core.files.storage import default_storage
from django.utils import timezone
from services.business_time import business_today
from django.utils.dateparse import parse_date, parse_time
from django.utils.text import slugify
from django.db import transaction
from django.db.models import Q, Count, Sum, Avg, F
from django.core.mail import send_mail
from django.conf import settings
from datetime import datetime, time, timedelta
import json
import math
import logging
from pathlib import Path
from functools import wraps
from urllib.parse import urlsplit
import uuid
from threading import Thread
from typing import Optional, Dict, Any, List
from services.sla import get_ticket_dispatch_state

logger = logging.getLogger(__name__)

# Explicit __all__ so that `from helpers import *` includes underscore-prefixed
# helper functions that sub-modules depend on.
__all__ = ['record_arrival_validation_log', 'compute_arrival_validation_result', 'get_location_validation_settings', 
    # Private helpers used across sub-modules
    '_calculate_route_async',
    '_display_name',
    '_get_request_address',
    '_resolve_assignment_admin',
    '_notify_admin_superadmin',
    '_notify_ticket_assignment_recipients',
    '_notify_ticket_completion_recipients',
    '_default_ticket_admin_for_actor',
    # Constants
    'ACTIVE_TICKET_STATUSES',
    'BUSY_TECHNICIAN_TICKET_STATUSES',
    'TICKET_REQUEST_STATUS_MAP',
    'ALLOWED_TICKET_TRANSITIONS',
    'ASSIGNABLE_TICKET_STATUSES',
    'CLIENT_RESCHEDULABLE_TICKET_STATUSES',
    'CONTACTABLE_TICKET_STATUSES',
    'PARTS_REQUEST_TICKET_STATUSES',
    'TIME_SLOT_TO_TIME',
    'DAILY_TECHNICIAN_CAPACITY_MINUTES',
    'SKILL_LEVEL_WEIGHTS',
    # Public helpers
    'send_notification_email',
    'create_notification',
    'sync_ticket_maintenance_schedule',
    'user_can_manage_service_requests',
    'parse_technician_id_list',
    'get_technician_ticket_queryset',
    'ticket_has_technician_access',
    'serialize_ticket_crew_members',
    'get_assigned_admin_visible_ticket_queryset',
    'get_assigned_admin_tracking_ticket_queryset',
    'get_ticket_team_member_ids',
    'get_ticket_team_members',
    'sync_ticket_team_availability',
    'sync_ticket_crew_assignments',
    'build_ticket_daily_duration_allocations',
    'get_technician_scheduled_minutes_by_date',
    'get_technician_daily_scheduled_minutes',
    'get_technician_daily_capacity',
    'validate_technician_daily_capacity',
    'validate_technician_schedule_overlap',
    'get_general_service_type',
    'get_technician_service_skill',
    'get_eligible_technician_ids_for_service',
    'calculate_distance',
    'normalize_time_slot',
    'get_default_time_for_slot',
    'apply_schedule_fields',
    'build_initial_ticket_payload',
    'normalize_proof_media_payload',
    'save_uploaded_proof_media',
    'validate_proof_upload_batch',
    'cleanup_failed_proof_uploads',
    'collect_completion_proof',
    'cleanup_failed_completion_uploads',
    'parse_inventory_usage',
    'score_technician_fit',
    'get_visible_service_requests_queryset',
    'get_visible_service_tickets_queryset',
    'sync_technician_availability',
    'get_expected_technician_availability',
    'normalize_ticket_status',
    'clear_reschedule_request',
    'sync_request_status_from_ticket',
    'validate_ticket_transition',
    'ticket_requires_inspection_visit',
    'ensure_ticket_checklist_completed',
    'ensure_ticket_completion_proof',
    'apply_ticket_status_change',
    'TECHNICIAN_HOLDABLE_TICKET_STATUSES',
    'hold_ticket_for_technician',
    'INSPECTION_EVIDENCE_PHASE',
    'preserve_inspection_evidence',
    'keep_inspection_proof_media',
    # Re-exported imports (models, serializers, permissions, etc.)
    'viewsets', 'permissions', 'status', 'action', 'Response', 'api_view',
    'MethodNotAllowed', 'PermissionDenied',
    'default_storage', 'timezone', 'parse_date', 'parse_time', 'slugify',
    'transaction', 'Q', 'Count', 'Sum', 'Avg', 'F',
    'send_mail', 'settings', 'time', 'math', 'logging', 'Path', 'uuid', 'Thread',
    'logger',
    # Models
    'ServiceType', 'SLARule', 'ServiceRequest', 'ServiceLocation', 'ServiceTicket',
    'TechnicianSkill', 'ServiceStatusHistory', 'InspectionChecklist',
    'TechnicianLocationHistory', 'ServiceAnalytics', 'TechnicianPerformance',
    'DemandForecast', 'ServiceTrend', 'TicketCrewAssignment',
    # Maintenance
    'sync_completion_follow_up_case', 'sync_completion_warranty_case',
    # Search
    'build_ticket_search_query',
    'sync_maintenance_schedule', 'sync_ticket_warranty',
    # Serializers
    'ServiceTypeSerializer', 'SLARuleSerializer', 'ServiceRequestSerializer', 'ServiceLocationSerializer',
    'ServiceTicketSerializer', 'TechnicianSkillSerializer',
    'ServiceStatusHistorySerializer', 'InspectionChecklistSerializer',
    'TechnicianLocationHistorySerializer', 'AutoAssignSerializer',
    'ServiceAnalyticsSerializer', 'TechnicianPerformanceSerializer',
    'DemandForecastSerializer', 'ServiceTrendSerializer',
    # User models & utils
    'User', 'SelfUserUpdateSerializer',
    'IsAdmin', 'IsSupervisor', 'IsTechnician', 'IsClient',
    'IsAdminOrSupervisor', 'IsAdminOrSupervisorOrTechnician',
    'CanViewService', 'CanManageInventory', 'CanManageServiceRequests',
    'CanAccessServiceRequests', 'CanAccessServiceTickets', 'CanManageServiceTickets',
    'CanAccessDocuments', 'CanViewDocuments', 'CanManageDocuments',
    'CanAccessAnalytics', 'CanViewAnalytics', 'CanViewReports', 'CanExportReports',
    'CanViewSupervisorTracking', 'CanViewSupervisorDispatch', 'CanViewSupervisorTickets',
    'CanViewTechnicianChecklist', 'CanViewTechnicianDashboard',
    'CanViewTechnicianHistory', 'CanViewTechnicianJobDetails',
    'CanViewTechnicianJobs', 'CanViewTechnicianProfile', 'CanViewTechnicianSchedule',
    # RBAC
    'AFTER_SALES_VIEW_CAPABILITIES', 'SUPERVISOR_TICKETS_VIEW',
    'SERVICE_REQUEST_REVIEW_CAPABILITIES',
    'SUPERVISOR_TICKET_CAPABILITIES',
    'is_admin_workspace_role', 'user_has_capability', 'user_has_any_capability',
    # Inventory
    'issue_ticket_inventory_usage', 'issue_ticket_reservations', 'release_ticket_reservations',
    'serialize_ticket_inventory', 'sync_ticket_reservations',
    # Notifications
    'send_team_notification', 'send_user_notification',
]


def _calculate_route_async(ticket_id, start_coords, end_coords):
    """Calculate route in background without blocking response."""
    from django.conf import settings
    if getattr(settings, 'IS_TEST', False):
        return
    try:
        from services.ors_utils import get_route, is_road_route
        route = get_route(start_coords, end_coords)

        # Never save the straight-line stand-in as the ticket's road route.
        if is_road_route(route):
            # Re-fetch ticket to avoid stale objects
            ticket = ServiceTicket.objects.get(id=ticket_id)
            geom = route['features'][0].get('geometry')
            props = route['features'][0].get('properties', {}).get('segments', [{}])[0]
            ticket.route_geometry = geom
            ticket.route_distance = props.get('distance')
            ticket.route_duration = props.get('duration')
            ticket.save(update_fields=['route_geometry', 'route_distance', 'route_duration'])
            logger.info(f"Route for ticket {ticket_id}: {ticket.route_distance}m, {ticket.route_duration}s")
    except Exception as e:
        logger.warning(f"Async route calculation failed for ticket {ticket_id}: {e}")

from services.models import (
    ServiceType, SLARule, ServiceRequest, ServiceLocation, ServiceTicket,
    TechnicianSkill, ServiceStatusHistory, InspectionChecklist,
    TechnicianLocationHistory, ServiceAnalytics, TechnicianPerformance,
    DemandForecast, ServiceTrend, TicketCrewAssignment
)
from services.maintenance import (
    sync_completion_follow_up_case,
    sync_completion_warranty_case,
    sync_maintenance_schedule,
    sync_ticket_warranty,
)
from services.serializers import (
    ServiceTypeSerializer, SLARuleSerializer, ServiceRequestSerializer, ServiceLocationSerializer,
    ServiceTicketSerializer, TechnicianSkillSerializer,
    ServiceStatusHistorySerializer, InspectionChecklistSerializer,
    TechnicianLocationHistorySerializer, AutoAssignSerializer,
    ServiceAnalyticsSerializer, TechnicianPerformanceSerializer,
    DemandForecastSerializer, ServiceTrendSerializer
)
from users.models import User, Management, Technician, Client
from users.serializers import SelfUserUpdateSerializer
from users.permissions import (
    IsAdmin, IsSupervisor, IsTechnician, IsClient,
    IsAdminOrSupervisor, IsAdminOrSupervisorOrTechnician,
    CanViewService, CanManageInventory,
    CanManageServiceRequests, CanAccessServiceRequests, CanAccessServiceTickets,
    CanManageServiceTickets,
    CanAccessDocuments, CanViewDocuments, CanManageDocuments,
    CanAccessAnalytics, CanViewAnalytics, CanViewReports, CanExportReports,
    CanViewSupervisorTracking,
    CanViewSupervisorDispatch, CanViewSupervisorTickets,
    CanViewTechnicianChecklist, CanViewTechnicianDashboard,
    CanViewTechnicianHistory, CanViewTechnicianJobDetails,
    CanViewTechnicianJobs, CanViewTechnicianProfile,
    CanViewTechnicianSchedule,
)
from users.rbac import (
    AFTER_SALES_VIEW_CAPABILITIES,
    SUPERVISOR_TICKETS_VIEW,
    SUPERVISOR_TICKET_CAPABILITIES,
    SERVICE_REQUEST_REVIEW_CAPABILITIES,
    is_admin_workspace_role,
    user_has_capability,
    user_has_any_capability,
)
from inventory.automation import (
    issue_ticket_inventory_usage,
    issue_ticket_reservations,
    release_ticket_reservations,
    serialize_ticket_inventory,
    sync_ticket_reservations,
)
from services.ticket_status import (
    ACTIVE_TICKET_STATUSES,
    COMPLETED_TICKET_STATUSES,
    FIELD_WORK_TICKET_STATUSES,
    SCHEDULED_LOAD_TICKET_STATUSES,
)
from notifications.notification_utils import send_team_notification, send_user_notification

BUSY_TECHNICIAN_TICKET_STATUSES = FIELD_WORK_TICKET_STATUSES

TICKET_REQUEST_STATUS_MAP = {
    'Not Started': 'Approved',
    'For Inspection': 'Approved',
    'Inspection Completed': 'In Progress',
    'Ready for Service': 'Approved',
    'Awaiting Materials': 'In Progress',
    'Navigating': 'In Progress',
    'Arrived on Site': 'In Progress',
    'In Progress': 'In Progress',
    'On Hold': 'In Progress',
    'Completed': 'Completed',
    'Cancelled': 'Cancelled',
}
ALLOWED_TICKET_TRANSITIONS = {
    'Not Started': {'For Inspection', 'Ready for Service', 'Navigating', 'Cancelled'},
    'For Inspection': {'Navigating', 'Inspection Completed', 'Cancelled'},
    'Inspection Completed': {'Ready for Service', 'Awaiting Materials', 'Navigating', 'Completed', 'Cancelled'},
    'Ready for Service': {'Navigating', 'For Inspection', 'Cancelled'},
    'Awaiting Materials': {'Ready for Service', 'Navigating', 'Cancelled'},
    'Navigating': {'Arrived on Site', 'On Hold', 'Cancelled'},
    'Arrived on Site': {'In Progress', 'On Hold', 'Cancelled'},
    'In Progress': {'Inspection Completed', 'Awaiting Materials', 'On Hold', 'Completed', 'Cancelled'},
    'On Hold': {'Ready for Service', 'In Progress', 'Cancelled'},
    'Completed': {'Turned Over / Accepted'},
    'Turned Over / Accepted': set(),
    'Cancelled': set(),
}
FIELD_WORK_STATUSES = {'Navigating', 'Arrived on Site', 'In Progress'}
POST_INSPECTION_WORK_STATUSES = {'Ready for Service', 'Navigating', 'Arrived on Site', 'In Progress', 'Completed'}
PRE_SERVICE_STATUSES = {'Not Started', 'Ready for Service'}
ASSIGNABLE_TICKET_STATUSES = {'Not Started', 'For Inspection', 'Ready for Service', 'Awaiting Materials', 'Navigating', 'On Hold'}
CLIENT_RESCHEDULABLE_TICKET_STATUSES = {'Not Started', 'For Inspection', 'Ready for Service'}
CONTACTABLE_TICKET_STATUSES = {
    'Not Started',
    'For Inspection',
    'Inspection Completed',
    'Ready for Service',
    'Awaiting Materials',
    'Navigating',
    'Arrived on Site',
    'In Progress',
    'On Hold',
}
PARTS_REQUEST_TICKET_STATUSES = {'Not Started', 'For Inspection', 'Inspection Completed', 'Ready for Service', 'Awaiting Materials', 'Navigating', 'Arrived on Site', 'In Progress', 'On Hold'}
TIME_SLOT_TO_TIME = {
    'morning': time(hour=9, minute=0),
    'midday': time(hour=12, minute=0),
    'afternoon': time(hour=15, minute=0),
    'evening': time(hour=18, minute=0),
}
DAILY_TECHNICIAN_CAPACITY_MINUTES = 8 * 60
DEFAULT_OVERTIME_CAPACITY_MINUTES = 10 * 60
SKILL_LEVEL_WEIGHTS = {
    'expert': 1.0,
    'intermediate': 0.75,
    'beginner': 0.5,
}
GENERAL_SERVICE_NAME = 'General Services'


def send_notification_email(user, subject, message):
    """Helper function to send email notifications (only while Email Alerts are on)."""
    from notifications.notification_utils import email_notifications_enabled, with_support_line

    if not email_notifications_enabled():
        return

    if not user.email:
        return

    recipient_email = user.email
    user_id = user.id
    if getattr(user, 'role', None) == 'client':
        message = with_support_line(message)

    def deliver():
        try:
            send_mail(
                subject,
                message,
                settings.DEFAULT_FROM_EMAIL,
                [recipient_email],
                fail_silently=False,
            )
        except Exception as e:
            logger.warning(f"Email notification failed for user {user_id} ({recipient_email}): {e}")

    # Never send mail for a change that may still roll back, and do not hold
    # row locks while waiting on the email provider.
    transaction.on_commit(deliver, robust=True)


def create_notification(user, message, notification_type='info', *, title='', ticket=None, service_request=None):
    """Helper to create in-app notifications.

    A title, ticket and request are optional; when given, the notification opens its record and its
    sidebar badge is routed by the system-written title instead of the free-text message.
    """
    from notifications.notification_utils import in_app_notifications_enabled
    from notifications.models import Notification

    if not in_app_notifications_enabled():
        return None

    return Notification.objects.create(
        user=user,
        message=message,
        type=notification_type,
        title=title or '',
        ticket=ticket,
        request=service_request or (ticket.request if ticket is not None else None),
    )


def _notify_admin_superadmin(*, message, notification_type='info', include_user=None, exclude_user=None, title='', ticket=None):
    recipients = User.objects.filter(role__in=['admin', 'superadmin'], is_active=True)
    if include_user is not None:
        recipients = recipients | User.objects.filter(pk=include_user.pk)
    if exclude_user is not None:
        recipients = recipients.exclude(pk=exclude_user.pk)

    for recipient in recipients.distinct():
        create_notification(recipient, message, notification_type, title=title, ticket=ticket)


def _notify_ticket_completion_recipients(*, ticket, technician):
    technician_name = _display_name(technician) if technician else 'Technician'
    service_name = (
        ticket.request.service_type.name
        if ticket.request and ticket.request.service_type
        else 'service'
    )
    client_name = _display_name(ticket.request.client) if ticket.request else 'the client'
    message = (
        f"{technician_name} completed ticket #{ticket.id} "
        f"for {service_name} requested by {client_name}."
    )

    _notify_admin_superadmin(
        message=message,
        notification_type='success',
        include_user=ticket.assigned_admin if ticket.assigned_admin_id else None,
    )


def sync_ticket_maintenance_schedule(ticket):
    """Refresh post-service lifecycle data without blocking ticket flow."""
    try:
        sync_ticket_warranty(ticket)
        if ticket.status in COMPLETED_TICKET_STATUSES:
            sync_maintenance_schedule(ticket)
            sync_completion_follow_up_case(ticket)
            try:
                inspection = ticket.inspection
            except InspectionChecklist.DoesNotExist:
                inspection = None
            if not (
                inspection and
                inspection.follow_up_required and
                inspection.follow_up_case_type == 'warranty'
            ):
                sync_completion_warranty_case(ticket)
    except Exception as exc:
        logger.warning(
            "Post-service lifecycle sync failed for ticket %s: %s",
            getattr(ticket, 'id', 'unknown'),
            exc,
        )


def _display_name(user):
    if not user:
        return None
    full_name = user.get_full_name().strip()
    return full_name or user.username


def _get_request_address(service_request):
    try:
        return service_request.location.address
    except ServiceLocation.DoesNotExist:
        return None


def _resolve_assignment_admin(ticket, acting_user):
    if ticket.assigned_admin_id:
        return ticket.assigned_admin
    if acting_user and is_admin_workspace_role(getattr(acting_user, 'role', None)):
        return acting_user
    return None


def user_can_manage_service_requests(user):
    return bool(
        user and
        getattr(user, 'is_authenticated', False) and
        (
            is_admin_workspace_role(user.role) and
            user_has_any_capability(user, SERVICE_REQUEST_REVIEW_CAPABILITIES)
        )
    )


def parse_technician_id_list(raw_value):
    if raw_value in [None, '']:
        return []

    if isinstance(raw_value, (list, tuple, set)):
        raw_values = list(raw_value)
    else:
        raw_values = [raw_value]

    resolved_ids = []
    for raw_item in raw_values:
        if raw_item in [None, '']:
            continue

        parts = raw_item.split(',') if isinstance(raw_item, str) else [raw_item]
        for part in parts:
            if part in [None, '']:
                continue

            try:
                technician_id = int(str(part).strip())
            except (TypeError, ValueError) as exc:
                raise ValueError('crew_ids must contain valid technician ids.') from exc

            if technician_id not in resolved_ids:
                resolved_ids.append(technician_id)

    return resolved_ids


def get_technician_ticket_queryset(technician, base_queryset=None):
    if base_queryset is None:
        base_queryset = ServiceTicket.objects.all()

    return base_queryset.filter(
        Q(technician=technician) | Q(crew_assignments__technician=technician)
    ).distinct()


def ticket_has_technician_access(ticket, technician):
    if not technician or getattr(technician, 'role', None) != 'technician':
        return False
    if ticket.technician_id == technician.id:
        return True
    return ticket.crew_assignments.filter(technician_id=technician.id).exists()


def serialize_ticket_crew_members(ticket, *, use_prefetch=False):
    cached = getattr(ticket, '_prefetched_objects_cache', {}).get('crew_assignments') if use_prefetch else None
    assignments = (
        sorted(cached, key=lambda assignment: (assignment.created_at, assignment.id))
        if cached is not None
        else ticket.crew_assignments.select_related('technician').order_by('created_at', 'id')
    )
    return [
        {
            'id': assignment.technician_id,
            'username': assignment.technician.username,
            'name': _display_name(assignment.technician),
        }
        for assignment in assignments
    ]


def get_assigned_admin_visible_ticket_queryset(assigned_admin, base_queryset=None):
    if base_queryset is None:
        base_queryset = ServiceTicket.objects.all()

    return base_queryset.filter(
        Q(assigned_admin=assigned_admin) | Q(assigned_admin__isnull=True)
    )


def get_assigned_admin_tracking_ticket_queryset(assigned_admin, base_queryset=None):
    if base_queryset is None:
        base_queryset = ServiceTicket.objects.all()

    return base_queryset.filter(assigned_admin=assigned_admin)


def get_ticket_team_member_ids(ticket, *, extra_technicians=None):
    technician_ids = set()
    if ticket.technician_id:
        technician_ids.add(ticket.technician_id)

    technician_ids.update(ticket.crew_assignments.values_list('technician_id', flat=True))

    for technician in extra_technicians or []:
        technician_id = getattr(technician, 'id', technician)
        if technician_id in [None, '']:
            continue
        try:
            technician_ids.add(int(technician_id))
        except (TypeError, ValueError):
            continue

    return technician_ids


def get_ticket_team_members(ticket, *, extra_technicians=None):
    technician_ids = get_ticket_team_member_ids(ticket, extra_technicians=extra_technicians)
    if not technician_ids:
        return Management.objects.none()

    return Technician.objects.filter(id__in=technician_ids)


def sync_ticket_team_availability(ticket, *, extra_technicians=None):
    for technician in get_ticket_team_members(ticket, extra_technicians=extra_technicians):
        sync_technician_availability(technician)


def sync_ticket_crew_assignments(ticket, crew_members):
    desired_ids = [
        technician.id
        for technician in crew_members
        if technician and technician.id and technician.id != ticket.technician_id
    ]
    existing_assignments = {
        assignment.technician_id: assignment
        for assignment in ticket.crew_assignments.all()
    }

    for technician_id, assignment in existing_assignments.items():
        if technician_id not in desired_ids:
            assignment.delete()

    for technician_id in desired_ids:
        if technician_id not in existing_assignments:
            TicketCrewAssignment.objects.create(ticket=ticket, technician_id=technician_id)


def _notify_ticket_assignment_recipients(*, ticket, technician, acting_user, crew_members=None, auto_assigned=False):
    crew_members = [
        member for member in (crew_members or [])
        if member and member.id != technician.id
    ]
    service_type_name = ticket.request.service_type.name
    technician_name = _display_name(technician)
    crew_member_names = [_display_name(member) for member in crew_members]
    assigned_phrase = 'auto-assigned' if auto_assigned else 'assigned'
    assignee_title = 'New Auto-Assigned Ticket' if auto_assigned else 'New Ticket Assignment'
    assignee_message = (
        f"You have been {assigned_phrase} to ticket #{ticket.id} for {service_type_name}."
    )
    notification_payload = {
        'type': 'ticket_assigned',
        'action': 'view_job',
        'job_id': ticket.id,
        'ticket_id': ticket.id,
        'service_type': service_type_name,
        'assigned_technician_id': technician.id,
        'assigned_technician_name': technician_name,
        'crew_member_ids': [member.id for member in crew_members],
        'crew_member_names': crew_member_names,
    }

    send_user_notification(
        user=technician,
        title=assignee_title,
        body=assignee_message,
        notification_type='ticket_assigned',
        ticket=ticket,
        request=ticket.request,
        data=notification_payload,
    )

    for crew_member in crew_members:
        crew_title = 'Added to Auto-Assigned Ticket Crew' if auto_assigned else 'Added to Ticket Crew'
        crew_message = (
            f"You were added to the crew for ticket #{ticket.id} for {service_type_name} "
            f"with lead technician {technician_name}."
        )
        send_user_notification(
            user=crew_member,
            title=crew_title,
            body=crew_message,
            notification_type='ticket_assigned',
            ticket=ticket,
            request=ticket.request,
            data={
                **notification_payload,
                'assignment_role': 'crew',
            },
        )

    assigned_admin = _resolve_assignment_admin(ticket, acting_user)
    if not assigned_admin:
        return

    team_member_ids = (
        ServiceTicket.objects.filter(
            assigned_admin_id=assigned_admin.id,
            technician__isnull=False,
        )
        .values_list('technician_id', flat=True)
        .distinct()
    )
    team_members = Technician.objects.filter(
        id__in=team_member_ids,
        is_active=True,
    ).exclude(id__in=[technician.id, *[member.id for member in crew_members]])

    if not team_members.exists():
        return

    team_message = f"Ticket #{ticket.id} was {assigned_phrase} to {technician_name}"
    if crew_member_names:
        team_message += f" with crew support from {', '.join(crew_member_names)}"
    team_message += f" for {service_type_name}."

    send_team_notification(
        'New Team Task',
        team_message,
        users=team_members,
        notification_type='ticket_assigned',
        ticket=ticket,
        request=ticket.request,
        data=notification_payload,
    )


def calculate_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate distance between two coordinates in kilometers using Haversine formula"""
    R = 6371  # Earth's radius in kilometers

    lat1_rad = math.radians(float(lat1))
    lat2_rad = math.radians(float(lat2))
    delta_lat = math.radians(float(lat2) - float(lat1))
    delta_lon = math.radians(float(lon2) - float(lon1))

    a = math.sin(delta_lat/2)**2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lon/2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

    return R * c


def normalize_time_slot(value):
    if value in [None, '']:
        return None
    value = str(value).strip().lower()
    if value in TIME_SLOT_TO_TIME:
        return value
    return None


def get_default_time_for_slot(time_slot):
    return TIME_SLOT_TO_TIME.get(normalize_time_slot(time_slot))


def apply_schedule_fields(ticket, *, scheduled_date=None, scheduled_time=None, scheduled_time_slot=None):
    if scheduled_date is not None:
        ticket.scheduled_date = scheduled_date

    if scheduled_time_slot is not None:
        ticket.scheduled_time_slot = normalize_time_slot(scheduled_time_slot)

    if scheduled_time is not None:
        ticket.scheduled_time = scheduled_time
    elif scheduled_time_slot is not None:
        ticket.scheduled_time = get_default_time_for_slot(scheduled_time_slot)

    return ticket


def build_initial_ticket_payload(request_obj):
    preferred_time_slot = normalize_time_slot(request_obj.preferred_time_slot)
    return {
        'scheduled_date': request_obj.preferred_date or business_today(),
        'scheduled_time_slot': preferred_time_slot,
        'scheduled_time': get_default_time_for_slot(preferred_time_slot),
        'status': 'Not Started',
        'notes': request_obj.scheduling_notes or None,
    }


def _default_ticket_admin_for_actor(actor):
    if actor and is_admin_workspace_role(getattr(actor, 'role', None)):
        return actor
    return None


def normalize_proof_media_payload(*, photos=None, videos=None, media=None):
    normalized_media = []

    def as_entries(value):
        if value in (None, ''):
            return []
        return value if isinstance(value, list) else [value]

    def normalize_reference(value):
        reference = str(value or '').strip()
        if not reference or len(reference) > 2048 or any(ord(char) < 32 for char in reference):
            raise ValidationError({'media': 'Proof media references must be non-empty and at most 2048 characters.'})
        parsed = urlsplit(reference)
        if parsed.scheme and parsed.scheme.lower() not in {'http', 'https'}:
            raise ValidationError({'media': 'Proof media URLs must use HTTP or HTTPS.'})
        if not parsed.scheme and reference.startswith('//'):
            raise ValidationError({'media': 'Protocol-relative proof media URLs are not supported.'})
        return reference

    for item in as_entries(media):
        if isinstance(item, dict):
            media_type = str(item.get('type') or 'photo').strip().lower()
            if media_type not in {'photo', 'video'}:
                raise ValidationError({'media': 'Proof media type must be photo or video.'})
            reference = normalize_reference(item.get('url') or item.get('name'))
            normalized_media.append({
                'type': media_type,
                'name': str(item.get('name') or reference).strip()[:255],
                'url': reference,
            })
        else:
            reference = normalize_reference(item)
            normalized_media.append({'type': 'photo', 'name': reference[:255], 'url': reference})

    for entry in as_entries(photos):
        reference = normalize_reference(entry)
        normalized_media.append({'type': 'photo', 'name': reference[:255], 'url': reference})

    for entry in as_entries(videos):
        reference = normalize_reference(entry)
        normalized_media.append({'type': 'video', 'name': reference[:255], 'url': reference})

    if len(normalized_media) > 50:
        raise ValidationError({'media': 'No more than 50 proof media references may be submitted at once.'})

    return normalized_media


def save_uploaded_proof_media(*, ticket, uploaded_files, request=None, media_type='photo', saved_names=None):
    from afn_service_management.upload_validation import validate_image_upload, validate_video_upload

    normalized_media = []
    upload_directory = f'checklists/ticket-{ticket.id}'

    allowed_content_types = {
        'photo': {'image/jpeg', 'image/png', 'image/webp'},
        'video': {'video/mp4', 'video/webm', 'video/quicktime'},
    }
    max_sizes = {
        'photo': 10 * 1024 * 1024,
        'video': 50 * 1024 * 1024,
    }

    uploaded_files = list(uploaded_files or [])
    if len(uploaded_files) > 20:
        raise ValidationError({f'{media_type}_files': 'Upload no more than 20 files at a time.'})

    validated_extensions = []
    for uploaded_file in uploaded_files:
        content_type = str(getattr(uploaded_file, 'content_type', '') or '').lower()
        if media_type == 'photo':
            # Inspect the image signature before trusting browser MIME metadata.
            # Safe JPEG/PNG uploads sometimes arrive with a blank or legacy MIME
            # alias, while unsupported formats still fail the signature check.
            _format, _content_type, safe_extension, _stem = validate_image_upload(
                uploaded_file,
                max_bytes=max_sizes[media_type],
                allowed_formats={'JPEG', 'PNG', 'WEBP'},
                field_name='photo_files',
            )
        else:
            if content_type not in allowed_content_types.get(media_type, set()):
                raise ValidationError({
                    f'{media_type}_files': 'Unsupported video file. Upload MP4, WebM, or MOV files only.'
                })
            safe_extension = validate_video_upload(
                uploaded_file,
                max_bytes=max_sizes[media_type],
                field_name='video_files',
            )
        validated_extensions.append(safe_extension)

    for uploaded_file, safe_extension in zip(uploaded_files, validated_extensions):
        original_name = Path(getattr(uploaded_file, 'name', '') or f'{media_type}-proof').name
        stem = slugify(Path(original_name).stem) or f'{media_type}-proof'
        stored_name = default_storage.save(
            f'{upload_directory}/{uuid.uuid4().hex}-{stem}{safe_extension}',
            uploaded_file,
        )
        if saved_names is not None:
            saved_names.append(stored_name)
        # Cloudinary returns the public ID without the file extension, and the
        # storage picks image/video/raw delivery from that extension. Without it
        # a photo URL points at raw delivery, which 404s, so add the checked
        # extension back before building the URL.
        url_name = stored_name if Path(stored_name).suffix else f'{stored_name}{safe_extension}'
        file_url = default_storage.url(url_name)
        if request is not None:
            file_url = request.build_absolute_uri(file_url)

        normalized_media.append({
            'type': media_type,
            'name': original_name,
            'url': file_url,
        })

    return normalized_media


MAX_PROOF_UPLOAD_FILES = 20
MAX_PROOF_UPLOAD_BYTES = 50 * 1024 * 1024


def validate_proof_upload_batch(*file_groups):
    """Bound the complete multipart proof batch before any storage write begins."""
    uploaded_files = [uploaded_file for group in file_groups for uploaded_file in list(group or [])]
    if len(uploaded_files) > MAX_PROOF_UPLOAD_FILES:
        raise ValidationError({
            'media_files': f'Upload no more than {MAX_PROOF_UPLOAD_FILES} photo and video files at a time.',
        })

    total_bytes = sum(max(0, int(getattr(uploaded_file, 'size', 0) or 0)) for uploaded_file in uploaded_files)
    if total_bytes > MAX_PROOF_UPLOAD_BYTES:
        raise ValidationError({
            'media_files': 'The combined photo and video upload must be 50 MB or smaller.',
        })
    return uploaded_files


def cleanup_failed_proof_uploads(view):
    """Delete nontransactional storage writes whenever the surrounding API action fails."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        request = next((arg for arg in args if hasattr(arg, 'FILES') and hasattr(arg, 'user')), None)
        if request is None:
            return view(*args, **kwargs)

        request._proof_upload_names = []
        succeeded = False
        try:
            response = view(*args, **kwargs)
            succeeded = response.status_code < 400
            return response
        finally:
            if not succeeded:
                for name in request._proof_upload_names:
                    try:
                        default_storage.delete(name)
                    except Exception:
                        logger.exception('Unable to remove failed proof upload %s', name)
    return wrapped


cleanup_failed_completion_uploads = cleanup_failed_proof_uploads


def collect_completion_proof(request, ticket):
    """New completion evidence must be signature-validated uploads, never caller-supplied URLs."""
    data = request.data
    references = data.getlist('completion_proof_images') if hasattr(data, 'getlist') else data.get('completion_proof_images', [])
    if references is None:
        references = []
    elif not isinstance(references, list):
        references = [references]

    for reference in references:
        if isinstance(reference, str) and not reference.strip():
            continue
        raise ValueError('Upload completion photos as image files. Refresh the app and attach the photo again.')

    files = request.FILES.getlist('completion_photo_files') if hasattr(request.FILES, 'getlist') else []
    validate_proof_upload_batch(files)
    uploaded = save_uploaded_proof_media(
        ticket=ticket, uploaded_files=files, request=request, media_type='photo',
        saved_names=request._proof_upload_names,
    )
    return [entry['url'] for entry in uploaded]


def parse_inventory_usage(value):
    """Inventory usage arrives as a list in JSON requests and as a JSON string in multipart uploads."""
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        try:
            return json.loads(value)
        except ValueError as exc:
            raise ValueError('Material usage must be valid JSON.') from exc
    return value


def build_ticket_daily_duration_allocations(ticket, *, limit_minutes=None, scheduled_date=None, calendar=None):
    """{date: minutes} a ticket occupies: day 1 is its scheduled date, later days are working days
    (days off and holidays are skipped; see services/work_calendar.py)."""
    from services.work_calendar import load_work_calendar, work_day_allocations

    effective_scheduled_date = scheduled_date or getattr(ticket, 'scheduled_date', None)
    if not ticket or not effective_scheduled_date:
        return {}

    if calendar is None:
        calendar = load_work_calendar(daily_limit_minutes=int(limit_minutes or get_daily_capacity_limit_minutes()))
    minutes = max(0, int(ticket.request.service_type.estimated_duration or 0))
    return work_day_allocations(effective_scheduled_date, minutes, calendar)


def get_technician_scheduled_minutes_by_date(technician, start_date, end_date, *, exclude_ticket=None):
    if not technician or not start_date or not end_date:
        return {}

    from services.business_time import business_timezone
    from services.work_calendar import load_work_calendar

    limit_minutes = get_daily_capacity_limit_minutes()
    calendar = load_work_calendar(daily_limit_minutes=limit_minutes)
    totals = {}
    queryset = get_technician_ticket_queryset(technician).filter(
        scheduled_date__lte=end_date,
    ).exclude(status='Cancelled')
    if exclude_ticket is not None:
        queryset = queryset.exclude(pk=exclude_ticket.pk)

    for existing_ticket in queryset.select_related('request__service_type'):
        allocations = build_ticket_daily_duration_allocations(existing_ticket, calendar=calendar)
        # A finished job stops reserving days after the day it finished.
        finished_on = None
        if existing_ticket.status in COMPLETED_TICKET_STATUSES and existing_ticket.completed_date:
            finished_on = existing_ticket.completed_date.astimezone(business_timezone()).date()
        for allocated_date, allocated_minutes in allocations.items():
            if finished_on and allocated_date > finished_on:
                continue
            if start_date <= allocated_date <= end_date:
                totals[allocated_date] = totals.get(allocated_date, 0) + allocated_minutes

    return totals


def get_technician_daily_scheduled_minutes(technician, scheduled_date, *, exclude_ticket=None):
    if not technician or not scheduled_date:
        return 0

    totals = get_technician_scheduled_minutes_by_date(
        technician,
        scheduled_date,
        scheduled_date,
        exclude_ticket=exclude_ticket,
    )
    return totals.get(scheduled_date, 0)


def get_daily_capacity_limit_minutes(settings_obj=None):
    if settings_obj is None:
        from users.models import AdminSettings

        settings_obj = AdminSettings.objects.order_by('id').first()
    if not settings_obj or not settings_obj.allow_overtime_dispatch:
        return DAILY_TECHNICIAN_CAPACITY_MINUTES

    overtime_minutes = int(settings_obj.overtime_daily_capacity_minutes or DEFAULT_OVERTIME_CAPACITY_MINUTES)
    return max(DAILY_TECHNICIAN_CAPACITY_MINUTES, overtime_minutes)


def get_technician_daily_capacity(technician, scheduled_date, ticket):
    limit_minutes = get_daily_capacity_limit_minutes()
    candidate_allocations = build_ticket_daily_duration_allocations(
        ticket,
        limit_minutes=limit_minutes,
        scheduled_date=scheduled_date,
    )
    if not candidate_allocations:
        return {
            'assigned_minutes': 0,
            'ticket_minutes': 0,
            'projected_minutes': 0,
            'normal_limit_minutes': DAILY_TECHNICIAN_CAPACITY_MINUTES,
            'limit_minutes': limit_minutes,
            'remaining_minutes': limit_minutes,
            'uses_overtime': limit_minutes > DAILY_TECHNICIAN_CAPACITY_MINUTES,
            'days_required': 0,
            'schedule': [],
            'fits': True,
        }

    start_date = min(candidate_allocations)
    end_date = max(candidate_allocations)
    assigned_by_date = get_technician_scheduled_minutes_by_date(
        technician,
        start_date,
        end_date,
        exclude_ticket=ticket,
    )
    schedule = []
    for allocated_date in sorted(candidate_allocations):
        assigned_minutes = assigned_by_date.get(allocated_date, 0)
        ticket_day_minutes = candidate_allocations[allocated_date]
        projected_minutes = assigned_minutes + ticket_day_minutes
        schedule.append({
            'date': allocated_date,
            'assigned_minutes': assigned_minutes,
            'ticket_minutes': ticket_day_minutes,
            'projected_minutes': projected_minutes,
            'remaining_minutes': limit_minutes - assigned_minutes,
            'fits': projected_minutes <= limit_minutes,
        })

    assigned_minutes = max((day['assigned_minutes'] for day in schedule), default=0)
    projected_minutes = max((day['projected_minutes'] for day in schedule), default=0)
    remaining_minutes = min((day['remaining_minutes'] for day in schedule), default=limit_minutes)
    return {
        'assigned_minutes': assigned_minutes,
        'ticket_minutes': sum(candidate_allocations.values()),
        'projected_minutes': projected_minutes,
        'normal_limit_minutes': DAILY_TECHNICIAN_CAPACITY_MINUTES,
        'limit_minutes': limit_minutes,
        'remaining_minutes': remaining_minutes,
        'uses_overtime': limit_minutes > DAILY_TECHNICIAN_CAPACITY_MINUTES,
        'days_required': len(candidate_allocations),
        'schedule': schedule,
        'fits': all(day['fits'] for day in schedule),
    }


def validate_technician_daily_capacity(technician, scheduled_date, ticket):
    capacity = get_technician_daily_capacity(technician, scheduled_date, ticket)
    if capacity['fits']:
        return capacity

    overloaded_day = next((day for day in capacity.get('schedule', []) if not day['fits']), None)
    assigned_hours = (overloaded_day or capacity)['assigned_minutes'] / 60
    ticket_hours = (overloaded_day or capacity)['ticket_minutes'] / 60
    limit_hours = capacity['limit_minutes'] / 60
    date_label = f" on {overloaded_day['date']}" if overloaded_day else f" on {scheduled_date}"
    raise ValueError(
        f'{technician.username} already has {assigned_hours:g} scheduled hour(s){date_label}. '
        f'Adding this {ticket_hours:g}-hour job would exceed the {limit_hours:g}-hour daily limit.'
    )


def validate_technician_schedule_overlap(technician, scheduled_date, scheduled_time, ticket):
    """Reject an exact-time overlap for a lead technician or crew member.

    Tickets without a concrete time remain governed by the daily-duration
    capacity check because there is no honest interval to compare.
    """
    if not technician or not scheduled_date or not scheduled_time or not ticket:
        return None

    duration_minutes = max(1, int(ticket.request.service_type.estimated_duration or 60))
    candidate_start = datetime.combine(scheduled_date, scheduled_time)
    candidate_end = candidate_start + timedelta(minutes=duration_minutes)
    conflicts = get_technician_ticket_queryset(technician).filter(
        scheduled_date=scheduled_date,
        scheduled_time__isnull=False,
    ).exclude(
        pk=ticket.pk,
    ).exclude(
        status='Cancelled',
    ).select_related('request__service_type').order_by('scheduled_time', 'id')

    for existing_ticket in conflicts:
        existing_start = datetime.combine(existing_ticket.scheduled_date, existing_ticket.scheduled_time)
        existing_duration = max(1, int(existing_ticket.request.service_type.estimated_duration or 60))
        existing_end = existing_start + timedelta(minutes=existing_duration)
        if candidate_start < existing_end and existing_start < candidate_end:
            name = _display_name(technician) or technician.username
            raise ValueError(
                f'{name} has an overlapping appointment with ticket #{existing_ticket.id} '
                f'on {scheduled_date} at {existing_ticket.scheduled_time.strftime("%H:%M")}.'
            )

    return None


def get_general_service_type():
    return ServiceType.objects.filter(name__iexact=GENERAL_SERVICE_NAME).first()


def get_technician_service_skill(technician, service_type):
    if not technician or not service_type:
        return None

    exact_skill = TechnicianSkill.objects.filter(
        technician=technician,
        service_type=service_type,
    ).first()
    if exact_skill:
        return exact_skill

    equivalent_name_skill = TechnicianSkill.objects.filter(
        technician=technician,
        service_type__name__iexact=str(service_type.name or '').strip(),
    ).select_related('service_type').first()
    if equivalent_name_skill:
        return equivalent_name_skill

    if str(service_type.name or '').casefold() == GENERAL_SERVICE_NAME.casefold():
        return None

    general_service = get_general_service_type()
    if not general_service:
        return None

    return TechnicianSkill.objects.filter(
        technician=technician,
        service_type=general_service,
    ).first()


def get_eligible_technician_ids_for_service(service_type):
    if not service_type:
        return TechnicianSkill.objects.none().values_list('technician_id', flat=True)

    service_ids = list(ServiceType.objects.filter(
        name__iexact=str(service_type.name or '').strip(),
    ).values_list('id', flat=True))
    if service_type.id not in service_ids:
        service_ids.append(service_type.id)
    general_service = get_general_service_type()
    if (
        general_service and
        general_service.id != service_type.id and
        str(service_type.name or '').casefold() != GENERAL_SERVICE_NAME.casefold()
    ):
        service_ids.append(general_service.id)

    return TechnicianSkill.objects.filter(
        service_type_id__in=service_ids,
    ).values_list('technician_id', flat=True)


def score_technician_fit(
    ticket: ServiceTicket,
    technician: User,
    request_lat: float,
    request_lon: float
) -> Optional[Dict[str, Any]]:
    """
    Score a technician's fitness for a ticket based on proximity (primary),
    skill, and workload.

    Returns:
        Dict with score, distance_km, skill_level, service_counts, summary,
        or None if not qualified or over daily limit.
    """
    if technician.current_latitude is None or technician.current_longitude is None:
        return None

    skill = get_technician_service_skill(technician, ticket.request.service_type)
    if not skill:
        return None

    distance_km = calculate_distance(
        request_lat,
        request_lon,
        technician.current_latitude,
        technician.current_longitude,
    )
    estimated_minutes = (distance_km * 1.3) / (35 / 60)  # ~2.2 minutes per km

    technician_tickets = get_technician_ticket_queryset(technician)
    active_load = technician_tickets.filter(
        status__in=ACTIVE_TICKET_STATUSES,
    ).exclude(pk=ticket.pk).count()
    same_day_load = technician_tickets.filter(
        scheduled_date=ticket.scheduled_date,
        status__in=SCHEDULED_LOAD_TICKET_STATUSES,
    ).exclude(pk=ticket.pk).count()

    capacity = get_technician_daily_capacity(technician, ticket.scheduled_date, ticket)
    if not capacity['fits']:
        return None

    # Enforce daily limit per service type
    service_type = ticket.request.service_type
    same_day_same_service = technician_tickets.filter(
        scheduled_date=ticket.scheduled_date,
        request__service_type=service_type,
    ).exclude(pk=ticket.pk).exclude(status='Cancelled').count()
    if same_day_same_service >= service_type.max_daily_assignments:
        return None  # Over daily limit, skip this technician

    # Service counts: (active, completed, total)
    completed_count = technician_tickets.filter(status='Completed').count()
    total_count = technician_tickets.count()

    # Scoring — proximity is PRIMARY factor (50 points max)
    score = 0.0
    score += max(0, 50 - (estimated_minutes * 1.0))  # 1 point per minute, proximity dominant
    score += SKILL_LEVEL_WEIGHTS.get(skill.skill_level, 0.4) * 25
    score += max(0, 15 - (active_load * 5))
    score += max(0, 10 - (same_day_load * 3))
    if technician.is_available:
        score += 5

    days_text = (
        f"{capacity['days_required']} scheduled day(s), "
        if capacity.get('days_required', 1) > 1
        else ""
    )
    summary = (
        f"{skill.get_skill_level_display()} skill, ~{distance_km:.1f} km straight-line distance "
        f"(~{estimated_minutes:.0f} min estimated travel), "
        f"{active_load} active job(s), {same_day_load} job(s) on this date, {days_text}"
        f"{capacity['projected_minutes'] / 60:g}/{capacity['limit_minutes'] / 60:g} scheduled hour(s)."
    )
    return {
        'score': round(score, 2),
        'distance_km': round(distance_km, 2),
        'skill_level': skill.skill_level,
        'daily_assigned_minutes': capacity['assigned_minutes'],
        'daily_projected_minutes': capacity['projected_minutes'],
        'daily_limit_minutes': capacity['limit_minutes'],
        'scheduled_days_required': capacity['days_required'],
        'service_counts': {
            'active': active_load,
            'completed': completed_count,
            'total': total_count,
        },
        'summary': summary,
    }


def get_visible_service_requests_queryset(user, base_queryset=None, include_follow_up=False):
    if base_queryset is None:
        base_queryset = ServiceRequest.objects.select_related('client', 'location', 'service_type').prefetch_related(
            'service_items__service_type',
        )
    # Keep approval queues oldest-first so the most time-sensitive requests surface first.
    base_queryset = base_queryset.order_by('request_date', 'id')

    if is_admin_workspace_role(user.role):
        return base_queryset
    if user.role == 'client':
        return base_queryset.filter(client=user)
    if user.role == 'technician':
        assigned_request_ids = get_technician_ticket_queryset(user).values_list('request_id', flat=True)
        return base_queryset.filter(id__in=assigned_request_ids)
    return base_queryset.none()


def get_visible_service_tickets_queryset(user, base_queryset=None):
    if base_queryset is None:
        base_queryset = ServiceTicket.objects.select_related(
            'technician', 'request__service_type', 'request__client', 'request__location'
        ).prefetch_related('crew_assignments__technician')
    if not base_queryset.ordered:
        base_queryset = base_queryset.order_by('-created_at', '-id')

    if is_admin_workspace_role(user.role):
        return base_queryset
    if user.role == 'technician':
        return get_technician_ticket_queryset(user, base_queryset=base_queryset)
    if user.role == 'client':
        return base_queryset.filter(request__client=user)
    return base_queryset.none()


def get_expected_technician_availability(technician):
    if not technician or technician.role != 'technician':
        return None

    has_active_field_work = get_technician_ticket_queryset(
        technician,
    ).filter(
        status__in=BUSY_TECHNICIAN_TICKET_STATUSES,
    ).exists()
    return not has_active_field_work


def sync_technician_availability(technician, *, force_available=False):
    if not technician or technician.role != 'technician':
        return False

    if force_available:
        desired_availability = True
    else:
        desired_availability = get_expected_technician_availability(technician)

    if technician.is_available != desired_availability:
        technician.is_available = desired_availability
        technician.save(update_fields=['is_available'])
        return True

    return False


def normalize_ticket_status(value):
    if value in [None, '']:
        return None

    aliases = {}
    for status_value, _label in ServiceTicket.STATUS_CHOICES:
        aliases[status_value.lower()] = status_value
        aliases[status_value.lower().replace(' ', '_')] = status_value

    return aliases.get(str(value).strip().lower())


def clear_reschedule_request(ticket):
    ticket.reschedule_requested = False
    ticket.reschedule_reason = None
    ticket.reschedule_requested_at = None


def sync_request_status_from_ticket(ticket):
    mapped_status = TICKET_REQUEST_STATUS_MAP.get(ticket.status)
    request_obj = ticket.request
    if mapped_status and request_obj.status != mapped_status:
        request_obj.status = mapped_status
        request_obj.save(update_fields=['status', 'updated_at'])


def validate_ticket_transition(ticket, new_status, *, allow_same=False):
    normalized_status = normalize_ticket_status(new_status)
    if not normalized_status:
        raise ValueError('Unsupported ticket status.')

    if normalized_status == ticket.status:
        if allow_same:
            return normalized_status
        raise ValueError(f'Ticket is already {normalized_status}.')

    allowed_statuses = ALLOWED_TICKET_TRANSITIONS.get(ticket.status, set())
    if normalized_status not in allowed_statuses:
        raise ValueError(f'Cannot move ticket from {ticket.status} to {normalized_status}.')

    # Field work needs someone in the field: a ticket cannot be "on the way", "arrived" or
    # "in progress" with no technician (the client would see work that nobody is doing).
    if normalized_status in FIELD_WORK_STATUSES and not ticket.technician_id:
        raise ValueError('Assign a technician before moving this ticket into field work.')

    # One lead, one place: the technician's own buttons already refuse a second active job, but the
    # office's manual status change did not, so a lead could be "working" on two jobs at once.
    # Found by the flow explorer, 2026-11-19.
    if normalized_status in FIELD_WORK_STATUSES and ticket.status not in FIELD_WORK_STATUSES and ticket.pk:
        other = (
            ServiceTicket.objects
            .filter(technician_id=ticket.technician_id, status__in=FIELD_WORK_STATUSES)
            .exclude(pk=ticket.pk)
            .order_by('id')
            .first()
        )
        if other is not None:
            raise ValueError(
                f'The lead technician is already on ticket #{other.id} ({other.status}). '
                'Pause or finish that job first.'
            )

    # A reported inspection visit leaves "Inspection Completed" only through the office review
    # (which turns it into the service job first) or a cancellation. Travelling or working on it
    # again (a stray "Start travel" tap), or a manual "Ready for Service" / "Awaiting Materials",
    # skipped the review and left an inspection visit that could never be finished.
    # Found by the flow explorer, 2026-11-18.
    if (
        ticket.ticket_type == 'inspection'
        and ticket.status == 'Inspection Completed'
        and normalized_status != 'Cancelled'
    ):
        if normalized_status in FIELD_WORK_STATUSES:
            raise ValueError('This inspection is reported. The office reviews it next, then dispatches the service work.')
        raise ValueError('Use Review Inspection to decide a reported inspection; it turns the visit into the service job.')

    # A service that needs a site inspection cannot leave "Not Started" / "Ready for Service" for
    # service work before the inspection visit has reported, whichever action asks (dispatch, the
    # office's manual status change, ...). Tickets already past those points are not re-checked, so
    # older records without a full status history never get stuck mid-job.
    if (
        ticket.status in PRE_SERVICE_STATUSES
        and normalized_status in POST_INSPECTION_WORK_STATUSES
        and ticket_requires_inspection_visit(ticket)
    ):
        raise ValueError('This service needs a site inspection first. Dispatch the inspection visit before service work.')

    if normalized_status in {'Ready for Service', 'Navigating'} and ticket.ticket_type != 'inspection':
        from services.deposits import ticket_deposit_gate

        gate = ticket_deposit_gate(ticket)
        if not gate['ready']:
            raise ValueError(gate['message'])

    return normalized_status


def ticket_requires_inspection_visit(ticket):
    """True when the service needs a site inspection that has not happened yet."""
    service_request = getattr(ticket, 'request', None)
    if not service_request or not service_request.requires_site_inspection:
        return False
    if ticket.ticket_type == 'inspection':
        return False
    if not ticket.pk:
        return True
    return not ServiceStatusHistory.objects.filter(ticket=ticket, status='Inspection Completed').exists()


def ensure_ticket_checklist_completed(ticket):
    # An inspection visit ends with its report (Inspection Completed) and the office decision;
    # finishing it as a completed job would close the work before installation.
    if ticket.ticket_type == 'inspection':
        raise ValueError(
            'An inspection visit ends when the inspection report is submitted, not with Finish Job.'
        )
    try:
        checklist = ticket.inspection
    except InspectionChecklist.DoesNotExist:
        raise ValueError('Complete the job checklist before closing this job.')

    if not checklist.is_completed:
        raise ValueError('Complete the job checklist before closing this job.')

    return checklist


def ensure_ticket_completion_proof(ticket, proof_images):
    """Require meaningful post-service evidence for non-inspection tickets."""
    if ticket.ticket_type == 'inspection':
        return

    has_proof = any(
        bool(item.strip()) if isinstance(item, str) else bool(item)
        for item in proof_images
    )
    if not has_proof:
        raise ValueError('Upload at least one completion photo before finishing this job.')


def quotation_acceptance_required():
    from users.models import AdminSettings

    settings_obj = AdminSettings.objects.only('require_quotation_acceptance').first()
    return True if settings_obj is None else bool(settings_obj.require_quotation_acceptance)


def _prompt_sales_record(ticket, user):
    """Create a draft sales record so finished work shows up for the office to confirm."""
    from django.db import DatabaseError
    from services.views.sales_records import ensure_draft_sales_record

    try:
        with transaction.atomic():
            ensure_draft_sales_record(ticket, user)
    except (DatabaseError, ValueError):
        # A missing draft must never block completing the job; staff can still prepare it manually.
        logger.exception('Unable to create a draft sales record for ticket %s', ticket.id)


def apply_ticket_status_change(ticket, new_status, *, changed_by, notes='', extra_update_fields=None, inventory_usage=None):
    normalized_status = validate_ticket_transition(ticket, new_status)
    transition_notes = str(notes or '').strip()
    if not transition_notes:
        raise ValueError('Transition notes are required for every ticket status change.')
    if len(transition_notes) > 2000:
        raise ValueError('Transition notes must be 2000 characters or fewer.')
    now = timezone.now()
    update_fields = ['status', 'updated_at']

    ticket.status = normalized_status

    if normalized_status == 'In Progress':
        if not ticket.start_time:
            ticket.start_time = now
            update_fields.append('start_time')
        clear_reschedule_request(ticket)
        update_fields.extend(['reschedule_requested', 'reschedule_reason', 'reschedule_requested_at'])
    elif normalized_status == 'Completed':
        if not ticket.start_time:
            ticket.start_time = now
            update_fields.append('start_time')
        ticket.end_time = now
        ticket.completed_date = now
        clear_reschedule_request(ticket)
        update_fields.extend([
            'end_time',
            'completed_date',
            'reschedule_requested',
            'reschedule_reason',
            'reschedule_requested_at',
        ])
    elif normalized_status == 'Cancelled':
        clear_reschedule_request(ticket)
        update_fields.extend(['reschedule_requested', 'reschedule_reason', 'reschedule_requested_at'])

    if extra_update_fields:
        update_fields.extend(extra_update_fields)

    ticket._activity_reason = transition_notes

    ticket.save(update_fields=list(dict.fromkeys(update_fields)))
    sync_request_status_from_ticket(ticket)
    sync_ticket_team_availability(ticket)

    if normalized_status == 'Completed':
        if inventory_usage is None:
            issue_ticket_reservations(
                ticket,
                performed_by=changed_by,
                reason=f'Issued automatically when ticket #{ticket.id} was completed.',
            )
        else:
            issue_ticket_inventory_usage(
                ticket,
                usage=inventory_usage,
                performed_by=changed_by,
                reason=f'Issued confirmed stock usage when ticket #{ticket.id} was completed.',
            )
        sync_ticket_maintenance_schedule(ticket)
        if ticket.ticket_type != 'inspection':
            _prompt_sales_record(ticket, changed_by)
    elif normalized_status == 'Cancelled':
        release_ticket_reservations(
            ticket,
            performed_by=changed_by,
            reason=f'Released automatically when ticket #{ticket.id} was cancelled.',
        )
        from services.deposits import notify_deposit_decision_needed

        notify_deposit_decision_needed(ticket)

    ServiceStatusHistory.objects.create(
        ticket=ticket,
        status=normalized_status,
        changed_by=changed_by,
        notes=transition_notes,
    )

    return normalized_status


INSPECTION_EVIDENCE_PHASE = 'inspection'


def preserve_inspection_evidence(checklist, *, changed_by):
    """Tag inspection photos and record the findings before the record is reused as the service checklist.

    The caller saves `proof_media`. The findings go to the append-only status history, so later service
    checklist submissions cannot overwrite them.
    """
    tagged_media = []
    for entry in checklist.proof_media or []:
        if not isinstance(entry, dict):
            entry = {'type': 'photo', 'name': str(entry)[:255], 'url': str(entry)}
        tagged_media.append({**entry, 'phase': entry.get('phase') or INSPECTION_EVIDENCE_PHASE})
    checklist.proof_media = tagged_media

    def answer(label, value, detail):
        text = f"{label}: {'Yes' if value else 'No'}"
        return f'{text} ({detail.strip()})' if detail and detail.strip() else text

    findings = [
        answer('Site accessible', checklist.site_accessible, checklist.site_accessible_notes),
        answer('Electrical adequate', checklist.electrical_adequate, checklist.electrical_notes),
        answer('Safety equipment present', checklist.safety_equipment_present, checklist.safety_hazards),
    ]
    from services.inspection_checks import describe_inspection_answers

    # Service-specific answers live in checklist_items, which the service checklist later reuses.
    findings.extend(describe_inspection_answers(checklist.checklist_items))
    if checklist.recommendation:
        findings.append(f'Recommendation: {checklist.recommendation}')
    if checklist.additional_notes and checklist.additional_notes.strip():
        findings.append(f'Notes: {checklist.additional_notes.strip()}')
    findings.append(f'Site photos kept: {len(tagged_media)}')

    ServiceStatusHistory.objects.create(
        ticket=checklist.ticket,
        status=checklist.ticket.status,
        changed_by=changed_by,
        notes=('Inspection findings: ' + '; '.join(findings))[:4000],
    )


def keep_inspection_proof_media(existing_media, new_media):
    """Service checklist saves replace their own media but never drop tagged inspection photos."""
    kept = [
        entry for entry in (existing_media or [])
        if isinstance(entry, dict) and entry.get('phase') == INSPECTION_EVIDENCE_PHASE
    ]
    kept_urls = {entry.get('url') for entry in kept}
    return kept + [entry for entry in new_media if entry.get('url') not in kept_urls]


# A technician may pause field work they are travelling to or doing; office states stay with the office.
TECHNICIAN_HOLDABLE_TICKET_STATUSES = {'Navigating', 'Arrived on Site', 'In Progress'}


def hold_ticket_for_technician(ticket, technician, reason, *, notify_client=True):
    """Put the lead technician's job on hold. Raises PermissionDenied or ValueError."""
    reason = str(reason or '').strip()
    if ticket.technician_id != technician.id:
        raise PermissionDenied('Only the lead technician can put this job on hold.')
    if ticket.status not in TECHNICIAN_HOLDABLE_TICKET_STATUSES:
        raise ValueError('A job can only be put on hold while navigating, on site, or in progress.')
    if len(reason) < 5:
        raise ValueError('Please give a reason for putting the job on hold.')

    technician_name = _display_name(technician) or technician.username
    apply_ticket_status_change(
        ticket,
        'On Hold',
        changed_by=technician,
        notes=f'{technician_name} put the job on hold: {reason}',
    )
    if notify_client:
        create_notification(
            ticket.request.client,
            f"Work on ticket #{ticket.id} is paused for now. We will let you know when it resumes.",
            'info',
            title=f'Ticket #{ticket.id} Paused',
            ticket=ticket,
        )
    _notify_admin_superadmin(
        message=f"{technician_name} put ticket #{ticket.id} on hold: {reason}",
        notification_type='warning',
        include_user=ticket.assigned_admin if ticket.assigned_admin_id else None,
        title=f'Ticket #{ticket.id} On Hold',
        ticket=ticket,
    )
    return ticket.status


from services.models import ArrivalValidationLog
from users.models import AdminSettings

def get_location_validation_settings():
    settings_obj = AdminSettings.objects.order_by('id').first()
    return {
        'settings': settings_obj,
        'enabled': True if settings_obj is None else bool(settings_obj.location_validation_enabled),
        'radius_meters': 30 if settings_obj is None else int(settings_obj.arrival_radius_meters or 30),
        'disabled_reason': '' if settings_obj is None else (settings_obj.location_validation_disabled_reason or ''),
        'updated_by': None if settings_obj is None else settings_obj.location_validation_updated_by,
        'updated_at': None if settings_obj is None else settings_obj.location_validation_updated_at,
    }


def record_arrival_validation_log(
    *,
    ticket,
    technician=None,
    performed_by=None,
    action,
    validation_result='not_required',
    technician_latitude=None,
    technician_longitude=None,
    service_latitude=None,
    service_longitude=None,
    distance_meters=None,
    validation_enabled=True,
    radius_meters=30,
    remarks='',
):
    return ArrivalValidationLog.objects.create(
        ticket=ticket,
        technician=technician or ticket.technician,
        performed_by=performed_by or technician or ticket.technician,
        action=action,
        validation_result=validation_result,
        technician_latitude=technician_latitude,
        technician_longitude=technician_longitude,
        service_latitude=service_latitude,
        service_longitude=service_longitude,
        distance_meters=distance_meters,
        validation_enabled=validation_enabled,
        radius_meters=radius_meters,
        remarks=remarks or '',
    )


def compute_arrival_validation_result(ticket, technician_latitude, technician_longitude):
    validation_settings = get_location_validation_settings()
    validation_enabled = validation_settings['enabled']
    radius_meters = validation_settings['radius_meters']

    try:
        location = ticket.request.location
    except Exception as exc:
        raise ValueError('This ticket does not have a service location.') from exc

    if location.latitude is None or location.longitude is None:
        raise ValueError('This ticket does not have valid service coordinates yet.')

    if technician_latitude is None or technician_longitude is None:
        raise ValueError('Technician location is required to validate arrival.')

    distance_km = calculate_distance(
        technician_latitude,
        technician_longitude,
        float(location.latitude),
        float(location.longitude),
    )
    distance_meters = distance_km * 1000

    if not validation_enabled:
        return {
            'validation_enabled': False,
            'radius_meters': radius_meters,
            'validation_result': 'bypassed',
            'distance_meters': distance_meters,
            'service_latitude': float(location.latitude),
            'service_longitude': float(location.longitude),
            'service_location': location,
            'blocked': False,
        }

    if distance_meters <= radius_meters:
        return {
            'validation_enabled': True,
            'radius_meters': radius_meters,
            'validation_result': 'passed',
            'distance_meters': distance_meters,
            'service_latitude': float(location.latitude),
            'service_longitude': float(location.longitude),
            'service_location': location,
            'blocked': False,
        }

    return {
        'validation_enabled': True,
        'radius_meters': radius_meters,
        'validation_result': 'failed',
        'distance_meters': distance_meters,
        'service_latitude': float(location.latitude),
        'service_longitude': float(location.longitude),
        'service_location': location,
        'blocked': True,
    }


def build_ticket_search_query(search_string):
    """
    Builds a robust multi-field search Q object for ServiceTickets based on tokenized input.
    """
    from django.db.models import Q
    search_query = str(search_string or '').strip()
    if not search_query:
        return Q()

    tokens = search_query.split()
    base_q = Q()
    
    for token in tokens:
        token_q = (
            Q(request__client__username__icontains=token) |
            Q(request__client__first_name__icontains=token) |
            Q(request__client__last_name__icontains=token) |
            Q(request__client__client_profile__company_name__icontains=token) |
            Q(request__service_type__name__icontains=token) |
            Q(technician__username__icontains=token) |
            Q(technician__first_name__icontains=token) |
            Q(technician__last_name__icontains=token) |
            Q(request__location__address__icontains=token) |
            Q(request__location__city__icontains=token)
        )
        if not base_q:
            base_q = token_q
        else:
            base_q &= token_q

    search_id = None
    if search_query.lower().startswith('tkt-'):
        digits = search_query[4:]
        if digits.isdigit():
            search_id = int(digits)
    elif search_query.isdigit():
        search_id = int(search_query)

    if search_id is not None:
        return base_q | Q(id=search_id)
    
    return base_q
