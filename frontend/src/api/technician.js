import { api, fetchAllPages, getApiErrorMessage } from './core';
import { isNetworkFailure, queueAction, registerOfflineAction, runOrQueue } from '../utils/offlineQueue';

const toNumericId = (value, fallback = null) => {
  const numericValue = Number(value);
  return Number.isFinite(numericValue) ? numericValue : fallback;
};

const toNumber = (value, fallback = null) => {
  const numericValue = Number(value);
  return Number.isFinite(numericValue) ? numericValue : fallback;
};

const normalizeInventoryReservation = (reservation) => ({
  ...reservation,
  reservationCode: reservation?.reservation_code || (reservation?.id != null ? `RSV-${String(reservation.id).padStart(6, '0')}` : ''),
  itemName: reservation?.item_name || reservation?.itemName || 'Equipment',
  itemSku: reservation?.item_sku || reservation?.itemSku || '',
  quantity: toNumericId(reservation?.quantity, 0),
  status: String(reservation?.status || 'pending').toLowerCase(),
  requiredDate: reservation?.required_date || reservation?.requiredDate || null,
  technicianName: reservation?.technician_name || reservation?.technicianName || ''
});

const normalizeInventoryItem = (item) => ({
  ...item,
  id: toNumericId(item?.id),
  name: item?.name || 'Equipment',
  sku: item?.sku || '',
  availableQuantity: toNumericId(item?.available_quantity ?? item?.availableQuantity, 0),
  quantity: toNumericId(item?.quantity, 0),
  reservedQuantity: toNumericId(item?.reserved_quantity ?? item?.reservedQuantity, 0),
  status: item?.status || 'available'
});

const normalizeTechnicianJob = (job) => ({
  ...job,
  crewMembers: Array.isArray(job?.crew_members)
    ? job.crew_members.map((member) => ({
        ...member,
        name: member?.name || member?.username || 'Technician'
      }))
    : [],
  service: job.service || job.service_type || job.serviceType || 'Service',
  serviceType: job.service_type || job.serviceType || job.service || 'Service',
  serviceTypes: (Array.isArray(job?.service_types) ? job.service_types : []).map((serviceType) => ({
    id: toNumericId(serviceType?.id),
    name: serviceType?.name || 'Service',
    estimatedDurationMinutes: toNumber(serviceType?.estimated_duration_minutes ?? serviceType?.estimatedDurationMinutes, 0),
    procedures: Array.isArray(serviceType?.procedures) ? serviceType.procedures : [],
    requiredEquipment: Array.isArray(serviceType?.required_equipment) ? serviceType.required_equipment : [],
    inspectionProcedures: Array.isArray(serviceType?.inspection_procedures) ? serviceType.inspection_procedures : [],
  })),
  ticketId: toNumericId(job.id, toNumericId(job.ticketId, toNumericId(job.ticket_id))),
  ticketType: job.ticket_type || job.ticketType || 'installation',
  ticketCode: job.ticket_id || (job.id != null ? `TKT-${String(job.id).padStart(4, '0')}` : ''),
  scheduledDate: job.scheduledDate || job.scheduled_date,
  scheduledTime: job.scheduled_time || job.scheduledTime || null,
  scheduledTimeSlot: job.scheduled_time_slot || job.scheduledTimeSlot || '',
  estimatedDurationMinutes: toNumber(job?.estimated_duration_minutes ?? job?.estimatedDurationMinutes, 0),
  requestDescription: job?.request_description || job?.requestDescription || '',
  completedDate: job.completed_date || job.completedDate || null,
  address: job.address || job.location || '',
  location: job.location || job.address || '',
  latitude: toNumber(job.latitude),
  longitude: toNumber(job.longitude),
  status: String(job.status || '').toLowerCase().replace(/\s+/g, '_'),
  requestSource: job.request_source || job.requestSource || 'client_portal',
  requestSourceLabel: job.request_source_label || job.requestSourceLabel || 'Client Portal',
  assignmentRole: job.assignment_role || job.assignmentRole || 'lead',
  leadTechnician: job.lead_technician || job.technician || '',
  inventoryReservations: Array.isArray(job?.inventory_reservations)
    ? job.inventory_reservations.map(normalizeInventoryReservation)
    : [],
  checklistCompleted: Boolean(job?.checklist_completed ?? job?.checklistCompleted),
  checklistCompletedAt: job?.checklist_completed_at || job?.checklistCompletedAt || null,
  checklistTotalSteps: toNumericId(job?.checklist_total_steps ?? job?.checklistTotalSteps, 0),
  checklistCompletedSteps: toNumericId(job?.checklist_completed_steps ?? job?.checklistCompletedSteps, 0),
  completionProofImages: Array.isArray(job?.completion_proof_images)
    ? job.completion_proof_images
    : (Array.isArray(job?.completionProofImages) ? job.completionProofImages : []),
  completionNotes: job?.completion_notes || job?.completionNotes || '',
  inspection: job?.inspection || null,
  maintenanceSchedule: job?.maintenance_schedule || job?.maintenanceSchedule || null,
  afterSalesCases: Array.isArray(job?.after_sales_cases)
    ? job.after_sales_cases
    : (Array.isArray(job?.afterSalesCases) ? job.afterSalesCases : []),
  warrantyStatus: job?.warranty_status || job?.warrantyStatus || 'not_applicable',
  warrantyStartDate: job?.warranty_start_date || job?.warrantyStartDate || null,
  warrantyEndDate: job?.warranty_end_date || job?.warrantyEndDate || null,
  warrantyNotes: job?.warranty_notes || job?.warrantyNotes || '',
  clientRating: job?.client_rating ?? job?.clientRating ?? null,
  clientFeedback: job?.client_feedback || job?.clientFeedback || '',
  installedEquipment: Array.isArray(job?.installed_equipment) ? job.installed_equipment : [],
  fieldServiceReports: Array.isArray(job?.field_service_reports) ? job.field_service_reports : [],
  generatedDocuments: Array.isArray(job?.generated_documents) ? job.generated_documents : [],
  startTime: job?.start_time || job?.startTime || null,
  endTime: job?.end_time || job?.endTime || null,
  durationMinutes: toNumber(job?.duration_minutes ?? job?.durationMinutes),
  crewSummary: Array.isArray(job?.crew_members)
    ? job.crew_members.map((member) => member?.name || member?.username || 'Technician').join(', ')
    : ''
});

