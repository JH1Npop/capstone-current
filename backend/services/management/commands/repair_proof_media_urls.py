"""Repair proof photo/video URLs that point at Cloudinary raw delivery.

Before the fix in save_uploaded_proof_media, a proof photo uploaded to
Cloudinary was stored as an image, but its URL was built without the file
extension, so it pointed at /raw/upload/... and returned 404 ("image failed to
load"). This command rewrites those saved URLs to the image or video delivery
URL that actually serves the file.

Dry run by default; pass --apply to save the changes.
"""
import re

import requests
from django.core.management.base import BaseCommand

from progress.models import TicketProgress
from services.models import InspectionChecklist, ServiceTicket

BROKEN_URL = re.compile(
    r'^(?P<base>https://res\.cloudinary\.com/[^/]+)/raw/upload/(?P<public_id>media/checklists/[^?#]+)$'
)


def _has_extension(public_id):
    return '.' in public_id.rsplit('/', 1)[-1]


def _serves(url):
    try:
        return requests.head(url, timeout=(5, 15), allow_redirects=True).status_code == 200
    except requests.RequestException:
        return False


class Command(BaseCommand):
    help = 'Point proof photo/video URLs saved with Cloudinary raw delivery at their working image/video URL.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Save the repaired URLs (default is a dry run).')

    def handle(self, *args, **options):
        apply = options['apply']
        self.fixed = 0
        self.unresolved = []
        self.cache = {}

        updated_rows = 0
        for ticket in ServiceTicket.objects.exclude(completion_proof_images__isnull=True).iterator():
            images = ticket.completion_proof_images or []
            repaired = [self._repair(url) if isinstance(url, str) else url for url in images]
            if repaired != list(images):
                updated_rows += 1
                if apply:
                    ticket.completion_proof_images = repaired
                    ticket.save(update_fields=['completion_proof_images'])

        for checklist in InspectionChecklist.objects.exclude(proof_media__isnull=True).iterator():
            media = checklist.proof_media or []
            repaired = []
            for item in media:
                if isinstance(item, dict) and isinstance(item.get('url'), str):
                    kind = 'video' if str(item.get('type', '')).lower() == 'video' else None
                    item = {**item, 'url': self._repair(item['url'], kind)}
                elif isinstance(item, str):
                    item = self._repair(item)
                repaired.append(item)
            if repaired != list(media):
                updated_rows += 1
                if apply:
                    checklist.proof_media = repaired
                    checklist.save(update_fields=['proof_media'])

        for progress in TicketProgress.objects.iterator():
            photos = progress.photo_urls or []
            repaired = [self._repair(url, 'image') if isinstance(url, str) else url for url in photos]
            if repaired != list(photos):
                updated_rows += 1
                if apply:
                    progress.photo_urls = repaired
                    progress.save(update_fields=['photo_urls'])

        mode = 'Repaired' if apply else 'Would repair'
        self.stdout.write(f'{mode} {self.fixed} URL(s) across {updated_rows} record(s).')
        for url in self.unresolved:
            self.stdout.write(self.style.WARNING(f'No working image/video found for: {url}'))
        if not apply and self.fixed:
            self.stdout.write('Run again with --apply to save.')

    def _repair(self, url, kind=None):
        match = BROKEN_URL.match(url)
        if not match or _has_extension(match['public_id']):
            return url
        if url in self.cache:
            new_url = self.cache[url]
        else:
            base, public_id = match['base'], match['public_id']
            candidates = []
            if kind != 'video':
                candidates.append(f'{base}/image/upload/{public_id}')
            if kind != 'image':
                candidates.append(f'{base}/video/upload/{public_id}.mp4')
            new_url = next((candidate for candidate in candidates if _serves(candidate)), None)
            self.cache[url] = new_url
            if new_url is None:
                self.unresolved.append(url)
        if new_url is None:
            return url
        self.fixed += 1
        return new_url
