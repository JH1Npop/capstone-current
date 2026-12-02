import MoneyInput from '../../components/ui/MoneyInput';
import { useEffect, useRef, useState } from 'react';
import { FiPlus, FiTrash2, FiEdit2, FiChevronDown, FiChevronUp, FiTool, FiClock, FiList, FiPackage, FiPower, FiMoreVertical } from 'react-icons/fi';
import Layout from '../../components/layout/Layout';
import { ListSkeleton } from '../../components/ui/LoadingSkeleton';
import {
  createService,
  createServiceInventoryRequirement,
  deleteService,
  deleteServiceInventoryRequirement,
  fetchInventory,
  fetchServiceInventoryRequirements,
  fetchServices,
  updateService
} from '../../api/api';
import { useAuth } from '../../context/AuthContext';
import {
  hasAnyCapability,
  INVENTORY_MANAGE_CAPABILITIES,
  INVENTORY_VIEW_CAPABILITIES,
  SERVICE_CATALOG_MANAGE_CAPABILITIES,
  SERVICE_CATALOG_VIEW_CAPABILITIES,
} from '../../rbac';
import ExcelImportExport from '../../components/shared/ExcelImportExport';

const DEFAULT_SERVICE_FORM = {
  name: '',
  description: '',
  category: '',
  color: '#2563eb',
  icon: '',
  display_order: 0,
  estimated_duration: 60,
  estimated_cost: 0,
  max_daily_assignments: 5,
  is_active: true,
  requires_site_inspection: false,
  deposit_policy: 'none',
  maintenance_service: '',
  deposit_value: 0,
  procedures: [],
  required_equipment: [],
  inspection_procedures: [],
};

const normalizeInspectionChecks = (checks) => (
  Array.isArray(checks)
    ? checks.map((check) => (
        typeof check === 'string'
          ? { title: check, description: '' }
          : { title: check?.title || '', description: check?.description || '' }
      ))
    : []
);

const normalizeProcedures = (procedures) => (
  Array.isArray(procedures)
    ? procedures.map((procedure, index) => {
        if (typeof procedure === 'string') {
          return { step: index + 1, title: procedure, description: '' };
        }
        return {
          step: Number(procedure?.step || index + 1),
          title: procedure?.title || procedure?.label || '',
          description: procedure?.description || '',
          requires_photo: Boolean(
            procedure?.requires_photo ||
            procedure?.requiresPhoto ||
            procedure?.requires_image ||
            procedure?.photo_required
          )
        };
      })
    : []
);

const normalizeEquipment = (equipment) => (
  Array.isArray(equipment)
    ? equipment.map((item) => {
        if (typeof item === 'string') {
          return { name: item, quantity: 1 };
        }
        return {
          name: item?.name || item?.label || '',
          quantity: Number(item?.quantity || 1)
        };
      })
    : []
);

const toServiceFormState = (service) => ({
  name: service?.name || '',
  description: service?.description || '',
  category: service?.category || '',
  color: service?.color || '#2563eb',
  icon: service?.icon || '',
  display_order: Number(service?.display_order || 0),
  estimated_duration: Number(service?.estimated_duration || 60),
  estimated_cost: Number(service?.estimated_cost || 0),
  max_daily_assignments: Number(service?.max_daily_assignments || 5),
  is_active: service?.is_active !== false,
  requires_site_inspection: Boolean(service?.requires_site_inspection),
  deposit_policy: service?.deposit_policy || 'none',
  maintenance_service: service?.maintenance_service ? String(service.maintenance_service) : '',
  deposit_value: Number(service?.deposit_value || 0),
  procedures: normalizeProcedures(service?.procedures),
  required_equipment: normalizeEquipment(service?.required_equipment),
  inspection_procedures: normalizeInspectionChecks(service?.inspection_procedures),
});

const WORKDAY_MINUTES = 8 * 60;

const formatDuration = (minutes) => {
  const safeMinutes = Math.max(0, Number(minutes || 0));
  const days = Math.floor(safeMinutes / WORKDAY_MINUTES);
  const remainingAfterDays = safeMinutes % WORKDAY_MINUTES;
  const hours = Math.floor(remainingAfterDays / 60);
  const remainingMinutes = remainingAfterDays % 60;
  const parts = [];
  if (days > 0) parts.push(`${days}d`);
  if (hours > 0) parts.push(`${hours}h`);
  if (remainingMinutes > 0 || parts.length === 0) parts.push(`${remainingMinutes}m`);
  return parts.join(' ');
};

const formatCost = (cost) => {
  const num = Number(cost || 0);
  return num.toLocaleString('en-PH', { style: 'currency', currency: 'PHP' });
};

const canPermanentlyDeleteService = (service) => (
  service?.can_delete === true
  || (service?.can_delete == null && Number(service?.usage_count || 0) === 0)
);

const getDurationParts = (minutes) => {
  const safeMinutes = Math.max(0, Number(minutes || 0));
  const days = Math.floor(safeMinutes / WORKDAY_MINUTES);
  const remainingAfterDays = safeMinutes % WORKDAY_MINUTES;
  return {
    days,
    hours: Math.floor(remainingAfterDays / 60),
    minutes: remainingAfterDays % 60
  };
};

const mergeDurationPart = (currentMinutes, part, value) => {
  const current = getDurationParts(currentMinutes);
  const numericValue = Math.max(0, Number(value || 0));
  const next = {
    ...current,
    [part]: part === 'minutes'
      ? Math.min(numericValue, 59)
      : part === 'hours'
        ? Math.min(numericValue, 7)
        : numericValue
  };
  return (next.days * WORKDAY_MINUTES) + (next.hours * 60) + next.minutes;
};

const normalizeRequirement = (requirement) => ({
  ...requirement,
  service_type: Number(requirement?.service_type || 0) || '',
  item: Number(requirement?.item || 0) || '',
  quantity: Number(requirement?.quantity || 0),
  available_quantity: Number(requirement?.available_quantity || 0)
});

