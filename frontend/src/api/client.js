import { api, fetchAllPages, getApiErrorMessage } from './core';
import { clientTechnicianDisplayString } from '../utils/clientTechnicianDisplay';

const extractList = (data) => (Array.isArray(data) ? data : (Array.isArray(data?.results) ? data.results : []));

const normalizeStatus = (value) => String(value || '')
  .toLowerCase()
  .replace(/[^a-z0-9]+/g, '_')
  .replace(/^_+|_+$/g, '');

const toNumber = (value) => {
  const numericValue = Number(value);
  return Number.isFinite(numericValue) ? numericValue : null;
};

const buildProgress = (status) => {
  switch (status) {
    case 'completed':
      return 100;
    case 'in_progress':
      return 60;
    case 'approved':
    case 'not_started':
      return 25;
    case 'pending':
      return 10;
    default:
      return 0;
  }
};

const deriveClientStatus = (requestStatus, ticketStatus) => {
  switch (ticketStatus) {
    case 'completed':
    case 'turned_over_accepted':
      return 'completed';
    case 'cancelled':
      return 'cancelled';
    case 'in_progress':
    case 'on_hold':
    case 'navigating':
    case 'arrived_on_site':
    case 'inspection_completed':
    case 'awaiting_materials':
      return 'in_progress';
    case 'for_inspection':
    case 'ready_for_service':
    case 'not_started':
      return requestStatus === 'pending' ? 'pending' : 'approved';
    default:
      return requestStatus;
  }
};

// Client-facing wording for where the request is; avoids internal terms such as "ticket".
// The current step follows the status: a dismissed or finished request is not "waiting for review".
const formatWorkflowLabel = (hasTicket, status = '') => {
  if (status === 'cancelled') return 'Closed, no further work';
  if (status === 'completed') return 'Work finished';
  return hasTicket ? 'Being handled by our team' : 'Waiting for office review';
};

const normalizeServiceRequest = (request) => {
  const requestStatus = normalizeStatus(request.status);
  const serviceItems = Array.isArray(request.service_items) ? request.service_items : [];
  const serviceNames = serviceItems.map((item) => item?.service_type_name).filter(Boolean);
  const serviceName = request.service_summary || serviceNames.join(', ') || request.service_type_name;

  return {
    id: request.id,
    request_id: request.id,
    ticket_id: null,
    has_ticket: false,
    workflow_stage: 'request',
    workflow_label: formatWorkflowLabel(false, requestStatus),
    // An office rejection is stored as Cancelled; keep the status for filtering but show it truthfully.
    rejected: request.closure?.kind === 'rejected',
    closure_reason: request.closure?.reason || '',
    request_source: request.request_source || 'client_portal',
    request_source_label: request.request_source_label || 'Client Portal',
    status: requestStatus,
    request_status: requestStatus,
    ticket_status: null,
    operational_status: requestStatus,
    service_type: request.service_type,
    service_type_name: serviceName,
    clientFullname: request.client_fullname || request.client_name || '',
    service_items: serviceItems,
    description: request.description,
    priority: request.priority,
    address: request.location?.address || '',
    city: request.location?.city || '',
    province: request.location?.province || '',
    latitude: request.location?.latitude == null ? null : Number(request.location.latitude),
    longitude: request.location?.longitude == null ? null : Number(request.location.longitude),
    request_date: request.request_date,
    preferred_date: request.preferred_date,
    preferred_time_slot: request.preferred_time_slot,
    scheduling_notes: request.scheduling_notes,
    updated_at: request.updated_at,
    scheduled_date: null,
    scheduled_time: null,
    scheduled_time_slot: null,
    start_time: null,
    end_time: null,
    completed_date: null,
    technician_name: '',
    technician_contact: '',
    client_rating: null,
    client_feedback: '',
    reschedule_requested: false,
    reschedule_reason: '',
    warranty_status: 'not_applicable',
    warranty_period_days: null,
    warranty_start_date: null,
    warranty_end_date: null,
    warranty_notes: '',
    proof_media: [],
    completion_proof_images: [],
    completion_notes: '',
    installed_equipment: [],
    field_service_reports: [],
    inspection: null,
    maintenance_schedule: null,
    after_sales_cases: [],
    progress: buildProgress(requestStatus),
    progress_label: requestStatus === 'pending' ? 'Request under review' : 'Request received',
    progress_basis: 'request_status',
    progress_paused: false,
    progress_track: 'request',
    progress_track_label: 'Service request',
  };
};

