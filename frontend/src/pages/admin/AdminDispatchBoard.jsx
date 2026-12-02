import { useEffect, useState } from 'react';
import { FiUser, FiAlertCircle, FiArrowRight, FiFilter, FiCheckCircle, FiClipboard, FiRefreshCw, FiX } from 'react-icons/fi';
import Layout from '../../components/layout/Layout';
import StatusBadge from '../../components/ui/StatusBadge';
import ConfirmationDialog from '../../components/shared/ConfirmationDialog';
import SLABadge, { formatSlaSummary } from '../../components/ui/SLABadge';
import { formatClientId, formatRoleId, formatTechnicianId, formatTicketId } from '../../utils/roleIds';
import { queueActionLabel } from '../../utils/dashboardHelpers';
import {
  assignTechnician,
  autoAssignTechnician,
  fetchAdminTechnicians,
  fetchInventory,
  fetchServiceInventoryRequirements,
  fetchServiceTicketSummary,
  fetchServiceTypes,
  fetchServiceTickets
} from '../../api/api';

const normalizeSkillValue = (value) => String(value || '').toLowerCase().replace(/\s+/g, '_');

const formatAssignedAt = (value) => {
  if (!value) {
    return '-';
  }

  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return '-';
  }

  return date.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit'
  });
};

const technicianMatchesSkill = (technician, filterSkill) => {
  if (filterSkill === 'all') {
    return true;
  }

  const technicianSkills = [
    technician.skill,
    ...(Array.isArray(technician.skills) ? technician.skills : [])
  ]
    .map(normalizeSkillValue)
    .filter(Boolean);

  return technicianSkills.includes(normalizeSkillValue(filterSkill));
};

// A request can hold several services; fall back to the main service for older tickets.
const getTicketServiceTypeIds = (ticket) => {
  const ids = (Array.isArray(ticket?.serviceItems) ? ticket.serviceItems : [])
    .map((item) => Number(item?.service_type))
    .filter(Boolean);
  if (ids.length) return [...new Set(ids)];
  return ticket?.serviceTypeId ? [Number(ticket.serviceTypeId)] : [];
};

const getTicketServiceNames = (ticket) => {
  const names = new Map();
  (Array.isArray(ticket?.serviceItems) ? ticket.serviceItems : []).forEach((item) => {
    if (item?.service_type && item?.service_type_name) names.set(Number(item.service_type), item.service_type_name);
  });
  if (!names.size && ticket?.serviceTypeId) names.set(Number(ticket.serviceTypeId), ticket.service || 'Service');
  return names;
};

const technicianMatchesService = (technician, serviceTypeId, serviceTypeName = '') => {
  if (!serviceTypeId) {
    return true;
  }

  const normalizedServiceName = normalizeSkillValue(serviceTypeName);
  return Array.isArray(technician.skillDetails) && technician.skillDetails.some((skill) => (
    Number(skill.service_type) === Number(serviceTypeId) ||
    (normalizedServiceName && normalizeSkillValue(skill.service_type_name) === normalizedServiceName) ||
    normalizeSkillValue(skill.service_type_name) === 'general_services'
  ));
};

const getTechnicianSkillLabel = (technician, serviceTypeId, serviceTypeName = '') => {
  const normalizedServiceName = normalizeSkillValue(serviceTypeName);
  const matchingSkill = (Array.isArray(technician.skillDetails) ? technician.skillDetails : []).find((skill) => (
    Number(skill.service_type) === Number(serviceTypeId) ||
    (normalizedServiceName && normalizeSkillValue(skill.service_type_name) === normalizedServiceName) ||
    normalizeSkillValue(skill.service_type_name) === 'general_services'
  ));
  return matchingSkill?.service_type_name || serviceTypeName || 'No matching service skill';
};

const getDispatchPresence = (technician) => {
  if (!technician.active) {
    return {
      status: 'inactive',
      description: 'Account is inactive and cannot receive assignments.'
    };
  }
  if (technician.isOnline) {
    return {
      status: 'online',
      description: 'Technician portal connected recently.'
    };
  }
  return {
    status: 'offline',
    description: technician.isAvailable
      ? 'Offline with no active job. Can be scheduled, but is not connected now.'
      : 'Offline and currently assigned to active work.'
  };
};

const getDispatchSortRank = (technician) => {
  if (!technician.active) return 4;
  if (technician.isAvailable) return technician.isOnline ? 0 : 1;
  return technician.isOnline ? 2 : 3;
};

const sortByDispatchUrgency = (firstTicket, secondTicket) => {
  if (firstTicket.isMissedDispatch !== secondTicket.isMissedDispatch) {
    return firstTicket.isMissedDispatch ? -1 : 1;
  }
  return new Date(firstTicket.scheduledDate || 0) - new Date(secondTicket.scheduledDate || 0);
};

