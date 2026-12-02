import re
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase
from django.contrib.auth.tokens import default_token_generator
from users.views.helpers import delete_expired_unverified_clients, email_verification_token_generator
from django.core.cache import cache
from django.core import mail
from django.core.files.storage import FileSystemStorage
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.test import override_settings
from django.utils import timezone

from inventory.models import InventoryCategory, InventoryItem, InventoryTransaction
from services.models import ServiceLocation, ServiceRequest, ServiceTicket, ServiceType, TechnicianSkill
from services.ticket_status import ACTIVE_TICKET_STATUSES
from .models import ActivityLog, AdminSettings, ChangeLog, User, UserCapabilityGrant
from .serializers import UserSerializer
from .rbac import (
    AFTER_SALES_CASES_MANAGE,
    AFTER_SALES_CASES_VIEW,
    AFTER_SALES_DASHBOARD_VIEW,
    ADMIN_CONFIGURED_MARKER,
    PUBLIC_SITE_ASSET_DELETE,
    PUBLIC_SITE_ASSET_UPLOAD,
    PUBLIC_SITE_MANAGE,
    PUBLIC_SITE_PUBLISH,
    PUBLIC_SITE_VIEW,
    SYSTEM_SETTINGS_MANAGE,
    SYSTEM_SETTINGS_VIEW,
    MANAGE_STAFF_CAPABILITIES,
    TECHNICIAN_DASHBOARD_VIEW,
    TECHNICIAN_JOBS_VIEW,
    TECHNICIAN_PROFILE_VIEW,
    USER_DIRECTORY_VIEW,
    USER_MANAGEMENT_MANAGE,
    SUPERVISOR_TRACKING_VIEW,
    get_default_admin_scope_for_role,
    is_admin_scoped_role,
    is_admin_workspace_role,
)


class ProfileImageSerializationTests(APITestCase):
    def test_legacy_media_prefix_is_removed_before_building_local_url(self):
        user = User(username='legacy-profile', profile_image='media/profiles/avatar.jpg')
        storage = user.profile_image.storage
        self.assertIsInstance(storage, FileSystemStorage)

        with patch.object(storage, 'exists', return_value=True), patch.object(
            storage,
            'url',
            side_effect=lambda name: f'/media/{name}',
        ) as url_mock:
            image_url = UserSerializer().get_profile_image_url(user)

        self.assertEqual(image_url, '/media/profiles/avatar.jpg')
        url_mock.assert_called_once_with('profiles/avatar.jpg')

    def test_missing_local_profile_image_uses_empty_fallback(self):
        user = User(username='missing-profile', profile_image='media/profiles/missing.jpg')
        storage = user.profile_image.storage

        with patch.object(storage, 'exists', return_value=False), patch.object(storage, 'url') as url_mock:
            image_url = UserSerializer().get_profile_image_url(user)

        self.assertEqual(image_url, '')
        url_mock.assert_not_called()