/* Procedure Step Editor */
function ProcedureEditor({ procedures, onChange }) {
  const addStep = () => {
    onChange([...procedures, { step: procedures.length + 1, title: '', description: '', requires_photo: false }]);
  };
  const removeStep = (index) => {
    onChange(procedures.filter((_, i) => i !== index).map((p, i) => ({ ...p, step: i + 1 })));
  };
  const updateStep = (index, field, value) => {
    const updated = [...procedures];
    updated[index] = { ...updated[index], [field]: value };
    onChange(updated);
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <label className="text-sm font-medium text-slate-700">Technician Checklist Steps</label>
        <button
          type="button"
          onClick={addStep}
          className="inline-flex items-center gap-1 rounded-lg bg-brand-50 px-2.5 py-1 text-xs font-medium text-brand-600 hover:bg-brand-100"
        >
          <FiPlus size={12} /> Add Step
        </button>
      </div>
      {procedures.length === 0 ? (
        <p className="rounded-lg border border-dashed border-slate-300 px-3 py-4 text-center text-sm text-slate-400">
          No checklist steps defined. Add steps that technicians will follow.
        </p>
      ) : (
        <div className="space-y-2">
          {procedures.map((proc, i) => (
            <div key={i} className="flex items-start gap-2 rounded-lg border border-slate-200 bg-slate-50 p-2">
              <span className="mt-2 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-brand-500 text-xs font-bold text-white">
                {i + 1}
              </span>
              <div className="flex-1 space-y-1">
                <input
                  className="w-full rounded-lg border border-slate-200 px-2 py-1.5 text-sm"
                  placeholder="Step title"
                  aria-label={`Checklist step ${i + 1} title`}
                  value={proc.title}
                  onChange={(e) => updateStep(i, 'title', e.target.value)}
                />
                <input
                  className="w-full rounded-lg border border-slate-200 px-2 py-1.5 text-sm"
                  placeholder="Description (optional)"
                  aria-label={`Checklist step ${i + 1} description`}
                  value={proc.description || ''}
                  onChange={(e) => updateStep(i, 'description', e.target.value)}
                />
                <label className="inline-flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-800">
                  <input
                    type="checkbox"
                    checked={Boolean(proc.requires_photo)}
                    onChange={(e) => updateStep(i, 'requires_photo', e.target.checked)}
                  />
                  Photo required before next step
                </label>
              </div>
              <button
                type="button"
                onClick={() => removeStep(i)}
                aria-label={`Remove checklist step ${i + 1}`}
                className="mt-1.5 rounded-lg p-1 text-red-400 hover:bg-red-50 hover:text-red-600"
              >
                <FiTrash2 size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/* Service-specific inspection checks, asked after the general site checks */
function InspectionCheckEditor({ checks, onChange }) {
  const addCheck = () => onChange([...checks, { title: '', description: '' }]);
  const removeCheck = (index) => onChange(checks.filter((_, i) => i !== index));
  const updateCheck = (index, field, value) => {
    const updated = [...checks];
    updated[index] = { ...updated[index], [field]: value };
    onChange(updated);
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <label className="text-sm font-medium text-slate-700">Site Inspection Checks</label>
        <button
          type="button"
          onClick={addCheck}
          className="inline-flex items-center gap-1 rounded-lg bg-purple-50 px-2.5 py-1 text-xs font-medium text-purple-700 hover:bg-purple-100"
        >
          <FiPlus size={12} /> Add Check
        </button>
      </div>
      <p className="text-xs text-slate-500">
        Every inspection already asks the general checks (site access, electrical supply, safety equipment).
        Add Yes/No checks specific to this service; a No answer needs a note from the technician.
      </p>
      {checks.length === 0 ? (
        <p className="rounded-lg border border-dashed border-slate-300 px-3 py-4 text-center text-sm text-slate-400">
          No service-specific checks. Only the general checks will be asked.
        </p>
      ) : (
        <div className="space-y-2">
          {checks.map((check, i) => (
            <div key={i} className="flex items-start gap-2 rounded-lg border border-slate-200 bg-slate-50 p-2">
              <span className="mt-2 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-purple-500 text-xs font-bold text-white">
                {i + 1}
              </span>
              <div className="flex-1 space-y-1">
                <input
                  className="w-full rounded-lg border border-slate-200 px-2 py-1.5 text-sm"
                  placeholder="Check, e.g. Roof can carry the panel array"
                  aria-label={`Inspection check ${i + 1}`}
                  value={check.title}
                  onChange={(e) => updateCheck(i, 'title', e.target.value)}
                />
                <input
                  className="w-full rounded-lg border border-slate-200 px-2 py-1.5 text-sm"
                  placeholder="What to look for (optional)"
                  aria-label={`Inspection check ${i + 1} guidance`}
                  value={check.description || ''}
                  onChange={(e) => updateCheck(i, 'description', e.target.value)}
                />
              </div>
              <button
                type="button"
                onClick={() => removeCheck(i)}
                aria-label={`Remove inspection check ${i + 1}`}
                className="mt-1.5 rounded-lg p-1 text-red-400 hover:bg-red-50 hover:text-red-600"
              >
                <FiTrash2 size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/* Equipment Editor */
function EquipmentEditor({ equipment, onChange }) {
  const addItem = () => {
    onChange([...equipment, { name: '', quantity: 1 }]);
  };
  const removeItem = (index) => {
    onChange(equipment.filter((_, i) => i !== index));
  };
  const updateItem = (index, field, value) => {
    const updated = [...equipment];
    updated[index] = { ...updated[index], [field]: value };
    onChange(updated);
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <label className="text-sm font-medium text-slate-700">Checklist Equipment / Tools</label>
        <button
          type="button"
          onClick={addItem}
          className="inline-flex items-center gap-1 rounded-lg bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-600 hover:bg-emerald-100"
        >
          <FiPlus size={12} /> Add Tool
        </button>
      </div>
      {equipment.length === 0 ? (
        <p className="rounded-lg border border-dashed border-slate-300 px-3 py-4 text-center text-sm text-slate-400">
          No required equipment defined.
        </p>
      ) : (
        <div className="space-y-2">
          {equipment.map((item, i) => (
            <div key={i} className="flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 p-2">
              <FiTool size={14} className="shrink-0 text-slate-400" />
              <input
                className="flex-1 rounded-lg border border-slate-200 px-2 py-1.5 text-sm"
                placeholder="Tool name"
                aria-label={`Equipment name ${i + 1}`}
                value={item.name}
                onChange={(e) => updateItem(i, 'name', e.target.value)}
              />
              <input
                type="number"
                min="1"
                className="w-20 rounded-lg border border-slate-200 px-2 py-1.5 text-sm"
                placeholder="Qty"
                aria-label={`Equipment quantity ${i + 1}`}
                value={item.quantity}
                onChange={(e) => updateItem(i, 'quantity', e.target.value)}
              />
              <button
                type="button"
                onClick={() => removeItem(i)}
                aria-label={`Remove equipment item ${i + 1}`}
                className="rounded-lg p-1 text-red-400 hover:bg-red-50 hover:text-red-600"
              >
                <FiTrash2 size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/* Expandable Service Card */
function ServiceCard({ service, requirements, inventoryItems, canManage, canManageInventory, onEdit, onCatalogAction, onSaveRequirement, onDeleteRequirement }) {
  const [expanded, setExpanded] = useState(false);
  const [reqForm, setReqForm] = useState(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef(null);
  const menuButtonRef = useRef(null);
  // An item can be a template for a service only once (the server enforces it too).
  const templatedItemIds = new Set(requirements.map((requirement) => Number(requirement.item)));
  const selectableInventoryItems = inventoryItems.filter((item) => (
    item.status !== 'retired' && !templatedItemIds.has(Number(item.id))
  ));

  useEffect(() => {
    if (!menuOpen) return undefined;

    const handlePointerDown = (event) => {
      if (!menuRef.current?.contains(event.target)) setMenuOpen(false);
    };
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') {
        setMenuOpen(false);
        menuButtonRef.current?.focus();
      }
    };

    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [menuOpen]);

  const startAddRequirement = () => {
    setReqForm({
      service_type: service.id,
      item: selectableInventoryItems[0]?.id || '',
      quantity: 1,
      auto_reserve: true,
      notes: '',
    });
  };

  const handleSaveReq = async () => {
    if (!reqForm) return;
    if (!Number.isFinite(Number(reqForm.quantity)) || Number(reqForm.quantity) < 1) return;
    await onSaveRequirement(reqForm);
    setReqForm(null);
  };

  const procedures = normalizeProcedures(service.procedures);
  const equipment = normalizeEquipment(service.required_equipment);

  return (
    <div className="rounded-xl border border-slate-200 bg-white shadow-sm transition-shadow hover:shadow-md">
      {/* Header */}
      <div className="flex flex-col items-stretch gap-4 px-4 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-5">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 sm:gap-3">
            <span
              className="h-3 w-3 shrink-0 rounded-full ring-2 ring-white"
              style={{ backgroundColor: service.color || '#2563eb' }}
              title={service.color || '#2563eb'}
            />
            <h4 className="min-w-0 basis-[calc(100%-1.5rem)] break-words text-base font-semibold text-slate-900 sm:basis-auto">{service.name}</h4>
            <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
              service.is_active === false
                ? 'bg-slate-100 text-slate-600'
                : 'bg-emerald-50 text-emerald-700'
            }`}>
              {service.is_active === false ? 'Deactivated' : 'Active'}
            </span>
            {service.requires_site_inspection ? (
              <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-700">
                Site inspection first
              </span>
            ) : null}
            <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${service.deposit_policy && service.deposit_policy !== 'none' ? 'bg-blue-50 text-blue-700' : 'bg-slate-100 text-slate-600'}`}>
              {service.deposit_policy === 'percentage'
                ? `${Number(service.deposit_value || 0).toLocaleString('en-PH')}% deposit`
                : service.deposit_policy === 'fixed'
                  ? `${formatCost(service.deposit_value)} deposit`
                  : 'No deposit'}
            </span>
            <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-xs font-semibold text-brand-600">
              {formatDuration(service.estimated_duration)}
            </span>
            {service.category && (
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-600">
                {service.category}
              </span>
            )}
          </div>
          <p className="mt-2 break-words text-sm text-slate-500">{service.description || 'No description'}</p>

          {/* Quick stats row */}
          <div className="mt-2 flex flex-wrap gap-3 text-xs text-slate-500">
            <span className="inline-flex items-center gap-1 font-semibold text-emerald-700">
              {formatCost(service.estimated_cost)}
            </span>
            <span className="inline-flex items-center gap-1">
              <FiClock size={12} className="text-amber-500" />
              Max {service.max_daily_assignments}/day per tech
            </span>
            <span className="inline-flex items-center gap-1">
              <FiList size={12} className="text-brand-500" />
              {procedures.length} step{procedures.length !== 1 ? 's' : ''}
            </span>
            <span className="inline-flex items-center gap-1">
              <FiTool size={12} className="text-violet-500" />
              {equipment.length} tool{equipment.length !== 1 ? 's' : ''}
            </span>
            <span className="inline-flex items-center gap-1">
              <FiPackage size={12} className="text-sky-500" />
              {requirements.length} inventory template{requirements.length !== 1 ? 's' : ''}
            </span>
            <span className="inline-flex items-center gap-1">
              {Number(service.usage_count || 0)} use{Number(service.usage_count || 0) !== 1 ? 's' : ''}
            </span>
          </div>
        </div>

        <div className="flex shrink-0 items-center justify-start gap-2 sm:justify-end">
          <button
            type="button"
            onClick={() => setExpanded(!expanded)}
            aria-expanded={expanded}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-100 px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-200"
          >
            {expanded ? <FiChevronUp size={16} /> : <FiChevronDown size={16} />}
            {expanded ? 'Hide' : 'Details'}
          </button>
          {canManage ? (
            <div className="relative" ref={menuRef}>
              <button
                ref={menuButtonRef}
                type="button"
                aria-label={`Actions for ${service.name}`}
                aria-haspopup="menu"
                aria-expanded={menuOpen}
                onClick={() => setMenuOpen((current) => !current)}
                className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-600 transition hover:border-brand-200 hover:bg-brand-50 hover:text-brand-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
              >
                <FiMoreVertical size={17} aria-hidden="true" />
              </button>
              {menuOpen ? (
                <div
                  role="menu"
                  aria-label={`Service actions for ${service.name}`}
                  className="absolute left-0 top-10 z-20 min-w-44 rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg sm:left-auto sm:right-0"
                >
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      onEdit(service);
                    }}
                    className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm font-medium text-slate-700 hover:bg-slate-100 focus:bg-slate-100 focus:outline-none"
                  >
                    <FiEdit2 size={15} aria-hidden="true" />
                    Edit Service
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      onCatalogAction(service, service.is_active === false ? 'activate' : 'deactivate');
                    }}
                    className={`flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm font-medium focus:outline-none ${
                      service.is_active === false
                        ? 'text-emerald-700 hover:bg-emerald-50 focus:bg-emerald-50'
                        : 'text-amber-700 hover:bg-amber-50 focus:bg-amber-50'
                    }`}
                  >
                    <FiPower size={15} aria-hidden="true" />
                    {service.is_active === false ? 'Reactivate' : 'Deactivate'}
                  </button>
                  {canPermanentlyDeleteService(service) ? (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMenuOpen(false);
                        onCatalogAction(service, 'delete');
                      }}
                      className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm font-medium text-red-700 hover:bg-red-50 focus:bg-red-50 focus:outline-none"
                    >
                      <FiTrash2 size={15} aria-hidden="true" />
                      Delete unused service
                    </button>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>

      {/* Expanded details */}
      {expanded && (
        <div className="border-t border-slate-100 px-5 py-4 space-y-4">
          {/* Procedures */}
          {procedures.length > 0 && (
            <div>
              <h5 className="mb-2 text-sm font-semibold text-slate-700">Procedures</h5>
              <div className="space-y-1.5">
                {procedures.map((proc, i) => (
                  <div key={i} className="flex items-start gap-2 text-sm">
                    <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-brand-100 text-xs font-bold text-brand-600">
                      {proc.step || i + 1}
                    </span>
                    <div>
                      <span className="font-medium text-slate-800">{proc.title || `Step ${i + 1}`}</span>
                      {proc.description && <p className="text-slate-500">{proc.description}</p>}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Required Equipment */}
          {equipment.length > 0 && (
            <div>
              <h5 className="mb-2 text-sm font-semibold text-slate-700">Required Equipment</h5>
              <div className="flex flex-wrap gap-2">
                {equipment.map((item, i) => (
                  <span key={i} className="inline-flex items-center gap-1.5 rounded-lg bg-slate-100 px-3 py-1.5 text-sm text-slate-700">
                    <FiTool size={12} className="text-slate-400" />
                    {item.name} <span className="text-slate-400">x{item.quantity}</span>
                  </span>
                ))}
              </div>
            </div>
          )}

          {/* Inventory Templates */}
          <div>
            <div className="mb-2 flex items-center justify-between">
              <h5 className="text-sm font-semibold text-slate-700">Inventory Templates</h5>
              {canManageInventory && selectableInventoryItems.length > 0 && (
                <button
                  type="button"
                  onClick={startAddRequirement}
                  className="inline-flex items-center gap-1 rounded-lg bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-600 hover:bg-emerald-100"
                >
                  <FiPlus size={12} /> Add
                </button>
              )}
            </div>

            {requirements.length === 0 && !reqForm ? (
              <p className="text-sm text-slate-400">No inventory templates configured.</p>
            ) : (
              <div className="space-y-1.5">
                {requirements.map((req) => (
                  <div key={req.id} className="flex items-center justify-between rounded-lg bg-slate-50 px-3 py-2 text-sm">
                    <div>
                      <span className="font-medium text-slate-800">{req.item_name}</span>
                      <span className="ml-2 text-slate-400">x{req.quantity}</span>
                      <span className="ml-2 text-slate-400">({req.auto_reserve ? 'Auto' : 'Manual'})</span>
                    </div>
                    {canManageInventory ? <button
                      type="button"
                      onClick={() => onDeleteRequirement(req.id)}
                      aria-label={`Remove inventory template ${req.item_name}`}
                      className="rounded p-1 text-red-400 hover:text-red-600"
                    >
                      <FiTrash2 size={13} />
                    </button> : null}
                  </div>
                ))}
              </div>
            )}

            {/* Inline add requirement form */}
            {reqForm && (
              <div className="mt-2 flex flex-wrap items-end gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
                <select
                  className="flex-1 rounded-lg border border-slate-200 px-2 py-1.5 text-sm"
                  aria-label="Inventory template item"
                  value={reqForm.item}
                  onChange={(e) => setReqForm({ ...reqForm, item: Number(e.target.value) })}
                >
                  {selectableInventoryItems.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name} ({item.available_quantity ?? item.quantity ?? 0} available)
                    </option>
                  ))}
                </select>
                <input
                  type="number"
                  min="1"
                  className="w-20 rounded-lg border border-slate-200 px-2 py-1.5 text-sm"
                  aria-label="Inventory requirement quantity"
                  value={reqForm.quantity}
                  onChange={(e) => setReqForm({ ...reqForm, quantity: e.target.value })}
                />
                <button
                  type="button"
                  onClick={handleSaveReq}
                  disabled={!Number.isFinite(Number(reqForm.quantity)) || Number(reqForm.quantity) < 1}
                  className="rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Save
                </button>
                <button
                  type="button"
                  onClick={() => setReqForm(null)}
                  className="rounded-lg bg-slate-200 px-3 py-1.5 text-sm hover:bg-slate-300"
                >
                  Dismiss
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/* Main Page */
export default function AdminServices() {
  const { user } = useAuth();
  const canManageServices = hasAnyCapability(user, SERVICE_CATALOG_MANAGE_CAPABILITIES);
  const canViewInventory = hasAnyCapability(user, INVENTORY_VIEW_CAPABILITIES);
  const canManageInventory = hasAnyCapability(user, INVENTORY_MANAGE_CAPABILITIES);
  const [services, setServices] = useState([]);
  const [inventoryItems, setInventoryItems] = useState([]);
  const [requirements, setRequirements] = useState([]);
  const [loading, setLoading] = useState(true);
  const [editingService, setEditingService] = useState(null);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [serviceActionBusy, setServiceActionBusy] = useState(false);
  const [requirementDeleteTarget, setRequirementDeleteTarget] = useState(null);
  const [serviceFormData, setServiceFormData] = useState(DEFAULT_SERVICE_FORM);
  // Page-level messages carry an explicit tone; guessing from words showed errors in green.
  const [feedback, setFeedbackState] = useState({ text: '', tone: 'success' });
  const setFeedback = (text, tone = 'success') => setFeedbackState({ text: text || '', tone });
  const showError = (text) => setFeedback(text, 'error');
  // Errors while the form is open are shown inside the form, not behind it.
  const [formError, setFormError] = useState('');
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const formSnapshot = useRef(JSON.stringify(DEFAULT_SERVICE_FORM));
  const [showForm, setShowForm] = useState(false);
  const [serviceVisibility, setServiceVisibility] = useState('active');

  const load = async () => {
    setLoading(true);
    try {
      const [serviceList, inventoryList, requirementList] = await Promise.all([
        fetchServices(),
        canViewInventory ? fetchInventory() : Promise.resolve([]),
        canViewInventory ? fetchServiceInventoryRequirements() : Promise.resolve([])
      ]);
      setServices(serviceList);
      setInventoryItems(inventoryList);
      setRequirements(requirementList.map(normalizeRequirement));
    } catch (error) {
      setServices([]);
      setInventoryItems([]);
      setRequirements([]);
      showError(error.message || 'Unable to load services.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, [canViewInventory]);

  const onSaveService = async () => {
    try {
      const serviceName = serviceFormData.name.trim();
      if (!serviceName) {
        setFormError('Service name is required.');
        return;
      }
      if (services.some((service) => service.name.toLowerCase() === serviceName.toLowerCase() && service.id !== editingService?.id)) {
        setFormError('A service with this name already exists.');
        return;
      }
      if (Number(serviceFormData.estimated_duration || 0) <= 0) {
        setFormError('Duration must be greater than zero.');
        return;
      }
      if (Number(serviceFormData.estimated_cost || 0) < 0) {
        setFormError('Estimated cost cannot be negative.');
        return;
      }
      if (Number(serviceFormData.max_daily_assignments || 0) <= 0) {
        setFormError('Max daily assignments must be at least 1.');
        return;
      }
      const invalidEquipment = serviceFormData.required_equipment.find((item) => (
        String(item?.name || '').trim()
        && (!Number.isFinite(Number(item?.quantity)) || Number(item.quantity) < 1)
      ));
      if (invalidEquipment) {
        setFormError(`Equipment quantity must be at least 1 for ${invalidEquipment.name || 'each item'}.`);
        return;
      }
      if (serviceFormData.deposit_policy === 'percentage' && (Number(serviceFormData.deposit_value) <= 0 || Number(serviceFormData.deposit_value) > 100)) {
        setFormError('Deposit percentage must be greater than 0 and no more than 100.');
        return;
      }
      if (serviceFormData.deposit_policy === 'fixed' && Number(serviceFormData.deposit_value) <= 0) {
        setFormError('Fixed deposit amount must be greater than zero.');
        return;
      }

      const payload = {
        ...serviceFormData,
        name: serviceName,
        description: serviceFormData.description.trim(),
        category: serviceFormData.category.trim(),
        icon: serviceFormData.icon.trim(),
        display_order: Number(serviceFormData.display_order || 0),
        deposit_value: serviceFormData.deposit_policy === 'none' ? 0 : Number(serviceFormData.deposit_value || 0),
        maintenance_service: serviceFormData.maintenance_service ? Number(serviceFormData.maintenance_service) : null,
      };

      setFormError('');
      if (editingService) {
        await updateService(editingService.id, payload);
        setFeedback(`${serviceName} updated.`);
      } else {
        await createService(payload);
        setFeedback(`${serviceName} created.`);
      }
      closeForm();
      await load();
    } catch (error) {
      setFormError(error.message || 'Unable to save the service.');
    }
  };

  const openForm = (service = null) => {
    const formState = service ? toServiceFormState(service) : DEFAULT_SERVICE_FORM;
    setEditingService(service);
    setServiceFormData(formState);
    formSnapshot.current = JSON.stringify(formState);
    setFormError('');
    setConfirmDiscard(false);
    setShowForm(true);
    setFeedback('');
  };

  const closeForm = () => {
    setServiceFormData(DEFAULT_SERVICE_FORM);
    setEditingService(null);
    setFormError('');
    setConfirmDiscard(false);
    setShowForm(false);
  };

  // Backdrop, Escape, Close and Dismiss ask before throwing away unsaved changes.
  const requestCloseForm = () => {
    if (JSON.stringify(serviceFormData) !== formSnapshot.current) {
      setConfirmDiscard(true);
      return;
    }
    closeForm();
  };

  useEffect(() => {
    if (!showForm) return undefined;
    const handleKeyDown = (event) => {
      if (event.key !== 'Escape') return;
      if (confirmDiscard) setConfirmDiscard(false);
      else requestCloseForm();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  });

  const onConfirmCatalogAction = async () => {
    if (!deleteTarget || serviceActionBusy) return;
    const { service, mode } = deleteTarget;
    setServiceActionBusy(true);
    try {
      if (mode === 'activate' || mode === 'deactivate') {
        const isActivating = mode === 'activate';
        await updateService(service.id, { ...service, is_active: isActivating });
        setFeedback(isActivating
          ? `${service.name} is active and available for new requests again.`
          : `${service.name} is now inactive and hidden from new requests. Historical records were preserved. Use the Deactivated services view to reactivate it.`);
      } else {
        await deleteService(service.id);
        setFeedback(`${service.name} was deleted.`);
      }
      setDeleteTarget(null);
      await load();
    } catch (error) {
      showError(error.message || `Unable to ${mode} service.`);
    } finally {
      setServiceActionBusy(false);
    }
  };

  const onEditService = (service) => openForm(service);

  const onSaveRequirement = async (formData) => {
    try {
      await createServiceInventoryRequirement(formData);
      setFeedback('Inventory template added.');
      await load();
    } catch (error) {
      showError(error.message || 'Unable to save the inventory template.');
    }
  };

  const onDeleteRequirement = async (id) => {
    try {
      await deleteServiceInventoryRequirement(id);
      setFeedback('Template removed.');
      setRequirementDeleteTarget(null);
      await load();
    } catch (error) {
      showError(error.message || 'Unable to remove the inventory template.');
    }
  };

  const durationParts = getDurationParts(serviceFormData.estimated_duration);
  const activeServiceCount = services.filter((service) => service.is_active !== false).length;
  const deactivatedServiceCount = services.length - activeServiceCount;
  const visibleServices = services.filter((service) => {
    if (serviceVisibility === 'active') return service.is_active !== false;
    if (serviceVisibility === 'deactivated') return service.is_active === false;
    return true;
  });

  return (
    <Layout>
      {feedback.text && (
        <div
          role={feedback.tone === 'error' ? 'alert' : 'status'}
          className={`mb-4 rounded-xl border px-4 py-3 text-sm ${
            feedback.tone === 'error'
              ? 'border-red-200 bg-red-50 text-red-700'
              : 'border-emerald-200 bg-emerald-50 text-emerald-700'
          }`}
        >
          {feedback.text}
        </div>
      )}

      {/* Service Form */}
      {showForm && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 px-4 py-6 backdrop-blur-sm"
          onClick={requestCloseForm}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="service-form-title"
            className="max-h-[90vh] w-full max-w-4xl overflow-y-auto rounded-2xl border border-slate-200 bg-white shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 px-6 py-5">
              <div>
                <p className="text-xs font-semibold uppercase tracking-[0.16em] text-brand-600">Services</p>
                <h3 id="service-form-title" className="mt-1 text-lg font-semibold text-slate-950">
                  {editingService ? 'Manage Service' : 'Create Service'}
                </h3>
              </div>
              <button
                type="button"
                onClick={requestCloseForm}
                className="rounded-xl border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
              >
                Close
              </button>
            </div>

          <div className="grid grid-cols-1 gap-4 px-6 py-5 md:grid-cols-2">
            <div>
              <label htmlFor="service-name" className="mb-1 block text-sm font-medium text-slate-700">Service Name</label>
              <input
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                id="service-name"
                placeholder="e.g. Aircon Installation"
                value={serviceFormData.name}
                onChange={(e) => setServiceFormData({ ...serviceFormData, name: e.target.value })}
                required
              />
            </div>
            <div>
              <label htmlFor="service-category" className="mb-1 block text-sm font-medium text-slate-700">Category</label>
              <input
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                id="service-category"
                placeholder="e.g. Solar, Air Conditioning, FDAS"
                value={serviceFormData.category}
                onChange={(e) => setServiceFormData({ ...serviceFormData, category: e.target.value })}
              />
            </div>
            <div>
              <label className="mb-1 block text-sm font-medium text-slate-700">Service Color</label>
              <div className="flex items-center gap-2">
                <input
                  type="color"
                  aria-label="Service color picker"
                  className="h-10 w-12 rounded-lg border border-slate-200 bg-white p-1"
                  value={serviceFormData.color || '#2563eb'}
                  onChange={(e) => setServiceFormData({ ...serviceFormData, color: e.target.value })}
                />
                <input
                  className="min-w-0 flex-1 rounded-xl border border-slate-200 px-3 py-2 text-sm"
                  value={serviceFormData.color}
                  onChange={(e) => setServiceFormData({ ...serviceFormData, color: e.target.value })}
                  aria-label="Service color hex code"
                  placeholder="#2563eb"
                />
              </div>
            </div>
            <div>
              <label htmlFor="service-display-order" className="mb-1 block text-sm font-medium text-slate-700">Display Order</label>
              <input
                type="number"
                min="0"
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                id="service-display-order"
                value={serviceFormData.display_order}
                onChange={(e) => setServiceFormData({ ...serviceFormData, display_order: e.target.value })}
              />
            </div>
            <div>
              <label htmlFor="service-icon" className="mb-1 block text-sm font-medium text-slate-700">Icon Key</label>
              <input
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                id="service-icon"
                placeholder="Optional, e.g. solar, aircon, fire"
                value={serviceFormData.icon}
                onChange={(e) => setServiceFormData({ ...serviceFormData, icon: e.target.value })}
              />
            </div>
            <div>
              <label className="mb-1 block text-sm font-medium text-slate-700">Service Duration</label>
              <div className="grid grid-cols-3 gap-2">
                <div className="relative">
                  <input
                    type="number"
                    min="0"
                    aria-label="Service duration days"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 pr-12 text-sm"
                    value={durationParts.days}
                    onChange={(e) => setServiceFormData({
                      ...serviceFormData,
                      estimated_duration: mergeDurationPart(serviceFormData.estimated_duration, 'days', e.target.value)
                    })}
                  />
                  <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-slate-500">day</span>
                </div>
                <div className="relative">
                  <input
                    type="number"
                    min="0"
                    max="7"
                    aria-label="Service duration hours"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 pr-12 text-sm"
                    value={durationParts.hours}
                    onChange={(e) => setServiceFormData({
                      ...serviceFormData,
                      estimated_duration: mergeDurationPart(serviceFormData.estimated_duration, 'hours', e.target.value)
                    })}
                  />
                  <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-slate-500">hr</span>
                </div>
                <div className="relative">
                  <input
                    type="number"
                    min="0"
                    max="59"
                    aria-label="Service duration minutes"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 pr-12 text-sm"
                    value={durationParts.minutes}
                    onChange={(e) => setServiceFormData({
                      ...serviceFormData,
                      estimated_duration: mergeDurationPart(serviceFormData.estimated_duration, 'minutes', e.target.value)
                    })}
                  />
                  <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs text-slate-500">min</span>
                </div>
              </div>
              <p className="mt-1 text-xs text-slate-500">
                {formatDuration(serviceFormData.estimated_duration)} total. One day equals 8 working hours for technician scheduling.
              </p>
            </div>
            <div>
              <label htmlFor="service-cost" className="mb-1 block text-sm font-medium text-slate-700">Estimated Cost (Philippine Peso)</label>
              <div className="relative">
                <MoneyInput
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 pl-12 text-sm"
                  id="service-cost"
                  value={serviceFormData.estimated_cost}
                  onValueChange={(amount) => setServiceFormData({ ...serviceFormData, estimated_cost: amount })}
                />
                <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-xs font-semibold text-slate-500">PHP</span>
              </div>
            </div>
            <div>
              <label className="mb-1 block text-sm font-medium text-slate-700">Max Daily Assignments (per tech)</label>
              <input
                type="number"
                min="1"
                aria-label="Max daily assignments per technician"
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                value={serviceFormData.max_daily_assignments}
                onChange={(e) => setServiceFormData({ ...serviceFormData, max_daily_assignments: e.target.value })}
              />
            </div>
            <div className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2">
              <span>
                <span className="block text-sm font-medium text-slate-700">Available for new requests</span>
                <span className="block text-xs text-slate-500">Use the service card action menu so status changes remain confirmed.</span>
              </span>
              <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${
                serviceFormData.is_active ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-200 text-slate-600'
              }`}>
                {serviceFormData.is_active ? 'Active' : 'Inactive'}
              </span>
            </div>
            <label className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 px-3 py-2">
              <span>
                <span className="block text-sm font-medium text-slate-700">Requires site inspection first</span>
                <span className="block text-xs text-slate-500">Jobs for this service are dispatched as an inspection visit, and service work is scheduled only after the inspection is reviewed. Leave off for routine work such as cleaning or maintenance.</span>
              </span>
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                checked={Boolean(serviceFormData.requires_site_inspection)}
                onChange={(e) => setServiceFormData({ ...serviceFormData, requires_site_inspection: e.target.checked })}
              />
            </label>
            <div className="rounded-xl border border-slate-200 p-3 md:col-span-2">
              <label className="mb-1 block text-sm font-medium text-slate-700" htmlFor="service-deposit-policy">Pre-service deposit</label>
              <select
                id="service-deposit-policy"
                value={serviceFormData.deposit_policy}
                onChange={(event) => setServiceFormData({
                  ...serviceFormData,
                  deposit_policy: event.target.value,
                  deposit_value: event.target.value === 'none' ? 0 : serviceFormData.deposit_value,
                })}
                className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
              >
                <option value="none">No deposit required</option>
                <option value="percentage">Percentage of accepted quotation</option>
                <option value="fixed">Fixed PHP amount</option>
              </select>
              {serviceFormData.deposit_policy !== 'none' ? (
                <div className="relative mt-3">
                  {serviceFormData.deposit_policy !== 'percentage' ? (
                    <MoneyInput
                      aria-label="Fixed deposit amount"
                      value={serviceFormData.deposit_value}
                      onValueChange={(amount) => setServiceFormData({ ...serviceFormData, deposit_value: amount })}
                      className="w-full rounded-xl border border-slate-200 px-3 py-2 pr-16 text-sm"
                    />
                  ) : (
                  <input
                    aria-label={serviceFormData.deposit_policy === 'percentage' ? 'Deposit percentage' : 'Fixed deposit amount'}
                    type="number"
                    min="0.01"
                    max={serviceFormData.deposit_policy === 'percentage' ? 100 : undefined}
                    step="0.01"
                    value={serviceFormData.deposit_value}
                    onChange={(event) => setServiceFormData({ ...serviceFormData, deposit_value: event.target.value })}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 pr-16 text-sm"
                  />
                  )}
                  <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs font-semibold text-slate-500">
                    {serviceFormData.deposit_policy === 'percentage' ? '%' : 'PHP'}
                  </span>
                </div>
              ) : null}
              <p className="mt-2 text-xs text-slate-500">
                This rule is copied into each new quotation. If required, the client must accept the quotation and the office must record the full deposit before service dispatch. Site inspection can still happen first.
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 p-3 md:col-span-2">
              <label className="mb-1 block text-sm font-medium text-slate-700" htmlFor="service-maintenance-service">Maintenance visit service</label>
              <select
                id="service-maintenance-service"
                value={serviceFormData.maintenance_service}
                onChange={(event) => setServiceFormData({ ...serviceFormData, maintenance_service: event.target.value })}
                className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
              >
                <option value="">Same as this service</option>
                {services
                  .filter((option) => option.is_active !== false || String(option.id) === serviceFormData.maintenance_service)
                  .map((option) => <option key={option.id} value={String(option.id)}>{option.name}</option>)}
              </select>
              <p className="mt-2 text-xs text-slate-500">
                When this job's maintenance is due, a booked visit uses this service. For example, Solar Installation can be maintained with Solar Panel Cleaning. It can still be changed when booking.
              </p>
            </div>
            <div className="md:col-span-2">
              <label htmlFor="service-description" className="mb-1 block text-sm font-medium text-slate-700">Description</label>
              <textarea
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                rows={2}
                id="service-description"
                placeholder="Describe the service"
                value={serviceFormData.description}
                onChange={(e) => setServiceFormData({ ...serviceFormData, description: e.target.value })}
              />
            </div>
          </div>

          {/* Procedures */}
          <div className="px-6 pb-5">
            <ProcedureEditor
              procedures={serviceFormData.procedures}
              onChange={(procedures) => setServiceFormData({ ...serviceFormData, procedures })}
            />
          </div>

          {/* Inspection checks only matter when the service is dispatched as an inspection first */}
          {serviceFormData.requires_site_inspection && (
            <div className="px-6 pb-5">
              <InspectionCheckEditor
                checks={serviceFormData.inspection_procedures}
                onChange={(inspection_procedures) => setServiceFormData({ ...serviceFormData, inspection_procedures })}
              />
            </div>
          )}

          {/* Equipment */}
          <div className="px-6 pb-5">
            <EquipmentEditor
              equipment={serviceFormData.required_equipment}
              onChange={(required_equipment) => setServiceFormData({ ...serviceFormData, required_equipment })}
            />
          </div>

          <div className="sticky bottom-0 border-t border-slate-200 bg-white px-6 py-4">
          {formError ? (
            <p role="alert" className="mb-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm font-medium text-red-700">
              {formError}
            </p>
          ) : null}
          {confirmDiscard ? (
            <div role="alertdialog" aria-labelledby="discard-service-title" className="mb-3 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2">
              <p id="discard-service-title" className="text-sm font-medium text-amber-900">Discard your unsaved changes?</p>
              <div className="flex gap-2">
                <button type="button" onClick={() => setConfirmDiscard(false)} className="rounded-lg border border-amber-300 bg-white px-3 py-1.5 text-sm font-semibold text-amber-900 hover:bg-amber-100">
                  Keep editing
                </button>
                <button type="button" onClick={closeForm} className="rounded-lg bg-amber-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-amber-700">
                  Discard changes
                </button>
              </div>
            </div>
          ) : null}
          <div className="flex justify-end gap-3">
            <button
              type="button"
              onClick={requestCloseForm}
              className="rounded-xl border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
            >
              Dismiss
            </button>
            <button
              type="button"
              className="rounded-xl bg-brand-500 px-4 py-2 text-sm font-semibold text-white transition hover:bg-brand-600"
              onClick={onSaveService}
            >
              {editingService ? 'Save Changes' : 'Create Service'}
            </button>
          </div>
          </div>
          </div>
        </div>
      )}

      <div
        className="mb-3 flex flex-wrap items-center justify-between gap-3"
        role="region"
        aria-label="Service catalog controls"
      >
        <p className="text-xs font-medium text-slate-500">
          {activeServiceCount} active · {deactivatedServiceCount} deactivated
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <label>
            <span className="sr-only">Service visibility</span>
            <select
              value={serviceVisibility}
              onChange={(event) => setServiceVisibility(event.target.value)}
              className="h-10 min-w-[190px] rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 shadow-sm"
            >
              <option value="active">Active Services ({activeServiceCount})</option>
              <option value="deactivated">Deactivated Services ({deactivatedServiceCount})</option>
              <option value="all">All Services ({services.length})</option>
            </select>
          </label>
          <ExcelImportExport
            dataset="services"
            label="Services"
            canExport={hasAnyCapability(user, SERVICE_CATALOG_VIEW_CAPABILITIES)}
            canImport={canManageServices}
            onImported={() => load()}
          />
          {canManageServices ? (
            <button
              type="button"
              onClick={() => openForm()}
              className="inline-flex h-10 items-center gap-1.5 rounded-lg bg-brand-500 px-4 text-sm font-semibold text-white shadow-sm hover:bg-brand-600"
            >
              <FiPlus size={15} aria-hidden="true" />
              Add Service
            </button>
          ) : null}
        </div>
      </div>

      {/* Services List */}
      {/* Skeleton only on the first load: replacing the list on every reload collapsed the open cards. */}
      {loading && services.length === 0 ? (
        <ListSkeleton rows={5} />
      ) : services.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-white px-4 py-5 text-sm text-slate-500">
          No services yet. Use Add Service to create the first catalog entry.
        </div>
      ) : (
        <section aria-labelledby="service-catalog-heading">
          <h3 id="service-catalog-heading" className="sr-only">Service catalog</h3>

          {visibleServices.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white px-4 py-5 text-sm font-medium text-slate-600">
              {serviceVisibility === 'deactivated' ? 'No deactivated services.' : 'No active services.'}
            </div>
          ) : <div className="space-y-3">
          {visibleServices.map((service) => (
            <ServiceCard
              key={service.id}
              service={service}
              requirements={requirements.filter((r) => Number(r.service_type) === Number(service.id))}
              inventoryItems={inventoryItems}
              canManage={canManageServices}
              canManageInventory={canManageServices && canManageInventory}
              onEdit={onEditService}
              onCatalogAction={(target, mode) => setDeleteTarget({
                service: target,
                mode,
              })}
              onSaveRequirement={onSaveRequirement}
              onDeleteRequirement={(id) => {
                const target = requirements.find((requirement) => requirement.id === id);
                setRequirementDeleteTarget(target || { id });
              }}
            />
          ))}
          </div>}
        </section>
      )}

      {deleteTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 px-4 py-6 backdrop-blur-sm"
          onClick={() => {
            if (!serviceActionBusy) setDeleteTarget(null);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="service-catalog-action-title"
            className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <h3 id="service-catalog-action-title" className="text-lg font-semibold text-slate-950">
              {deleteTarget.mode === 'activate'
                ? 'Activate service?'
                : (deleteTarget.mode === 'deactivate' ? 'Deactivate service?' : 'Delete unused service?')}
            </h3>
            <p className="mt-2 text-sm leading-6 text-slate-600">
              {deleteTarget.mode === 'activate' ? (
                <>
                  <span className="font-semibold text-slate-900">{deleteTarget.service.name}</span> will become available for new client and staff requests again. Existing history will remain unchanged.
                </>
              ) : deleteTarget.mode === 'deactivate' ? (
                <>
                  <span className="font-semibold text-slate-900">{deleteTarget.service.name}</span> has {Number(deleteTarget.service.usage_count || 0)} historical reference{Number(deleteTarget.service.usage_count || 0) === 1 ? '' : 's'}. It will be hidden from new requests while all existing records remain available.
                </>
              ) : (
                <>
                  This permanently removes <span className="font-semibold text-slate-900">{deleteTarget.service.name}</span>. It has no request, ticket, or maintenance history.
                </>
              )}
            </p>
            <div className="mt-6 flex justify-end gap-3">
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                disabled={serviceActionBusy}
                className="rounded-xl border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
              >
                Dismiss
              </button>
              <button
                type="button"
                onClick={onConfirmCatalogAction}
                disabled={serviceActionBusy}
                className={`rounded-xl px-4 py-2 text-sm font-semibold text-white transition disabled:cursor-not-allowed disabled:opacity-60 ${
                  deleteTarget.mode === 'activate'
                    ? 'bg-emerald-600 hover:bg-emerald-700'
                    : (deleteTarget.mode === 'deactivate'
                      ? 'bg-amber-600 hover:bg-amber-700'
                      : 'bg-red-600 hover:bg-red-700')
                }`}
              >
                {serviceActionBusy
                  ? (deleteTarget.mode === 'activate'
                    ? 'Activating...'
                    : (deleteTarget.mode === 'deactivate' ? 'Deactivating...' : 'Deleting...'))
                  : (deleteTarget.mode === 'activate'
                    ? 'Activate service'
                    : (deleteTarget.mode === 'deactivate' ? 'Deactivate service' : 'Delete permanently'))}
              </button>
            </div>
          </div>
        </div>
      )}

      {requirementDeleteTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 px-4 py-6 backdrop-blur-sm"
          onClick={() => setRequirementDeleteTarget(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="remove-template-title"
            className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <h3 id="remove-template-title" className="text-lg font-semibold text-slate-950">Remove inventory template?</h3>
            <p className="mt-2 text-sm leading-6 text-slate-600">
              This removes the template from this service. It does not delete the inventory item itself.
            </p>
            <div className="mt-6 flex justify-end gap-3">
              <button
                type="button"
                onClick={() => setRequirementDeleteTarget(null)}
                className="rounded-xl border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
              >
                Dismiss
              </button>
              <button
                type="button"
                onClick={() => onDeleteRequirement(requirementDeleteTarget.id)}
                className="rounded-xl bg-red-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-red-700"
              >
                Remove
              </button>
            </div>
          </div>
        </div>
      )}
    </Layout>
  );
}