const mergeRequestWithTicket = (serviceRequest, ticket) => {
  const requestStatus = normalizeStatus(serviceRequest.request_status || serviceRequest.status);
  const ticketStatus = normalizeStatus(ticket.status);
  const clientStatus = deriveClientStatus(requestStatus, ticketStatus);

  return {
    ...serviceRequest,
    ticket_id: ticket.id,
    has_ticket: true,
    workflow_stage: 'ticket',
    workflow_label: formatWorkflowLabel(true, clientStatus),
    request_source: ticket.request_source || serviceRequest.request_source,
    request_source_label: ticket.request_source_label || serviceRequest.request_source_label,
    status: clientStatus,
    ticket_status: ticketStatus,
    operational_status: ticketStatus,
    priority: ticket.priority || serviceRequest.priority,
    scheduled_date: ticket.scheduled_date,
    scheduled_time: ticket.scheduled_time,
    scheduled_time_slot: ticket.scheduled_time_slot,
    start_time: ticket.start_time,
    end_time: ticket.end_time,
    completed_date: ticket.completed_date,
    technician_name: clientTechnicianDisplayString(ticket),
    technician_contact: ticket.technician_contact || '',
    client_rating: ticket.client_rating,
    client_feedback: ticket.client_feedback,
    reschedule_requested: Boolean(ticket.reschedule_requested),
    reschedule_reason: ticket.reschedule_reason,
    warranty_status: ticket.warranty_status || 'not_applicable',
    warranty_period_days: ticket.warranty_period_days,
    warranty_start_date: ticket.warranty_start_date,
    warranty_end_date: ticket.warranty_end_date,
    warranty_notes: ticket.warranty_notes,
    proof_media: Array.isArray(ticket.inspection?.proof_media) ? ticket.inspection.proof_media : [],
    completion_proof_images: Array.isArray(ticket.completion_proof_images) ? ticket.completion_proof_images : [],
    completion_notes: ticket.completion_notes || '',
    installed_equipment: Array.isArray(ticket.installed_equipment) ? ticket.installed_equipment : [],
    field_service_reports: Array.isArray(ticket.field_service_reports) ? ticket.field_service_reports : [],
    inspection: ticket.inspection || null,
    maintenance_schedule: ticket.maintenance_schedule || null,
    after_sales_cases: Array.isArray(ticket.after_sales_cases) ? ticket.after_sales_cases : [],
    updated_at: ticket.updated_at || serviceRequest.updated_at,
    progress: Number.isFinite(Number(ticket.workflow_progress))
      ? Number(ticket.workflow_progress)
      : buildProgress(clientStatus),
    progress_label: ticket.workflow_progress_label || 'Current workflow stage',
    progress_basis: ticket.workflow_progress_basis || 'workflow_status',
    progress_paused: Boolean(ticket.workflow_progress_paused),
    progress_track: ticket.workflow_progress_track || 'service',
    progress_track_label: ticket.workflow_progress_track_label || 'Service job',
    // For the step tracker: the ticket's status as stored ("In Progress") and, when paused, the stage before the hold.
    ticket_status_label: ticket.status || '',
    progress_stage_status: ticket.workflow_progress_stage_status || '',
  };
};

// Same rule as the server: an open request can be dismissed until the technician is on the way
// or working on site (then the office has to do it).
const FIELD_OR_FINISHED_TICKET_STATUSES = ['navigating', 'arrived_on_site', 'in_progress', 'on_hold', 'completed', 'turned_over_accepted', 'cancelled'];
export const canClientDismissRequest = (request) => {
  if (!request) return false;
  const status = String(request.status || '').toLowerCase().replace(/\s+/g, '_');
  if (['completed', 'cancelled', 'canceled', 'rejected', 'closed'].includes(status) || request.rejected) return false;
  return !FIELD_OR_FINISHED_TICKET_STATUSES.includes(String(request.ticket_status || ''));
};