export const fetchTechnicianJobs = async (techName) => {
  try {
    const { data } = await api.get('/technician/jobs/', { params: { techName } });
    const jobArray = Array.isArray(data) ? data : (Array.isArray(data?.results) ? data.results : []);
    return Array.isArray(jobArray) ? jobArray.map(normalizeTechnicianJob) : [];
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to load technician jobs.'));
  }
};

export const fetchTechnicianJob = async (ticketId) => {
  try {
    const { data } = await api.get(`/technician/jobs/${ticketId}/`);
    return normalizeTechnicianJob(data);
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to load technician job details.'));
  }
};

export const startJobNavigation = async (ticketId) => {
  try {
    const { data } = await api.post(`/technician/jobs/${ticketId}/start-navigation/`, {});
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to record navigation start.'));
  }
};

// ── Offline field recording (utils/offlineQueue.js) ──
// These field actions are saved on the phone when there is no signal and sent later. Each "...Now"
// function sends immediately and throws the raw API error, so the queue can tell "no network" from
// "refused by the server".
const jobStatusKey = async (ticketId) => {
  const { data } = await api.get(`/technician/jobs/${ticketId}/`);
  return String(data?.status || '').toLowerCase().replace(/[\s/]+/g, '_');
};
const reachedAny = (...statuses) => async (ticketId) => statuses.includes(await jobStatusKey(ticketId));
const AFTER_ARRIVAL = ['arrived_on_site', 'in_progress', 'on_hold', 'inspection_completed', 'completed', 'turned_over_accepted'];

const markTechnicianArrivalNow = async (ticketId, { latitude = null, longitude = null } = {}) => {
  const payload = {};
  if (latitude !== null && latitude !== undefined) payload.latitude = latitude;
  if (longitude !== null && longitude !== undefined) payload.longitude = longitude;
  const { data } = await api.post(`/technician/jobs/${ticketId}/arrive/`, payload);
  return data;
};
registerOfflineAction('arrive', markTechnicianArrivalNow, reachedAny(...AFTER_ARRIVAL));

export const markTechnicianArrival = async (ticketId, position = {}) => {
  try {
    return await runOrQueue({ type: 'arrive', ticketId, args: [ticketId, position], label: 'Arrival' });
  } catch (error) {
    const wrapped = new Error(getApiErrorMessage(error, 'Unable to mark arrival.'));
    // Keep the server's details (distance_meters, radius_meters) so the page can explain them.
    wrapped.data = error?.response?.data || null;
    throw wrapped;
  }
};

export const fetchTechnicianInventoryItems = async () => {
  try {
    const itemArray = await fetchAllPages('/inventory/items/');
    return itemArray.map(normalizeInventoryItem);
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to load inventory equipment.'));
  }
};

export const requestAdditionalEquipment = async (jobId, { itemId, quantity, items, notes = '', pauseJob = false }) => {
  try {
    const payload = { notes, pause_job: Boolean(pauseJob) };
    if (Array.isArray(items)) {
      payload.items = items.map((item) => ({
        item_id: item.itemId ?? item.item_id ?? item.id,
        quantity: item.quantity
      }));
    } else {
      payload.item_id = itemId;
      payload.quantity = quantity;
    }

    const { data } = await api.post(`/services/service-tickets/${jobId}/request_parts/`, {
      ...payload
    });
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to request additional equipment.'));
  }
};

