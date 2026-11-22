"""Client accounts in Excel.

Owner rules (2026-11-23):
- importing is superadmin-only, like creating or editing a client in the app;
- a new client gets an account with no password and no email; the client sets a
  password with "Forgot password" on the login page (the account is active and
  counted as verified so that link works and the unverified-account cleanup
  never removes it);
- the email of an existing client cannot be changed by import (that would hand
  the account to whoever owns the new address); change it in the app instead;
- role, status, passwords and balances are never imported.
"""

import re

from django.contrib.auth import get_user_model
from rest_framework import serializers

from users.models import ClientProfile
from users.rbac import USER_DIRECTORY_VIEW_CAPABILITIES
from users.serializers import validate_ph_mobile_phone

from .engine import Dataset
from .workbook import Column

User = get_user_model()

USER_FIELDS = ('first_name', 'middle_name', 'last_name', 'phone', 'landline', 'address')
PROFILE_FIELDS = ('client_type', 'company_name', 'billing_address', 'preferred_contact_method')
KEEP_FILLED = ('first_name', 'last_name')
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
CLIENT_TYPES = tuple(ClientProfile._meta.get_field('client_type').choices)
CONTACT_METHODS = tuple(ClientProfile._meta.get_field('preferred_contact_method').choices)


class ClientsDataset(Dataset):
    name = 'clients'
    label = 'Clients'
    natural_key = 'email'
    activity_category = 'users'
    view_capabilities = USER_DIRECTORY_VIEW_CAPABILITIES
    manage_capabilities = None
    import_roles = ('superadmin',)

    columns = (
        Column('id', 'ID', kind='int', editable=False, width=8, help='Leave empty for a new client.'),
        Column('email', 'Email', required=True, width=30,
               help='Needed for a new client. Cannot be changed here for an existing client.'),
        Column('first_name', 'First name', required=True, width=16),
        Column('middle_name', 'Middle name', width=14),
        Column('last_name', 'Last name', required=True, width=16),
        Column('phone', 'Mobile number', width=16, help='11 digits starting with 09.'),
        Column('landline', 'Landline', width=14),
        Column('address', 'Address', width=40),
        Column('client_type', 'Client type', kind='choice', choices=CLIENT_TYPES, width=12),
        Column('company_name', 'Company name', width=22),
        Column('billing_address', 'Billing address', width=30),
        Column('preferred_contact_method', 'Preferred contact', kind='choice', choices=CONTACT_METHODS, width=12),
        Column('status', 'Account status', editable=False, width=12),
        Column('can_sign_in', 'Has a password', editable=False, width=12,
               help='No until the client sets one with "Forgot password".'),
        Column('date_joined', 'Joined', kind='date', editable=False, width=12),
        Column('row_version', 'Row version', editable=False, width=14),
    )

    def queryset(self):
        return User.objects.filter(role='client').select_related('client_profile').order_by('id')

    def find_by_natural_key(self, value):
        email = str(value).strip()
        return User.objects.filter(email__iexact=email).first() or User.objects.filter(pending_email__iexact=email).first()

    def export_values(self, obj):
        profile = getattr(obj, 'client_profile', None)
        values = {key: getattr(obj, key) for key in USER_FIELDS}
        values.update({key: getattr(profile, key, None) for key in PROFILE_FIELDS})
        values.update(
            id=obj.pk,
            email=obj.email,
            status='Active' if obj.status == 'active' and obj.is_active else 'Inactive',
            can_sign_in='Yes' if obj.has_usable_password() else 'No',
            date_joined=obj.date_joined.date() if obj.date_joined else None,
        )
        if profile is None:
            values.update(client_type='individual', preferred_contact_method='email')
        return values

    def comparable(self, key, value):
        if key == 'email' and value:
            return str(value).strip().lower()
        if key == 'phone' and value:
            return ''.join(ch for ch in str(value) if ch.isdigit())
        return super().comparable(key, value)

    # ----------------------------------------------------------- checks

    def _check_values(self, plan, keys):
        for key in keys:
            value = plan.values.get(key)
            if key == 'phone' and value:
                try:
                    validate_ph_mobile_phone(value)
                except serializers.ValidationError as exc:
                    plan.errors.append(f'Mobile number: {" ".join(str(m) for m in exc.detail)}')
            for column in self.columns:
                if column.key == key and value and column.kind == 'text':
                    limit = _max_length(key)
                    if limit and len(str(value)) > limit:
                        plan.errors.append(f'{column.label}: at most {limit} characters.')

    def check_create(self, plan, ctx):
        for column in self.columns:
            if column.required and not plan.values.get(column.key):
                plan.errors.append(f'{column.label} is required for a new client.')
        email = (plan.values.get('email') or '').strip()
        if email and not EMAIL_RE.match(email):
            plan.errors.append('Email: enter a valid email address.')
        self._check_values(plan, USER_FIELDS + PROFILE_FIELDS)
        if not plan.errors:
            plan.warnings.append('No email is sent. The client sets a password with "Forgot password" on the login page.')

    def check_update(self, plan, ctx):
        changed = {key for key, _, _ in plan.changes}
        if 'email' in changed:
            plan.errors.append('Email cannot be changed by import. Change it on the client\'s account in the app.')
        for key in KEEP_FILLED:
            if key in changed and not plan.values.get(key):
                plan.errors.append(f'{_label(self, key)} cannot be empty.')
        if 'phone' in changed and plan.obj.phone and not plan.values.get('phone'):
            plan.errors.append('Mobile number cannot be emptied once it is on the account.')
        for key in ('client_type', 'preferred_contact_method'):
            if key in changed and not plan.values.get(key):
                plan.errors.append(f'{_label(self, key)} cannot be empty.')
        self._check_values(plan, [key for key in USER_FIELDS + PROFILE_FIELDS if key in changed])

    # ----------------------------------------------------------- saving

    def save_create(self, plan, ctx):
        values = plan.values
        email = values['email'].strip()
        if self.find_by_natural_key(email):
            raise ValueError(f'Email "{email}" was added by someone else meanwhile.')
        user = User.objects.create_user(
            username=_unique_username(email),
            email=email,
            password=None,                  # unusable: the client sets it via "Forgot password"
            role='client',
            status='active',
            is_active=True,
            email_verified=True,
            **{key: _user_value(key, values.get(key)) for key in USER_FIELDS},
        )
        ClientProfile.objects.update_or_create(user=user, defaults=_profile_defaults(values))

    def save_update(self, plan, ctx):
        changed = {key for key, _, _ in plan.changes}
        user = User.objects.select_for_update().get(pk=plan.obj.pk, role='client')
        user_changes = [key for key in USER_FIELDS if key in changed]
        for key in user_changes:
            setattr(user, key, _user_value(key, plan.values.get(key)))
        if user_changes:
            user.save(update_fields=user_changes + ['updated_at'])
        profile_changes = {key: plan.values.get(key) for key in PROFILE_FIELDS if key in changed}
        if profile_changes:
            profile, _ = ClientProfile.objects.get_or_create(user=user)
            for key, value in profile_changes.items():
                setattr(profile, key, _clean(value) if key in ('company_name', 'billing_address') else value)
            profile.save()


def _label(dataset, key):
    return next(column.label for column in dataset.columns if column.key == key)


def _max_length(key):
    model = User if key in USER_FIELDS else ClientProfile
    return getattr(model._meta.get_field(key), 'max_length', None)


def _clean(value):
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _user_value(key, value):
    cleaned = _clean(value)
    if cleaned is None and not User._meta.get_field(key).null:
        return ''                      # names are stored as '' rather than NULL
    return cleaned


def _profile_defaults(values):
    return {
        'client_type': values.get('client_type') or 'individual',
        'preferred_contact_method': values.get('preferred_contact_method') or 'email',
        'company_name': _clean(values.get('company_name')),
        'billing_address': _clean(values.get('billing_address')),
    }


def _unique_username(email):
    base = re.sub(r'[^a-z0-9_.]', '', email.split('@', 1)[0].lower())[:30] or 'client'
    candidate, number = base, 1
    while User.objects.filter(username__iexact=candidate).exists():
        number += 1
        candidate = f'{base}{number}'
    return candidate