export const fetchClientRequests = async () => {
  try {
    const [requestArray, ticketArray] = await Promise.all([
      fetchAllPages('/services/service-requests/'),
      fetchAllPages('/services/service-tickets/'),
    ]);

    const requestMap = new Map(
      requestArray.map((request) => [String(request.id), normalizeServiceRequest(request)])
    );

    ticketArray.forEach((ticket) => {
      const ticketRequest = ticket.request_details || {};
      const requestId = ticketRequest.id ?? ticket.request;
      const requestKey = String(requestId);
      const existingRequest = requestMap.get(requestKey);
      const normalizedRequest = existingRequest || normalizeServiceRequest({
        ...ticketRequest,
        id: requestId,
      });

      requestMap.set(requestKey, mergeRequestWithTicket(normalizedRequest, ticket));
    });

    return [...requestMap.values()].sort((left, right) => {
      const rightTimestamp = new Date(right.updated_at || right.completed_date || right.request_date || 0).getTime();
      const leftTimestamp = new Date(left.updated_at || left.completed_date || left.request_date || 0).getTime();
      return rightTimestamp - leftTimestamp;
    });
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to load client requests.'));
  }
};

export const updateUserProfile = async (profileData) => {
  try {
    const hasFile = profileData?.profile_image instanceof File;
    const payload = hasFile ? new FormData() : profileData;

    if (hasFile) {
      Object.entries(profileData).forEach(([key, value]) => {
        if (value !== undefined && value !== null) {
          payload.append(key, value);
        }
      });
    }

    const { data } = await api.patch('/users/me/', payload, hasFile ? {
      headers: { 'Content-Type': 'multipart/form-data' }
    } : undefined);
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to update user profile.'));
  }
};

export const changePassword = async (passwordData) => {
  try {
    const { data } = await api.post('/users/change_password/', {
      current_password: passwordData.currentPassword,
      new_password: passwordData.newPassword
    });
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to change password.'));
  }
};

export const getMfaStatus = async () => {
  try {
    const { data } = await api.get('/users/mfa_status/');
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to load MFA status.'));
  }
};

export const startMfaSetup = async (currentPassword) => {
  try {
    const { data } = await api.post('/users/mfa_setup/', { current_password: currentPassword });
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to start MFA setup.'));
  }
};

export const confirmMfaSetup = async ({ currentPassword, setupToken, code }) => {
  try {
    const { data } = await api.post('/users/mfa_confirm/', {
      current_password: currentPassword,
      setup_token: setupToken,
      code,
    });
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to confirm MFA setup.'));
  }
};

export const disableMfa = async ({ currentPassword, code }) => {
  try {
    const { data } = await api.post('/users/mfa_disable/', {
      current_password: currentPassword,
      code,
    });
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to disable MFA.'));
  }
};

export const fetchRequestDetail = async (requestId, options = {}) => {
  try {
    const entityType = options.entityType || 'request';
    const requests = await fetchClientRequests();

    const matchers = {
      request: (item) => String(item.request_id) === String(requestId) || String(item.id) === String(requestId),
      ticket: (item) => String(item.ticket_id) === String(requestId),
      auto: (item) =>
        String(item.request_id) === String(requestId) ||
        String(item.ticket_id) === String(requestId) ||
        String(item.id) === String(requestId),
    };

    const matcher = matchers[entityType] || matchers.auto;
    const matchedRequest = requests.find(matcher);

    if (!matchedRequest) {
      throw new Error('Request not found.');
    }

    return matchedRequest;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to load request details.'));
  }
};

export const submitRequestRating = async (requestId, ratingData) => {
  try {
    const { data } = await api.post(`/services/service-tickets/${requestId}/submit_feedback/`, {
      rating: ratingData.rating,
      feedback: ratingData.feedback
    });
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to submit request rating.'));
  }
};

export const requestTicketReschedule = async (requestId, schedulingData) => {
  try {
    const { data } = await api.post(`/services/service-tickets/${requestId}/request_reschedule/`, schedulingData);
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to request a schedule change.'));
  }
};
