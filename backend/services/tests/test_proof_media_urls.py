import io
from types import SimpleNamespace
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from PIL import Image

from services.views.helpers import save_uploaded_proof_media


def _png_upload(name='roof.png'):
    buffer = io.BytesIO()
    Image.new('RGB', (4, 4), 'white').save(buffer, format='PNG')
    return SimpleUploadedFile(name, buffer.getvalue(), content_type='image/png')


class ProofMediaUrlTests(SimpleTestCase):
    """Cloudinary drops the extension from the stored name; the URL must keep it."""

    @patch('services.views.helpers.default_storage')
    def test_extensionless_stored_name_gets_its_extension_back_for_the_url(self, storage):
        storage.save.return_value = 'media/checklists/ticket-7/abc-roof_x1y2'
        storage.url.side_effect = lambda name: f'https://cdn.test/{name}'

        media = save_uploaded_proof_media(ticket=SimpleNamespace(id=7), uploaded_files=[_png_upload()])

        storage.url.assert_called_once_with('media/checklists/ticket-7/abc-roof_x1y2.png')
        self.assertEqual(media[0]['url'], 'https://cdn.test/media/checklists/ticket-7/abc-roof_x1y2.png')

    @patch('services.views.helpers.default_storage')
    def test_stored_name_with_extension_is_used_as_is(self, storage):
        storage.save.return_value = 'checklists/ticket-7/abc-roof.png'
        storage.url.side_effect = lambda name: f'/media/{name}'

        media = save_uploaded_proof_media(ticket=SimpleNamespace(id=7), uploaded_files=[_png_upload()])

        storage.url.assert_called_once_with('checklists/ticket-7/abc-roof.png')
        self.assertEqual(media[0]['url'], '/media/checklists/ticket-7/abc-roof.png')
