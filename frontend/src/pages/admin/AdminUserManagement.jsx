import { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { FiEye, FiEyeOff, FiLoader, FiPlus, FiSearch, FiSettings, FiUserCheck, FiUsers, FiX } from 'react-icons/fi';
import Layout from '../../components/layout/Layout';
import { TableSkeleton } from '../../components/ui/LoadingSkeleton';
import ConfirmationDialog from '../../components/shared/ConfirmationDialog';
import useEscapeKey from '../../hooks/useEscapeKey';
import { useAuth } from '../../context/AuthContext';
import ExcelImportExport from '../../components/shared/ExcelImportExport';
import {
  api,
  createAdminClient,
  createAdminTechnician,
  createAdminUser,
  deactivateAdminUser,
  deleteAdminClient,
  deleteAdminTechnician,
  fetchAllPages,
  fetchAdminTechnician,
  fetchAdminUsers,
  fetchAssignableCapabilities,
  fetchUserCapabilities,
  updateAdminClient,
  updateAdminTechnician,
  updateAdminTechnicianSkills,
  updateAdminUser,
  updateUserCapabilities
} from '../../api/api';
import {
  CAPABILITIES,
  USER_DIRECTORY_CAPABILITIES,
  USER_MANAGEMENT_CAPABILITIES,
  TECHNICIAN_SKILLS_MANAGE_CAPABILITIES,
  canManageStaffAccess,
  canManageStaffTargetRole,
  hasAnyCapability
} from '../../rbac';
import { formatRoleId } from '../../utils/roleIds';

const ROLE_SECTIONS = [
  { value: 'superadmin', label: 'Superadmin' },
  { value: 'admin', label: 'Administrators' },
  { value: 'technician', label: 'Technicians' },
  { value: 'client', label: 'Clients' }
];
const CREATE_ROLE_SECTIONS = ROLE_SECTIONS.filter((section) => section.value !== 'superadmin');
const ACCESS_AREA_DEFINITIONS = [
  {
    roles: ['admin', 'superadmin'],
    label: 'Dashboard',
    capabilities: [CAPABILITIES.adminOperationsDashboardView, CAPABILITIES.afterSalesDashboardView]
  },
  {
    roles: ['admin', 'superadmin'],
    label: 'Tickets',
    capabilities: [CAPABILITIES.adminTicketsView]
  },
  {
    roles: ['admin', 'superadmin'],
    label: 'Dispatch',
    capabilities: [CAPABILITIES.adminDispatchView]
  },
  {
    roles: ['admin', 'superadmin'],
    label: 'Tracking',
    capabilities: [CAPABILITIES.adminTrackingView]
  },
  {
    roles: ['admin', 'superadmin'],
    label: 'After Sales',
    capabilities: [
      CAPABILITIES.afterSalesDashboardView,
      CAPABILITIES.afterSalesCasesView,
      CAPABILITIES.afterSalesCasesManage
    ]
  },
  {
    roles: ['admin', 'superadmin'],
    label: 'Job History',
    capabilities: [CAPABILITIES.adminJobHistoryView]
  },
  {
    roles: ['admin', 'superadmin'],
    label: 'User Directory',
    capabilities: [CAPABILITIES.userDirectoryView]
  },
  {
    roles: ['admin', 'superadmin'],
    label: 'Access Control',
    capabilities: [CAPABILITIES.manageStaffCapabilities]
  },
  {
    roles: ['technician'],
    label: 'Dashboard',
    capabilities: [CAPABILITIES.technicianDashboardView]
  },
  {
    roles: ['technician'],
    label: 'Jobs',
    capabilities: [CAPABILITIES.technicianJobsView]
  },
  {
    roles: ['technician'],
    label: 'Schedule',
    capabilities: [CAPABILITIES.technicianScheduleView]
  },
  {
    roles: ['technician'],
    label: 'Navigation',
    capabilities: [CAPABILITIES.technicianNavigationView]
  },
  {
    roles: ['technician'],
    label: 'Checklist',
    capabilities: [CAPABILITIES.technicianChecklistView]
  },
  {
    roles: ['technician'],
    label: 'Messages',
    capabilities: [CAPABILITIES.technicianMessagesView]
  },
  {
    roles: ['technician'],
    label: 'History',
    capabilities: [CAPABILITIES.technicianHistoryView]
  },
  {
    roles: ['technician'],
    label: 'Profile',
    capabilities: [CAPABILITIES.technicianProfileView]
  }
];
const inputClass = 'w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 outline-none transition focus:border-brand-400 focus:ring-2 focus:ring-brand-100 disabled:bg-slate-50 disabled:text-slate-500';
const panelClass = 'rounded-lg border border-slate-200 bg-white p-5 shadow-sm';
const ITEMS_PER_PAGE = 10;
const emptyCreate = { username: '', name: '', role: 'technician', email: '', phone: '', address: '', status: 'available', password: '', passwordConfirm: '' };
const emptyEdit = { name: '', email: '', phone: '', address: '', status: 'available', lat: '', lng: '', skills: [] };
const emptySkillEntry = { service_type: '', skill_level: 'intermediate' };
const SKILL_LEVEL_OPTIONS = [
  { value: 'beginner', label: 'Beginner' },
  { value: 'intermediate', label: 'Intermediate' },
  { value: 'expert', label: 'Expert' }
];

const PH_MOBILE_MESSAGE = 'Phone must be a Philippine mobile number starting with 09 (11 digits).';
const isPhMobile = (value) => {
  const digits = String(value || '').replace(/\D/g, '');
  return digits.startsWith('09') && digits.length === 11;
};
// An account that was given an email but has not confirmed it yet cannot sign in.
const isPendingVerification = (record) => Boolean(record.email) && !record.email_verified;
const sameCapabilities = (left, right) => JSON.stringify([...left].sort()) === JSON.stringify([...right].sort());

const getRoleLabel = (role) => ROLE_SECTIONS.find((section) => section.value === role)?.label || role || 'Unknown';
const getRoleBadgeLabel = (role) => ({
  superadmin: 'Superadmin',
  admin: 'Administrator',
  technician: 'Technician',
  client: 'Client'
}[role] || role || 'Unknown');
const getEntityLabel = (role) => (role === 'technician' ? 'Technician' : role === 'client' ? 'Client' : role === 'admin' ? 'Administrator' : 'User');
const isHardDeleteRole = (role) => false;
const getAllowedRoleFilter = (canViewAllUsers, search) => {
  const requested = new URLSearchParams(search).get('role');
  const allowed = canViewAllUsers ? ['all', ...ROLE_SECTIONS.map((section) => section.value)] : ['technician'];
  return allowed.includes(requested) ? requested : (canViewAllUsers ? 'all' : 'technician');
};
const getTechnicianStatusLabel = (status) => (status === 'available' ? 'Available' : status === 'on_job' ? 'On job' : 'Offline');
const sanitizeCapabilities = (capabilities = [], availableCapabilities = []) => {
  const allowedCapabilities = new Set((availableCapabilities || []).map((item) => item.code));
  return capabilities.filter((capability) => allowedCapabilities.has(capability));
};
const matchesSearch = (user, query) => !query || [
  user.username,
  user.first_name,
  user.last_name,
  user.name,
  user.email,
  user.phone,
  user.address,
  user.role,
  getRoleLabel(user.role),
  user.role === 'technician' ? getTechnicianStatusLabel(user.technicianStatus) : '',
  isPendingVerification(user) ? 'pending verification' : '',
  user.active ? 'active' : 'inactive'
].some((value) => String(value || '').toLowerCase().includes(query));
const getFullName = (user) => [user.first_name, user.last_name].filter(Boolean).join(' ').trim() || '-';
const getAddressSummary = (user) => user.address || 'No address on file';
const getAccessAreas = (record) => {
  if (record.role === 'superadmin') return ['All areas'];
  const capabilitySet = new Set(record.capabilities || []);
  return ACCESS_AREA_DEFINITIONS
    .filter((area) => area.roles.includes(record.role) && area.capabilities.some((capability) => capabilitySet.has(capability)))
    .map((area) => area.label);
};
const groupCapabilitiesByCategory = (capabilities = []) => capabilities.reduce((groups, capability) => {
  const category = capability.category || 'General';
  return {
    ...groups,
    [category]: [...(groups[category] || []), capability]
  };
}, {});

export default function AdminUserManagement() {
  const location = useLocation();
  const { user } = useAuth();
  const isSuperadmin = user?.role === 'superadmin';
  const canViewAllUsers = isSuperadmin || (user?.role === 'admin' && hasAnyCapability(user, USER_DIRECTORY_CAPABILITIES));
  const canManageUsers = isSuperadmin || (user?.role === 'admin' && hasAnyCapability(user, USER_MANAGEMENT_CAPABILITIES));
  const canManageTechnicianSkills = isSuperadmin || (user?.role === 'admin' && hasAnyCapability(user, TECHNICIAN_SKILLS_MANAGE_CAPABILITIES));
  const allowCapabilityManagement = canManageStaffAccess(user);
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [catalog, setCatalog] = useState([]);
  const [availableServiceTypes, setAvailableServiceTypes] = useState([]);
  const [createForm, setCreateForm] = useState(emptyCreate);
  const [editForm, setEditForm] = useState(emptyEdit);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [roleFilter, setRoleFilter] = useState(() => getAllowedRoleFilter(canViewAllUsers, location.search));
  const [currentPage, setCurrentPage] = useState(1);
  const [showInactive, setShowInactive] = useState(false);
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [showCreatePassword, setShowCreatePassword] = useState(false);
  const [editingProfileUser, setEditingProfileUser] = useState(null);
  const [editingAccessUser, setEditingAccessUser] = useState(null);
  const [viewingAccessUser, setViewingAccessUser] = useState(null);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [editingCapabilities, setEditingCapabilities] = useState([]);
  const [busyUserId, setBusyUserId] = useState(null);
  const [loadingProfileUserId, setLoadingProfileUserId] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isSavingProfile, setIsSavingProfile] = useState(false);
  const [isSavingAccess, setIsSavingAccess] = useState(false);
  // Errors from a dialog are shown inside it; `error` is for the page itself.
  const [dialogError, setDialogError] = useState('');
  const [pendingDiscard, setPendingDiscard] = useState(null);
  const [editBaseline, setEditBaseline] = useState('');
  const [accessBaseline, setAccessBaseline] = useState([]);
  const hasLoadedOnce = useRef(false);

  // Mirrors the server: only a superadmin creates, deactivates or edits clients and admin accounts.
  // An admin may edit technicians (profile with Manage users, skills with Manage technician skills).
  const canCreateAccounts = isSuperadmin;
  const canEditRecord = (record) => {
    if (record.id === user?.id || record.role === 'superadmin') return false;
    if (isSuperadmin) return true;
    return record.role === 'technician' && (canManageUsers || canManageTechnicianSkills);
  };
  const canDeactivateRecord = (record) => isSuperadmin && record.id !== user?.id && record.role !== 'superadmin';
  const createDirty = JSON.stringify(createForm) !== JSON.stringify(emptyCreate);
  const editDirty = Boolean(editingProfileUser) && JSON.stringify(editForm) !== editBaseline;
  const accessDirty = Boolean(editingAccessUser) && !sameCapabilities(editingCapabilities, accessBaseline);

  useEffect(() => {
    if (message) {
      const timer = setTimeout(() => setMessage(''), 3500);
      return () => clearTimeout(timer);
    }
  }, [message]);

  const load = async ({ preserveFeedback = false } = {}) => {
    if (!hasLoadedOnce.current) setLoading(true);
    try {
      const fetchedUsers = await fetchAdminUsers();
      setUsers([...fetchedUsers].sort((left, right) => Number(right.id || 0) - Number(left.id || 0)));
      if (!preserveFeedback) {
        setMessage('');
        setError('');
      }
    } catch (loadError) {
      setUsers([]);
      if (!preserveFeedback) setMessage('');
      setError(loadError.message || 'Unable to load users.');
    } finally {
      hasLoadedOnce.current = true;
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);
  useEffect(() => { setRoleFilter(getAllowedRoleFilter(canViewAllUsers, location.search)); }, [canViewAllUsers, location.search]);
  useEffect(() => { setCurrentPage(1); }, [roleFilter, searchTerm, showInactive]);
  useEffect(() => {
    let isMounted = true;
    fetchAllPages('/services/service-types/').then((data) => {
      if (!isMounted) return;
      const serviceTypes = Array.isArray(data) ? data : [];
      setAvailableServiceTypes(
        [...serviceTypes].sort((left, right) => String(left?.name || '').localeCompare(String(right?.name || '')))
      );
    }).catch(() => {
      if (isMounted) setAvailableServiceTypes([]);
    });
    return () => { isMounted = false; };
  }, []);
  useEffect(() => {
    let isMounted = true;
    if (!allowCapabilityManagement) {
      setCatalog([]);
      return () => { isMounted = false; };
    }
    fetchAssignableCapabilities().then((capabilities) => {
      if (isMounted) setCatalog(Array.isArray(capabilities) ? capabilities : []);
    }).catch(() => {
      if (isMounted) setCatalog([]);
    });
    return () => { isMounted = false; };
  }, [allowCapabilityManagement]);

  const filteredByAccess = useMemo(
    () => (canViewAllUsers ? users : users.filter((record) => canManageStaffTargetRole(record.role))),
    [canViewAllUsers, users]
  );
  const scopedUsers = useMemo(
    () => filteredByAccess.filter((record) => (showInactive ? !record.active : record.active)),
    [filteredByAccess, showInactive]
  );
  const inactiveCount = useMemo(
    () => filteredByAccess.filter((record) => !record.active).length,
    [filteredByAccess]
  );
  useEffect(() => {
    if (showInactive && inactiveCount === 0 && !loading) setShowInactive(false);
  }, [showInactive, inactiveCount, loading]);
  const roleCounts = useMemo(
    () => ROLE_SECTIONS.reduce((counts, section) => ({
      ...counts,
      [section.value]: scopedUsers.filter((record) => record.role === section.value).length
    }), {}),
    [scopedUsers]
  );
  const visibleUsers = useMemo(() => {
    const normalizedSearch = searchTerm.trim().toLowerCase();
    return scopedUsers.filter((record) => (
      (roleFilter === 'all' || record.role === roleFilter) && matchesSearch(record, normalizedSearch)
    ));
  }, [roleFilter, scopedUsers, searchTerm]);
  const totalPages = Math.max(1, Math.ceil(visibleUsers.length / ITEMS_PER_PAGE));
  const safeCurrentPage = Math.min(currentPage, totalPages);
  const pageStartIndex = (safeCurrentPage - 1) * ITEMS_PER_PAGE;
  const paginatedUsers = visibleUsers.slice(pageStartIndex, pageStartIndex + ITEMS_PER_PAGE);
  const capabilityGroups = useMemo(() => groupCapabilitiesByCategory(catalog), [catalog]);

  useEffect(() => {
    if (currentPage !== safeCurrentPage) {
      setCurrentPage(safeCurrentPage);
    }
  }, [currentPage, safeCurrentPage]);

  const canManageAccessTarget = (role) => isSuperadmin
    ? ['admin'].includes(role)
    : false;

  const resetCreate = () => {
    setCreateForm(emptyCreate);
    setShowCreatePassword(false);
    setShowCreateForm(false);
    setDialogError('');
  };
  const closeCreate = () => {
    if (isSubmitting) return;
    if (createDirty) setPendingDiscard('create');
    else resetCreate();
  };
  const resetProfile = () => {
    setEditingProfileUser(null);
    setEditForm(emptyEdit);
    setDialogError('');
  };
  const closeProfile = () => {
    if (isSavingProfile) return;
    if (editDirty) setPendingDiscard('profile');
    else resetProfile();
  };
  const resetAccess = () => {
    setEditingAccessUser(null);
    setEditingCapabilities([]);
    setDialogError('');
  };
  const closeAccess = () => {
    if (isSavingAccess) return;
    if (accessDirty) setPendingDiscard('access');
    else resetAccess();
  };
  const confirmDiscard = () => {
    if (pendingDiscard === 'create') resetCreate();
    if (pendingDiscard === 'profile') resetProfile();
    if (pendingDiscard === 'access') resetAccess();
    setPendingDiscard(null);
  };

  // Escape closes the top layer only; the confirmation dialogs handle their own Escape.
  useEscapeKey(
    Boolean(viewingAccessUser || editingAccessUser || editingProfileUser || showCreateForm) && !pendingDiscard && !deleteTarget,
    () => {
      if (viewingAccessUser) setViewingAccessUser(null);
      else if (editingAccessUser) closeAccess();
      else if (editingProfileUser) closeProfile();
      else if (showCreateForm) closeCreate();
    },
  );

  const handleCreate = async (event) => {
    event.preventDefault();
    if (!canCreateAccounts) return;
    setMessage('');
    setError('');
    setDialogError('');
    if (!createForm.username.trim()) return setDialogError('Username is required.');
    if (createForm.email.trim() && !/^\S+@\S+\.\S+$/.test(createForm.email.trim())) return setDialogError('Enter a valid email address.');
    if (createForm.phone.trim() && !isPhMobile(createForm.phone)) return setDialogError(PH_MOBILE_MESSAGE);
    if (!createForm.password) return setDialogError('Password is required.');
    if (createForm.password.length < 8) return setDialogError('Password must be at least 8 characters.');
    if (createForm.password !== createForm.passwordConfirm) return setDialogError('Passwords do not match.');
    const basePayload = { username: createForm.username.trim(), name: createForm.name, role: createForm.role, email: createForm.email, phone: createForm.phone, password: createForm.password, passwordConfirm: createForm.passwordConfirm };
    setIsSubmitting(true);
    try {
      if (createForm.role === 'technician') await createAdminTechnician({ ...basePayload, status: createForm.status });
      else if (createForm.role === 'client') await createAdminClient({ ...basePayload, address: createForm.address });
      else await createAdminUser(basePayload);
      const createdEmail = createForm.email.trim();
      const createdRole = createForm.role;
      resetCreate();
      setMessage(
        !createdEmail
          ? `${getEntityLabel(createdRole)} created.`
          : createdRole === 'client'
            ? `Client created. A verification email was sent to ${createdEmail}; they appear in this list once they verify.`
            : `${getEntityLabel(createdRole)} created. A verification email was sent to ${createdEmail}; they can sign in once they verify.`,
      );
      await load({ preserveFeedback: true });
    } catch (createError) {
      setDialogError(createError.message || 'Failed to create user.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const openProfileEditor = async (record) => {
    setMessage('');
    setError('');
    setLoadingProfileUserId(record.id);
    try {
      const resolvedRecord = record.role === 'technician'
        ? await fetchAdminTechnician(record.id)
        : record;
      setEditingProfileUser(resolvedRecord);
      setDialogError('');
      const nextForm = {
        ...emptyEdit,
        name: resolvedRecord.name || '',
        email: resolvedRecord.email || '',
        phone: resolvedRecord.phone || '',
        address: resolvedRecord.address || '',
        status: resolvedRecord.role === 'technician' ? resolvedRecord.technicianStatus || 'available' : 'available',
        lat: resolvedRecord.lat || '',
        lng: resolvedRecord.lng || '',
        skills: resolvedRecord.role === 'technician'
          ? (Array.isArray(resolvedRecord.skillDetails) && resolvedRecord.skillDetails.length > 0
              ? resolvedRecord.skillDetails.map((skill) => ({
                  service_type: String(skill.service_type),
                  skill_level: skill.skill_level || 'intermediate'
                }))
              : [])
          : [],
      };
      setEditForm(nextForm);
      setEditBaseline(JSON.stringify(nextForm));
    } catch (loadError) {
      setEditingProfileUser(null);
      setEditForm(emptyEdit);
      setError(loadError.message || 'Unable to load user details.');
    } finally {
      setLoadingProfileUserId(null);
    }
  };

  const saveProfile = async () => {
    if (!editingProfileUser || (!canManageUsers && !canManageTechnicianSkills)) return;
    setDialogError('');
    if (canManageUsers) {
      if (!editForm.name.trim()) {
        setDialogError('Full name is required.');
        return;
      }
      if (editForm.email.trim() && !/^\S+@\S+\.\S+$/.test(editForm.email.trim())) {
        setDialogError('Enter a valid email address.');
        return;
      }
      if (editForm.phone.trim() && !isPhMobile(editForm.phone)) {
        setDialogError(PH_MOBILE_MESSAGE);
        return;
      }
      if (editingProfileUser.role === 'technician') {
        for (const [key, label, limit] of [['lat', 'Latitude', 90], ['lng', 'Longitude', 180]]) {
          const raw = String(editForm[key] ?? '').trim();
          if (raw !== '' && !(Number.isFinite(Number(raw)) && Math.abs(Number(raw)) <= limit)) {
            setDialogError(`${label} must be a number between -${limit} and ${limit}.`);
            return;
          }
        }
      }
    }
    const technicianSkills = editingProfileUser.role === 'technician'
      ? (Array.isArray(editForm.skills) ? editForm.skills : [])
      : [];
    if (editingProfileUser.role === 'technician') {
      const seenServiceTypes = new Set();
      for (let index = 0; index < technicianSkills.length; index += 1) {
        const skill = technicianSkills[index];
        const serviceTypeId = String(skill?.service_type || '').trim();
        if (!serviceTypeId) {
          setDialogError(`Select a service type for skill #${index + 1}.`);
          return;
        }
        if (seenServiceTypes.has(serviceTypeId)) {
          setDialogError('Each service type can only be assigned once per technician.');
          return;
        }
        seenServiceTypes.add(serviceTypeId);
      }
    }
    const updates = { name: editForm.name, email: editForm.email, phone: editForm.phone, active: editingProfileUser.active };
    setIsSavingProfile(true);
    setMessage('');
    setError('');
    setDialogError('');
    try {
      if (editingProfileUser.role === 'technician') {
        const skills = technicianSkills.map((skill) => ({
          service_type: Number(skill.service_type),
          skill_level: skill.skill_level || 'intermediate'
        }));
        const technicianProfileChanged = [
          [editForm.name, editingProfileUser.name || ''],
          [editForm.email, editingProfileUser.email || ''],
          [editForm.phone, editingProfileUser.phone || ''],
          [editForm.status, editingProfileUser.technicianStatus || 'available'],
          [String(editForm.lat || ''), String(editingProfileUser.lat || '')],
          [String(editForm.lng || ''), String(editingProfileUser.lng || '')]
        ].some(([currentValue, originalValue]) => currentValue !== originalValue);

        if (canManageUsers && technicianProfileChanged) {
          await updateAdminTechnician(editingProfileUser.id, {
            ...updates,
            status: editForm.status,
            lat: editForm.lat,
            lng: editForm.lng,
            ...(canManageTechnicianSkills ? { skills } : {})
          });
        } else if (canManageTechnicianSkills) {
          await updateAdminTechnicianSkills(editingProfileUser.id, skills);
        }
      }
      else if (editingProfileUser.role === 'client') await updateAdminClient(editingProfileUser.id, { ...updates, address: editForm.address });
      else await updateAdminUser(editingProfileUser.id, updates);
      const savedName = editForm.name.trim() || editingProfileUser.username;
      resetProfile();
      setMessage(`${savedName} updated.`);
      await load({ preserveFeedback: true });
    } catch (saveError) {
      setDialogError(saveError.message || 'Unable to update user.');
    } finally {
      setIsSavingProfile(false);
    }
  };

  const addSkillRow = () => {
    setEditForm((current) => ({
      ...current,
      skills: [...(Array.isArray(current.skills) ? current.skills : []), { ...emptySkillEntry }]
    }));
  };

  const addAllServiceSkills = () => {
    setEditForm((current) => {
      const currentSkills = Array.isArray(current.skills) ? current.skills : [];
      const assignedSkills = currentSkills.filter((skill) => String(skill?.service_type || '').trim());
      const assignedServiceIds = new Set(assignedSkills.map((skill) => String(skill.service_type)));
      const missingServiceSkills = availableServiceTypes
        .filter((serviceType) => serviceType?.id != null && !assignedServiceIds.has(String(serviceType.id)))
        .map((serviceType) => ({
            service_type: String(serviceType.id),
            skill_level: 'intermediate'
        }));

      return {
        ...current,
        skills: [...assignedSkills, ...missingServiceSkills]
      };
    });
  };

  const updateSkillRow = (index, field, value) => {
    setEditForm((current) => ({
      ...current,
      skills: (Array.isArray(current.skills) ? current.skills : []).map((skill, skillIndex) => (
        skillIndex === index
          ? { ...skill, [field]: value }
          : skill
      ))
    }));
  };

  const removeSkillRow = (index) => {
    setEditForm((current) => ({
      ...current,
      skills: (Array.isArray(current.skills) ? current.skills : []).filter((_, skillIndex) => skillIndex !== index)
    }));
  };

  const reactivateUser = async (record) => {
    if (!canEditRecord(record) || record.active) return;
    setBusyUserId(record.id);
    setMessage('');
    setError('');
    try {
      const names = { first_name: record.first_name || '', last_name: record.last_name || '' };
      if (record.role === 'technician') await updateAdminTechnician(record.id, { ...names, status: 'available' });
      else if (record.role === 'client') await updateAdminClient(record.id, { ...names, status: 'active' });
      else await updateAdminUser(record.id, { ...names, status: 'active' });
      setMessage(`${getFullName(record) !== '-' ? getFullName(record) : record.username} reactivated.`);
      await load({ preserveFeedback: true });
    } catch (reactivateError) {
      setError(reactivateError.message || 'Unable to reactivate this account.');
    } finally {
      setBusyUserId(null);
    }
  };

  const removeUser = async (record) => {
    if (!canDeactivateRecord(record)) return;
    if (!record.active) return;
    setDialogError('');
    const hardDelete = isHardDeleteRole(record.role);
    setBusyUserId(record.id);
    setMessage('');
    setError('');
    try {
      const label = getFullName(record) !== '-' ? getFullName(record) : record.username;
      if (record.role === 'technician') await deleteAdminTechnician(record.id);
      else if (record.role === 'client') await deleteAdminClient(record.id);
      else await deactivateAdminUser(record.id);
      setMessage(`${label} deactivated.`);
      if (editingProfileUser?.id === record.id) setEditingProfileUser(null);
      if (editingAccessUser?.id === record.id) setEditingAccessUser(null);
      if (viewingAccessUser?.id === record.id) setViewingAccessUser(null);
      if (deleteTarget?.id === record.id) setDeleteTarget(null);
      await load({ preserveFeedback: true });
    } catch (removeError) {
      setDialogError(removeError.message || 'Unable to deactivate this account.');
    } finally {
      setBusyUserId(null);
    }
  };

  const openAccessEditor = async (record) => {
    if (!allowCapabilityManagement || !canManageAccessTarget(record.role)) return;
    setViewingAccessUser(null);
    setBusyUserId(record.id);
    setMessage('');
    setError('');
    try {
      const accessData = await fetchUserCapabilities(record.id);
      if (Array.isArray(accessData.available_capabilities) && accessData.available_capabilities.length > 0) setCatalog(accessData.available_capabilities);
      setEditingAccessUser(record);
      const currentCapabilities = Array.isArray(accessData.direct_capabilities) && accessData.direct_capabilities.length > 0
        ? accessData.direct_capabilities
        : accessData.effective_capabilities || [];
      const initialCapabilities = sanitizeCapabilities(currentCapabilities, accessData.available_capabilities || []);
      setEditingCapabilities(initialCapabilities);
      setAccessBaseline(initialCapabilities);
      setDialogError('');
    } catch (accessError) {
      setError(accessError.message || 'Unable to load user access.');
    } finally {
      setBusyUserId(null);
    }
  };

  const saveAccess = async () => {
    if (!editingAccessUser) return;
    setIsSavingAccess(true);
    setMessage('');
    setError('');
    setDialogError('');
    try {
      const payload = sanitizeCapabilities(editingCapabilities, catalog);
      await updateUserCapabilities(editingAccessUser.id, payload);
      const savedUsername = editingAccessUser.username;
      resetAccess();
      setMessage(`Access updated for ${savedUsername}.`);
      await load({ preserveFeedback: true });
    } catch (saveError) {
      setDialogError(saveError.message || 'Unable to update user access.');
    } finally {
      setIsSavingAccess(false);
    }
  };

  return (
    <Layout>
      <div className="mb-5 flex flex-wrap items-center justify-end gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {message ? (
            <div role="status" className="fixed left-1/2 top-6 z-[100] flex max-w-[90vw] -translate-x-1/2 items-center gap-3 rounded-xl border border-slate-200 bg-white px-5 py-3 text-sm font-medium text-slate-800 shadow-xl ring-1 ring-black/5">
              <FiUserCheck className="h-5 w-5 text-emerald-500" />
              {message}
            </div>
          ) : null}
          <ExcelImportExport
            dataset="clients"
            label="Clients"
            canExport={canViewAllUsers}
            canImport={isSuperadmin}
            onImported={() => load({ preserveFeedback: true })}
          />
          {canCreateAccounts ? (
            <button
              type="button"
              onClick={() => { setDialogError(''); setShowCreateForm(true); }}
              className="inline-flex items-center gap-2 rounded-lg bg-brand-500 px-4 py-2 text-sm font-semibold text-white transition hover:bg-brand-600"
            >
              <FiPlus size={16} />
              New User
            </button>
          ) : null}
        </div>
      </div>
      {error ? (
        <div role="alert" className="mb-5 flex items-start justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm font-medium text-rose-700">
          <span>{error}</span>
          <button type="button" onClick={() => setError('')} className="shrink-0 font-semibold">Dismiss</button>
        </div>
      ) : null}
      {canCreateAccounts && showCreateForm ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 px-3 py-4 backdrop-blur-sm sm:px-6" onClick={closeCreate}>
          <form onSubmit={handleCreate} noValidate role="dialog" aria-modal="true" aria-labelledby="create-user-title" className="flex max-h-[calc(100dvh-2rem)] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl shadow-slate-950/25" onClick={(event) => event.stopPropagation()}>
            <header className="flex items-start justify-between gap-4 border-b border-slate-200 px-5 py-4 sm:px-6">
              <div className="flex min-w-0 items-start gap-3">
                <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-brand-50 text-brand-700 ring-1 ring-brand-100">
                  <FiUserCheck size={19} />
                </span>
                <div className="min-w-0">
                  <h3 id="create-user-title" className="text-base font-semibold text-slate-950">Create user</h3>
                  <p className="mt-0.5 max-w-xl text-xs leading-5 text-slate-500">Add an administrator, technician, or client. Accounts with an email must verify it before signing in.</p>
                </div>
              </div>
              <button type="button" disabled={isSubmitting} onClick={closeCreate} aria-label="Close" className="grid h-9 w-9 shrink-0 place-items-center rounded-lg border border-slate-200 text-slate-500 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-800 disabled:cursor-not-allowed disabled:opacity-60">
                <FiX size={18} />
              </button>
            </header>

            <div className="overflow-y-auto px-5 py-5 sm:px-6">
              <section aria-labelledby="create-account-details">
                <div className="mb-4">
                  <h4 id="create-account-details" className="text-sm font-semibold text-slate-900">Account details</h4>
                  <p className="mt-0.5 text-xs text-slate-500">Choose the role and enter the user’s contact information.</p>
                </div>
                <div className="grid grid-cols-1 gap-x-4 gap-y-4 sm:grid-cols-2">
                  <div>
                    <label htmlFor="create-username" className="mb-1.5 block text-sm font-medium text-slate-700">Username</label>
                    <input id="create-username" autoComplete="off" className={inputClass} value={createForm.username} onChange={(event) => setCreateForm({ ...createForm, username: event.target.value })} />
                  </div>
                  <div>
                    <label htmlFor="create-full-name" className="mb-1.5 block text-sm font-medium text-slate-700">Full name</label>
                    <input id="create-full-name" autoComplete="name" className={inputClass} value={createForm.name} onChange={(event) => setCreateForm({ ...createForm, name: event.target.value })} />
                  </div>
                  <div>
                    <label htmlFor="create-role" className="mb-1.5 block text-sm font-medium text-slate-700">Role</label>
                    <select id="create-role" className={inputClass} value={createForm.role} onChange={(event) => setCreateForm({ ...createForm, role: event.target.value })}>
                      {CREATE_ROLE_SECTIONS.map((section) => <option key={section.value} value={section.value}>{section.label}</option>)}
                    </select>
                  </div>
                  <div>
                    <label htmlFor="create-email" className="mb-1.5 block text-sm font-medium text-slate-700">Email <span className="font-normal text-slate-400">(optional)</span></label>
                    <input id="create-email" type="email" autoComplete="email" className={inputClass} value={createForm.email} onChange={(event) => setCreateForm({ ...createForm, email: event.target.value })} />
                  </div>
                  <div>
                    <label htmlFor="create-phone" className="mb-1.5 block text-sm font-medium text-slate-700">Phone <span className="font-normal text-slate-400">(optional)</span></label>
                    <input id="create-phone" type="tel" inputMode="numeric" autoComplete="tel" placeholder="09XXXXXXXXX" className={inputClass} value={createForm.phone} onChange={(event) => setCreateForm({ ...createForm, phone: event.target.value })} />
                  </div>
                  {createForm.role === 'client' ? (
                    <div>
                      <label htmlFor="create-address" className="mb-1.5 block text-sm font-medium text-slate-700">Address <span className="font-normal text-slate-400">(optional)</span></label>
                      <input id="create-address" autoComplete="street-address" className={inputClass} value={createForm.address} onChange={(event) => setCreateForm({ ...createForm, address: event.target.value })} />
                    </div>
                  ) : null}
                </div>
              </section>

              <section aria-labelledby="create-security-details" className="mt-6 rounded-xl border border-slate-200 bg-slate-50/70 p-4 sm:p-5">
                <div className="mb-4">
                  <h4 id="create-security-details" className="text-sm font-semibold text-slate-900">Secure access</h4>
                  <p className="mt-0.5 text-xs text-slate-500">Use at least 8 characters. The confirmation stays hidden for privacy.</p>
                </div>
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <label htmlFor="create-password" className="mb-1.5 block text-sm font-medium text-slate-700">Password</label>
                    <div className="relative">
                      <input id="create-password" type={showCreatePassword ? 'text' : 'password'} autoComplete="new-password" className={`${inputClass} pr-11`} value={createForm.password} onChange={(event) => setCreateForm({ ...createForm, password: event.target.value })} />
                      <button type="button" onClick={() => setShowCreatePassword((visible) => !visible)} aria-label={showCreatePassword ? 'Hide password' : 'Show password'} aria-pressed={showCreatePassword} className="absolute inset-y-0 right-0 grid w-11 place-items-center rounded-r-lg text-slate-500 transition hover:text-brand-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand-400">
                        {showCreatePassword ? <FiEyeOff size={18} /> : <FiEye size={18} />}
                      </button>
                    </div>
                  </div>
                  <div>
                    <label htmlFor="create-password-confirm" className="mb-1.5 block text-sm font-medium text-slate-700">Confirm password</label>
                    <input id="create-password-confirm" type="password" autoComplete="new-password" className={inputClass} value={createForm.passwordConfirm} onChange={(event) => setCreateForm({ ...createForm, passwordConfirm: event.target.value })} />
                  </div>
                </div>
              </section>
            </div>

            <footer className="border-t border-slate-200 bg-white px-5 py-4 sm:px-6">
              {dialogError ? <p role="alert" className="mb-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm font-medium text-rose-700">{dialogError}</p> : null}
              <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
                <button type="button" disabled={isSubmitting} onClick={closeCreate} className="min-h-10 rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60">Cancel</button>
                <button type="submit" disabled={isSubmitting} className="min-h-10 rounded-lg bg-brand-500 px-5 py-2 text-sm font-semibold text-white shadow-sm transition hover:bg-brand-600 disabled:cursor-not-allowed disabled:opacity-60">
                  {isSubmitting ? 'Creating...' : 'Create User'}
                </button>
              </div>
            </footer>
          </form>
        </div>
      ) : null}

      <div className={`${panelClass} mb-6`}>
        <div className="space-y-4">
          {canViewAllUsers ? (
            <div>
              <p className="mb-2 text-sm font-semibold text-slate-700">Category</p>
              <div className="flex flex-wrap gap-2">
                <button type="button" aria-pressed={roleFilter === 'all'} onClick={() => setRoleFilter('all')} className={`rounded-lg px-3 py-2 text-sm font-semibold transition ${roleFilter === 'all' ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}>All ({scopedUsers.length})</button>
                {ROLE_SECTIONS.map((section) => {
                  const count = roleCounts[section.value] || 0;
                  return <button key={section.value} type="button" aria-pressed={roleFilter === section.value} onClick={() => setRoleFilter(section.value)} className={`rounded-lg px-3 py-2 text-sm font-semibold transition ${roleFilter === section.value ? 'bg-brand-500 text-white' : 'bg-brand-50 text-brand-700 hover:bg-brand-100'}`}>{section.label} ({count})</button>;
                })}
              </div>
            </div>
          ) : (
            <div className="rounded-lg bg-slate-50 px-4 py-3 text-sm text-slate-600">Technician accounts available: <span className="font-semibold text-slate-900">{scopedUsers.filter((record) => record.role === 'technician').length}</span></div>
          )}
          <div>
            <label htmlFor="user-search" className="mb-2 block text-sm font-semibold text-slate-700">Search users</label>
            <div className="relative">
              <FiSearch className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={16} />
              <input
                id="user-search"
                value={searchTerm}
                onChange={(event) => setSearchTerm(event.target.value)}
                className="w-full rounded-lg border border-slate-300 px-9 py-2.5 text-sm outline-none transition focus:border-brand-400 focus:ring-2 focus:ring-brand-100"
                placeholder="Name, username, email, phone, role, address, or status"
              />
            </div>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
          <p className="flex items-center gap-2 text-sm text-slate-500">
            <FiUsers size={15} />
            <span>Showing {visibleUsers.length} {showInactive ? 'inactive' : 'active'} user{visibleUsers.length === 1 ? '' : 's'}{roleFilter === 'all' ? ' across all roles.' : ` in ${getRoleLabel(roleFilter)}.`}</span>
          </p>
          {canManageUsers && (inactiveCount > 0 || showInactive) ? (
            <label className="flex w-fit cursor-pointer items-center gap-2 text-sm font-medium text-slate-600">
              <input
                type="checkbox"
                checked={showInactive}
                onChange={(event) => setShowInactive(event.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-blue-600 focus:ring-blue-500"
              />
              Show inactive accounts ({inactiveCount})
            </label>
          ) : null}
        </div>
      </div>

      {loading ? (
        <div className={`${panelClass} p-0`}>
          <TableSkeleton rows={8} columns={7} />
        </div>
      ) : visibleUsers.length === 0 ? (
        <div className={panelClass}>No users match the current search or selected category.</div>
      ) : (
        <div className={`${panelClass} overflow-hidden p-0`}>
          <div className="overflow-x-auto w-full">
            <div className="min-w-[1040px] max-h-[68vh] overflow-y-auto">
              <table className="w-full border-separate border-spacing-0 text-sm">
              <thead className="sticky top-0 z-10 bg-slate-50 text-left text-xs font-bold uppercase tracking-wide text-slate-500">
                <tr>
                  <th className={`${canManageUsers ? 'w-[22%]' : 'w-[25%]'} border-b border-slate-200 px-3 py-3`}>User</th>
                  <th className="w-[14%] min-w-[144px] border-b border-slate-200 px-3 py-3">Role</th>
                  <th className={`${canManageUsers ? 'w-[18%]' : 'w-[22%]'} border-b border-slate-200 px-3 py-3`}>Address</th>
                  <th className={`${canManageUsers ? 'w-[20%]' : 'w-[24%]'} border-b border-slate-200 px-3 py-3`}>Contact</th>
                  <th className={`${canManageUsers ? 'w-[13%]' : 'w-[12%]'} min-w-[132px] border-b border-slate-200 px-3 py-3`}>Access</th>
                  <th className="w-[8%] border-b border-slate-200 px-3 py-3">Status</th>
                  {(canManageUsers || canManageTechnicianSkills) ? <th className="w-[12%] min-w-[128px] border-b border-slate-200 px-3 py-3 text-right">Actions</th> : null}
                </tr>
              </thead>
              <tbody>
                {paginatedUsers.map((record) => {
                  const canEditAccess = allowCapabilityManagement && canManageAccessTarget(record.role);
                  const verificationPending = isPendingVerification(record);
                  const canEdit = canEditRecord(record);
                  const canRemove = canDeactivateRecord(record) && record.active;
                  const canReactivate = canEdit && !record.active && canManageUsers;
                  const removeLabel = 'Deactivate';
                  const busyRemoveLabel = 'Deactivating...';
                  const accessAreas = getAccessAreas(record);
                  const recordName = getFullName(record) !== '-' ? getFullName(record) : record.username;
                  const accessSummary = record.role === 'superadmin'
                    ? 'All areas'
                    : accessAreas.length > 0
                      ? `${accessAreas.length} ${accessAreas.length === 1 ? 'area' : 'areas'}`
                      : (canViewAllUsers ? 'Read only' : 'Technician only');
                  return (
                    <tr key={record.id} className="bg-white transition hover:bg-brand-50/40">
                      <td className="border-b border-slate-100 px-3 py-2 align-middle">
                        <div className="min-w-0">
                          <div className="truncate font-semibold text-slate-900" title={getFullName(record)}>{getFullName(record)}</div>
                          <div className="mt-0.5 flex min-w-0 items-center gap-2 text-xs leading-4">
                            <span className={`shrink-0 font-semibold ${verificationPending ? 'text-amber-700' : 'text-brand-700'}`}>
                              {verificationPending ? 'Pending verification' : formatRoleId(record.role, record.id)}
                            </span>
                            <span className="min-w-0 truncate text-slate-500" title={record.username}>@{record.username}</span>
                          </div>
                        </div>
                      </td>
                      <td className="min-w-[144px] border-b border-slate-100 px-3 py-2 align-middle">
                        <span className="inline-flex whitespace-nowrap rounded-lg bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-700">{getRoleBadgeLabel(record.role)}</span>
                      </td>
                      <td className="border-b border-slate-100 px-3 py-2 align-middle text-slate-600">
                        <div className="line-clamp-2">{getAddressSummary(record)}</div>
                      </td>
                      <td className="border-b border-slate-100 px-3 py-2 align-middle text-slate-600">
                        <div className="min-w-0">
                          <div className="truncate" title={record.email || ''}>{record.email || '-'}</div>
                          <div className="mt-0.5 truncate text-xs text-slate-500" title={record.phone || ''}>{record.phone || '-'}</div>
                        </div>
                      </td>
                      <td className="min-w-[132px] border-b border-slate-100 px-3 py-2 align-middle">
                        {canEditAccess ? (
                          <div className="inline-flex h-8 items-stretch overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm">
                            <button type="button" aria-label={`Accessible areas for ${recordName}`} onClick={() => setViewingAccessUser(record)} className="inline-flex items-center gap-2 whitespace-nowrap px-2.5 text-xs font-semibold text-slate-700 transition hover:bg-blue-50 hover:text-blue-700 focus-visible:z-10">
                              <span aria-hidden="true" className="h-1.5 w-1.5 shrink-0 rounded-full bg-blue-500" />
                              {accessSummary}
                            </button>
                            <button type="button" aria-label={`Manage access for ${recordName}`} title="Manage access" disabled={busyUserId === record.id} onClick={() => openAccessEditor(record)} className="grid w-8 shrink-0 place-items-center border-l border-slate-200 text-slate-500 transition hover:bg-slate-50 hover:text-blue-700 focus-visible:z-10 disabled:cursor-not-allowed disabled:opacity-60">
                              {busyUserId === record.id && editingAccessUser?.id !== record.id
                                ? <FiLoader aria-hidden="true" className="animate-spin" size={14} />
                                : <FiSettings aria-hidden="true" size={14} />}
                            </button>
                          </div>
                        ) : (
                          <button type="button" aria-label={`Accessible areas for ${recordName}`} onClick={() => setViewingAccessUser(record)} className="inline-flex h-8 items-center gap-2 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-semibold text-slate-600 shadow-sm transition hover:border-blue-200 hover:bg-blue-50 hover:text-blue-700">
                            <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${accessAreas.length > 0 ? 'bg-blue-500' : 'bg-slate-400'}`} />
                            {accessSummary}
                          </button>
                        )}
                      </td>
                      <td className="border-b border-slate-100 px-3 py-2 align-middle">
                        <span className={`rounded-lg px-2 py-1 text-xs font-semibold ${!record.active ? 'bg-slate-200 text-slate-700' : verificationPending ? 'bg-amber-100 text-amber-800' : 'bg-emerald-100 text-emerald-700'}`}>
                          {!record.active ? 'Inactive' : verificationPending ? 'Pending verification' : 'Active'}
                        </span>
                      </td>
                      {(canManageUsers || canManageTechnicianSkills) ? (
                        <td className="min-w-[128px] border-b border-slate-100 px-3 py-2 align-middle text-right">
                          {canEdit || canRemove || canReactivate ? <div className="flex flex-col items-end gap-1.5">
                            {canEdit ? (
                              <button
                                type="button"
                                aria-label={`Edit ${recordName}`}
                                disabled={loadingProfileUserId === record.id}
                                onClick={() => openProfileEditor(record)}
                                className="min-w-[76px] rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
                              >
                                {loadingProfileUserId === record.id ? 'Loading...' : 'Edit'}
                              </button>
                            ) : null}
                            {canRemove ? (
                              <button type="button" aria-label={`Deactivate ${recordName}`} disabled={busyUserId === record.id} onClick={() => { setDialogError(''); setDeleteTarget(record); }} className="min-w-[76px] rounded-lg border border-rose-200 px-2.5 py-1.5 text-xs font-semibold text-rose-700 transition hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-60">{busyUserId === record.id ? busyRemoveLabel : removeLabel}</button>
                            ) : null}
                            {canReactivate ? (
                              <button type="button" aria-label={`Reactivate ${recordName}`} disabled={busyUserId === record.id} onClick={() => reactivateUser(record)} className="min-w-[76px] rounded-lg border border-emerald-200 px-2.5 py-1.5 text-xs font-semibold text-emerald-700 transition hover:bg-emerald-50 disabled:cursor-not-allowed disabled:opacity-60">{busyUserId === record.id ? 'Reactivating...' : 'Reactivate'}</button>
                            ) : null}
                          </div> : (
                            <span className="text-sm text-slate-400">
                              {record.id === user?.id ? 'You' : record.role === 'superadmin' ? 'Owner account' : record.active ? 'View only' : 'Inactive'}
                            </span>
                          )}
                        </td>
                      ) : null}
                    </tr>
                  );
                })}
              </tbody>
            </table>
            </div>
          </div>
          {visibleUsers.length > ITEMS_PER_PAGE && (
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-5 py-3 text-sm">
              <span className="text-slate-500">
                Showing {pageStartIndex + 1}-{Math.min(pageStartIndex + ITEMS_PER_PAGE, visibleUsers.length)} of {visibleUsers.length} users
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setCurrentPage((page) => Math.max(1, page - 1))}
                  disabled={safeCurrentPage === 1}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-medium text-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Previous
                </button>
                <span className="text-slate-500">Page {safeCurrentPage} of {totalPages}</span>
                <button
                  type="button"
                  onClick={() => setCurrentPage((page) => Math.min(totalPages, page + 1))}
                  disabled={safeCurrentPage === totalPages}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-medium text-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}
      {viewingAccessUser ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 px-4 py-6 backdrop-blur-sm" onClick={() => setViewingAccessUser(null)}>
          <div role="dialog" aria-modal="true" aria-label="Accessible areas" className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl" onClick={(event) => event.stopPropagation()}>
            <div className="mb-5 flex items-start justify-between gap-4">
              <div>
                <h3 className="text-lg font-semibold text-slate-900">Accessible areas</h3>
                <p className="text-sm text-slate-500">{viewingAccessUser.username} can access these areas.</p>
              </div>
              <button type="button" onClick={() => setViewingAccessUser(null)} className="rounded-xl border border-slate-200 px-3 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50">Close</button>
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              {getAccessAreas(viewingAccessUser).length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-300 px-4 py-5 text-sm text-slate-500 sm:col-span-2">No granted areas.</div>
              ) : (
                getAccessAreas(viewingAccessUser).map((area) => (
                  <div key={area} className="rounded-xl border border-blue-100 bg-blue-50 px-4 py-3 text-sm font-semibold text-blue-800">
                    {area}
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      ) : null}
      {editingProfileUser ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 px-4 py-6 backdrop-blur-sm" onClick={closeProfile}>
          <div role="dialog" aria-modal="true" aria-label={`Edit ${getEntityLabel(editingProfileUser.role)}`} className={`max-h-[90vh] w-full overflow-y-auto rounded-2xl border border-slate-200 bg-white shadow-2xl ${editingProfileUser.role === 'technician' ? 'max-w-4xl' : 'max-w-2xl'}`} onClick={(event) => event.stopPropagation()}>
            <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-200 px-6 py-5">
              <div>
                <h3 className="text-lg font-semibold">Edit {getEntityLabel(editingProfileUser.role)}</h3>
                <p className="mt-1 text-sm text-slate-500">Update this account's profile information.</p>
              </div>
              <button type="button" onClick={closeProfile} disabled={isSavingProfile} className="rounded-xl border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60">Close</button>
            </div>
            <div className="px-6 py-5">
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <label className="block">
                  <span className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">Username</span>
                  <input className={`${inputClass} bg-slate-50 text-slate-500`} value={editingProfileUser.username} disabled />
                </label>
                <label className="block">
                  <span className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">Role</span>
                  <input className={`${inputClass} bg-slate-50 text-slate-500`} value={getEntityLabel(editingProfileUser.role)} disabled />
                </label>
                <label className="block">
                  <span className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">Full name</span>
                  <input className={inputClass} value={editForm.name} disabled={!canManageUsers} onChange={(event) => setEditForm({ ...editForm, name: event.target.value })} />
                </label>
                <label className="block">
                  <span className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">Email address</span>
                  <input type="email" className={inputClass} value={editForm.email} disabled={!canManageUsers} onChange={(event) => setEditForm({ ...editForm, email: event.target.value })} />
                </label>
                <label className="block">
                  <span className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">Phone number</span>
                  <input type="tel" placeholder="09XXXXXXXXX" className={inputClass} value={editForm.phone} disabled={!canManageUsers} onChange={(event) => setEditForm({ ...editForm, phone: event.target.value })} />
                </label>
              {editingProfileUser.role === 'technician' ? (
                <label className="block">
                  <span className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">Dispatch status</span>
                  <select className={inputClass} value={editForm.status} disabled={!canManageUsers} onChange={(event) => setEditForm({ ...editForm, status: event.target.value })}>
                    <option value="available">Available</option>
                    <option value="on_job">On job</option>
                    <option value="offline">Offline (deactivates the account)</option>
                  </select>
                  <span className="mt-1 block text-xs text-slate-500">Offline deactivates the account. A technician with open tickets cannot be set offline.</span>
                </label>
              ) : null}
              {editingProfileUser.role === 'client' ? (
                <label className="block md:col-span-2">
                  <span className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">Address</span>
                  <input className={inputClass} value={editForm.address} disabled={!canManageUsers} onChange={(event) => setEditForm({ ...editForm, address: event.target.value })} />
                </label>
              ) : null}
              {editingProfileUser.role === 'technician' ? (
                <>
                  <label className="block">
                    <span className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">Latitude</span>
                    <input type="number" step="any" className={inputClass} value={editForm.lat} disabled={!canManageUsers} onChange={(event) => setEditForm({ ...editForm, lat: event.target.value })} />
                  </label>
                  <label className="block">
                    <span className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">Longitude</span>
                    <input type="number" step="any" className={inputClass} value={editForm.lng} disabled={!canManageUsers} onChange={(event) => setEditForm({ ...editForm, lng: event.target.value })} />
                  </label>
                </>
              ) : null}
              </div>
            {editingProfileUser.role === 'technician' ? (
              <div className="mt-6 rounded-2xl border border-slate-200 p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h4 className="text-sm font-semibold text-slate-900">Technician skills</h4>
                    <p className="text-sm text-slate-500">Superadmins and admins granted Manage technician skills can update current qualifications. Existing ticket history stays unchanged.</p>
                  </div>
                  <div className="flex flex-wrap justify-end gap-2">
                    <button
                      type="button"
                      onClick={addAllServiceSkills}
                      disabled={!canManageTechnicianSkills || availableServiceTypes.length === 0}
                      className="rounded-xl border border-brand-200 bg-brand-50 px-3 py-2 text-sm font-semibold text-brand-700 transition hover:bg-brand-100 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      Add all services
                    </button>
                    <button type="button" onClick={addSkillRow} disabled={!canManageTechnicianSkills} className="rounded-xl border border-slate-200 px-3 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50">
                      Add skill
                    </button>
                  </div>
                </div>
                {editForm.skills.length === 0 ? (
                  <div className="mt-4 rounded-2xl border border-dashed border-slate-300 px-4 py-5 text-sm text-slate-500">No skills assigned yet.</div>
                ) : (
                  <div className="mt-4 space-y-3">
                    {editForm.skills.map((skill, index) => (
                      <div key={index} className="grid gap-3 md:grid-cols-[1.6fr_1fr_auto]">
                        <select aria-label={`Skill ${index + 1} service type`} className={inputClass} value={skill.service_type} disabled={!canManageTechnicianSkills} onChange={(event) => updateSkillRow(index, 'service_type', event.target.value)}>
                          <option value="">Select service type</option>
                          {availableServiceTypes.map((serviceType) => (
                            <option key={serviceType.id} value={serviceType.id}>{serviceType.name}</option>
                          ))}
                        </select>
                        <select aria-label={`Skill ${index + 1} level`} className={inputClass} value={skill.skill_level} disabled={!canManageTechnicianSkills} onChange={(event) => updateSkillRow(index, 'skill_level', event.target.value)}>
                          {SKILL_LEVEL_OPTIONS.map((option) => (
                            <option key={option.value} value={option.value}>{option.label}</option>
                          ))}
                        </select>
                        <button type="button" aria-label={`Remove skill ${index + 1}`} onClick={() => removeSkillRow(index)} disabled={!canManageTechnicianSkills} className="rounded-xl border border-red-200 px-4 py-2 text-sm font-medium text-red-600 transition hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50">
                          Remove
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : null}
            </div>
            <div className="sticky bottom-0 border-t border-slate-200 bg-white px-6 py-4">
              {dialogError ? <p role="alert" className="mb-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm font-medium text-rose-700">{dialogError}</p> : null}
              <div className="flex items-center justify-end gap-3">
                {editDirty ? <span className="text-xs font-medium text-amber-700">Unsaved changes</span> : null}
                <button type="button" onClick={saveProfile} disabled={isSavingProfile || !editDirty} className="rounded-xl bg-slate-900 px-4 py-2 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60">
                  {isSavingProfile ? 'Saving...' : 'Save changes'}
                </button>
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {deleteTarget ? (
        <ConfirmationDialog
          title={`Deactivate ${getFullName(deleteTarget) !== '-' ? getFullName(deleteTarget) : deleteTarget.username}?`}
          message={`This removes their active access. ${deleteTarget.role === 'technician' ? 'A technician with open tickets must be reassigned first. ' : ''}You can reactivate the account later from Show inactive accounts.`}
          tone="danger"
          icon="danger"
          confirmLabel="Deactivate"
          cancelLabel="Keep active"
          loading={busyUserId === deleteTarget.id}
          onCancel={() => { setDeleteTarget(null); setDialogError(''); }}
          onConfirm={() => removeUser(deleteTarget)}
        >
          {dialogError ? <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">{dialogError}</p> : null}
        </ConfirmationDialog>
      ) : null}

      {pendingDiscard ? (
        <ConfirmationDialog
          title="Discard your changes?"
          message="You have changes that are not saved. Closing now discards them."
          tone="warning"
          icon="warning"
          confirmLabel="Discard"
          cancelLabel="Keep editing"
          onCancel={() => setPendingDiscard(null)}
          onConfirm={confirmDiscard}
        />
      ) : null}

      {editingAccessUser ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 px-4 py-6 backdrop-blur-sm" onClick={closeAccess}>
          <div role="dialog" aria-modal="true" aria-label={`Capabilities for ${editingAccessUser.username}`} className="max-h-[90vh] w-full max-w-4xl overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl" onClick={(event) => event.stopPropagation()}>
            <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
              <div>
                <h3 className="text-lg font-semibold text-slate-900">Capabilities for {getRoleLabel(editingAccessUser.role)}</h3>
                <p className="text-sm text-slate-500">Select which capabilities {editingAccessUser.username} can access.</p>
              </div>
              <button type="button" onClick={closeAccess} disabled={isSavingAccess} className="rounded-xl border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50">Close</button>
            </div>
            <div className="space-y-5">
              {Object.entries(capabilityGroups).map(([category, capabilities]) => (
                <section key={category}>
                  <div className="mb-2 flex items-center justify-between gap-3">
                    <h4 className="text-sm font-semibold uppercase tracking-[0.14em] text-blue-600">{category}</h4>
                    <span className="text-xs font-medium text-slate-500">
                      {capabilities.filter((capability) => editingCapabilities.includes(capability.code)).length}/{capabilities.length} selected
                    </span>
                  </div>
                  <div className="grid gap-3 md:grid-cols-2">
                    {capabilities.map((capability) => (
                      <label key={capability.code} className={`flex cursor-pointer items-start gap-3 rounded-2xl border px-4 py-3 text-sm transition ${editingCapabilities.includes(capability.code) ? 'border-slate-900 bg-slate-900/5 text-slate-900' : 'border-slate-200 text-slate-700 hover:bg-slate-50'}`}>
                        <input type="checkbox" checked={editingCapabilities.includes(capability.code)} onChange={() => setEditingCapabilities((current) => current.includes(capability.code) ? current.filter((item) => item !== capability.code) : [...current, capability.code])} className="mt-1" />
                        <span>
                          <span className="block font-semibold text-slate-900">{capability.label}</span>
                          <span className="mt-1 block text-xs leading-5 text-slate-500">{capability.description}</span>
                        </span>
                      </label>
                    ))}
                  </div>
                </section>
              ))}
            </div>
            {catalog.length === 0 ? (
              <div className="mt-4 rounded-2xl border border-dashed border-slate-300 px-4 py-5 text-sm text-slate-500">No capabilities are available for this account.</div>
            ) : null}
            <div className="sticky bottom-0 mt-5 border-t border-slate-200 bg-white pt-4">
              {dialogError ? <p role="alert" className="mb-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm font-medium text-rose-700">{dialogError}</p> : null}
              <div className="flex items-center justify-end gap-3">
                {accessDirty ? <span className="text-xs font-medium text-amber-700">Unsaved changes</span> : null}
                <button type="button" onClick={saveAccess} disabled={isSavingAccess || !accessDirty} className="rounded-xl bg-slate-900 px-4 py-2 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60">
                  {isSavingAccess ? 'Saving access...' : 'Save access'}
                </button>
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </Layout>
  );
}
