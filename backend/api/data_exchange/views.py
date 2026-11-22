"""Routes: GET  /api/data-exchange/<dataset>/export/   download an .xlsx
          POST /api/data-exchange/<dataset>/preview/  dry run, writes nothing
          POST /api/data-exchange/<dataset>/apply/    save the previewed file (all or nothing)
"""

from django.http import Http404, HttpResponse
from rest_framework import permissions, status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from services.business_time import business_today
from users.rbac import is_admin_workspace_role, user_has_any_capability
from users.signals import log_activity

from . import engine
from .clients import ClientsDataset
from .inventory import InventoryDataset
from .services import ServicesDataset
from .workbook import XLSX_CONTENT_TYPE, WorkbookError, build_workbook, check_upload

DATASETS = {dataset.name: dataset for dataset in (InventoryDataset(), ServicesDataset(), ClientsDataset())}


def get_dataset(name):
    dataset = DATASETS.get(name)
    if dataset is None:
        raise Http404('Unknown dataset.')
    return dataset


class _DatasetPermission(permissions.BasePermission):
    capability_attr = ''
    message = 'You do not have permission to do this.'

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated or not is_admin_workspace_role(user.role):
            return False
        dataset = DATASETS.get(view.kwargs.get('dataset'))
        if dataset is None:
            return True  # the view answers 404
        roles = getattr(dataset, self.roles_attr, None) if self.roles_attr else None
        if roles and user.role not in roles:
            return False
        capabilities = getattr(dataset, self.capability_attr, None)
        return roles is not None if capabilities is None else user_has_any_capability(user, capabilities)


class CanExportDataset(_DatasetPermission):
    capability_attr = 'view_capabilities'
    roles_attr = ''


class CanImportDataset(_DatasetPermission):
    # Clients: superadmin only, the same as creating or editing a client in the app.
    capability_attr = 'manage_capabilities'
    roles_attr = 'import_roles'


class DatasetExportView(APIView):
    permission_classes = [CanExportDataset]

    def get(self, request, dataset):
        spec = get_dataset(dataset)
        content = build_workbook(
            title=f'AFN {spec.label} - exported {business_today().isoformat()}',
            columns=spec.columns,
            records=spec.export_records(),
        )
        response = HttpResponse(content, content_type=XLSX_CONTENT_TYPE)
        response['Content-Disposition'] = f'attachment; filename="afn-{spec.name}-{business_today().isoformat()}.xlsx"'
        response['Cache-Control'] = 'no-store'
        return response


class _ImportView(APIView):
    permission_classes = [CanImportDataset]
    parser_classes = [MultiPartParser]

    def _context(self, request, raw):
        return {
            'request': request,
            'reason': (request.data.get('reason') or '').strip()[:200],
            'reference': f'XLSX-{engine.file_fingerprint(raw)[:10].upper()}',
        }


class DatasetPreviewView(_ImportView):
    def post(self, request, dataset):
        spec = get_dataset(dataset)
        try:
            raw = check_upload(request.FILES.get('file'))
            return Response(engine.preview(spec, raw, self._context(request, raw)))
        except WorkbookError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class DatasetApplyView(_ImportView):
    def post(self, request, dataset):
        spec = get_dataset(dataset)
        try:
            raw = check_upload(request.FILES.get('file'))
            ctx = self._context(request, raw)
            result = engine.apply(spec, raw, ctx, expected_hash=request.data.get('file_hash'))
        except WorkbookError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except engine.ImportRefused as exc:
            return Response({'detail': exc.message, 'preview': exc.preview}, status=status.HTTP_409_CONFLICT)

        counts = result['counts']
        upload_name = getattr(request.FILES.get('file'), 'name', '')[:80]
        log_activity(
            actor=request.user,
            category=spec.activity_category,
            action='update',
            message=f'Excel import of {spec.label.lower()}: {counts["create"]} added, {counts["update"]} changed',
            metadata={
                'dataset': spec.name,
                'file_name': upload_name,
                'reference': ctx['reference'],
                'added': counts['create'],
                'changed': counts['update'],
                'reason': ctx['reason'],
            },
        )
        return Response({**result, 'applied': True, 'reference': ctx['reference']})