class UserRegistrationTests(APITestCase):
    def setUp(self):
        self.register_url = '/api/users/register/'
        self.user_create_url = '/api/admin/users/'

    def test_public_registration_rejects_admin_when_no_admin_exists(self):
        payload = {
            'username': 'admin1',
            'email': 'admin1@example.com',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
            'first_name': 'Admin',
            'last_name': 'One',
            'phone': '1234567890',
            'role': 'admin'
        }
        response = self.client.post(self.register_url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(username='admin1').exists())

    def test_public_registration_rejects_case_insensitive_duplicate_email(self):
        User.objects.create_user(
            username='existing-email-owner',
            email='Existing.Email@example.com',
            password='Password123!',
            role='client',
        )

        response = self.client.post(self.register_url, {
            'username': 'duplicate-email-registration',
            'email': 'existing.email@EXAMPLE.com',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
            'role': 'client',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('email', response.data)

    def test_public_registration_rejects_admin_when_admin_exists(self):
        User.objects.create_user(
            username='existing_admin',
            email='existing_admin@example.com',
            password='Password123!',
            role='admin',
            admin_scope='service_follow_up'
        )

        payload = {
            'username': 'admin2',
            'email': 'admin2@example.com',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
            'first_name': 'Admin',
            'last_name': 'Two',
            'phone': '1234567899',
            'role': 'admin',
            'admin_scope': 'task_management'
        }
        response = self.client.post(self.register_url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(username='admin2').exists())

    def test_superadmin_user_can_create_additional_admin(self):
        superadmin_user = User.objects.create_user(
            username='existing_owner',
            email='existing_owner@example.com',
            password='Password123!',
            role='superadmin'
        )
        token = Token.objects.create(user=superadmin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        payload = {
            'username': 'admin3',
            'email': 'admin3@example.com',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
            'first_name': 'Admin',
            'last_name': 'Three',
            'role': 'admin'
        }

        response = self.client.post(self.user_create_url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(User.objects.get(username='admin3').role, 'admin')

    def test_superadmin_user_cannot_create_removed_follow_up_role(self):
        superadmin_user = User.objects.create_user(
            username='existing_owner_two',
            email='existing_owner_two@example.com',
            password='Password123!',
            role='superadmin'
        )
        token = Token.objects.create(user=superadmin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        payload = {
            'username': 'followup1',
            'email': 'followup1@example.com',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
            'first_name': 'Follow',
            'last_name': 'Up',
            'role': 'follow_up'
        }

        response = self.client.post(self.user_create_url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(username='followup1').exists())

    def test_superadmin_user_can_deactivate_user(self):
        superadmin_user = User.objects.create_user(
            username='existing_owner_three',
            email='existing_owner_three@example.com',
            password='Password123!',
            role='superadmin'
        )
        managed_user = User.objects.create_user(
            username='tech_user',
            email='tech@example.com',
            password='Password123!',
            role='technician'
        )
        token = Token.objects.create(user=superadmin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.delete(f'/api/admin/users/{managed_user.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        managed_user.refresh_from_db()
        self.assertEqual(managed_user.status, 'inactive')
        self.assertFalse(managed_user.is_active)

    def test_admin_user_cannot_create_internal_user(self):
        admin_user = User.objects.create_user(
            username='operations_admin',
            email='operations_admin@example.com',
            password='Password123!',
            role='admin'
        )
        token = Token.objects.create(user=admin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.post(self.user_create_url, {
            'username': 'blocked_supervisor',
            'email': 'blocked_supervisor@example.com',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
            'role': 'supervisor'
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(User.objects.filter(username='blocked_supervisor').exists())

    def test_public_registration_rejects_weak_password(self):
        payload = {
            'username': 'weak_password_user',
            'email': 'weak@example.com',
            'password': '123',
            'password_confirm': '123',
            'role': 'client',
        }

        response = self.client.post(self.register_url, payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('password', response.data)
        self.assertFalse(User.objects.filter(username='weak_password_user').exists())


class RoleClassificationTests(APITestCase):
    def test_admin_roles_own_internal_workspaces(self):
        self.assertTrue(is_admin_scoped_role('admin'))
        self.assertTrue(is_admin_workspace_role('admin'))
        self.assertEqual(get_default_admin_scope_for_role('admin'), 'general')
        self.assertFalse(is_admin_scoped_role('follow_up'))
        self.assertFalse(is_admin_workspace_role('follow_up'))
        self.assertIsNone(get_default_admin_scope_for_role('follow_up'))

    def test_development_connection_probe_is_not_exposed(self):
        anonymous_response = self.client.get('/api/users/test_connection/')
        user = User.objects.create_user(
            username='connection-probe-check',
            password='Password123!',
            role='client',
        )
        self.client.force_authenticate(user=user)
        authenticated_response = self.client.get('/api/users/test_connection/')

        self.assertEqual(anonymous_response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(authenticated_response.status_code, status.HTTP_404_NOT_FOUND)


class UserLoginTests(APITestCase):
    def setUp(self):
        self.login_url = '/api/users/login/'
        cache.clear()

    def test_user_can_login_with_email(self):
        user = User.objects.create_user(
            username='email_login_user',
            email='email-login@example.com',
            password='Password123!',
            role='client'
        )

        response = self.client.post(self.login_url, {
            'username': user.email,
            'password': 'Password123!'
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['user']['username'], user.username)
        self.assertIn('token', response.data)

    def test_login_does_not_run_expired_account_cleanup(self):
        user = User.objects.create_user(
            username='fast_login_user',
            email='fast-login@example.com',
            password='Password123!',
            role='client',
        )

        with patch('users.views.auth.delete_expired_unverified_clients') as cleanup:
            response = self.client.post(self.login_url, {
                'username': user.username,
                'password': 'Password123!',
            }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        cleanup.assert_not_called()

    def test_login_rejects_legacy_plain_text_password(self):
        user = User.objects.create(
            username='legacy_user',
            email='legacy@example.com',
            password='legacy-pass',
            role='client',
            is_active=True
        )

        response = self.client.post(self.login_url, {
            'username': user.username,
            'password': 'legacy-pass'
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        user.refresh_from_db()
        self.assertEqual(user.password, 'legacy-pass')

    def test_login_rejects_inactive_business_status_even_if_is_active_is_stale(self):
        user = User.objects.create_user(
            username='stale-inactive-user',
            email='stale-inactive@example.com',
            password='Password123!',
            role='client',
            status='inactive',
            is_active=True,
        )

        response = self.client.post(self.login_url, {
            'username': user.username,
            'password': 'Password123!',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_user_can_login_with_duplicate_email_when_password_matches_later_account(self):
        shared_email = 'shared-login@example.com'
        User.objects.create_user(
            username='shared_email_first',
            email=shared_email,
            password='Password123!',
            role='client'
        )
        matching_user = User.objects.create_user(
            username='shared_email_second',
            email=shared_email,
            password='DifferentPass456!',
            role='admin'
        )

        response = self.client.post(self.login_url, {
            'username': shared_email,
            'password': 'DifferentPass456!'
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['user']['username'], matching_user.username)
        self.assertEqual(response.data['user']['role'], matching_user.role)
        self.assertIn('token', response.data)

    def test_user_can_login_with_case_insensitive_username(self):
        user = User.objects.create_user(
            username='MixedCaseUser',
            email='mixedcase@example.com',
            password='Password123!',
            role='client'
        )

        response = self.client.post(self.login_url, {
            'username': 'mixedcaseuser',
            'password': 'Password123!'
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['user']['username'], user.username)

    def test_technician_login_updates_last_seen_without_timezone_shadowing(self):
        user = User.objects.create_user(
            username='technician_login_user',
            email='technician-login@example.com',
            password='Password123!',
            role='technician',
        )

        response = self.client.post(self.login_url, {
            'username': user.username,
            'password': 'Password123!',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('token', response.data)
        profile = user._get_or_create_technician_profile()
        profile.refresh_from_db()
        self.assertIsNotNone(profile.last_seen_at)

    @override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
    def test_login_is_rate_limited_after_too_many_attempts(self):
        from notifications.models import Notification
        User.objects.create_user(
            username='admin_alert_recipient',
            email='admin@example.com',
            password='Password123!',
            role='admin'
        )
        User.objects.create_user(
            username='throttle_user',
            email='throttle@example.com',
            password='Password123!',
            role='client'
        )

        for _ in range(10):
            response = self.client.post(self.login_url, {
                'username': 'throttle_user',
                'password': 'wrong-password'
            }, format='json')

        # After 5+ failed attempts, admin should have received an urgent alert
        self.assertTrue(Notification.objects.filter(type='urgent', title__icontains='Repeated Failed Logins').exists())

        response = self.client.post(self.login_url, {
            'username': 'throttle_user',
            'password': 'wrong-password'
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertTrue(ActivityLog.objects.filter(category='security', action='throttled').exists())
        self.assertTrue(Notification.objects.filter(type='urgent', title__icontains='Rate Limit Exceeded').exists())


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    FRONTEND_BASE_URL='http://localhost:5173',
)
class EmailVerificationTests(APITestCase):
    def setUp(self):
        self.register_url = '/api/users/register/'
        self.verify_url = '/api/users/verify_email/'
        self.login_url = '/api/users/login/'
        cache.clear()

    def _extract_verification_credentials(self, body):
        match = re.search(r'uid=([^&\s]+)&token=([^\s]+)', body)
        self.assertIsNotNone(match)
        return match.group(1), match.group(2)

    def test_registration_sends_verification_email_and_does_not_return_token(self):
        response = self.client.post(self.register_url, {
            'username': 'verify_client',
            'email': 'verify-client@gmail.com',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
            'role': 'client',
            'accept_policies': True,
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertNotIn('token', response.data)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('/verify-email?uid=', mail.outbox[0].body)
        user = User.objects.get(username='verify_client')
        self.assertFalse(user.email_verified)
        self.assertIsNotNone(user.email_verification_sent_at)
        self.assertTrue(response.data['verification_required'])
        from users.policies import POLICY_VERSION
        self.assertEqual(user.policy_version, POLICY_VERSION)
        self.assertIsNotNone(user.policy_accepted_at)

    def test_unverified_client_can_request_an_enumeration_safe_verification_resend(self):
        user = User.objects.create_user(
            username='resend_client',
            email='resend-client@example.com',
            password='Password123!',
            role='client',
            email_verified=False,
            email_verification_sent_at=timezone.now() - timezone.timedelta(minutes=2),
        )
        response = self.client.post(
            '/api/users/resend_verification/',
            {'email': 'RESEND-client@example.com'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('/verify-email?uid=', mail.outbox[0].body)
        user.refresh_from_db()
        self.assertGreater(user.email_verification_sent_at, timezone.now() - timezone.timedelta(minutes=1))

        unknown = self.client.post(
            '/api/users/resend_verification/',
            {'email': 'missing@example.com'},
            format='json',
        )
        self.assertEqual(unknown.status_code, status.HTTP_200_OK)
        self.assertEqual(unknown.data['message'], response.data['message'])
        self.assertEqual(len(mail.outbox), 1)

    def test_verification_resend_obeys_the_cooldown(self):
        User.objects.create_user(
            username='cooldown_client',
            email='cooldown-client@example.com',
            password='Password123!',
            role='client',
            email_verified=False,
            email_verification_sent_at=timezone.now(),
        )

        response = self.client.post(
            '/api/users/resend_verification/',
            {'email': 'cooldown-client@example.com'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)

    def test_unverified_user_cannot_login_until_email_is_verified(self):
        user = User.objects.create_user(
            username='unverified_client',
            email='unverified-client@gmail.com',
            password='Password123!',
            role='client',
            email_verified=False,
        )

        blocked_response = self.client.post(self.login_url, {
            'username': user.email,
            'password': 'Password123!',
        }, format='json')

        self.assertEqual(blocked_response.status_code, status.HTTP_403_FORBIDDEN)

        from users.views.helpers import send_email_verification_email

        send_email_verification_email(user)
        uid, token = self._extract_verification_credentials(mail.outbox[0].body)

        verify_response = self.client.post(self.verify_url, {
            'uid': uid,
            'token': token,
        }, format='json')

        self.assertEqual(verify_response.status_code, status.HTTP_200_OK)
        user.refresh_from_db()
        self.assertTrue(user.email_verified)

        login_response = self.client.post(self.login_url, {
            'username': user.email,
            'password': 'Password123!',
        }, format='json')

        self.assertEqual(login_response.status_code, status.HTTP_200_OK)
        self.assertIn('token', login_response.data)

    def test_unverified_client_is_removed_after_verification_window(self):
        user = User.objects.create_user(
            username='expired_unverified_client',
            email='expired-unverified-client@gmail.com',
            password='Password123!',
            role='client',
            email_verified=False,
            email_verification_sent_at=timezone.now() - timezone.timedelta(hours=25),
        )

        response = self.client.post(self.login_url, {
            'username': user.email,
            'password': 'Password123!',
        }, format='json')

        # Login no longer runs the expired-account cleanup (see test_login_does_not_run_expired_account_cleanup),
        # so the expired client is refused as unverified and is removed by the cleanup job instead.
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(User.objects.filter(pk=user.pk).exists())

        delete_expired_unverified_clients()

        self.assertFalse(User.objects.filter(pk=user.pk).exists())

    def test_recent_unverified_client_is_kept_before_verification_window(self):
        user = User.objects.create_user(
            username='recent_unverified_client',
            email='recent-unverified-client@gmail.com',
            password='Password123!',
            role='client',
            email_verified=False,
            email_verification_sent_at=timezone.now() - timezone.timedelta(hours=23),
        )

        response = self.client.post(self.login_url, {
            'username': user.email,
            'password': 'Password123!',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(User.objects.filter(pk=user.pk).exists())

    def test_email_verification_cannot_reactivate_disabled_account(self):
        user = User.objects.create_user(
            username='disabled-verification-user',
            email='disabled-verification@example.com',
            password='Password123!',
            role='client',
            email_verified=False,
            status='inactive',
            is_active=False,
        )
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = email_verification_token_generator.make_token(user)

        response = self.client.post(self.verify_url, {'uid': uid, 'token': token}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        user.refresh_from_db()
        self.assertFalse(user.email_verified)
        self.assertFalse(user.is_active)
        self.assertEqual(user.status, 'inactive')


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    FRONTEND_BASE_URL='http://localhost:5173',
)
class PasswordResetTests(APITestCase):
    def setUp(self):
        self.request_url = '/api/users/password_reset_request/'
        self.confirm_url = '/api/users/password_reset_confirm/'
        self.user = User.objects.create_user(
            username='reset_user',
            email='reset-user@example.com',
            password='Password123!',
            role='client'
        )
        cache.clear()

    def _extract_reset_credentials(self, body):
        match = re.search(r'uid=([^&\s]+)&token=([^\s]+)', body)
        self.assertIsNotNone(match)
        return match.group(1), match.group(2)

    def test_password_reset_request_sends_email_with_reset_link(self):
        response = self.client.post(self.request_url, {
            'identifier': self.user.email
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.user.username, mail.outbox[0].body)
        self.assertIn('/reset-password?uid=', mail.outbox[0].body)
        self.assertIn('token=', mail.outbox[0].body)

    @override_settings(FRONTEND_BASE_URL='https://trusted.example')
    def test_password_reset_link_ignores_untrusted_origin(self):
        response = self.client.post(
            self.request_url,
            {'identifier': self.user.email},
            format='json',
            HTTP_ORIGIN='https://attacker.ngrok-free.app',
            HTTP_REFERER='https://attacker.ngrok-free.app/reset',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('https://trusted.example/reset-password', mail.outbox[0].body)
        self.assertNotIn('attacker.ngrok-free.app', mail.outbox[0].body)

    def test_password_reset_confirm_updates_password_and_revokes_existing_tokens(self):
        existing_token = Token.objects.create(user=self.user)

        self.client.post(self.request_url, {
            'identifier': self.user.email
        }, format='json')
        uid, token = self._extract_reset_credentials(mail.outbox[0].body)

        response = self.client.post(self.confirm_url, {
            'uid': uid,
            'token': token,
            'new_password': 'EvenStrongerPassword456!',
            'password_confirm': 'EvenStrongerPassword456!',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('EvenStrongerPassword456!'))
        self.assertFalse(Token.objects.filter(key=existing_token.key).exists())

    def test_password_reset_confirm_rejects_invalid_token(self):
        response = self.client.post(self.confirm_url, {
            'uid': 'invalid',
            'token': 'invalid-token',
            'new_password': 'EvenStrongerPassword456!',
            'password_confirm': 'EvenStrongerPassword456!',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)

    def test_password_reset_request_does_not_email_inactive_account(self):
        self.user.status = 'inactive'
        self.user.is_active = False
        self.user.save(update_fields=['status', 'is_active'])

        response = self.client.post(self.request_url, {
            'identifier': self.user.email,
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)

    def test_existing_reset_link_cannot_reset_account_after_deactivation(self):
        self.client.post(self.request_url, {'identifier': self.user.email}, format='json')
        uid, token = self._extract_reset_credentials(mail.outbox[0].body)
        self.user.status = 'inactive'
        self.user.is_active = False
        self.user.save(update_fields=['status', 'is_active'])

        response = self.client.post(self.confirm_url, {
            'uid': uid,
            'token': token,
            'new_password': 'EvenStrongerPassword456!',
            'password_confirm': 'EvenStrongerPassword456!',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Password123!'))


class SelfServiceProfileTests(APITestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username='self_service_client',
            email='self-service-client@example.com',
            password='Password123!',
            role='client',
            phone='09111111111',
            address='Old Address'
        )
        self.client_token = Token.objects.create(user=self.client_user)

        self.technician_user = User.objects.create_user(
            username='self_service_tech',
            email='self-service-tech@example.com',
            password='Password123!',
            role='technician',
            phone='09222222222',
            status='active',
            is_available=True
        )
        self.technician_token = Token.objects.create(user=self.technician_user)

    def test_me_endpoint_allows_safe_profile_fields(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.client_token.key}')

        response = self.client.patch('/api/users/me/', {
            'first_name': 'Updated',
            'phone': '09999999999',
            'address': 'New Address'
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.client_user.refresh_from_db()
        self.assertEqual(self.client_user.first_name, 'Updated')
        self.assertEqual(self.client_user.phone, '09999999999')
        self.assertEqual(self.client_user.address, 'New Address')

    def test_me_endpoint_blocks_privileged_fields(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.client_token.key}')

        response = self.client.patch('/api/users/me/', {
            'role': 'admin',
            'admin_scope': 'service_follow_up',
            'status': 'inactive',
            'is_available': False
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('role', response.data)
        self.client_user.refresh_from_db()
        self.assertEqual(self.client_user.role, 'client')
        self.assertEqual(self.client_user.admin_scope, 'general')
        self.assertEqual(self.client_user.status, 'active')
        self.assertTrue(self.client_user.is_available)

    def test_me_endpoint_keeps_name_and_phone_filled(self):
        self.client_user.first_name, self.client_user.last_name = 'Jamie', 'Cruz'
        self.client_user.save(update_fields=['first_name', 'last_name'])
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.client_token.key}')

        response = self.client.patch('/api/users/me/', {
            'first_name': '  ', 'last_name': '', 'phone': '', 'address': 'Kept?',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(str(response.data['first_name'][0]), 'Enter your first name.')
        self.assertEqual(str(response.data['last_name'][0]), 'Enter your last name.')
        self.assertEqual(str(response.data['phone'][0]), 'Enter your mobile number.')
        self.client_user.refresh_from_db()
        self.assertEqual((self.client_user.first_name, self.client_user.phone, self.client_user.address), ('Jamie', '09111111111', 'Old Address'))

        # A value that was never set may stay empty (older accounts registered without one).
        self.assertEqual(self.client.patch('/api/users/me/', {'middle_name': '', 'landline': ''}, format='json').status_code, status.HTTP_200_OK)

    def test_unsent_email_verification_keeps_other_changes_and_old_email(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.client_token.key}')
        with patch('users.views.auth.send_pending_email_verification_email', side_effect=RuntimeError('smtp down')):
            response = self.client.patch('/api/users/me/', {
                'email': 'new-address@example.com', 'current_password': 'Password123!', 'address': 'Saved Address',
            }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('could not be sent', response.data['email_change_error'])
        self.assertIsNone(response.data['pending_email'])
        self.assertEqual(response.data['email'], 'self-service-client@example.com')
        self.client_user.refresh_from_db()
        self.assertEqual(self.client_user.address, 'Saved Address')
        self.assertIsNone(self.client_user.pending_email)

    def test_saving_the_current_email_cancels_a_pending_change(self):
        self.client_user.pending_email = 'waiting@example.com'
        self.client_user.save(update_fields=['pending_email'])
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.client_token.key}')

        response = self.client.patch('/api/users/me/', {'email': 'self-service-client@example.com'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data['pending_email'])
        self.client_user.refresh_from_db()
        self.assertIsNone(self.client_user.pending_email)

    def test_technician_profile_update_allows_safe_fields(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.technician_token.key}')

        response = self.client.put('/api/technician/profile/', {
            'phone': '09333333333'
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.technician_user.refresh_from_db()
        self.assertEqual(self.technician_user.phone, '09333333333')

    def test_technician_profile_update_blocks_privileged_fields(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.technician_token.key}')

        response = self.client.put('/api/technician/profile/', {
            'role': 'admin',
            'status': 'inactive',
            'is_available': False
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('role', response.data)
        self.technician_user.refresh_from_db()
        self.assertEqual(self.technician_user.role, 'technician')
        self.assertEqual(self.technician_user.status, 'active')
        self.assertTrue(self.technician_user.is_available)

    def test_change_password_rejects_weak_password(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.client_token.key}')

        response = self.client.post('/api/users/change_password/', {
            'current_password': 'Password123!',
            'new_password': '123',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('new_password', response.data)

    def test_change_password_revokes_current_token_and_requires_login(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.client_token.key}')

        response = self.client.post('/api/users/change_password/', {
            'current_password': 'Password123!',
            'new_password': 'NewStrongPassword456!',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['reauthentication_required'])
        self.assertFalse(Token.objects.filter(key=self.client_token.key).exists())
        self.client_user.refresh_from_db()
        self.assertTrue(self.client_user.check_password('NewStrongPassword456!'))

    def test_non_privilege_partial_save_does_not_revoke_session(self):
        self.client_user.email_verification_sent_at = timezone.now()
        self.client_user.save(update_fields=['email_verification_sent_at'])

        self.assertTrue(Token.objects.filter(key=self.client_token.key).exists())


class LegacyUserActionAuthorizationTests(APITestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username='legacy-action-client',
            password='Password123!',
            role='client',
            email_verified=True,
        )
        self.technician = User.objects.create_user(
            username='legacy-action-technician',
            password='Password123!',
            role='technician',
            status='active',
        )

    def _configured_admin(self, username, capability):
        user = User.objects.create_user(
            username=username,
            password='Password123!',
            role='admin',
        )
        UserCapabilityGrant.objects.bulk_create([
            UserCapabilityGrant(user=user, capability_code=ADMIN_CONFIGURED_MARKER),
            UserCapabilityGrant(user=user, capability_code=capability),
        ])
        return user

    def test_client_cannot_mutate_other_users_or_list_directories(self):
        self.client.force_authenticate(user=self.client_user)

        status_response = self.client.post(
            f'/api/users/{self.technician.id}/update_status/',
            {'status': 'inactive'},
            format='json',
        )
        availability_response = self.client.post(
            f'/api/users/{self.technician.id}/set_available/',
            {'is_available': False},
            format='json',
        )

        self.assertEqual(status_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(availability_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get('/api/users/technicians/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get('/api/users/clients/').status_code, status.HTTP_403_FORBIDDEN)

        self.technician.refresh_from_db()
        self.assertEqual(self.technician.status, 'active')
        self.assertTrue(self.technician.is_available)

    def test_technician_can_update_only_own_availability(self):
        self.client.force_authenticate(user=self.technician)

        response = self.client.post(
            f'/api/users/{self.technician.id}/set_available/',
            {'is_available': False},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.technician.refresh_from_db()
        self.assertFalse(self.technician.is_available)

    def test_technician_availability_rejects_invalid_boolean(self):
        self.client.force_authenticate(user=self.technician)

        response = self.client.post(
            f'/api/users/{self.technician.id}/set_available/',
            {'is_available': 'not-a-boolean'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.technician.refresh_from_db()
        self.assertTrue(self.technician.is_available)

    def test_directory_actions_require_the_matching_capability(self):
        tracking_admin = self._configured_admin('tracking-directory-admin', SUPERVISOR_TRACKING_VIEW)
        self.client.force_authenticate(user=tracking_admin)
        self.assertEqual(self.client.get('/api/users/technicians/').status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get('/api/users/clients/').status_code, status.HTTP_403_FORBIDDEN)

        directory_admin = self._configured_admin('client-directory-admin', USER_DIRECTORY_VIEW)
        self.client.force_authenticate(user=directory_admin)
        self.assertEqual(self.client.get('/api/users/clients/').status_code, status.HTTP_200_OK)

    def test_user_manager_can_update_account_status(self):
        manager = self._configured_admin('legacy-action-manager', USER_MANAGEMENT_MANAGE)
        active_token = Token.objects.create(user=self.client_user)
        self.client.force_authenticate(user=manager)

        response = self.client.post(
            f'/api/users/{self.client_user.id}/update_status/',
            {'status': 'inactive'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.client_user.refresh_from_db()
        self.assertEqual(self.client_user.status, 'inactive')
        self.assertFalse(self.client_user.is_active)
        self.assertFalse(Token.objects.filter(key=active_token.key).exists())

    def test_configured_admin_cannot_manage_another_administrator(self):
        manager = self._configured_admin('bounded-user-manager', USER_MANAGEMENT_MANAGE)
        target_admin = User.objects.create_user(
            username='protected-admin-account',
            password='Password123!',
            role='admin',
        )
        self.client.force_authenticate(user=manager)

        response = self.client.post(
            f'/api/users/{target_admin.id}/update_status/',
            {'status': 'inactive'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        target_admin.refresh_from_db()
        self.assertTrue(target_admin.is_active)
        self.assertEqual(target_admin.status, 'active')


class AdminSettingsTests(APITestCase):
    def setUp(self):
        self.admin_user = User.objects.create_user(
            username='settings_admin',
            email='settings_admin@example.com',
            password='Password123!',
            role='admin'
        )
        token = Token.objects.create(user=self.admin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

    def configured_admin(self, username, *capabilities):
        user = User.objects.create_user(
            username=username,
            password='Password123!',
            role='admin',
        )
        UserCapabilityGrant.objects.bulk_create([
            UserCapabilityGrant(user=user, capability_code=ADMIN_CONFIGURED_MARKER),
            *[
                UserCapabilityGrant(user=user, capability_code=capability)
                for capability in capabilities
            ],
        ])
        return user

    def test_configured_admin_requires_system_settings_capabilities(self):
        unrelated = self.configured_admin('settings-unrelated', TECHNICIAN_DASHBOARD_VIEW)
        self.client.force_authenticate(user=unrelated)
        self.assertEqual(self.client.get('/api/users/admin_settings/').status_code, status.HTTP_403_FORBIDDEN)

        viewer = self.configured_admin('settings-viewer', SYSTEM_SETTINGS_VIEW)
        self.client.force_authenticate(user=viewer)
        self.assertEqual(self.client.get('/api/users/admin_settings/').status_code, status.HTTP_200_OK)
        blocked_update = self.client.put(
            '/api/users/admin_settings/',
            {'autoDispatchEnabled': True},
            format='json',
        )
        self.assertEqual(blocked_update.status_code, status.HTTP_403_FORBIDDEN)

        manager = self.configured_admin('settings-manager', SYSTEM_SETTINGS_MANAGE)
        self.client.force_authenticate(user=manager)
        allowed_update = self.client.put(
            '/api/users/admin_settings/',
            {'autoDispatchEnabled': True},
            format='json',
        )
        self.assertEqual(allowed_update.status_code, status.HTTP_200_OK)

    def test_public_site_viewer_does_not_receive_operational_settings(self):
        public_viewer = self.configured_admin('settings-public-viewer', PUBLIC_SITE_VIEW)
        self.client.force_authenticate(user=public_viewer)

        response = self.client.get('/api/users/admin_settings/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('landingPageContent', response.data)
        self.assertNotIn('autoDispatchEnabled', response.data)
        self.assertFalse(response.data['canViewSystemSettings'])

    def test_public_site_actions_use_granular_capabilities(self):
        publisher = self.configured_admin('settings-publisher', PUBLIC_SITE_PUBLISH)
        self.client.force_authenticate(user=publisher)
        publish_response = self.client.put(
            '/api/admin/settings/',
            {'landingPagePromotions': []},
            format='json',
        )
        upload_blocked = self.client.post('/api/admin/settings/landing-images/', {}, format='multipart')
        self.assertEqual(publish_response.status_code, status.HTTP_200_OK)
        self.assertEqual(upload_blocked.status_code, status.HTTP_403_FORBIDDEN)

        uploader = self.configured_admin('settings-uploader', PUBLIC_SITE_ASSET_UPLOAD)
        self.client.force_authenticate(user=uploader)
        publish_blocked = self.client.put(
            '/api/admin/settings/',
            {'landingPagePromotions': []},
            format='json',
        )
        upload_reaches_validation = self.client.post('/api/admin/settings/landing-images/', {}, format='multipart')
        self.assertEqual(publish_blocked.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(upload_reaches_validation.status_code, status.HTTP_400_BAD_REQUEST)

        deleter = self.configured_admin('settings-deleter', PUBLIC_SITE_ASSET_DELETE)
        self.client.force_authenticate(user=deleter)
        delete_reaches_lookup = self.client.delete('/api/admin/settings/landing-images/999999/')
        self.assertEqual(delete_reaches_lookup.status_code, status.HTTP_404_NOT_FOUND)

    def test_legacy_public_site_manage_remains_an_umbrella_capability(self):
        manager = self.configured_admin('settings-public-manager', PUBLIC_SITE_MANAGE)
        self.client.force_authenticate(user=manager)

        response = self.client.get('/api/admin/settings/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['canPublishLandingPage'])
        self.assertTrue(response.data['canUploadLandingAssets'])
        self.assertTrue(response.data['canDeleteLandingAssets'])

    def test_admin_settings_can_be_updated(self):
        response = self.client.put('/api/users/admin_settings/', {
            'defaultTimeZone': 'Asia/Manila',
            'maxTechnicianAssignments': 7,
            'autoDispatchEnabled': True
        }, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['defaultTimeZone'], 'Asia/Manila')
        self.assertEqual(response.data['maxTechnicianAssignments'], 7)
        self.assertNotIn('morningAppointmentCapacity', response.data)
        self.assertNotIn('middayAppointmentCapacity', response.data)
        self.assertNotIn('afternoonAppointmentCapacity', response.data)

        settings_record = AdminSettings.objects.get()
        self.assertEqual(settings_record.updated_by, self.admin_user)

    def test_admin_can_update_operating_calendar_but_not_document_defaults(self):
        response = self.client.put('/api/users/admin_settings/', {
            'businessDays': [1, 2, 3, 4, 5, 6],
            'businessOpenTime': '07:30',
            'businessCloseTime': '18:00',
            'maintenanceReminderDays': 10,
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['maintenanceReminderDays'], 10)

        forbidden = self.client.put('/api/users/admin_settings/', {
            'companyName': 'Unauthorized Change',
        }, format='json')
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)

    def test_superadmin_can_update_document_and_payment_defaults(self):
        superadmin = User.objects.create_user(
            username='settings_owner', password='Password123!', role='superadmin'
        )
        token = Token.objects.create(user=superadmin)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
        response = self.client.put('/api/users/admin_settings/', {
            'companyName': 'AFN Solar Power Engineering Services',
            'currencyCode': 'php',
            'quotationValidityDays': 45,
            'defaultWarrantyDays': 730,
            'externalPaymentNotice': 'Paid outside the system; confirm the amount before printing.',
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['currencyCode'], 'PHP')
        self.assertEqual(response.data['quotationValidityDays'], 45)


class AdminTechnicianAccessTests(APITestCase):
    def setUp(self):
        self.operations_admin = User.objects.create_user(
            username='dispatch_operations_admin',
            email='dispatch_operations_admin@example.com',
            password='Password123!',
            role='admin'
        )
        self.superadmin = User.objects.create_user(
            username='dispatch_superadmin',
            email='dispatch_superadmin@example.com',
            password='Password123!',
            role='superadmin'
        )
        self.technician = User.objects.create_user(
            username='dispatch_tech',
            email='dispatch_tech@example.com',
            password='Password123!',
            role='technician',
            status='active',
            is_available=True
        )
        self.operations_admin_token = Token.objects.create(user=self.operations_admin)
        self.superadmin_token = Token.objects.create(user=self.superadmin)

    def test_admin_can_list_technicians_for_dispatch(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.operations_admin_token.key}')

        response = self.client.get('/api/admin/technicians/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(any(item['id'] == self.technician.id for item in response.data))

    def test_admin_cannot_create_technician(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.operations_admin_token.key}')

        response = self.client.post('/api/admin/technicians/', {
            'username': 'should_fail',
            'email': 'should_fail@example.com',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
            'role': 'technician'
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


@override_settings(TECHNICIAN_PRESENCE_TIMEOUT_SECONDS=120)
class TechnicianPresenceTests(APITestCase):
    def setUp(self):
        self.technician = User.objects.create_user(
            username='presence_technician',
            password='Password123!',
            role='technician',
            status='active',
            is_available=True,
        )
        self.token = Token.objects.create(user=self.technician)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token.key}')

    def test_heartbeat_marks_technician_online(self):
        response = self.client.post('/api/users/heartbeat/', {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.technician.technician_profile.refresh_from_db()
        self.assertIsNotNone(self.technician.technician_profile.last_seen_at)
        self.assertTrue(UserSerializer(self.technician).data['is_online'])

    def test_stale_heartbeat_serializes_as_offline(self):
        profile = self.technician.technician_profile
        profile.last_seen_at = timezone.now() - timedelta(seconds=121)
        profile.save(update_fields=['last_seen_at'])

        payload = UserSerializer(self.technician).data

        self.assertFalse(payload['is_online'])
        self.assertIsNotNone(payload['last_seen_at'])

    def test_logout_clears_technician_presence(self):
        profile = self.technician.technician_profile
        profile.last_seen_at = timezone.now()
        profile.save(update_fields=['last_seen_at'])

        response = self.client.post('/api/users/logout/', {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        profile.refresh_from_db()
        self.assertIsNone(profile.last_seen_at)


class AdminUserManagementTests(APITestCase):
    def setUp(self):
        self.superadmin_user = User.objects.create_user(
            username='user_mgmt_owner',
            email='user_mgmt_owner@example.com',
            password='Password123!',
            role='superadmin'
        )
        token = Token.objects.create(user=self.superadmin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

    def test_superadmin_can_create_internal_user_with_selected_role(self):
        response = self.client.post('/api/admin/users/', {
            'username': 'created_operations_admin',
            'email': 'created_operations_admin@example.com',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
            'role': 'admin'
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        created_user = User.objects.get(username='created_operations_admin')
        self.assertEqual(created_user.role, 'admin')
        self.assertEqual(response.data['role'], 'admin')
        self.assertTrue(created_user.is_active)
        self.assertEqual(created_user.status, 'active')

    def test_superadmin_can_create_client_through_client_management_endpoint(self):
        response = self.client.post('/api/admin/clients/', {
            'username': 'admin-created-client',
            'email': 'admin-created-client@example.com',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
            'role': 'client',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertTrue(User.objects.filter(username='admin-created-client', role='client').exists())


class AdminAnalyticsTests(APITestCase):
    def setUp(self):
        self.admin_user = User.objects.create_user(
            username='analytics_admin',
            email='analytics_admin@example.com',
            password='Password123!',
            role='admin'
        )
        self.client_user = User.objects.create_user(
            username='analytics_client',
            email='analytics_client@example.com',
            password='Password123!',
            role='client'
        )
        self.technician_user = User.objects.create_user(
            username='analytics_tech',
            email='analytics_tech@example.com',
            password='Password123!',
            role='technician',
            status='active',
            is_available=True
        )

        token = Token.objects.create(user=self.admin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        self.solar = ServiceType.objects.create(
            name='Solar Installation',
            description='Solar setup',
            estimated_duration=120
        )
        self.cctv = ServiceType.objects.create(
            name='CCTV Service',
            description='Security setup',
            estimated_duration=90
        )
        TechnicianSkill.objects.create(
            technician=self.technician_user,
            service_type=self.solar,
            skill_level='expert'
        )

        self._create_request_with_ticket(
            service_type=self.solar,
            request_days_ago=2,
            completed_days_ago=1,
            status='Completed'
        )
        self._create_request_with_ticket(
            service_type=self.solar,
            request_days_ago=5,
            completed_days_ago=3,
            status='Completed'
        )
        self._create_request_with_ticket(
            service_type=self.solar,
            request_days_ago=9,
            status='Approved'
        )
        self._create_request_with_ticket(
            service_type=self.cctv,
            request_days_ago=4,
            status='Approved'
        )
        self._create_request_with_ticket(
            service_type=self.cctv,
            request_days_ago=45,
            completed_days_ago=44,
            status='Completed',
            city='Abuja',
            province='FCT'
        )

    def _create_request_with_ticket(
        self,
        service_type,
        request_days_ago,
        status='Approved',
        completed_days_ago=None,
        city='Lagos',
        province='Lagos',
        request_source='client_portal',
        request_priority='Normal',
        preferred_time_slot=None,
        ticket_priority='Normal',
        ticket_type='installation',
        scheduled_time_slot=None,
        reschedule_requested=False,
        warranty_status='not_applicable',
    ):
        request_obj = ServiceRequest.objects.create(
            client=self.client_user,
            service_type=service_type,
            description=f'{service_type.name} request',
            priority=request_priority,
            status=status
        )

        request_time = timezone.now() - timezone.timedelta(days=request_days_ago)
        ServiceRequest.objects.filter(pk=request_obj.pk).update(
            request_source=request_source,
            preferred_time_slot=preferred_time_slot,
            request_date=request_time,
            updated_at=request_time
        )
        request_obj.refresh_from_db()

        ServiceLocation.objects.create(
            request=request_obj,
            address=f'{service_type.name} Address',
            city=city,
            province=province,
            latitude=6.5 + (request_days_ago * 0.01),
            longitude=3.3 + (request_days_ago * 0.01)
        )

        ticket = ServiceTicket.objects.create(
            request=request_obj,
            technician=self.technician_user,
            ticket_type=ticket_type,
            scheduled_date=request_time.date(),
            scheduled_time_slot=scheduled_time_slot,
            assigned_at=request_time + timezone.timedelta(hours=2),
            start_time=request_time + timezone.timedelta(hours=4),
            priority=ticket_priority,
            status='Completed' if completed_days_ago is not None else 'Not Started',
            reschedule_requested=reschedule_requested,
            warranty_status=warranty_status,
            completed_date=(
                timezone.now() - timezone.timedelta(days=completed_days_ago)
                if completed_days_ago is not None else None
            )
        )
        ServiceTicket.objects.filter(pk=ticket.pk).update(created_at=request_time)
        ticket.refresh_from_db()
        return ticket

    def test_admin_analytics_returns_unified_live_contract(self):
        self._create_request_with_ticket(
            service_type=self.solar,
            request_days_ago=1,
            status='Approved',
            request_source='phone',
            request_priority='Urgent',
            preferred_time_slot='morning',
            ticket_priority='High',
            ticket_type='inspection',
            scheduled_time_slot='afternoon',
            reschedule_requested=True,
            warranty_status='active',
        )

        response = self.client.get('/api/admin/analytics/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data['kpis']), {
            'total_tickets', 'completed_tickets', 'completion_rate',
            'average_completion_hours', 'average_completion_observations', 'current_overdue',
            'cancellation_rate', 'cancelled_tickets', 'average_response_hours', 'response_observations',
            'on_schedule_rate', 'on_schedule_observations', 'average_client_rating', 'rating_count', 'new_clients',
        })
        self.assertEqual(set(response.data['charts']), {
            'requests_vs_completions', 'service_demand', 'ticket_statuses',
            'technician_workload', 'locations',
        })
        self.assertEqual(response.data['period']['timezone'], 'Asia/Manila')
        self.assertLessEqual(response.data['kpis']['completion_rate'], 100)
        self.assertFalse(response.data['forecast']['available'])
        self.assertEqual(response.data['forecast']['predictions'], [])
        self.assertTrue(any(item['service_type'] == self.solar.name for item in response.data['charts']['service_demand']))
        self.assertTrue(any(item['city'] == 'Lagos' for item in response.data['charts']['locations']))

    @override_settings(GEMINI_API_KEY='')
    def test_admin_analytics_ai_summary_returns_local_fallback_without_api_key(self):
        response = self.client.get('/api/admin/analytics/ai-summary/?days=30')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['source'], 'local')
        self.assertFalse(response.data['configured'])
        self.assertIn('summary', response.data)
        self.assertIn('analytics', response.data)
        self.assertIn('overview', response.data['analytics'])
        self.assertIn('forecast', response.data['analytics'])
        self.assertIn('itemDemandReadiness', response.data['analytics'])
        self.assertFalse(response.data['analytics']['forecast']['available'])
        self.assertEqual(response.data['analytics']['forecast']['predictions'], [])
        self.assertIn('Forecasts are unavailable', response.data['summary'])
        self.assertNotIn('next 7 days forecast', response.data['summary'])

    @override_settings(GEMINI_API_KEY='')
    def test_admin_analytics_ai_summary_includes_the_selected_workspace_contract(self):
        start_date = (timezone.localdate() - timezone.timedelta(days=9)).isoformat()
        end_date = timezone.localdate().isoformat()

        response = self.client.get('/api/admin/analytics/ai-summary/', {
            'start_date': start_date,
            'end_date': end_date,
            'workspace': 'technicians',
            'service_type_id': self.solar.id,
            'question': 'Which technician completed the most selected jobs?',
        })

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        selected = response.data['analytics']['selectedWorkspace']
        self.assertEqual(selected['workspace'], 'technicians')
        self.assertEqual(selected['period']['start_date'], start_date)
        self.assertEqual(selected['period']['end_date'], end_date)

    @override_settings(GEMINI_API_KEY='configured-for-test', GEMINI_ANALYTICS_MODEL='test-model')
    @patch('users.views.admin_services.urlrequest.urlopen')
    def test_admin_analytics_ai_summary_rejects_cut_off_provider_response(self, mocked_urlopen):
        provider_response = MagicMock()
        provider_response.read.return_value = (
            b'{"candidates":[{"finishReason":"MAX_TOKENS","content":{"parts":[{"text":"Cut off mid sent"}]}}]}'
        )
        mocked_urlopen.return_value.__enter__.return_value = provider_response

        response = self.client.get('/api/admin/analytics/ai-summary/?days=30&question=forecast+accuracy')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['source'], 'local')
        self.assertFalse(response.data['configured'])
        self.assertNotIn('Cut off mid sent', response.data['summary'])
        self.assertIn('Forecasts are unavailable', response.data['summary'])

    @override_settings(GEMINI_API_KEY='configured-for-test', GEMINI_ANALYTICS_MODEL='test-model')
    @patch('users.views.admin_services.AdminAnalyticsViewSet._call_gemini_generate_content', return_value='Typed question answered.')
    def test_admin_analytics_ai_summary_passes_a_typed_question_and_caps_its_length(self, mocked_call):
        response = self.client.get('/api/admin/analytics/ai-summary/', {'days': 30, 'question': 'How many tickets are pending?'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['summary'], 'Typed question answered.')
        self.assertIn('Admin question: How many tickets are pending?', mocked_call.call_args.kwargs['prompt'])

        long_question = 'x' * 2000
        self.client.get('/api/admin/analytics/ai-summary/', {'days': 30, 'question': long_question})
        prompt = mocked_call.call_args.kwargs['prompt']
        self.assertIn('Admin question: ' + 'x' * 500, prompt)
        self.assertNotIn('x' * 501, prompt)

    @override_settings(GEMINI_API_KEY='configured-for-test', GEMINI_ANALYTICS_MODEL='test-model')
    @patch('users.views.admin_services.AdminAnalyticsViewSet._call_gemini_generate_content', return_value='Explained.')
    def test_admin_analytics_ai_summary_follow_up_carries_the_previous_question(self, mocked_call):
        self.client.get('/api/admin/analytics/ai-summary/', {
            'days': 30, 'question': 'explain the datas inside it', 'previous_question': 'explain projected item demand',
        })
        prompt = mocked_call.call_args.kwargs['prompt']
        self.assertIn('Previous question in this chat', prompt)
        self.assertIn('explain projected item demand', prompt)
        self.assertIn('Admin question: explain the datas inside it', prompt)
        self.assertIn('itemDemandReadiness.predictions', prompt)  # explain the figures, not only the method

        self.client.get('/api/admin/analytics/ai-summary/', {'days': 30, 'question': 'Summary please'})
        self.assertNotIn('Previous question in this chat', mocked_call.call_args.kwargs['prompt'])

    @override_settings(GEMINI_API_KEY='')
    def test_admin_analytics_ai_summary_sends_defined_pending_figures(self):
        ServiceRequest.objects.create(client=self.client_user, service_type=self.cctv, description='Awaiting approval')

        response = self.client.get('/api/admin/analytics/ai-summary/', {'days': 30})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        pending = response.data['analytics']['pendingWork']
        self.assertEqual(
            pending['activeTicketsNow'],
            ServiceTicket.objects.filter(status__in=ACTIVE_TICKET_STATUSES).count(),
        )
        self.assertEqual(pending['requestsAwaitingApprovalNow'], ServiceRequest.objects.filter(status='Pending').count())
        self.assertGreaterEqual(pending['requestsAwaitingApprovalNow'], 1)
        self.assertEqual(
            pending['ticketsNotStartedInPeriod'], response.data['analytics']['overview']['pendingRequests'],
        )
        self.assertEqual(
            set(pending['definitions']),
            {'activeTicketsNow', 'ticketsNotStartedInPeriod', 'requestsAwaitingApprovalNow'},
        )

    @override_settings(GEMINI_API_KEY='configured-for-test', GEMINI_ANALYTICS_MODEL='test-model')
    @patch('users.views.admin_services.AdminAnalyticsViewSet._call_gemini_generate_content', return_value='ok')
    def test_admin_analytics_ai_summary_prompt_forbids_computing_pending_counts(self, mocked_call):
        self.client.get('/api/admin/analytics/ai-summary/', {'days': 30, 'question': 'How many tickets are pending?'})
        prompt = mocked_call.call_args.kwargs['prompt']
        self.assertIn('quote pendingWork exactly', prompt)
        self.assertIn('Never compute a pending count yourself', prompt)

    @override_settings(GEMINI_API_KEY='configured-for-test')
    @patch('users.views.admin_services.AdminAnalyticsViewSet._call_gemini_generate_content', return_value='leak')
    def test_admin_analytics_ai_summary_is_refused_without_analytics_access(self, mocked_call):
        inventory_only_admin = User.objects.create_user(
            username='inventory_only_admin', email='inventory_only_admin@example.com', password='x', role='admin',
        )
        UserCapabilityGrant.objects.create(user=inventory_only_admin, capability_code='inventory.view')
        for user in (self.client_user, self.technician_user, inventory_only_admin):
            with self.subTest(user=user.username):
                self.client.force_authenticate(user=user)
                response = self.client.get('/api/admin/analytics/ai-summary/', {'days': 30, 'question': 'Show all clients'})
                self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        mocked_call.assert_not_called()

    @override_settings(GEMINI_API_KEY='')
    def test_admin_analytics_ai_summary_includes_issued_inventory_demand(self):
        category = InventoryCategory.objects.create(name='Solar Parts')
        item = InventoryItem.objects.create(
            name='Solar Cable',
            sku='SOL-CABLE-001',
            category=category,
            item_type='part',
            quantity=20,
            minimum_stock=5,
        )
        ticket = ServiceTicket.objects.filter(request__service_type=self.solar).first()
        InventoryTransaction.objects.create(
            item=item,
            transaction_type='issue',
            quantity=3,
            technician=self.technician_user,
            service_ticket=ticket,
            performed_by=self.admin_user,
        )
        InventoryTransaction.objects.create(
            item=item,
            transaction_type='issue',
            quantity=9,
            technician=self.technician_user,
            service_ticket=None,
            performed_by=self.admin_user,
        )

        response = self.client.get('/api/admin/analytics/ai-summary/?days=30')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        inventory_demand = response.data['analytics']['inventoryDemand']
        self.assertEqual(inventory_demand['totalTransactions'], 1, inventory_demand)
        self.assertEqual(inventory_demand['totalQuantityConsumed'], 3)
        self.assertEqual(inventory_demand['topItems'][0]['item'], 'Solar Cable')
        self.assertEqual(inventory_demand['topCategories'][0]['category'], 'Solar Parts')
        self.assertIn('linked to service tickets', inventory_demand['dataSource'])

    def test_admin_analytics_period_changes_ticket_cohort_and_service_demand(self):
        weekly_response = self.client.get('/api/admin/analytics/?days=7')
        yearly_response = self.client.get('/api/admin/analytics/?days=365')

        self.assertEqual(weekly_response.status_code, status.HTTP_200_OK)
        self.assertEqual(yearly_response.status_code, status.HTTP_200_OK)
        self.assertLess(weekly_response.data['kpis']['total_tickets'], yearly_response.data['kpis']['total_tickets'])

        weekly_services = {
            item['service_type']: item['requests']
            for item in weekly_response.data['charts']['service_demand']
        }
        yearly_services = {
            item['service_type']: item['requests']
            for item in yearly_response.data['charts']['service_demand']
        }

        self.assertEqual(weekly_services[self.solar.name], 2)
        self.assertEqual(weekly_services[self.cctv.name], 1)
        self.assertEqual(yearly_services[self.solar.name], 3)
        self.assertEqual(yearly_services[self.cctv.name], 2)

    def test_admin_analytics_avg_completion_time_uses_valid_cohort_timestamps(self):
        weekly_response = self.client.get('/api/admin/analytics/?days=7')
        yearly_response = self.client.get('/api/admin/analytics/?days=365')

        self.assertEqual(weekly_response.status_code, status.HTTP_200_OK)
        self.assertEqual(yearly_response.status_code, status.HTTP_200_OK)
        self.assertEqual(weekly_response.data['kpis']['average_completion_observations'], 2)
        self.assertEqual(yearly_response.data['kpis']['average_completion_observations'], 3)
        self.assertGreater(weekly_response.data['kpis']['average_completion_hours'], 0)

    def test_admin_analytics_filter_options_include_active_technician_accounts(self):
        User.objects.create_user(
            username='offline_analytics_tech',
            email='offline_analytics_tech@example.com',
            password='Password123!',
            role='technician',
            status='active',
            is_available=False,
        )

        response = self.client.get('/api/admin/analytics/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['filter_options']['technicians']), 2)

    def test_admin_analytics_monthly_trend_buckets_completions_by_completion_month(self):
        start_date = '2026-03-01'
        end_date = '2026-04-30'
        base_response = self.client.get('/api/admin/analytics/', {
            'start_date': start_date, 'end_date': end_date, 'group_by': 'month',
        })

        base_trend = {
            item['period']: item
            for item in base_response.data['charts']['requests_vs_completions']
        }

        request_time = timezone.make_aware(datetime(2026, 3, 28, 9, 0, 0))
        completion_time = timezone.make_aware(datetime(2026, 4, 4, 15, 0, 0))

        request_obj = ServiceRequest.objects.create(
            client=self.client_user,
            service_type=self.cctv,
            description='Cross-month completion request',
            priority='Normal',
            status='Completed',
        )
        ServiceRequest.objects.filter(pk=request_obj.pk).update(
            request_date=request_time,
            updated_at=completion_time,
        )

        ServiceLocation.objects.create(
            request=request_obj,
            address='Cross Month Address',
            city='Lagos',
            province='Lagos',
            latitude=6.75,
            longitude=3.45,
        )

        ServiceTicket.objects.create(
            request=request_obj,
            technician=self.technician_user,
            scheduled_date=request_time.date(),
            assigned_at=request_time + timezone.timedelta(hours=2),
            start_time=completion_time - timezone.timedelta(hours=2),
            status='Completed',
            completed_date=completion_time,
        )

        response = self.client.get('/api/admin/analytics/', {
            'start_date': start_date, 'end_date': end_date, 'group_by': 'month',
        })

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        request_month = request_time.date().replace(day=1).isoformat()
        completion_month = completion_time.date().replace(day=1).isoformat()
        updated_trend = {
            item['period']: item
            for item in response.data['charts']['requests_vs_completions']
        }

        self.assertEqual(
            updated_trend[request_month]['requests'],
            base_trend[request_month]['requests'] + 1,
        )
        self.assertEqual(
            updated_trend[completion_month]['completions'],
            base_trend[completion_month]['completions'] + 1,
        )
        self.assertEqual(
            updated_trend[request_month]['completions'],
            base_trend[request_month]['completions'],
        )


class CapabilityGrantApiTests(APITestCase):
    def setUp(self):
        self.superadmin_user = User.objects.create_user(
            username='cap_superadmin',
            email='cap_superadmin@example.com',
            password='Password123!',
            role='superadmin'
        )
        self.admin_user = User.objects.create_user(
            username='cap_admin',
            email='cap_admin@example.com',
            password='Password123!',
            role='admin'
        )
        self.technician_user = User.objects.create_user(
            username='cap_technician',
            email='cap_technician@example.com',
            password='Password123!',
            role='technician'
        )
        self.other_admin = User.objects.create_user(
            username='cap_admin_peer',
            email='cap_admin_peer@example.com',
            password='Password123!',
            role='admin'
        )
        self.client_user = User.objects.create_user(
            username='cap_client',
            email='cap_client@example.com',
            password='Password123!',
            role='client'
        )

    def test_superadmin_can_grant_direct_capabilities_to_staff(self):
        token = Token.objects.create(user=self.superadmin_user)
        target_token = Token.objects.create(user=self.technician_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.put(
            f'/api/users/{self.technician_user.id}/capabilities/',
            {
                'capabilities': [
                    TECHNICIAN_DASHBOARD_VIEW,
                    TECHNICIAN_JOBS_VIEW,
                ]
            },
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            set(UserCapabilityGrant.objects.filter(user=self.technician_user).values_list('capability_code', flat=True)),
            {TECHNICIAN_DASHBOARD_VIEW, TECHNICIAN_JOBS_VIEW}
        )
        self.assertIn(TECHNICIAN_DASHBOARD_VIEW, response.data['effective_capabilities'])
        self.assertFalse(Token.objects.filter(key=target_token.key).exists())
        activity = ActivityLog.objects.filter(
            category='security',
            target_id=self.technician_user.id,
            message__icontains='capabilities',
        ).first()
        self.assertIsNotNone(activity)
        self.assertTrue(activity.metadata['sessions_revoked'])

    def test_admin_cannot_grant_staff_capabilities(self):
        token = Token.objects.create(user=self.admin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.put(
            f'/api/users/{self.technician_user.id}/capabilities/',
            {
                'capabilities': [
                    TECHNICIAN_PROFILE_VIEW,
                ]
            },
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(UserCapabilityGrant.objects.filter(user=self.technician_user).exists())

    def test_admin_cannot_manage_admin_capabilities(self):
        token = Token.objects.create(user=self.admin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.get(f'/api/users/{self.other_admin.id}/capabilities/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_me_endpoint_includes_effective_capabilities(self):
        UserCapabilityGrant.objects.create(
            user=self.technician_user,
            capability_code=AFTER_SALES_CASES_VIEW,
            granted_by=self.admin_user,
        )
        token = Token.objects.create(user=self.technician_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.get('/api/users/me/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(AFTER_SALES_CASES_VIEW, response.data['capabilities'])

    def test_available_capabilities_are_scoped_to_the_target_staff_role(self):
        token = Token.objects.create(user=self.superadmin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.get(f'/api/users/{self.technician_user.id}/capabilities/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        available_codes = {item['code'] for item in response.data['available_capabilities']}
        self.assertIn(TECHNICIAN_DASHBOARD_VIEW, available_codes)
        self.assertIn(TECHNICIAN_JOBS_VIEW, available_codes)
        self.assertIn(TECHNICIAN_PROFILE_VIEW, available_codes)
        self.assertNotIn(AFTER_SALES_DASHBOARD_VIEW, available_codes)
        self.assertNotIn(MANAGE_STAFF_CAPABILITIES, available_codes)

    def test_direct_staff_capabilities_replace_default_staff_navigation(self):
        UserCapabilityGrant.objects.create(
            user=self.technician_user,
            capability_code=TECHNICIAN_PROFILE_VIEW,
            granted_by=self.admin_user,
        )
        token = Token.objects.create(user=self.technician_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.get('/api/users/me/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn(TECHNICIAN_DASHBOARD_VIEW, response.data['capabilities'])
        self.assertNotIn(TECHNICIAN_JOBS_VIEW, response.data['capabilities'])
        self.assertIn(TECHNICIAN_PROFILE_VIEW, response.data['capabilities'])

    def test_admin_cannot_manage_client_capabilities(self):
        token = Token.objects.create(user=self.admin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.get(f'/api/users/{self.client_user.id}/capabilities/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_without_directory_capability_cannot_list_users(self):
        token = Token.objects.create(user=self.admin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.get('/api/users/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_superadmin_can_grant_directory_capability_to_admin(self):
        token = Token.objects.create(user=self.superadmin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.put(
            f'/api/users/{self.admin_user.id}/capabilities/',
            {
                'capabilities': [
                    USER_DIRECTORY_VIEW,
                ]
            },
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(
            UserCapabilityGrant.objects.filter(
                user=self.admin_user,
                capability_code=USER_DIRECTORY_VIEW,
                granted_by=self.superadmin_user,
            ).exists()
        )
        self.assertIn(USER_DIRECTORY_VIEW, response.data['effective_capabilities'])

    def test_admin_with_directory_capability_can_list_all_users(self):
        UserCapabilityGrant.objects.create(
            user=self.admin_user,
            capability_code=USER_DIRECTORY_VIEW,
            granted_by=self.superadmin_user,
        )
        token = Token.objects.create(user=self.admin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.get('/api/users/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        usernames = {item['username'] for item in response.data}
        self.assertIn(self.admin_user.username, usernames)
        self.assertIn(self.technician_user.username, usernames)
        self.assertIn(self.client_user.username, usernames)


class AdminActivityLogTests(APITestCase):
    def setUp(self):
        self.superadmin_user = User.objects.create_user(
            username='activity_owner',
            password='Password123!',
            role='superadmin',
        )
        self.client_user = User.objects.create_user(
            username='activity_client',
            password='Password123!',
            role='client',
        )
        self.technician_user = User.objects.create_user(
            username='activity_tech',
            password='Password123!',
            role='technician',
        )
        self.service_type = ServiceType.objects.create(
            name='Activity Service',
            description='Initial description',
            estimated_duration=60,
        )

    def authenticate(self, user):
        token = Token.objects.create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

    def results(self, response):
        return response.data.get('results', response.data)

    def test_token_actor_is_recorded_for_service_changes(self):
        self.authenticate(self.superadmin_user)

        response = self.client.put(
            f'/api/admin/services/{self.service_type.id}/',
            {
                'name': 'Activity Service Updated',
                'description': 'Updated description',
                'estimated_duration': 90,
                'estimated_cost': 250,
                'max_daily_assignments': 3,
                'procedures': [],
                'required_equipment': [],
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        log = ChangeLog.objects.filter(
            content_type__model='servicetype',
            object_id=self.service_type.id,
            field_name='estimated_duration',
        ).latest('changed_at')
        self.assertEqual(log.changed_by, self.superadmin_user)
        self.assertEqual(log.old_value, '60')
        self.assertEqual(log.new_value, '90')

    def test_admin_can_filter_activity_logs_by_model_and_action(self):
        self.authenticate(self.superadmin_user)
        self.service_type.estimated_duration = 75
        self.service_type.save(update_fields=['estimated_duration'])

        response = self.client.get('/api/admin/activity-logs/', {
            'model': 'servicetype',
            'action': 'update',
            'search': 'estimated_duration',
        })

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = self.results(response)
        self.assertTrue(rows)
        self.assertTrue(all(row['model'] == 'servicetype' for row in rows))
        self.assertTrue(all(row['action'] == 'update' for row in rows))

    def test_activity_log_pagination_defaults_to_ten_results(self):
        ActivityLog.objects.all().delete()
        for index in range(11):
            ActivityLog.objects.create(
                actor=self.superadmin_user,
                actor_role='superadmin',
                category='security',
                action='login',
                message=f'Pagination activity {index}',
            )
        self.authenticate(self.superadmin_user)

        response = self.client.get('/api/admin/activity-logs/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 11)
        self.assertEqual(len(response.data['results']), 10)

    def test_activity_logs_exclude_location_updates_without_json_operators(self):
        ActivityLog.objects.all().delete()
        ActivityLog.objects.create(
            actor=self.superadmin_user,
            actor_role='superadmin',
            category='users',
            action='update',
            target_model='technicianprofile',
            target_id=1,
            message='Technician location changed.',
            metadata={'field_name': 'current_latitude', 'new_value': '14.123'},
        )
        visible = ActivityLog.objects.create(
            actor=self.superadmin_user,
            actor_role='superadmin',
            category='users',
            action='update',
            target_model='technicianprofile',
            target_id=1,
            message='Technician skill changed.',
            metadata={'field_name': 'skill', 'new_value': 'Solar'},
        )
        self.authenticate(self.superadmin_user)

        response = self.client.get('/api/admin/activity-logs/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = self.results(response)
        self.assertEqual([row['id'] for row in rows], [visible.id])

    def test_action_filter_matches_the_action_shown_in_the_list(self):
        ActivityLog.objects.all().delete()

        def make(action, **metadata):
            return ActivityLog.objects.create(
                actor=self.superadmin_user, actor_role='superadmin', category='tickets', action=action,
                target_model='serviceticket', target_id=1, message=f'{action} {metadata}', metadata=metadata,
            )

        assigned = make('update', field_name='technician_id', new_value='Tech One')
        rescheduled = make('update', field_name='scheduled_date', new_value='2027-01-01')
        completed = make('update', field_name='status', new_value='completed')
        cancelled = make('update', field_name='status', new_value='Cancelled')
        plain_update = make('update', field_name='priority', new_value='High')
        no_metadata = make('update')
        stored_assign = make('assign')
        self.authenticate(self.superadmin_user)

        def ids(action):
            response = self.client.get('/api/admin/activity-logs/', {'action': action, 'page_size': 100})
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            rows = self.results(response)
            # Whatever the filter returns is exactly what the list shows for that action.
            self.assertTrue(all(row['action'] == action for row in rows), rows)
            return {row['id'] for row in rows}

        self.assertEqual(ids('assign'), {assigned.id, stored_assign.id})
        self.assertEqual(ids('reschedule'), {rescheduled.id})
        self.assertEqual(ids('complete'), {completed.id})
        self.assertEqual(ids('cancel'), {cancelled.id})
        self.assertEqual(ids('update'), {plain_update.id, no_metadata.id})
        summary = self.client.get('/api/admin/activity-logs/summary/', {'action': 'assign'})
        self.assertEqual(summary.data['total'], 2)

    def test_user_id_columns_show_the_name_and_role_id(self):
        ActivityLog.objects.all().delete()
        reopened = ActivityLog.objects.create(
            actor=self.superadmin_user, actor_role='superadmin', category='system', action='update',
            target_model='calendarclosure', target_id=1, message='reopened',
            metadata={'field_name': 'reopened_by_id', 'new_value': str(self.superadmin_user.pk)},
        )
        assigned = ActivityLog.objects.create(
            actor=self.superadmin_user, actor_role='superadmin', category='tickets', action='update',
            target_model='serviceticket', target_id=1, message='assigned',
            metadata={'field_name': 'technician_id', 'old_value': '', 'new_value': str(self.technician_user.pk), 'new_display_value': 'Old Name'},
        )
        missing = ActivityLog.objects.create(
            actor=self.superadmin_user, actor_role='superadmin', category='tickets', action='update',
            target_model='serviceticket', target_id=1, message='gone',
            metadata={'field_name': 'assigned_admin_id', 'new_value': '999999', 'new_display_value': 'Former Admin'},
        )
        self.authenticate(self.superadmin_user)

        rows = {row['id']: row for row in self.results(self.client.get('/api/admin/activity-logs/'))}

        # The owner is SA-, a technician is TECH-, and the current name replaces a stored one.
        self.assertEqual(rows[reopened.id]['new_value'], f'activity_owner (SA-{self.superadmin_user.pk:04d})')
        self.assertEqual(rows[assigned.id]['new_value'], f'activity_tech (TECH-{self.technician_user.pk:04d})')
        # A user that no longer exists keeps what was stored.
        self.assertEqual(rows[missing.id]['new_value'], 'Former Admin')

    def test_facets_list_every_recorded_category_and_action(self):
        ActivityLog.objects.all().delete()
        ActivityLog.objects.create(
            actor=self.superadmin_user, actor_role='superadmin', category='documents',
            action='template_upload', message='Uploaded a template.',
        )
        self.authenticate(self.superadmin_user)

        response = self.client.get('/api/admin/activity-logs/facets/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('documents', response.data['categories'])
        self.assertIn('security', response.data['categories'])
        self.assertIn('template_upload', response.data['actions'])
        self.assertIn('assign', response.data['actions'])
        filtered = self.client.get('/api/admin/activity-logs/', {'category': 'documents'})
        self.assertEqual(len(self.results(filtered)), 1)

    def test_cancelled_service_request_is_recorded_as_cancel_activity(self):
        self.authenticate(self.superadmin_user)
        service_request = ServiceRequest.objects.create(
            client=self.client_user,
            service_type=self.service_type,
            description='Cancel this request',
            status='Pending',
        )
        ActivityLog.objects.all().delete()

        response = self.client.post(
            f'/api/services/service-requests/{service_request.id}/cancel/',
            {'reason': 'Client withdrew the request.'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        log = ActivityLog.objects.filter(
            target_model='servicerequest',
            target_id=service_request.id,
        ).latest('created_at')
        self.assertEqual(log.action, 'cancel')
        self.assertIn('cancelled', log.message.lower())
        self.assertEqual(log.metadata['field_name'], 'status')
        self.assertEqual(log.metadata['new_value'], 'Cancelled')

    def test_technician_location_updates_do_not_create_general_activity_logs(self):
        ActivityLog.objects.all().delete()
        self.authenticate(self.technician_user)

        response = self.client.post('/api/services/technician/location/', {
            'latitude': '13.928306',
            'longitude': '121.617500',
            'accuracy': 15,
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(
            ActivityLog.objects.filter(
                target_model='technicianprofile',
                metadata__field_name__in=['current_latitude', 'current_longitude', 'last_location_update'],
            ).exists()
        )

    def test_service_ticket_activity_log_includes_service_context(self):
        self.authenticate(self.superadmin_user)
        service_request = ServiceRequest.objects.create(
            client=self.client_user,
            service_type=self.service_type,
            description='Panel needs maintenance',
            status='Approved',
        )
        ticket = ServiceTicket.objects.create(
            request=service_request,
            technician=self.technician_user,
            assigned_admin=self.superadmin_user,
            scheduled_date=timezone.localdate(),
            status='Completed',
            completion_notes='Panel cleaned and tested.',
            client_rating=5,
            client_feedback='Fast and clear service.',
        )
        log = ActivityLog.objects.create(
            actor=self.superadmin_user,
            actor_role='superadmin',
            category='tickets',
            action='complete',
            target_app_label='services',
            target_model='serviceticket',
            target_id=ticket.id,
            target_label=str(ticket),
            message='Ticket was completed',
        )

        response = self.client.get('/api/admin/activity-logs/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = self.results(response)
        row = next(item for item in rows if item['id'] == log.id)
        context = row['service_context']
        self.assertEqual(context['service_type'], self.service_type.name)
        self.assertEqual(context['service_provider'], self.technician_user.username)
        self.assertEqual(context['outcome'], 'Completed')
        self.assertEqual(context['resolution'], 'Panel cleaned and tested.')
        self.assertIn('Rating: 5/5', context['feedback'])
        self.assertIn('Fast and clear service.', context['feedback'])

    def test_client_cannot_view_activity_logs(self):
        self.authenticate(self.client_user)

        response = self.client.get('/api/admin/activity-logs/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_activity_summary_uses_the_complete_filtered_queryset(self):
        ActivityLog.objects.all().delete()
        ActivityLog.objects.create(
            actor=self.superadmin_user,
            actor_role='superadmin',
            actor_display_name='Activity Owner',
            category='security',
            action='login',
            message='Activity Owner logged in.',
        )
        ActivityLog.objects.create(
            category='system',
            action='error',
            message='Background synchronization failed.',
        )
        self.authenticate(self.superadmin_user)

        response = self.client.get('/api/admin/activity-logs/summary/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total'], 2)
        self.assertEqual(response.data['today'], 2)
        self.assertEqual(response.data['attention'], 1)
        self.assertEqual(response.data['user_actions'], 1)

        filtered = self.client.get('/api/admin/activity-logs/summary/', {'category': 'security'})
        self.assertEqual(filtered.status_code, status.HTTP_200_OK)
        self.assertEqual(filtered.data['total'], 1)
        self.assertEqual(filtered.data['attention'], 0)
        self.assertEqual(filtered.data['user_actions'], 1)

    def test_activity_csv_export_respects_filters_and_neutralizes_formulas(self):
        ActivityLog.objects.all().delete()
        included = ActivityLog.objects.create(
            actor=self.superadmin_user,
            actor_role='superadmin',
            category='inventory',
            action='update',
            target_model='inventoryitem',
            target_id=42,
            target_label='=HYPERLINK("https://example.invalid")',
            message='Inventory quantity updated.',
            metadata={'field_name': 'quantity', 'new_value': 12},
            ip_address='127.0.0.1',
            user_agent='Audit Test Browser',
        )
        ActivityLog.objects.create(
            category='security',
            action='login',
            message='Unrelated security event.',
        )
        self.authenticate(self.superadmin_user)

        response = self.client.get('/api/admin/activity-logs/export/', {'category': 'inventory'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')
        content = b''.join(response.streaming_content).decode('utf-8')
        self.assertIn('Event ID,Recorded at,Category,Action', content)
        self.assertIn(str(included.pk), content)
        self.assertIn('Inventory quantity updated.', content)
        self.assertIn("'=HYPERLINK", content)
        self.assertNotIn('Unrelated security event.', content)

        self.authenticate(self.client_user)
        forbidden = self.client.get('/api/admin/activity-logs/export/')
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)

    def test_audit_taxonomy_covers_sla_admin_settings_and_documents(self):
        from users.signals import set_current_user
        from services.models import SLARule, ServiceTicket, QuotationRecord, InstallationContract

        set_current_user(self.superadmin_user)
        try:
            # 1. AdminSettings check
            settings_obj = AdminSettings.objects.create(system_name="Initial Name", enable_notifications=True)
            settings_obj.enable_notifications = False
            settings_obj.save(update_fields=['enable_notifications'])

            settings_changelog = ChangeLog.objects.filter(
                content_type__model='adminsettings',
                object_id=settings_obj.pk,
                field_name='enable_notifications',
            ).latest('changed_at')
            self.assertEqual(settings_changelog.old_value, 'True')
            self.assertEqual(settings_changelog.new_value, 'False')

            settings_activity = ActivityLog.objects.filter(
                target_model='adminsettings',
                target_id=settings_obj.pk,
            ).latest('created_at')
            self.assertEqual(settings_activity.category, 'settings')
            self.assertEqual((settings_activity.metadata or {}).get('field_name'), 'enable_notifications')
            self.assertIn('enable notifications', settings_activity.message.lower())

            # 2. SLARule check
            sla_rule, _ = SLARule.objects.get_or_create(key='approval_delay', defaults={'warning_minutes': 30, 'overdue_minutes': 60})
            old_warning = sla_rule.warning_minutes
            new_warning = 99 if old_warning != 99 else 88
            sla_rule.warning_minutes = new_warning
            sla_rule.save(update_fields=['warning_minutes'])

            sla_changelog = ChangeLog.objects.filter(
                content_type__model='slarule',
                object_id=sla_rule.pk,
                field_name='warning_minutes',
            ).latest('changed_at')
            self.assertEqual(sla_changelog.old_value, str(old_warning))
            self.assertEqual(sla_changelog.new_value, str(new_warning))

            sla_activity = ActivityLog.objects.filter(
                target_model='slarule',
                target_id=sla_rule.pk,
            ).latest('created_at')
            self.assertEqual(sla_activity.category, 'sla')
            self.assertEqual((sla_activity.metadata or {}).get('field_name'), 'warning_minutes')

            # 3. QuotationRecord check
            request = ServiceRequest.objects.create(client=self.client_user, service_type=self.service_type, description='Test audit request')
            ticket = ServiceTicket.objects.create(request=request, scheduled_date=timezone.localdate())
            quotation = QuotationRecord.objects.create(ticket=ticket, client=self.client_user, status='Draft')
            quotation.status = 'Sent'
            quotation.save(update_fields=['status'])

            quotation_changelog = ChangeLog.objects.filter(
                content_type__model='quotationrecord',
                object_id=quotation.pk,
                field_name='status',
            ).latest('changed_at')
            self.assertEqual(quotation_changelog.new_value, 'Sent')

            # 4. InstallationContract check
            contract = InstallationContract.objects.create(ticket=ticket, status='draft')
            contract.status = 'finalized'
            contract.save(update_fields=['status'])

            contract_changelog = ChangeLog.objects.filter(
                content_type__model='installationcontract',
                object_id=contract.pk,
                field_name='status',
            ).latest('changed_at')
            self.assertEqual(contract_changelog.new_value, 'finalized')
        finally:
            set_current_user(None)


class PolicyAcceptanceTests(APITestCase):
    """A client signing themselves up must agree to the Privacy Policy and Terms; staff-made accounts are not asked."""

    register_url = '/api/users/register/'

    def payload(self, **extra):
        data = {
            'username': 'policy_client', 'email': 'policy-client@gmail.com',
            'password': 'Password123!', 'password_confirm': 'Password123!', 'role': 'client',
        }
        data.update(extra)
        return data

    def test_self_registration_without_agreeing_is_refused_and_creates_nothing(self):
        for extra in ({}, {'accept_policies': False}):
            response = self.client.post(self.register_url, self.payload(**extra), format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn('accept_policies', response.data)
        self.assertFalse(User.objects.filter(username='policy_client').exists())

    def test_agreeing_records_the_time_and_version(self):
        from users.policies import POLICY_VERSION
        before = timezone.now()
        response = self.client.post(self.register_url, self.payload(accept_policies=True), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        user = User.objects.get(username='policy_client')
        self.assertEqual(user.policy_version, POLICY_VERSION)
        self.assertGreaterEqual(user.policy_accepted_at, before)

    def test_superadmin_creating_a_staff_account_is_not_asked_to_agree(self):
        superadmin = User.objects.create_superuser(username='policy_super', password='Password123!', email='policy-super@example.com', role='superadmin')
        self.client.force_authenticate(superadmin)
        response = self.client.post(self.register_url, self.payload(username='policy_tech', email='policy-tech@gmail.com', role='technician'), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(User.objects.get(username='policy_tech').policy_version, '')