export default function AdminDispatchBoard() {
  const [currentPage, setCurrentPage] = useState(1);
  const ITEMS_PER_PAGE = 10;
  const [tickets, setTickets] = useState([]);
  const [technicians, setTechnicians] = useState([]);
  const [serviceTypes, setServiceTypes] = useState([]);
  const [inventoryItems, setInventoryItems] = useState([]);
  const [materialTemplates, setMaterialTemplates] = useState([]);
  const [filterSkill, setFilterSkill] = useState('all');
  const [selectedTicket, setSelectedTicket] = useState(null);
  const [selectedTech, setSelectedTech] = useState(null);
  const [selectedCrewIds, setSelectedCrewIds] = useState([]);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [assignmentInsight, setAssignmentInsight] = useState('');
  const [ticketSummary, setTicketSummary] = useState(null);
  const [equipmentPlan, setEquipmentPlan] = useState([]);
  const [isSubmitting, setIsSubmitting] = useState(false);
  // Find Best Match picks a lead only: the server clears crew and reserves the service's standard
  // equipment. Ask before discarding a crew or an equipment plan the operator changed.
  const [equipmentPlanEdited, setEquipmentPlanEdited] = useState(false);
  const [confirmBestMatch, setConfirmBestMatch] = useState(false);
  // An inspection-first ticket is an inspection visit before its inspection (or while a held
  // inspection visit waits). After the office decision the ticket becomes an installation, so
  // Ready for Service, Awaiting Materials, and a held installation are dispatched as service work.
  const selectedTicketIsInspection = Boolean(
    selectedTicket?.requiresSiteInspection
      && (
        ['not_started', 'for_inspection'].includes(selectedTicket.status)
        || (
          selectedTicket.ticketType === 'inspection'
          && !['inspection_completed', 'ready_for_service', 'awaiting_materials'].includes(selectedTicket.status)
        )
      )
  );

  const loadData = async () => {
    try {
      const [ticketData, technicianData, requirementData, inventoryData, summaryData] = await Promise.all([
        fetchServiceTickets({ queue: 'active' }),
        fetchAdminTechnicians(),
        fetchServiceInventoryRequirements(),
        fetchInventory(),
        fetchServiceTicketSummary()
      ]);
      const serviceTypeData = await fetchServiceTypes();
      setTickets(ticketData);
      setTechnicians(technicianData);
      setServiceTypes(serviceTypeData);
      setInventoryItems(inventoryData);
      setMaterialTemplates(requirementData);
      setTicketSummary(summaryData);
      setError('');
    } catch (err) {
      setTickets([]);
      setTechnicians([]);
      setServiceTypes([]);
      setInventoryItems([]);
      setMaterialTemplates([]);
      setTicketSummary(null);
      setError(err.message || 'Unable to load dispatch data.');
    }
  };

  useEffect(() => {
    loadData();
  }, []);

  useEffect(() => {
    let active = true;
    const refreshTechnicianPresence = async () => {
      if (document.visibilityState === 'hidden') return;
      try {
        const technicianData = await fetchAdminTechnicians();
        if (active) setTechnicians(technicianData);
      } catch {
        // Keep the last known directory during a transient refresh failure.
      }
    };
    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') refreshTechnicianPresence();
    };

    const intervalId = window.setInterval(refreshTechnicianPresence, 30_000);
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      active = false;
      window.clearInterval(intervalId);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, []);

  useEffect(() => {
    if (!selectedTicket) {
      setSelectedTech(null);
      setSelectedCrewIds([]);
      setEquipmentPlan([]);
    }
  }, [selectedTicket]);

  useEffect(() => {
    setSelectedTech((currentTech) => {
      if (!currentTech) return currentTech;
      return technicians.find((tech) => tech.id === currentTech.id) || currentTech;
    });
  }, [technicians]);

  useEffect(() => {
    setEquipmentPlanEdited(false);
    if (!selectedTicket) {
      setEquipmentPlan([]);
      return;
    }

    if (selectedTicketIsInspection) {
      setEquipmentPlan([]);
      return;
    }

    const pendingReservations = Array.isArray(selectedTicket.inventoryReservations)
      ? selectedTicket.inventoryReservations.filter((reservation) => reservation.status === 'pending')
      : [];

    if (pendingReservations.length > 0) {
      setEquipmentPlan(pendingReservations.map((reservation) => ({
        item: Number(reservation.item || reservation.item_id),
        quantity: String(reservation.quantity || 1)
      })).filter((reservation) => reservation.item));
      return;
    }

    // Every service on the request contributes its standard equipment; an item needed by two
    // services becomes one row with the quantities added together.
    const serviceIds = new Set(getTicketServiceTypeIds(selectedTicket));
    const quantityByItem = new Map();
    materialTemplates
      .filter((requirement) => serviceIds.has(Number(requirement.service_type)) && requirement.auto_reserve !== false)
      .forEach((requirement) => {
        const itemId = Number(requirement.item);
        if (!itemId) return;
        quantityByItem.set(itemId, (quantityByItem.get(itemId) || 0) + Number(requirement.quantity || 1));
      });
    setEquipmentPlan([...quantityByItem].map(([item, quantity]) => ({ item, quantity: String(quantity) })));
  }, [selectedTicket, selectedTicketIsInspection, materialTemplates]);

  const selectLeadTechnician = (tech) => {
    setSelectedTech(tech);
    setSelectedCrewIds((currentCrewIds) => currentCrewIds.filter((crewId) => crewId !== tech.id));
  };

  const selectTicketForAssignment = (ticket) => {
    const assignedLead = technicians.find((tech) => tech.id === ticket.assignedTechnicianId) || null;
    setSelectedTicket(ticket);
    setSelectedTech(assignedLead);
    setSelectedCrewIds(
      Array.isArray(ticket.crewMembers)
        ? ticket.crewMembers.map((member) => member.id)
        : []
    );
  };

  const toggleCrewMember = (techId) => {
    if (selectedTech?.id === techId) {
      return;
    }

    setSelectedCrewIds((currentCrewIds) =>
      currentCrewIds.includes(techId)
        ? currentCrewIds.filter((crewId) => crewId !== techId)
        : [...currentCrewIds, techId]
    );
  };

  const assignTicket = async () => {
    if (!selectedTicket || !selectedTech) {
      setMessage('Select both a ticket and technician');
      return;
    }

    setIsSubmitting(true);

    try {
      const selectedCrew = technicians.filter((tech) => selectedCrewIds.includes(tech.id));
      await assignTechnician({
        ticketId: selectedTicket.id,
        technicianId: selectedTech.id,
        crewIds: selectedCrewIds,
        // Services that require a site inspection are dispatched as an
        // inspection visit until the inspection has been reviewed.
        dispatchStage: selectedTicketIsInspection ? 'inspection' : 'service',
        equipmentReservations: (selectedTicketIsInspection ? [] : equipmentPlan)
          .map((entry) => ({
            item: entry.item,
            quantity: Number(entry.quantity || 0)
          }))
          .filter((entry) => entry.item && entry.quantity > 0)
      });
      await loadData();
      setMessage(
        `${selectedTicket.assignedTechnicianId ? 'Updated assignment for' : 'Assigned'} ${selectedTicket.service} (${formatTicketId(selectedTicket.id)}) to ${selectedTech.name}${
          selectedCrew.length ? ` with crew: ${selectedCrew.map((tech) => tech.name).join(', ')}` : ''
        }.`
      );
      setAssignmentInsight('');
      setSelectedTicket(null);
      setSelectedTech(null);
      setSelectedCrewIds([]);
      setEquipmentPlan([]);
      setTimeout(() => setMessage(''), 3000);
    } catch (err) {
      setError(err.message || 'Assignment failed.');
      // Refusals (deposit, skills, conflicts) need time to read.
      setTimeout(() => setError(''), 8000);
    } finally {
      setIsSubmitting(false);
    }
  };

  const editAssignment = (ticket) => {
    selectTicketForAssignment(ticket);
    setMessage('');
    setError('');
    window.setTimeout(() => {
      document.getElementById('assignment-control')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 0);
  };

  const requestBestMatch = () => {
    if (!selectedTicket) return;
    if (selectedCrewIds.length > 0 || (equipmentPlanEdited && !selectedTicketIsInspection)) {
      setConfirmBestMatch(true);
      return;
    }
    autoAssignTicket();
  };

  const autoAssignTicket = async () => {
    setConfirmBestMatch(false);
    if (!selectedTicket) {
      setMessage('Select a job before auto-assigning.');
      return;
    }

    setIsSubmitting(true);
    try {
      const result = await autoAssignTechnician({ ticketId: selectedTicket.id });
      await loadData();
      const technicianName = technicians.find((tech) => Number(tech.id) === Number(result.technician?.id))?.name
        || result.technician?.username
        || 'technician';
      setMessage(`Auto-assigned ${formatTicketId(selectedTicket.id)} to ${technicianName}.`);
      setAssignmentInsight(result.assignment_summary || '');
      setSelectedTicket(null);
      setSelectedTech(null);
      setSelectedCrewIds([]);
      setTimeout(() => setMessage(''), 3000);
    } catch (err) {
      setError(err.message || 'Auto-assignment failed.');
      // Same reading time as manual-assignment refusals.
      setTimeout(() => setError(''), 8000);
      setAssignmentInsight('');
    } finally {
      setIsSubmitting(false);
    }
  };

  const dispatchableTickets = tickets
    .filter((ticket) => !ticket.assignedTechnicianId && ['not_started', 'for_inspection', 'ready_for_service', 'awaiting_materials', 'on_hold'].includes(ticket.status))
    .sort(sortByDispatchUrgency);
  const missedDispatchTickets = dispatchableTickets.filter((ticket) => ticket.isMissedDispatch);
  const assignedTickets = tickets
    .filter((ticket) => ticket.assignedTechnicianId && !['completed', 'cancelled'].includes(ticket.status))
    .sort((firstTicket, secondTicket) => new Date(secondTicket.assignedAt || 0) - new Date(firstTicket.assignedAt || 0));
  const totalPages = Math.ceil(assignedTickets.length / ITEMS_PER_PAGE);
  // Keep the page in range when assignments finish or are removed after a refresh.
  useEffect(() => {
    if (currentPage > Math.max(1, totalPages)) setCurrentPage(Math.max(1, totalPages));
  }, [currentPage, totalPages]);

const paginatedAssignedTickets = assignedTickets.slice(
  (currentPage - 1) * ITEMS_PER_PAGE,
  currentPage * ITEMS_PER_PAGE
);
  const skillOptions = [
    { value: 'all', label: 'All Skills' },
    ...serviceTypes.map((serviceType) => ({
      value: `service:${serviceType.id}`,
      label: serviceType.name
    }))
  ];
  const filterServiceTypeId = String(filterSkill).startsWith('service:')
    ? Number(String(filterSkill).replace('service:', ''))
    : null;
  const filterServiceTypeName = filterServiceTypeId
    ? serviceTypes.find((serviceType) => Number(serviceType.id) === filterServiceTypeId)?.name || ''
    : '';
  const filteredTechs = technicians.filter((tech) => (
    filterServiceTypeId
      ? technicianMatchesService(tech, filterServiceTypeId, filterServiceTypeName)
      : technicianMatchesSkill(tech, filterSkill)
  ));
  const serviceMatchedTechs = (selectedTicket
    ? filteredTechs.filter((tech) => technicianMatchesService(tech, selectedTicket.serviceTypeId, selectedTicket.service))
    : filteredTechs
  ).sort((firstTech, secondTech) => getDispatchSortRank(firstTech) - getDispatchSortRank(secondTech));
  const selectedCrew = technicians.filter((tech) => selectedCrewIds.includes(tech.id));
  const selectedServiceIds = getTicketServiceTypeIds(selectedTicket);
  const selectedServiceNames = getTicketServiceNames(selectedTicket);
  const selectedServiceMaterials = selectedTicket
    ? materialTemplates.filter((requirement) => selectedServiceIds.includes(Number(requirement.service_type)))
    : [];
  const hasSeveralServices = selectedServiceIds.length > 1;
  // Which of this ticket's services list an item as standard equipment (for the row tag).
  const servicesNeedingItem = (itemId) => selectedServiceMaterials
    .filter((requirement) => Number(requirement.item) === Number(itemId))
    .map((requirement) => selectedServiceNames.get(Number(requirement.service_type)) || requirement.service_type_name || 'Service')
    .filter((name, index, names) => names.indexOf(name) === index);
  const selectedTicketReservations = Array.isArray(selectedTicket?.inventoryReservations)
    ? selectedTicket.inventoryReservations.filter((reservation) => reservation.status !== 'cancelled')
    : [];
  const pendingTicketReservations = selectedTicketReservations.filter((reservation) => reservation.status === 'pending');
  const selectedEquipmentItems = equipmentPlan
    .map((entry) => ({
      ...entry,
      itemDetails: inventoryItems.find((item) => Number(item.id) === Number(entry.item))
    }))
    .filter((entry) => entry.item);
  const selectedEquipmentIds = new Set(equipmentPlan.map((entry) => Number(entry.item)).filter(Boolean));
  const nextEquipmentItem = inventoryItems.find((item) => (
    !selectedEquipmentIds.has(Number(item.id))
    && Number(item.available_quantity ?? item.availableQuantity ?? item.quantity ?? 0) > 0
  ));
  const equipmentPlanValid = equipmentPlan.every((entry) => (
    Number(entry.item) > 0 && Number.isInteger(Number(entry.quantity)) && Number(entry.quantity) > 0
  ));
  const completedTicketReservations = selectedTicketReservations.filter((reservation) => reservation.status !== 'pending');

  const addEquipmentPlanRow = () => {
    if (!nextEquipmentItem) {
      setMessage(inventoryItems.length
        ? 'Every in-stock inventory item is already in this plan.'
        : 'Add inventory items before building an equipment plan.');
      return;
    }
    setEquipmentPlanEdited(true);
    setEquipmentPlan((currentPlan) => [...currentPlan, { item: Number(nextEquipmentItem.id), quantity: '1' }]);
  };

  const updateEquipmentPlanRow = (index, updates) => {
    setEquipmentPlanEdited(true);
    setEquipmentPlan((currentPlan) => currentPlan.map((entry, entryIndex) => (
      entryIndex === index ? { ...entry, ...updates } : entry
    )));
  };

  const removeEquipmentPlanRow = (index) => {
    setEquipmentPlanEdited(true);
    setEquipmentPlan((currentPlan) => currentPlan.filter((_, entryIndex) => entryIndex !== index));
  };
  const activeQueueCount = ticketSummary?.activeQueue ?? tickets.filter((ticket) => !['completed', 'cancelled'].includes(ticket.status)).length;
  const unassignedActiveCount = ticketSummary?.unassignedActive ?? tickets.filter((ticket) => !ticket.assignedTech && !['completed', 'cancelled'].includes(ticket.status)).length;
  const missedDispatchCount = ticketSummary?.missedDispatch ?? missedDispatchTickets.length;
  const dispatchableCount = ticketSummary?.dispatchable ?? dispatchableTickets.length;
  const assignedActiveCount = ticketSummary?.assignedActive ?? assignedTickets.length;
  const canSubmitAssignment = Boolean(selectedTicket && selectedTech && equipmentPlanValid && !isSubmitting);
  const workflowStep = !selectedTicket ? 1 : !selectedTech ? 2 : 3;

  return (
    <Layout>
      <div className="space-y-5">
        <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="text-sm font-semibold text-slate-900">Dispatch workflow</p>
            <p className="mt-0.5 text-xs text-slate-500">Assign eligible tickets, reserve equipment, and manage technician teams.</p>
          </div>
          <button
            type="button"
            onClick={loadData}
            className="inline-flex items-center justify-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50"
          >
            <FiRefreshCw className="h-4 w-4" /> Refresh board
          </button>
        </div>
        {assignmentInsight && (
          <div className="rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-800">
            {assignmentInsight}
          </div>
        )}

        {/* Two summary cards per row on phones so the dispatch work stays near the top of the screen. */}
        <section className="grid grid-cols-2 gap-3 xl:grid-cols-4">
          {[
            { label: 'All Active Tickets', value: activeQueueCount, tone: 'text-brand-600', helper: `${unassignedActiveCount} unassigned` },
            { label: 'Ready to Assign', value: dispatchableCount, tone: 'text-amber-600', helper: 'Eligible unassigned work' },
            { label: 'Assigned Active', value: assignedActiveCount, tone: 'text-emerald-600', helper: 'Current field assignments' },
            { label: 'Needs Reschedule', value: missedDispatchCount, tone: 'text-rose-600', helper: 'Missed dispatch window' }
          ].map((item) => (
            <div key={item.label} className="stat-card p-4">
              <p className="text-[13px] font-medium text-slate-500">{item.label}</p>
              <p className={`mt-1 text-3xl font-bold ${item.tone}`}>{item.value}</p>
              {item.helper && <p className="mt-1 text-xs text-slate-400">{item.helper}</p>}
            </div>
          ))}
        </section>

        <section aria-label="Assignment steps" className="rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
          <ol className="grid gap-2 sm:grid-cols-3">
            {[
              { number: 1, label: 'Select a ticket', helper: 'Choose eligible work' },
              { number: 2, label: 'Choose the team', helper: 'Set lead and crew' },
              { number: 3, label: 'Review and confirm', helper: 'Check equipment first' },
            ].map((step, index) => {
              const complete = workflowStep > step.number;
              const active = workflowStep === step.number;
              return (
                <li key={step.number} className={`relative flex items-center gap-3 rounded-lg px-3 py-2 ${active ? 'bg-brand-50 text-brand-800' : complete ? 'bg-emerald-50 text-emerald-800' : 'bg-slate-50 text-slate-500'}`}>
                  <span className={`grid h-7 w-7 flex-none place-items-center rounded-full text-xs font-bold ${active ? 'bg-brand-600 text-white' : complete ? 'bg-emerald-600 text-white' : 'bg-white text-slate-500 ring-1 ring-slate-200'}`}>
                    {complete ? <FiCheckCircle aria-hidden="true" /> : step.number}
                  </span>
                  <span className="min-w-0">
                    <span className="block text-xs font-semibold">{step.label}</span>
                    <span className="block text-xs opacity-70">{step.helper}</span>
                  </span>
                  {index < 2 && <FiArrowRight className="absolute -right-3 top-1/2 z-10 hidden -translate-y-1/2 text-slate-300 sm:block" aria-hidden="true" />}
                </li>
              );
            })}
          </ol>
        </section>

        <section id="assignment-control" className="grid gap-4 scroll-mt-24 xl:grid-cols-[1fr_1fr_1.15fr]">
          <div className="card order-1 overflow-hidden">
            <div className="flex items-center justify-between gap-3 border-b border-surface-200 px-4 py-3">
              <div>
                <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
                  <FiAlertCircle className="text-amber-500" />
                  <span><span className="mr-2 text-xs font-bold uppercase tracking-wider text-amber-600">1</span>Ready to Assign</span>
                </h2>
                <p className="text-xs text-slate-500">{dispatchableTickets.length} of {activeQueueCount} active tickets are eligible and waiting for assignment</p>
              </div>
            </div>
            <div className="max-h-[34rem] space-y-2 overflow-y-auto p-3">
              {dispatchableTickets.length > 0 ? (
                dispatchableTickets.map((ticket) => {
                  const active = selectedTicket?.id === ticket.id;
                  return (
                    <button
                      key={ticket.id}
                      type="button"
                      onClick={() => selectTicketForAssignment(ticket)}
                      aria-pressed={active}
                      className={`w-full rounded-xl border p-3 text-left transition ${
                        active
                          ? 'border-brand-300 bg-brand-50 shadow-sm'
                          : ticket.isMissedDispatch
                            ? 'border-rose-200 bg-rose-50 hover:bg-rose-100'
                            : 'border-surface-200 bg-white hover:bg-surface-50'
                      }`}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="font-bold text-brand-700">{formatTicketId(ticket.id)}</p>
                          <p className="mt-1 truncate font-semibold text-slate-900">{ticket.service}</p>
                          <p className="mt-0.5 truncate text-xs text-slate-600">{ticket.clientFullname || ticket.client}</p>
                        </div>
                        {ticket.isMissedDispatch ? <StatusBadge status="missed" size="sm" /> : <StatusBadge status={ticket.priority || 'low'} size="sm" />}
                      </div>
                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        <span className="rounded-full bg-sky-50 px-2 py-0.5 text-xs font-semibold text-sky-700 ring-1 ring-inset ring-sky-200">
                          {ticket.requestSourceLabel}
                        </span>
                        <StatusBadge status={ticket.status} size="sm" />
                      </div>
                      <p className={`mt-2 text-xs ${ticket.isMissedDispatch ? 'font-semibold text-rose-700' : 'text-slate-500'}`}>
                        {ticket.isMissedDispatch
                          ? 'Missed dispatch window: assign now or reschedule.'
                          : queueActionLabel(ticket)}
                      </p>
                    </button>
                  );
                })
              ) : (
                <div className="rounded-xl border border-dashed border-surface-200 bg-surface-50 p-8 text-center text-sm text-slate-500">
                  No tickets are ready to assign right now.
                </div>
              )}
            </div>
          </div>

          <div className="card order-3 overflow-hidden">
            <div className="border-b border-surface-200 px-4 py-3">
              <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
                <FiClipboard className="text-brand-500" />
                <span><span className="mr-2 text-xs font-bold uppercase tracking-wider text-brand-600">3</span>Assignment Review</span>
              </h2>
              <p className="text-xs text-slate-500">Review the selected job, equipment, lead technician, and crew before dispatch.</p>
            </div>
            <div className="space-y-4 p-4">
              {selectedTicket ? (
                <>
                  <div className="rounded-xl border border-brand-200 bg-brand-50 p-4">
                    <div className="flex min-w-0 items-start justify-between gap-3">
                      <p className="pt-1 text-xs font-semibold uppercase tracking-[0.18em] text-brand-600">Selected Ticket</p>
                      <div className="flex flex-none items-center gap-1.5">
                        <StatusBadge status={selectedTicket.status} />
                        <button
                          type="button"
                          onClick={() => setSelectedTicket(null)}
                          aria-label="Clear selected ticket"
                          className="rounded-lg p-1.5 text-slate-400 transition hover:bg-white hover:text-slate-700"
                        >
                          <FiX aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                    <p className="mt-2 text-sm font-bold text-brand-700">{formatTicketId(selectedTicket.id)}</p>
                    <h3 className="mt-0.5 break-words text-lg font-bold leading-snug text-slate-950">{selectedTicket.service}</h3>
                    <p className="mt-1 text-sm text-slate-600">{selectedTicket.clientFullname || selectedTicket.client}</p>
                    {selectedTicket.assignedTechnicianId && (
                      <p className="mt-3 rounded-lg border border-brand-200 bg-white px-3 py-2 text-xs font-medium text-brand-700">
                        Editing existing assignment. Choose a new lead or adjust crew, then update.
                      </p>
                    )}
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="rounded-xl border border-surface-200 bg-white p-3">
                      <p className="text-xs font-semibold uppercase tracking-[0.16em] text-slate-500">Lead Technician</p>
                      <p className="mt-2 text-sm font-semibold text-slate-900">{selectedTech?.name || 'No lead selected'}</p>
                      <p className="mt-1 text-xs text-slate-500">
                        {selectedTech ? `Skill: ${getTechnicianSkillLabel(selectedTech, selectedTicket.serviceTypeId, selectedTicket.service)}` : 'Select a technician from the right panel.'}
                      </p>
                    </div>
                    <div className="rounded-xl border border-surface-200 bg-white p-3">
                      <p className="text-xs font-semibold uppercase tracking-[0.16em] text-slate-500">Crew</p>
                      <p className="mt-2 text-sm font-semibold text-slate-900">{selectedCrew.length ? selectedCrew.map((tech) => tech.name).join(', ') : 'No extra crew selected'}</p>
                      <p className="mt-1 text-xs text-slate-500">Crew members assist the selected lead.</p>
                    </div>
                  </div>

                  <div className="rounded-xl border border-surface-200 bg-surface-50 p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <h3 className="text-sm font-semibold text-slate-900">Equipment Reservation Plan</h3>
                        <p className="mt-1 text-xs text-slate-500">
                          {selectedTicketIsInspection
                            ? 'Installation stock is planned only after the inspection is approved.'
                            : 'These quantities will be reserved for this ticket when the assignment is confirmed.'}
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={addEquipmentPlanRow}
                        disabled={selectedTicketIsInspection || !nextEquipmentItem}
                        title={selectedTicketIsInspection
                          ? 'Equipment is not reserved for an inspection visit.'
                          : !nextEquipmentItem ? 'No additional in-stock inventory items are available.' : undefined}
                        className="rounded-lg bg-brand-500 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-brand-600 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400"
                      >
                        Add item
                      </button>
                    </div>

                    {selectedTicketIsInspection ? (
                      <p className="mt-3 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-800">
                        Inspection visit: assign the lead and crew now. After approval, this same ticket returns to Dispatch Board for installation equipment and team assignment.
                      </p>
                    ) : pendingTicketReservations.length > 0 ? (
                      <p className="mt-3 rounded-lg bg-brand-50 px-3 py-2 text-xs text-brand-700">
                        Loaded the ticket's current reservation plan. Adjusting it will update pending reservations when you confirm.
                      </p>
                    ) : selectedServiceMaterials.length > 0 && (
                      <p className="mt-3 rounded-lg bg-brand-50 px-3 py-2 text-xs text-brand-700">
                        {hasSeveralServices
                          ? `Pre-filled from the standard equipment of ${selectedServiceIds.length} services (${[...selectedServiceNames.values()].join(', ')}). Items both services need are combined. Review the quantities below.`
                          : `Pre-filled from ${selectedServiceMaterials.length} service requirement${selectedServiceMaterials.length === 1 ? '' : 's'}. Review the quantities below.`}
                      </p>
                    )}

                    {completedTicketReservations.length > 0 && (
                      <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">
                        <div className="font-semibold">Already issued or completed</div>
                        <div className="mt-1">
                          {completedTicketReservations.map((reservation) => (
                            `${reservation.item_name} x${reservation.quantity} (${reservation.status})`
                          )).join(', ')}
                        </div>
                      </div>
                    )}

                    {!selectedTicketIsInspection && selectedEquipmentItems.length > 0 ? (
                      <div className="mt-3 overflow-hidden rounded-lg border border-surface-200 bg-white">
                        <div className="grid grid-cols-[minmax(0,1fr)_4.5rem_2rem] gap-2 border-b border-surface-200 bg-slate-50 px-3 py-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500" aria-hidden="true">
                          <span>Item</span>
                          <span>Qty</span>
                          <span />
                        </div>
                        <ul className="divide-y divide-surface-200">
                        {selectedEquipmentItems.map((entry, index) => {
                          const availableQuantity = Number(
                            entry.itemDetails?.available_quantity ??
                            entry.itemDetails?.availableQuantity ??
                            entry.itemDetails?.quantity ??
                            0
                          );
                          const currentReservationQuantity = pendingTicketReservations
                            .filter((reservation) => Number(reservation.item || reservation.item_id) === Number(entry.item))
                            .reduce((total, reservation) => total + Number(reservation.quantity || 0), 0);
                          const availableForPlan = availableQuantity + currentReservationQuantity;
                          const requestedQuantity = Number(entry.quantity || 0);
                          const shortageQuantity = Math.max(requestedQuantity - availableForPlan, 0);
                          return (
                            <li key={`${entry.item}-${index}`} className={`px-3 py-2 ${shortageQuantity ? 'bg-amber-50/60' : ''}`}>
                              <div className="grid grid-cols-[minmax(0,1fr)_4.5rem_2rem] items-center gap-2">
                              <label htmlFor={`equipment-item-${index}`} className="sr-only">Inventory item</label>
                              <select
                                id={`equipment-item-${index}`}
                                value={entry.item}
                                onChange={(event) => updateEquipmentPlanRow(index, { item: Number(event.target.value) })}
                                className="w-full min-w-0 rounded-lg border border-surface-200 bg-white px-2 py-1.5 text-xs text-slate-800 focus:border-brand-400 focus:outline-none focus:ring-2 focus:ring-brand-100"
                              >
                                {inventoryItems.map((item) => {
                                  const itemAvailable = Number(item.available_quantity ?? item.availableQuantity ?? item.quantity ?? 0);
                                  const usedElsewhere = selectedEquipmentIds.has(Number(item.id)) && Number(item.id) !== Number(entry.item);
                                  return (
                                    <option key={item.id} value={item.id} disabled={usedElsewhere || (itemAvailable <= 0 && Number(item.id) !== Number(entry.item))}>
                                      {item.name} {item.sku ? `(${item.sku})` : ''} · {itemAvailable} available
                                    </option>
                                  );
                                })}
                              </select>
                              <label htmlFor={`equipment-quantity-${index}`} className="sr-only">Quantity</label>
                              <input
                                id={`equipment-quantity-${index}`}
                                aria-describedby={`equipment-stock-${index}`}
                                type="number"
                                min="1"
                                step="1"
                                value={entry.quantity}
                                onChange={(event) => updateEquipmentPlanRow(index, { quantity: event.target.value.replace(/[^\d]/g, '') })}
                                className="w-full rounded-lg border border-surface-200 bg-white px-2 py-1.5 text-xs tabular-nums text-slate-800 focus:border-brand-400 focus:outline-none focus:ring-2 focus:ring-brand-100"
                              />
                              <button
                                type="button"
                                onClick={() => removeEquipmentPlanRow(index)}
                                aria-label="Remove"
                                title="Remove this item"
                                className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-rose-50 hover:text-rose-600"
                              >
                                <FiX size={15} aria-hidden="true" />
                              </button>
                              </div>
                              {hasSeveralServices ? (() => {
                                const forServices = servicesNeedingItem(entry.item);
                                return (
                                  <p className="mt-1">
                                    <span className={`inline-flex max-w-full rounded-md px-1.5 py-0.5 text-[11px] font-medium ${forServices.length ? 'bg-brand-50 text-brand-700' : 'bg-slate-100 text-slate-600'}`}>
                                      <span className="truncate">{forServices.length ? `For ${forServices.join(' + ')}` : 'Added by hand'}</span>
                                    </span>
                                  </p>
                                );
                              })() : null}
                              <p id={`equipment-stock-${index}`} className={`mt-1 text-[11px] ${shortageQuantity ? 'font-medium text-amber-800' : 'text-emerald-700'}`}>
                                {shortageQuantity
                                  ? `${availableForPlan} available. Short by ${shortageQuantity}; only available stock will be reserved.`
                                  : currentReservationQuantity
                                    ? `${availableForPlan} available · ${currentReservationQuantity} already reserved for this ticket.`
                                    : `${availableForPlan} available · stock is enough.`}
                              </p>
                            </li>
                          );
                        })}
                        </ul>
                      </div>
                    ) : (
                      <div className="mt-3 rounded-lg border border-dashed border-surface-200 bg-white px-3 py-3 text-xs text-slate-500">
                        {selectedTicketIsInspection
                          ? 'No installation equipment will be reserved during this inspection assignment.'
                          : 'No equipment in this plan. You can confirm without a reservation or add an in-stock item.'}
                      </div>
                    )}
                    {!selectedTicketIsInspection && !equipmentPlanValid && (
                      <p role="alert" className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-xs font-medium text-rose-700">
                        Every equipment row needs an inventory item and a quantity of at least 1.
                      </p>
                    )}
                  </div>

                  <div className="sticky bottom-0 -mx-4 -mb-4 flex flex-col gap-2 border-t border-surface-200 bg-white/95 p-4 backdrop-blur sm:flex-row">
                    <button
                      type="button"
                      onClick={assignTicket}
                      disabled={!canSubmitAssignment}
                      className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-brand-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-brand-700 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-500"
                    >
                      {isSubmitting ? 'Assigning...' : selectedTicket?.assignedTechnicianId ? 'Update Assignment' : 'Confirm Assignment'}
                    </button>
                    <button
                      type="button"
                      onClick={requestBestMatch}
                      disabled={!selectedTicket || isSubmitting}
                      className="inline-flex flex-1 items-center justify-center rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm font-semibold text-emerald-700 transition hover:bg-emerald-100 disabled:cursor-not-allowed disabled:border-surface-200 disabled:bg-surface-100 disabled:text-slate-400"
                    >
                      Find Best Match
                    </button>
                  </div>
                  <p className="text-xs text-slate-500">
                    Manual action. It checks skill, schedule conflicts, daily capacity, availability, and location score even when automatic dispatch is turned off.
                  </p>
                </>
              ) : (
                <div className="rounded-xl border border-dashed border-surface-200 bg-surface-50 p-8 text-center text-sm text-slate-500">
                  Select a ticket from the ready-to-assign queue to start an assignment.
                </div>
              )}
            </div>
          </div>

          <div className="card order-2 overflow-hidden">
            <div className="border-b border-surface-200 px-4 py-3">
              <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
                <FiUser className="text-emerald-500" />
                <span><span className="mr-2 text-xs font-bold uppercase tracking-wider text-emerald-600">2</span>{selectedTicket ? `Team for ${selectedTicket.service}` : 'Choose a Team'}</span>
              </h2>
              <p className="text-xs text-slate-500">{selectedTicket ? `${serviceMatchedTechs.length} technicians match this service` : 'Select a ticket before choosing technicians'}</p>
              <p className="mt-1 text-xs text-slate-400">Available is shown only when a technician is online and has no active job. Offline technicians may still be scheduled for future work.</p>
            </div>
            <div className="border-b border-surface-200 p-3">
              <label className="mb-1 flex items-center gap-1 text-xs font-semibold text-slate-600">
                <FiFilter size={14} /> Filter by skill
              </label>
              <select
                value={filterSkill}
                onChange={(e) => setFilterSkill(e.target.value)}
                className="w-full rounded-lg border border-surface-200 bg-white px-3 py-2 text-sm text-slate-800 focus:border-brand-400 focus:outline-none focus:ring-2 focus:ring-brand-100"
              >
                {skillOptions.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
            </div>
            <div className="max-h-[34rem] space-y-2 overflow-y-auto p-3">
              {serviceMatchedTechs.length > 0 ? (
                serviceMatchedTechs.map((tech) => {
                  const isLead = selectedTech?.id === tech.id;
                  const isCrew = selectedCrewIds.includes(tech.id);
                  const dispatchPresence = getDispatchPresence(tech);
                  const canSelectTechnician = Boolean(
                    selectedTicket
                    && ((tech.active && tech.isAvailable) || selectedTicket.assignedTechnicianId === tech.id)
                  );
                  return (
                    <div
                      key={tech.id}
                      className={`rounded-xl border p-3 transition ${
                        isLead
                          ? 'border-brand-300 bg-brand-50'
                          : isCrew
                            ? 'border-emerald-200 bg-emerald-50'
                            : 'border-surface-200 bg-white hover:bg-surface-50'
                      }`}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="truncate font-semibold text-slate-900">{tech.name}</p>
                          <div className="mt-1 flex flex-wrap gap-1.5">
                            <StatusBadge status={dispatchPresence.status} size="sm" />
                            {tech.active && tech.isOnline && tech.isAvailable && <StatusBadge status="available" size="sm" />}
                            {tech.active && !tech.isAvailable && <StatusBadge status="busy" size="sm" />}
                          </div>
                          <p className="mt-2 text-xs text-slate-500">Skill: {getTechnicianSkillLabel(tech, selectedTicket?.serviceTypeId, selectedTicket?.service)}</p>
                        </div>
                        <div className="flex shrink-0 flex-col gap-2">
                          <button
                            type="button"
                            onClick={() => selectLeadTechnician(tech)}
                            disabled={!canSelectTechnician}
                            aria-label={`${isLead ? 'Selected lead' : 'Set lead'} ${tech.name}`}
                            className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                              isLead
                                ? 'bg-brand-600 text-white'
                                : 'bg-slate-900 text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400'
                            }`}
                          >
                            {isLead ? 'Lead' : 'Set Lead'}
                          </button>
                          {!isLead && (
                            <button
                              type="button"
                              onClick={() => toggleCrewMember(tech.id)}
                              disabled={!canSelectTechnician}
                              aria-label={`${isCrew ? 'Selected crew' : 'Add crew'} ${tech.name}`}
                              className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                                isCrew
                                  ? 'bg-emerald-600 text-white hover:bg-emerald-700'
                                  : 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200 hover:bg-emerald-100 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400 disabled:ring-slate-200'
                              }`}
                            >
                              {isCrew ? 'Crew' : 'Add Crew'}
                            </button>
                          )}
                        </div>
                      </div>
                      <p className="mt-2 text-xs text-slate-500">
                        {dispatchPresence.description}
                      </p>
                    </div>
                  );
                })
              ) : (
                <div className="rounded-xl border border-dashed border-surface-200 bg-surface-50 p-8 text-center text-sm text-slate-500">
                  {selectedTicket ? 'No technicians match this service.' : 'No matching technicians.'}
                  {selectedTicket && (
                    <p className="mt-2 text-xs text-slate-500">
                      Only active technicians with this service as a skill appear here. Add the skill in User Management.
                    </p>
                  )}
                </div>
              )}
            </div>
          </div>
        </section>

      <div className="rounded-xl bg-white p-4 shadow-sm">
        <div className="mb-3 flex flex-col gap-1 sm:flex-row sm:items-end sm:justify-between">
          <h3 className="flex items-center gap-2 text-lg font-semibold">
            <FiCheckCircle className="text-emerald-500" />
            Current Assignments ({assignedTickets.length})
          </h3>
        </div>

        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <div className="divide-y divide-slate-200 md:hidden">
            {paginatedAssignedTickets.length > 0 ? paginatedAssignedTickets.map((ticket) => (
              <article key={`mobile-${ticket.id}`} className={`space-y-3 p-4 ${selectedTicket?.id === ticket.id ? 'bg-blue-50' : ''}`}>
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="font-semibold text-blue-700">{formatTicketId(ticket.id)}</p>
                    <p className="mt-1 break-words font-medium text-slate-900">{ticket.service}</p>
                  </div>
                  <StatusBadge status={ticket.status} size="sm" />
                </div>
                <dl className="grid gap-3 text-xs sm:grid-cols-2">
                  <div className="min-w-0 rounded-lg bg-slate-50 p-3">
                    <dt className="font-semibold uppercase tracking-wide text-slate-500">Client</dt>
                    <dd className="mt-1 break-words text-slate-800">{ticket.clientFullname || ticket.client}</dd>
                    <dd className="text-slate-500">{formatClientId(ticket.clientId)}</dd>
                  </div>
                  <div className="min-w-0 rounded-lg bg-slate-50 p-3">
                    <dt className="font-semibold uppercase tracking-wide text-slate-500">Assigned to</dt>
                    <dd className="mt-1 break-words text-slate-800">{ticket.technicianFullname || ticket.assignedTech}</dd>
                    <dd className="text-slate-500">{formatTechnicianId(ticket.assignedTechnicianId)}</dd>
                  </div>
                </dl>
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <span className="inline-flex rounded-md bg-sky-100 px-2 py-1 text-xs font-semibold text-sky-700">{ticket.requestSourceLabel}</span>
                  <button
                    type="button"
                    onClick={() => editAssignment(ticket)}
                    aria-label={`Edit assignment for ${formatTicketId(ticket.id)}`}
                    className="rounded-lg bg-blue-700 px-4 py-2 text-xs font-medium text-white transition hover:bg-slate-800"
                  >
                    Edit assignment
                  </button>
                </div>
              </article>
            )) : (
              <div className="px-5 py-10 text-center">
                <FiClipboard className="mx-auto h-5 w-5 text-slate-400" />
                <h3 className="mt-2 text-sm font-medium text-slate-700">No Assigned Tickets</h3>
                <p className="mt-1 text-sm text-slate-500">Confirm a dispatch assignment to move a ticket into this list.</p>
              </div>
            )}
          </div>
          <table className="wrap-cells hidden w-full text-sm md:table">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50">
                <th className="w-24 px-3 py-3 text-left text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Ticket
                </th>

                <th className="px-3 py-3 text-left text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Service / Client
                </th>

                <th className="w-32 px-3 py-3 text-left text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Assigned To
                </th>

                <th className="w-36 hidden xl:table-cell px-3 py-3 text-left text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Assigned By
                </th>

                <th className="w-32 hidden lg:table-cell px-3 py-3 text-left text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Assigned Time
                </th>

                <th className="w-40 px-3 py-3 text-center text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Status
                </th>

                <th className="w-24 hidden lg:table-cell px-3 py-3 text-left text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Crew
                </th>

                <th className="w-20 px-3 py-3 text-center text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Action
                </th>
              </tr>
            </thead>

            <tbody>
              {assignedTickets.length > 0 ? (
                paginatedAssignedTickets.map((ticket, index) => (
                  <tr
                    key={ticket.id}
                    className={`
                      border-b border-slate-100 transition-colors
                      hover:bg-sky-50/60
                      ${
                        selectedTicket?.id === ticket.id
                          ? 'bg-blue-50'
                          : index % 2 === 1
                          ? 'bg-slate-50/40'
                          : ''
                      }
                    `}
                  >
                    {/* Ticket */}
                    <td className="px-3 py-3">
                      <span className="font-semibold text-blue-700">
                        {formatTicketId(ticket.id)}
                      </span>
                    </td>

                    {/* Service / Client */}
                    <td className="min-w-[13rem] px-3 py-3">
                      <div className="space-y-1">
                        <div className="break-words font-medium text-slate-900">
                          {ticket.service}
                        </div>

                        <div className="break-words text-xs text-slate-500">
                          {ticket.clientFullname || ticket.client}
                          <span className="text-slate-400"> · {formatClientId(ticket.clientId)}</span>
                        </div>

                        <span className="mt-0.5 inline-flex rounded-md bg-sky-100 px-2 py-0.5 text-xs font-semibold text-sky-700">
                          {ticket.requestSourceLabel}
                        </span>
                      </div>
                    </td>

                    {/* Assigned To */}
                    <td className="px-3 py-3">
                      <div>
                        <div className="font-medium text-slate-900">
                          {ticket.technicianFullname || ticket.assignedTech}
                        </div>

                        <div className="text-xs text-slate-500">
                          {formatTechnicianId(ticket.assignedTechnicianId)}
                        </div>
                      </div>
                    </td>

                    {/* Assigned By */}
                    <td className="hidden xl:table-cell px-3 py-3">
                      <div>
                        <div className="font-medium text-slate-900">
                          {ticket.assignedByName || 'System'}
                        </div>

                        <div className="text-xs text-slate-500">
                          {ticket.assignedById
                            ? `${(ticket.assignedByRole || 'admin') === 'superadmin' ? 'Superadmin' : 'Admin'} · ${formatRoleId(
                                ticket.assignedByRole || 'admin',
                                ticket.assignedById
                              )}`
                            : 'Auto Assignment'}
                        </div>
                      </div>
                    </td>

                    {/* Assigned Time */}
                    <td className="hidden lg:table-cell px-3 py-3 text-slate-600 whitespace-nowrap">
                      {formatAssignedAt(ticket.assignedAt)}
                    </td>

                    {/* Status */}
                    <td className="px-3 py-3 text-center">
                      <StatusBadge status={ticket.status} size="sm" />
                    </td>

                    {/* Crew */}
                    <td className="hidden lg:table-cell px-3 py-3">
                      {ticket.crewMembers?.length ? (
                        <span className="text-xs text-slate-700">
                          {ticket.crewSummary}
                        </span>
                      ) : (
                        <span className="text-xs text-slate-400">
                          No crew
                        </span>
                      )}
                    </td>

                    {/* Action */}
                    <td className="px-3 py-3 text-center">
                      <button
                        type="button"
                        onClick={() => editAssignment(ticket)}
                        aria-label={`Edit assignment for ${formatTicketId(ticket.id)}`}
                        className="rounded-lg bg-blue-700 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-slate-800"
                      >
                          Edit
                      </button>
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td
                    colSpan={8}
                    className="px-6 py-12 text-center"
                  >
                    <div className="flex flex-col items-center gap-2">
                      <div className="rounded-full bg-slate-100 p-3">
                        <FiClipboard className="h-5 w-5 text-slate-400" />
                      </div>

                      <h3 className="text-sm font-medium text-slate-700">
                        No Assigned Tickets
                      </h3>

                      <p className="text-sm text-slate-500">
                        Confirm a dispatch assignment to move a ticket into this table.
                      </p>
                    </div>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          <div className="flex flex-col gap-3 border-t border-slate-200 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-sm text-slate-500">
              {assignedTickets.length
                ? `Showing ${(currentPage - 1) * ITEMS_PER_PAGE + 1}-${Math.min(currentPage * ITEMS_PER_PAGE, assignedTickets.length)} of ${assignedTickets.length} assignment${assignedTickets.length === 1 ? '' : 's'}`
                : 'No assignments yet'}
            </p>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={currentPage === 1}
                onClick={() => setCurrentPage((p) => p - 1)}
                className="rounded-lg border border-slate-300 px-3 py-1 text-sm disabled:opacity-50"
              >
                Previous
              </button>

              <span className="flex items-center px-2 text-sm font-medium">
                Page {currentPage} of {totalPages || 1}
              </span>

              <button
                type="button"
                disabled={currentPage === totalPages || totalPages === 0}
                onClick={() => setCurrentPage((p) => p + 1)}
                className="rounded-lg border border-slate-300 px-3 py-1 text-sm disabled:opacity-50"
              >
                Next
              </button>
            </div>
          </div>
        </div>
      </div>
    
      {confirmBestMatch && selectedTicket && (
        <ConfirmationDialog
          title="Replace your selections?"
          message={`Find Best Match chooses a lead technician for ${formatTicketId(selectedTicket.id)} on its own. ${selectedCrewIds.length ? 'The crew you selected will be removed. ' : ''}${equipmentPlanEdited && !selectedTicketIsInspection ? "Your equipment changes are not used; the service's standard equipment is reserved instead." : ''}`}
          tone="warning"
          icon="warning"
          confirmLabel="Find Best Match anyway"
          cancelLabel="Keep my selections"
          onCancel={() => setConfirmBestMatch(false)}
          onConfirm={autoAssignTicket}
        />
      )}

      {/* Toast Notifications */}
      <div className="fixed bottom-6 right-6 z-50 flex flex-col gap-3 max-w-sm pointer-events-none">
        {message && (
          <div className="pointer-events-auto rounded-xl border border-emerald-200 bg-emerald-50 p-4 shadow-xl flex items-start gap-3 text-emerald-800 animate-in slide-in-from-bottom-5 duration-300">
            <FiCheckCircle className="mt-0.5 shrink-0 text-emerald-600" />
            <div className="text-sm font-medium">{message}</div>
          </div>
        )}
        {error && (
          <div role="alert" className="pointer-events-auto rounded-xl border border-rose-200 bg-rose-50 p-4 shadow-xl flex items-start gap-3 text-rose-800 animate-in slide-in-from-bottom-5 duration-300">
            <FiAlertCircle className="mt-0.5 shrink-0 text-rose-600" />
            <div className="text-sm font-medium">{error}</div>
          </div>
        )}
      </div>
      </div>

    </Layout>
  );
}