export const fetchTechnicianSchedule = async (techName, options = {}) => {
  try {
    const params = { techName };
    if (options.start) params.start = options.start;
    if (options.end) params.end = options.end;
    if (options.showCompleted) params.show_completed = '1';
    const { data } = await api.get('/technician/schedule/', { params });
    // { jobs, day_notes }: the jobs plus what to know about each day (days off, holidays, closures).
    const scheduleArray = Array.isArray(data) ? data : (Array.isArray(data?.jobs) ? data.jobs : (Array.isArray(data?.results) ? data.results : []));
    return {
      jobs: scheduleArray.map(normalizeTechnicianJob),
      dayNotes: data && typeof data.day_notes === 'object' && !Array.isArray(data.day_notes) ? data.day_notes : {},
    };
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to load technician schedule.'));
  }
};

export const fetchTechnicianDashboard = async (techName) => {
  try {
    const { data } = await api.get('/technician/dashboard/', { params: { techName } });
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to load technician dashboard.'));
  }
};

export const fetchTechnicianProfile = async (techName) => {
  try {
    const { data } = await api.get('/technician/profile/', { params: { techName } });
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to load technician profile.'));
  }
};

export const updateTechnicianProfile = async (techNameOrPayload, updates) => {
  try {
    const resolvedUpdates = typeof techNameOrPayload === 'object' ? techNameOrPayload.updates : updates;
    const { data } = await api.put('/technician/profile/', resolvedUpdates);
    return data;
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to update technician profile.'));
  }
};

export const fetchTechnicianHistory = async (techName, filters = {}) => {
  try {
    const params = { techName };
    if (filters.search) params.search = filters.search;
    if (filters.dateFrom) params.date_from = filters.dateFrom;
    if (filters.dateTo) params.date_to = filters.dateTo;
    if (filters.page) params.page = filters.page;
    if (filters.pageSize) params.page_size = filters.pageSize;
    const { data } = await api.get('/technician/history/', { params });
    const historyArray = Array.isArray(data) ? data : (Array.isArray(data?.results) ? data.results : []);
    return {
      total: Array.isArray(data) ? historyArray.length : Number(data?.total || 0),
      page: Array.isArray(data) ? 1 : Number(data?.page || 1),
      pageSize: Array.isArray(data) ? historyArray.length : Number(data?.page_size || filters.pageSize || 10),
      totalPages: Array.isArray(data) ? 1 : Number(data?.total_pages || 1),
      summary: data?.summary || null,
      results: Array.isArray(historyArray) ? historyArray.map(normalizeTechnicianJob) : [],
    };
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to load technician history.'));
  }
};

const STATUS_DONE = {
  in_progress: ['in_progress', 'inspection_completed', 'completed', 'turned_over_accepted'],
  on_hold: ['on_hold'],
  completed: ['completed', 'turned_over_accepted'],
};
registerOfflineAction(
  'job_status',
  (...args) => updateJobStatusNow(...args),
  async (ticketId, _jobId, status) => (STATUS_DONE[status] || []).includes(await jobStatusKey(ticketId)),
);
const STATUS_LABELS = { in_progress: 'Start job', on_hold: 'Put on hold', completed: 'Finish job' };

export const updateJobStatus = async (jobId, status, notes = '', images = [], inventoryUsage = null) => {
  try {
    return await runOrQueue({
      type: 'job_status', ticketId: jobId, args: [jobId, status, notes, images, inventoryUsage],
      label: STATUS_LABELS[status] || 'Status change',
    });
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to update job status.'));
  }
};

const updateJobStatusNow = async (jobId, status, notes = '', images = [], inventoryUsage = null) => {
  {
    if (status === 'completed') {
      // Completion photos travel as real files so the server validates and stores them, instead of
      // embedding megabytes of base64 text that exceed the request limit for normal phone photos.
      const form = new FormData();
      form.append('status', status);
      form.append('completion_notes', notes || '');
      images.forEach((image) => {
        if (image instanceof File) form.append('completion_photo_files', image);
        else if (image) form.append('completion_proof_images', String(image));
      });
      if (inventoryUsage) form.append('inventory_usage', JSON.stringify(inventoryUsage));
      const { data } = await api.post(`/technician/jobs/${jobId}/status/`, form);
      return data;
    }

    const payload = { status };
    if (status === 'on_hold') {
      payload.reason = notes;
    }

    const { data } = await api.post(`/technician/jobs/${jobId}/status/`, payload);
    return data;
  }
};

registerOfflineAction('checklist', (...args) => submitChecklistNow(...args));

export const submitChecklist = async (checklist) => {
  try {
    return await runOrQueue({
      type: 'checklist', ticketId: checklist?.ticketId || checklist?.jobId, args: [checklist], label: 'Job checklist',
    });
  } catch (error) {
    throw new Error(getApiErrorMessage(error, 'Unable to submit checklist.'));
  }
};

const submitChecklistNow = async (checklist) => {
  {
    const formData = new FormData();
    const {
      photos = [],
      videos = [],
      proof_media,
      ...rest
    } = checklist;

    for (const [key, value] of Object.entries(rest)) {
      if (value === undefined || value === null || value === '') {
        continue;
      }

      if (typeof value === 'object') {
        formData.append(key, JSON.stringify(value));
      } else if (typeof value === 'boolean') {
        formData.append(key, value ? 'true' : 'false');
      } else {
        formData.append(key, String(value));
      }
    }

    if (proof_media !== undefined && proof_media !== null) {
      formData.append('proof_media', JSON.stringify(proof_media));
    }

    for (const photo of photos) {
      if (photo instanceof File) {
        formData.append('photo_files', photo);
      } else if (photo !== undefined && photo !== null && photo !== '') {
        formData.append('photos', String(photo));
      }
    }

    for (const video of videos) {
      if (video instanceof File) {
        formData.append('video_files', video);
      } else if (video !== undefined && video !== null && video !== '') {
        formData.append('videos', String(video));
      }
    }

    const { data } = await api.post('/checklist/', formData);
    return data;
  }
};

registerOfflineAction(
  'inspection_report',
  (...args) => submitInspectionChecklistNow(...args),
  reachedAny('inspection_completed'),
);

export const submitInspectionChecklist = async (ticketId, checklistData) => {
  // The photo callback cannot be saved on the phone; it only matters for an immediate send.
  const { onPhotosUploaded: _callback, ...savable } = checklistData || {};
  try {
    return await submitInspectionChecklistNow(ticketId, checklistData);
  } catch (error) {
    if (isNetworkFailure(error)) return queueAction('inspection_report', ticketId, [ticketId, savable], 'Inspection report');
    throw new Error(getApiErrorMessage(error, 'Unable to submit inspection checklist.'));
  }
};

const submitInspectionChecklistNow = async (ticketId, checklistData) => {
  {
    const payload = {
      ticket: ticketId,
      // Service-specific checks; the general checks travel as their own fields below.
      checklist_items: Array.isArray(checklistData.serviceChecks)
        ? checklistData.serviceChecks.map((check) => ({
            service_type_id: check.serviceTypeId,
            title: check.title,
            answer: check.answer,
            notes: check.answer === false ? String(check.notes || '').trim() : '',
          }))
        : [],
    };
    
    // General Assessment fields
    if (checklistData.siteAccessible !== undefined) payload.site_accessible = checklistData.siteAccessible;
    if (checklistData.siteAccessibleNotes) payload.site_accessible_notes = checklistData.siteAccessibleNotes;
    if (checklistData.electricalAdequate !== undefined) payload.electrical_adequate = checklistData.electricalAdequate;
    if (checklistData.electricalNotes) payload.electrical_notes = checklistData.electricalNotes;
    if (checklistData.safetyEquipmentPresent !== undefined) payload.safety_equipment_present = checklistData.safetyEquipmentPresent;
    if (checklistData.safetyHazards) payload.safety_hazards = checklistData.safetyHazards;
    if (checklistData.recommendation) payload.recommendation = checklistData.recommendation;
    
    if (checklistData.notes) payload.additional_notes = checklistData.notes;
    
    // Resume an incomplete inspection instead of failing on the ticket's
    // one-to-one checklist constraint after a temporary upload/network error.
    const { data: existingResponse } = await api.get('/services/inspections/', {
      params: { ticket: ticketId },
    });
    const existingInspections = Array.isArray(existingResponse)
      ? existingResponse
      : existingResponse?.results || [];
    const existingInspection = existingInspections.find((inspection) => !inspection.is_completed);
    const { data } = existingInspection
      ? await api.patch(`/services/inspections/${existingInspection.id}/`, payload)
      : await api.post('/services/inspections/', payload);
    
    // The page leaves out photos already on the ticket, so a retry after a failed last step does not upload them twice.
    if (checklistData.photos && checklistData.photos.length > 0) {
      const photoFormData = new FormData();
      for (const photo of checklistData.photos) {
        photoFormData.append('photo_files', photo);
      }
      // Let Axios/the browser add the multipart boundary. Supplying only the
      // media type can make Django receive the request with no parsed files.
      await api.post(`/services/service-tickets/${ticketId}/upload_photos/`, photoFormData);
      checklistData.onPhotosUploaded?.();
    }

    if (data && data.id) {
      await api.post(`/services/inspections/${data.id}/complete/`);
    }

    return data;
  }
};
