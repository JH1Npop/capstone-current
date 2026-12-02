"""Fill an empty system with 2020-2026 of believable day-to-day operations.

Creates technicians and clients, then about 300 service requests from January 2020 to now, each
carried through the same steps the app records: approval, dispatch, trip, arrival, work and
completion, with the inspection -> quotation -> deposit -> installation path for services that need a
site inspection. Completed jobs get purchase records, payments, stock issues (with monthly
restocks), installed equipment, warranties, maintenance plans, arrival checks, ratings and a few
follow-up cases. A handful of requests stay open so the dispatch board and calendar have work.

Every timestamp is backdated to when it would have happened. Nothing is emailed or sent: the audit
signals are paused while it runs, rows go in through the ORM, and stock movements are bulk-inserted
so current on-hand counts stay exactly as they are.

Usage (local SQLite):  python manage.py populate_operations_history
On any other database it also needs --i-understand-this-writes-to <database name>.
Undo: restore the database backup taken before running it.
"""
import random
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models.signals import post_save, pre_delete, pre_save
from django.utils import timezone

from services.business_time import business_timezone, business_today

SEED = 20200106
START = date(2020, 1, 6)
PASSWORD = 'Afn@Field2026'
EMAIL_DOMAIN = 'mail.test'  # reserved: can never deliver to a real inbox
D = Decimal

# Place, barangays, (lat, lng), weight. Weighted toward the shop's home area in Quezon province.
CITIES = [
    ('Lucena', 'Quezon', ['Ibabang Dupay', 'Gulang-Gulang', 'Isabang', 'Ibabang Iyam', 'Market View', 'Dalahican', 'Mayao Crossing', 'Cotta'], (13.9314, 121.6111), 30),
    ('Pagbilao', 'Quezon', ['Poblacion', 'Ibabang Palsabangon', 'Bantigue', 'Silangang Malicboy', 'Binahaan'], (13.9722, 121.6847), 12),
    ('Tayabas', 'Quezon', ['Ibabang Bukal', 'Lalo', 'Wakas', 'Isabang', 'Calumpang'], (14.0250, 121.5817), 12),
    ('Sariaya', 'Quezon', ['Poblacion', 'Bignay', 'Castañas', 'Concepcion', 'Montecillo'], (13.9633, 121.5244), 10),
    ('Candelaria', 'Quezon', ['Poblacion', 'Malabanban Norte', 'Masin', 'Mangilag Sur'], (13.9311, 121.4233), 7),
    ('Tiaong', 'Quezon', ['Lalig', 'Poblacion I', 'San Isidro', 'Lumingon'], (13.9586, 121.3214), 5),
    ('Atimonan', 'Quezon', ['Poblacion', 'Malinao', 'Talaba'], (14.0000, 121.9208), 4),
    ('Gumaca', 'Quezon', ['Poblacion', 'Rosario', 'Villa Bota'], (13.9242, 122.1011), 3),
    ('San Pablo', 'Laguna', ['San Rafael', 'Del Remedio', 'San Francisco'], (14.0719, 121.3233), 6),
    ('Lipa', 'Batangas', ['Marawoy', 'Sabang', 'Tambo', 'Banay-Banay'], (13.9416, 121.1633), 5),
    ('Calamba', 'Laguna', ['Real', 'Parian', 'Halang'], (14.2146, 121.1628), 3),
    ('Batangas City', 'Batangas', ['Kumintang Ibaba', 'Alangilan', 'Pallocan West'], (13.7565, 121.0583), 3),
]
STREETS = ['Rizal St.', 'Quezon Ave.', 'Gomez St.', 'Merchan St.', 'Granja St.', 'Maharlika Hi-way', 'Diversion Rd.',
           'Evangelista St.', 'Enriquez St.', 'Mabini St.', 'Burgos St.', 'Del Pilar St.', 'Purok 3', 'Purok 5', 'Zone 2']
SUBDIVISIONS = ['Villa Ma. Luisa Subd.', 'Grand Royale Subd.', 'Casa Primera', 'Ilaya Homes', 'Kalayaan Village',
                'St. Jude Subd.', 'Monte Carlo Subd.', 'Doña Aurora Homes']

TECHNICIANS = [
    # username, first, last, phone, level, areas, skills {service id: level}
    ('rdelacruz', 'Ramon', 'Dela Cruz', '09175820431', 'expert', 'Lucena, Pagbilao, Tayabas', {1: 'expert', 2: 'expert', 3: 'expert', 9: 'intermediate'}),
    ('jvillanueva', 'Jerome', 'Villanueva', '09284417260', 'expert', 'Lucena, Sariaya, Candelaria', {7: 'expert', 8: 'expert', 9: 'intermediate', 6: 'intermediate'}),
    ('mareyes', 'Mark Anthony', 'Reyes', '09453362108', 'intermediate', 'Lucena, Tayabas, San Pablo', {4: 'expert', 5: 'expert', 6: 'expert', 9: 'intermediate'}),
    ('pmendoza', 'Paolo', 'Mendoza', '09662075514', 'intermediate', 'Sariaya, Tiaong, Lipa', {1: 'intermediate', 2: 'expert', 3: 'intermediate', 8: 'intermediate'}),
    ('abautista', 'Arnel', 'Bautista', '09178840293', 'intermediate', 'Pagbilao, Atimonan, Gumaca', {7: 'intermediate', 8: 'expert', 2: 'intermediate', 9: 'expert'}),
    ('kgarcia', 'Kevin', 'Garcia', '09398126645', 'beginner', 'Lucena, Pagbilao', {8: 'intermediate', 4: 'intermediate', 5: 'beginner', 6: 'intermediate', 9: 'intermediate'}),
]

# service id -> base yearly weight
SERVICE_WEIGHTS = {1: 9, 2: 16, 3: 6, 4: 12, 5: 8, 6: 4, 7: 12, 8: 26, 9: 5}
# Labour/service fee charged on purchase records, as (low, high) PHP.
SERVICE_FEES = {1: (25000, 38000), 2: (3000, 4500), 3: (2500, 4200), 4: (1800, 3200), 5: (3000, 5500),
                6: (1500, 2500), 7: (2500, 3800), 8: (1200, 1800), 9: (800, 2500)}
INSTALLS = {1, 7}
PAIRS = [(4, 5), (8, 9), (2, 3), (5, 6), (4, 9), (8, 6)]

DESCRIPTIONS = {
    1: ['Gusto po naming magpakabit ng solar sa bahay, mga {kw}kW. Concrete roof po, 2 storey.',
        'Planning to install a {kw}kW grid-tie solar system for our house. Monthly bill is around PHP {bill}.',
        'Request for solar installation sa shop namin. Mataas na po ang Meralco bill, mga PHP {bill} monthly.',
        'Interested in a hybrid solar setup ({kw}kW) with battery provision. Metal roof, south facing.'],
    2: ['Annual cleaning and checkup of our solar panels. Bumaba po yung output this month.',
        'Solar panels need cleaning, maraming alikabok at dahon. Pa-check na rin ang wiring.',
        'Preventive maintenance for our {kw}kW system installed last year.',
        'Lower than usual generation reading on the app. Please inspect panels and connectors.'],
    3: ['Inverter showing fault code and not exporting power since yesterday.',
        'Nag-ooff po yung inverter tuwing tanghali. Pa-check po.',
        'Inverter fan is very noisy and the unit gets hot. Please repair.',
        'Grid fault error on the inverter display. System is offline.'],
    4: ['Quarterly preventive maintenance of our CCTV (8 cameras).',
        'Two cameras are blurry at night and the NVR keeps beeping.',
        'Pa-maintenance po ng CCTV sa store, may camera na walang display.',
        'Check CCTV recordings, hard drive seems full and some cameras are offline.'],
    5: ['Annual fire alarm inspection required for our business permit renewal.',
        'Fire alarm panel showing trouble signal. Need inspection and testing.',
        'Inspection and testing of FDAS for our building before BFP inspection.',
        'Pa-inspect po ng fire alarm system sa warehouse namin.'],
    6: ['Smoke detector keeps chirping, please check and service.',
        'Request smoke detector servicing and testing for our office.',
        'Paki-check po ang smoke detectors sa 2nd floor, false alarm kagabi.'],
    7: ['Installation of 1 unit split type aircon, 1.5HP, bedroom on 2nd floor.',
        'Bagong bili na aircon, pa-install po (split type). Need din ng bracket sa labas.',
        'Install split type AC in our office. Outdoor unit will be on the roof deck.',
        'Request AC installation for new house, 2 bedrooms.'],
    8: ['Aircon cleaning po, hindi na masyadong malamig.',
        'General cleaning of 2 split type units. Water is dripping from the indoor unit.',
        'Preventive maintenance for our office aircons.',
        'AC is blowing warm air and making a rattling sound. Pa-check po.',
        'Regular aircon cleaning, last cleaning was 6 months ago.'],
    9: ['Minor electrical repair, outlet in the kitchen is not working.',
        'Pa-check po ng wiring sa garage, nagtitrip yung breaker.',
        'Install additional lights and outlets in our store.',
        'General repair: replace breaker and check grounding.'],
}
COMPLETION_NOTES = {
    1: 'Installed {panels} x 550W panels, mounting rails and hybrid inverter. System tested and producing power. Client briefed on the monitoring app.',
    2: 'Cleaned {panels} panels, tightened clamps and checked MC4 connectors. Output back to normal range.',
    3: 'Replaced inverter fan and DC fuses. Cleared fault code and recommissioned. Unit running normally.',
    4: 'Cleaned lenses, re-terminated two RJ45 connectors, checked NVR and HDD health. All cameras online.',
    5: 'Tested all initiating devices and notification appliances. Replaced standby battery. Panel normal.',
    6: 'Cleaned and tested smoke detectors. Replaced one faulty detector. No more false alarms.',
    7: 'Installed split type unit with wall bracket, copper tubing and drain hose. Vacuumed lines and tested cooling.',
    8: 'Cleaned filters, coils and drain line. Checked refrigerant pressure and capacitor. Cooling normal.',
    9: 'Repaired wiring, replaced breaker and sealed outlet box. Tested circuits.',
}
FEEDBACK = {
    5: ['Very professional and on time. Malinis ang trabaho!', 'Excellent service, the technician explained everything clearly.',
        'Mabilis at maayos. Salamat AFN!', 'Great job, will book again for maintenance.', 'Very satisfied. Neat installation.',
        'Friendly technicians and they cleaned up after the work.', ''],
    4: ['Good service, medyo late lang ng konti.', 'Work was good, but it took longer than expected.',
        'Okay naman, maayos ang gawa.', 'Satisfied. Hope the next schedule is earlier in the day.', ''],
    3: ['Okay lang. Had to call twice to confirm the schedule.', 'The job was done but the technician arrived late.',
        'Average. Problem was fixed but needed a second visit.'],
    2: ['Delayed by almost two hours and no update was given.', 'Problem came back after a week.'],
}
REJECT_NOTES = ['Medyo mahal pa po for now, babalikan na lang namin.', 'We decided to postpone the project.',
                'Found a lower quote from another supplier.', 'Budget is not yet approved by management.']
CANCEL_REASONS = ['Client cancelled: schedule conflict.', 'Client cancelled: problem resolved on its own.',
                  'Client cancelled: decided to postpone.', 'Duplicate request.', 'Client could not be reached to confirm.']
METHODS = [('cash', 34), ('gcash', 26), ('bank_transfer', 24), ('maya', 6), ('check', 10)]


def money(value):
    return D(value).quantize(D('0.01'), rounding=ROUND_HALF_UP)


def php(value):
    return f'PHP {money(value):,.2f}'


class Command(BaseCommand):
    help = 'Fill the system with believable operations from 2020 to now (about 300 jobs).'

    def add_arguments(self, parser):
        parser.add_argument('--i-understand-this-writes-to', dest='confirm_db', default='',
                            help='Required on any non-SQLite database: the database NAME being written.')
        parser.add_argument('--with-open-work', action='store_true',
                            help='Also leave pending requests, upcoming jobs and unanswered quotations on the board. '
                                 'By default every job is finished and paid before today (a clean presentation).')

    # ── setup ────────────────────────────────────────────────────────────────
    def handle(self, *args, **options):
        engine = settings.DATABASES['default']['ENGINE']
        db_name = str(settings.DATABASES['default'].get('NAME'))
        if 'sqlite' not in engine and options['confirm_db'] != db_name:
            raise CommandError(f'This writes about 300 jobs to {db_name}. Re-run with --i-understand-this-writes-to {db_name}')

        from users.models import User
        if User.objects.filter(username=TECHNICIANS[0][0]).exists():
            raise CommandError('Operations history is already in this database (technician rdelacruz exists). Nothing written.')

        settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
        self.rng = random.Random(SEED)
        from faker import Faker
        self.fake = Faker('en_PH')
        self.fake.seed_instance(SEED)
        self.tz = business_timezone()
        self.today = business_today()
        self.settled = not options['with_open_work']

        paused = self._pause_signals()
        try:
            with transaction.atomic():
                self._load()
                self._make_technicians()
                self._make_clients()
                self._make_history()
                if not self.settled:
                    self._make_open_work()
                self._finish_inventory()
                self._finish_maintenance_plans()
        finally:
            self._resume_signals(paused)

        from services.views.helpers import sync_technician_availability
        for tech in User.objects.filter(role='technician'):
            sync_technician_availability(tech)
        self._report()

    def _pause_signals(self):
        from users import signals as audit
        from services import signals as ticket_signals
        from services.models import ServiceTicket
        pairs = [
            (pre_save, audit.changelog_pre_save, None),
            (post_save, audit.changelog_post_save, None),
            (pre_delete, audit.changelog_pre_delete, None),
            (pre_save, ticket_signals.remember_previous_ticket_technician, ServiceTicket),
            (post_save, ticket_signals.reconcile_ticket_technician_availability, ServiceTicket),
        ]
        from services.models import TicketCrewAssignment
        pairs.append((post_save, ticket_signals.reconcile_added_crew_availability, TicketCrewAssignment))
        for signal, receiver, sender in pairs:
            signal.disconnect(receiver, sender=sender)
        return pairs

    def _resume_signals(self, pairs):
        for signal, receiver, sender in pairs:
            signal.connect(receiver, sender=sender)

    def _load(self):
        from inventory.models import InventoryItem, ServiceTypeInventoryRequirement
        from services.models import ServiceType
        from users.models import User
        self.services = {s.id: s for s in ServiceType.objects.all()}
        missing = set(SERVICE_WEIGHTS) - set(self.services)
        if missing:
            raise CommandError(f'Expected the nine standard services; missing ids {sorted(missing)}.')
        self.items = {i.id: i for i in InventoryItem.objects.all()}
        self.requirements = defaultdict(list)
        for req in ServiceTypeInventoryRequirement.objects.all():
            self.requirements[req.service_type_id].append(req)
        self.office = list(User.objects.filter(role__in=['admin', 'superadmin'], status='active').order_by('id'))
        if not self.office:
            raise CommandError('Needs at least one active admin account.')
        self.counts = defaultdict(int)
        self.issues = []      # InventoryTransaction rows (unsaved)
        self.plans = {}       # install ticket id -> plan info
        self.tech_days = defaultdict(int)

    # ── time helpers ─────────────────────────────────────────────────────────
    def at(self, day, hour, minute=0):
        return datetime.combine(day, time(hour, minute), tzinfo=self.tz)

    def jitter(self, moment, low_min, high_min):
        return moment + timedelta(minutes=self.rng.randint(low_min, high_min))

    def workday(self, day, forward=True):
        step = 1 if forward else -1
        while day.weekday() == 6:  # closed on Sundays
            day += timedelta(days=step)
        return day

    def add_workdays(self, day, n):
        for _ in range(n):
            day = self.workday(day + timedelta(days=1))
        return day

    # ── people ───────────────────────────────────────────────────────────────
    def _password(self):
        from django.contrib.auth.hashers import make_password
        if not hasattr(self, '_hash'):
            self._hash = make_password(PASSWORD)
        return self._hash

    def _make_technicians(self):
        from services.models import TechnicianSkill
        from users.models import TechnicianProfile, User
        self.technicians = []
        hired = [date(2019, 7, 1), date(2019, 9, 16), date(2020, 11, 3), date(2021, 6, 7), date(2022, 8, 1), date(2024, 3, 4)]
        for (username, first, last, phone, level, areas, skills), joined in zip(TECHNICIANS, hired):
            user = User(username=username, first_name=first, last_name=last, role='technician', status='active',
                        email=f'{first.split()[0].lower()}.{last.replace(" ", "").lower()}@{EMAIL_DOMAIN}',
                        phone=phone, email_verified=True, password=self._password(),
                        policy_accepted_at=self.at(joined, 9), policy_version='2024-01')
            user.save()
            User.objects.filter(pk=user.pk).update(date_joined=self.at(joined, 9), created_at=self.at(joined, 9))
            profile, _ = TechnicianProfile.objects.get_or_create(user=user)
            profile.skill_level = level
            profile.preferred_work_areas = areas
            profile.max_daily_assignments = 4
            profile.is_available = True
            profile.save()
            for service_id, skill in skills.items():
                TechnicianSkill.objects.get_or_create(technician=user, service_type_id=service_id, defaults={'skill_level': skill})
            user.joined_on = joined
            user.skill_ids = set(skills)
            self.technicians.append(user)
        self.counts['technicians'] = len(self.technicians)

    def _make_clients(self):
        from users.models import ClientProfile, User
        self.clients = []
        used = set()
        for n in range(74):
            first, last = self.fake.first_name(), self.fake.last_name()
            base = f'{first.split()[0].lower()}{last.replace(" ", "").lower()}'
            base = ''.join(ch for ch in base if ch.isalnum())[:20]
            username = base
            while username in used or User.objects.filter(username=username).exists():
                username = f'{base}{self.rng.randint(2, 99)}'
            used.add(username)
            business = self.rng.random() < 0.18
            city = self._pick_city()
            joined = START - timedelta(days=self.rng.randint(0, 120)) if n < 12 else None
            user = User(username=username, first_name=first, last_name=last, role='client', status='active',
                        email=f'{username}@{EMAIL_DOMAIN}', phone=f'09{self.rng.randint(150000000, 999999999)}',
                        address=self._address(city), email_verified=True, password=self._password(),
                        policy_version='2024-01')
            user.save()
            profile, _ = ClientProfile.objects.get_or_create(user=user)
            if business:
                profile.client_type = 'business'
                profile.company_name = self.fake.company()
                profile.billing_address = user.address
            profile.preferred_contact_method = self.rng.choice(['phone', 'phone', 'email'])
            profile.save()
            user.city = city
            user.first_job = None
            user.joined_on = joined
            user.is_business = business
            self.clients.append(user)
        # A few loyal customers book much more often than the rest.
        self.client_weights = [self.rng.choice([1, 1, 1, 2, 2, 3, 6]) for _ in self.clients]
        self.counts['clients'] = len(self.clients)

    def _pick_city(self):
        return self.rng.choices(CITIES, weights=[c[4] for c in CITIES])[0]

    def _address(self, city):
        name, province, barangays, _, _ = city
        house = self.rng.randint(3, 480)
        if self.rng.random() < 0.35:
            street = f'Blk {self.rng.randint(1, 24)} Lot {self.rng.randint(1, 40)} {self.rng.choice(SUBDIVISIONS)}'
        else:
            street = f'{house} {self.rng.choice(STREETS)}'
        return f'{street}, Brgy. {self.rng.choice(barangays)}, {name}, {province}'

    def _fix_join_dates(self):
        from users.models import User
        for client in self.clients:
            first = client.first_job or self.today
            joined = client.joined_on or (first - timedelta(days=self.rng.randint(0, 6)))
            moment = self.jitter(self.at(joined, 8), 0, 11 * 60)
            User.objects.filter(pk=client.pk).update(date_joined=moment, created_at=moment, policy_accepted_at=moment,
                                                     last_login=self.jitter(self.at(max(first, joined), 9), 0, 600))

    # ── demand ───────────────────────────────────────────────────────────────
    def _request_plan(self):
        """(day, service) for every request, month by month.

        Monthly demand per service follows the business's growth (quiet 2020-2022, busier 2024-2026)
        and each service's season. Fractions carry over to the next month, so a service's monthly
        count moves smoothly the way steady customer demand does instead of jumping 0-3-0.
        """
        months = []
        cursor = START.replace(day=1)
        last_day = self.today - timedelta(days=5)
        while cursor <= last_day:
            months.append(cursor)
            cursor = (cursor + timedelta(days=32)).replace(day=1)
        span = max(1, len(months) - 1)
        carry = {sid: self.rng.uniform(0, 0.6) for sid in SERVICE_WEIGHTS}
        total_weight = sum(SERVICE_WEIGHTS.values())
        plan = []
        for index, month in enumerate(months):
            t = index / span
            volume = 0.6 + 4.6 * min(1.0, t / 0.8) ** 2.6  # grows, then steady from mid-2025
            if date(2020, 4, 1) <= month <= date(2020, 6, 1):
                volume *= 0.5  # community quarantine
            month_days = [month + timedelta(days=n) for n in range(31)
                          if (month + timedelta(days=n)).month == month.month
                          and (month + timedelta(days=n)).weekday() != 6
                          and month + timedelta(days=n) <= last_day]
            if not month_days:
                continue
            if month.year == last_day.year and month.month == last_day.month:
                volume *= len(month_days) / 26  # the current month is not over yet
            picked = []
            for sid, weight in SERVICE_WEIGHTS.items():
                carry[sid] += volume * weight / total_weight * self._season(sid, month.month)
                count = int(carry[sid])
                carry[sid] -= count
                picked += [sid] * count
            if not picked:  # even the quietest month had a call
                sid = self._pick_service(month)
                carry[sid] -= 1
                picked.append(sid)
            for sid in picked:
                weights = [0.6 if d.weekday() == 5 else 1.0 for d in month_days]
                plan.append((self.rng.choices(month_days, weights=weights)[0], sid))
        return sorted(plan, key=lambda row: row[0])

    def _season(self, sid, month):
        factor = 1.0
        if sid in (7, 8) and month in (3, 4, 5):
            factor = 1.6
        elif sid in (7, 8) and month in (11, 12, 1):
            factor = 0.8
        if sid == 1 and month in (1, 2, 3, 4):
            factor = 1.3
        if sid in (2, 3) and month in (7, 8, 9, 10):
            factor = 1.25
        if sid == 5 and month in (1, 2, 11, 12):
            factor = 1.5
        return factor

    def _request_days(self, total):
        """Business days weighted for growth, AC season (Mar-May) and the solar dry season."""
        days, weights = [], []
        day = START
        last = self.today - timedelta(days=5)
        span = (last - START).days
        while day <= last:
            if day.weekday() != 6:
                growth = 1 + 2.2 * (day - START).days / span
                if date(2020, 3, 16) <= day <= date(2020, 6, 30):
                    growth *= 0.4  # community quarantine
                elif date(2020, 7, 1) <= day <= date(2021, 3, 31):
                    growth *= 0.75
                season = {3: 1.25, 4: 1.45, 5: 1.35, 12: 0.8, 1: 0.9, 8: 0.9, 9: 0.85}.get(day.month, 1.0)
                weekday = 0.6 if day.weekday() == 5 else 1.0
                days.append(day)
                weights.append(growth * season * weekday)
            day += timedelta(days=1)
        picked = self.rng.choices(days, weights=weights, k=total)
        # Even the quietest month had at least one call (forecasting also needs no gaps).
        covered = {(d.year, d.month) for d in picked}
        by_month = defaultdict(list)
        for d in days:
            by_month[(d.year, d.month)].append(d)
        for key, month_days in by_month.items():
            if key not in covered:
                picked.append(self.rng.choice(month_days))
        return sorted(picked)

    def _pick_service(self, day):
        weights = dict(SERVICE_WEIGHTS)
        if day.month in (3, 4, 5):
            weights[7] *= 1.9
            weights[8] *= 1.7
        if day.month in (1, 2, 3, 4):
            weights[1] *= 1.3
        if day.month in (7, 8, 9, 10):  # rainy season: more inverter faults and panel checks
            weights[3] *= 1.4
            weights[2] *= 1.2
        if day.month in (1, 2, 11, 12):  # permit renewals
            weights[5] *= 1.6
        ids = list(weights)
        return self.rng.choices(ids, weights=[weights[i] for i in ids])[0]

    def _pick_client(self, day):
        pool = [(c, w) for c, w in zip(self.clients, self.client_weights) if not c.joined_on or c.joined_on <= day]
        return self.rng.choices([c for c, _ in pool], weights=[w for _, w in pool])[0]

    def _pick_tech(self, service_id, day, exclude=()):
        able = [t for t in self.technicians if service_id in t.skill_ids and t.joined_on <= day and t not in exclude]
        if not able:
            able = [t for t in self.technicians if t.joined_on <= day and t not in exclude] or self.technicians
        weights = [1 / (1 + self.tech_days[(t.id, day)] * 2) for t in able]
        tech = self.rng.choices(able, weights=weights)[0]
        self.tech_days[(tech.id, day)] += 1
        return tech

    # ── records ──────────────────────────────────────────────────────────────
    def _new_request(self, client, service_id, requested_at, extra_service=None, status='Pending', maintenance_plan=None):
        from services.models import ServiceLocation, ServiceRequest, ServiceRequestService
        kw, bill = self.rng.choice([3, 5, 5, 6, 8, 10]), self.rng.choice([3500, 4800, 6200, 8500, 12000, 18000])
        description = self.rng.choice(DESCRIPTIONS[service_id]).format(kw=kw, bill=f'{bill:,}')
        if extra_service:
            description += f' Isabay na rin po ang {self.services[extra_service].name.lower()}.'
        source = self.rng.choices(['client_portal', 'phone', 'walk_in', 'admin_created'], weights=[62, 22, 9, 7])[0]
        preferred = self.add_workdays(requested_at.date(), self.rng.randint(2, 8))
        request = ServiceRequest.objects.create(
            client=client, service_type_id=service_id, description=description, status=status,
            priority=self.rng.choices(['Normal', 'High', 'Low', 'Urgent'], weights=[74, 14, 8, 4])[0] if service_id not in (3, 5) else self.rng.choice(['High', 'Normal']),
            preferred_date=preferred, preferred_time_slot=self.rng.choices(['morning', 'midday', 'afternoon'], weights=[50, 22, 28])[0],
            request_source=source, request_date=requested_at, maintenance_plan=maintenance_plan,
        )
        services = [service_id] + ([extra_service] if extra_service else [])
        for order, sid in enumerate(services):
            ServiceRequestService.objects.create(request=request, service_type_id=sid, sort_order=order, status=status)
        city = client.city if self.rng.random() < 0.8 else self._pick_city()
        lat, lng = city[3]
        address = client.address if city is client.city else self._address(city)
        ServiceLocation.objects.create(
            request=request, address=address, city=city[0], province=city[1],
            latitude=D(str(round(lat + self.rng.uniform(-0.025, 0.025), 6))),
            longitude=D(str(round(lng + self.rng.uniform(-0.025, 0.025), 6))),
        )
        request.services = services
        request.lat, request.lng = float(request.location.latitude), float(request.location.longitude)
        if client.first_job is None or requested_at.date() < client.first_job:
            client.first_job = requested_at.date()
        self.counts['requests'] += 1
        return request

    def _history(self, ticket, entries):
        from services.models import ServiceStatusHistory
        for status, moment, who, note in entries:
            row = ServiceStatusHistory.objects.create(ticket=ticket, status=status, changed_by=who, notes=note)
            ServiceStatusHistory.objects.filter(pk=row.pk).update(timestamp=moment)

    def _backdate(self, model, pk, **fields):
        model.objects.filter(pk=pk).update(**fields)

    def _visit(self, ticket, tech, day, slot, duration_min, admin, crew=(), final_status='Completed', inspection=False):
        """Trip, arrival, work and finish on ``day``; returns (entries, start, end)."""
        from services.models import ArrivalValidationLog
        slot_hour = {'morning': 8, 'midday': 11, 'afternoon': 14}[slot]
        leave = self.jitter(self.at(day, slot_hour), -35, 25)
        travel = self.rng.randint(15, 55)
        arrive = leave + timedelta(minutes=travel)
        start = arrive + timedelta(minutes=self.rng.randint(5, 20))
        end = start + timedelta(minutes=duration_min)
        loc = ticket.request.location
        distance = round(self.rng.uniform(8, 140), 1)
        for action, moment in (('navigate', leave), ('arrival_success', arrive), ('job_started', start), ('job_completed', end)):
            log = ArrivalValidationLog.objects.create(
                ticket=ticket, technician=tech, performed_by=tech, action=action,
                technician_latitude=loc.latitude, technician_longitude=loc.longitude,
                service_latitude=loc.latitude, service_longitude=loc.longitude,
                distance_meters=distance if action == 'arrival_success' else None,
                validation_result='passed' if action == 'arrival_success' else 'not_required',
                validation_enabled=True, radius_meters=200,
            )
            self._backdate(ArrivalValidationLog, log.pk, created_at=moment)
        entries = [
            ('Navigating', leave, tech, None),
            ('Arrived on Site', arrive, tech, None),
            ('In Progress', start, tech, None),
            (final_status, end, tech, 'Site inspection finished.' if inspection else None),
        ]
        return entries, start, end, travel

    def _issue_stock(self, ticket, service_id, tech, moment, size=None):
        from inventory.models import InventoryTransaction
        lines = []
        for req in self.requirements.get(service_id, []):
            qty = int(req.quantity)
            if service_id == 1 and size:
                scale = {1: size, 10: max(2, size // 2), 12: size, 3: size, 11: size + size // 2, 16: 4 * size}
                qty = scale.get(req.item_id, qty)
            elif service_id in (2, 8, 4) and self.rng.random() < 0.3:
                continue  # consumable not needed this visit
            item = self.items.get(req.item_id)
            if not item or qty <= 0:
                continue
            self.issues.append(InventoryTransaction(
                item=item, transaction_type='issue', quantity=qty, technician=tech, service_ticket=ticket,
                reference_number=f'TKT-{ticket.id:04d}', notes=f'Issued for TKT-{ticket.id:04d}', performed_by=tech,
                transaction_date=moment,
            ))
            lines.append((item, qty))
        return lines

    def _sale(self, ticket, client, services, stock_lines, done_at, admin, quotation=None, agreed=None, pay_plan='full'):
        from services.models import SalesPayment, SalesRecord, SalesRecordLine
        sale_day = done_at.astimezone(self.tz).date()
        record = SalesRecord(ticket=ticket, client=client, quotation=quotation, status='confirmed', sale_date=sale_day,
                             created_by=admin, confirmed_by=admin, record_number=f'SAL-{sale_day:%Y}-{self.rng.getrandbits(32):08X}')
        lines, total = [], D('0')
        for order, sid in enumerate(services, start=1):
            fee = money(self.rng.randrange(*SERVICE_FEES[sid], 50)) if not quotation else None
            lines.append(SalesRecordLine(line_type='service', service_type_id=sid, name=self.services[sid].name, quantity=1,
                                         unit='service', unit_price=fee, line_total=fee, sort_order=order,
                                         source_snapshot={'source': 'service_request', 'service_type_id': sid}))
            total += fee or 0
        for order, (item, qty) in enumerate(stock_lines, start=len(lines) + 1):
            price = None if quotation else money(item.unit_price)
            line_total = None if quotation else money(item.unit_price * qty)
            lines.append(SalesRecordLine(line_type='product', inventory_item=item, name=item.name, sku=item.sku, quantity=qty,
                                         unit=item.unit_of_measurement or '', unit_price=price, line_total=line_total,
                                         sort_order=order, source_snapshot={'source': 'inventory_issue'}))
            total += line_total or 0
        record.agreed_total = money(agreed if agreed is not None else total)
        record.source_snapshot = {'snapshot_version': 1, 'agreed_value': {
            'source': 'accepted_quotation' if quotation else 'line_items', 'amount': str(record.agreed_total)}}
        record.save()
        for line in lines:
            line.sales_record = record
        SalesRecordLine.objects.bulk_create(lines)
        confirmed = self.jitter(done_at, 30, 26 * 60)
        self._backdate(SalesRecord, record.pk, created_at=self.jitter(done_at, 5, 25), updated_at=confirmed, confirmed_at=confirmed)
        self.counts['sales_records'] += 1

        paid_before = D('0')
        if quotation:
            deposits = SalesPayment.objects.filter(quotation=quotation)
            deposits.update(sales_record=record)
            paid_before = sum((p.amount for p in deposits), D('0'))
        balance = record.agreed_total - paid_before
        if balance <= 0 or pay_plan == 'unpaid':
            return record
        recent = (self.today - sale_day).days
        if pay_plan == 'partial':
            first = money(balance * D(self.rng.choice(['0.5', '0.4', '0.6'])))
            self._pay(record, None, first, sale_day + timedelta(days=self.rng.randint(0, 3)), admin, 'sale')
            return record
        when = sale_day + timedelta(days=0 if not quotation and self.rng.random() < 0.75 else self.rng.randint(1, min(21, max(1, recent))))
        self._pay(record, None, balance, min(when, self.today), admin, 'sale')
        return record

    def _pay(self, record, quotation, amount, day, admin, kind):
        from services.models import SalesPayment
        big = amount >= 50000
        method = self.rng.choices(['bank_transfer', 'check', 'cash', 'gcash'], weights=[50, 25, 15, 10])[0] if big else \
            self.rng.choices([m for m, _ in METHODS], weights=[w for _, w in METHODS])[0]
        reference = {
            'cash': f'OR-{self.rng.randint(10200, 48999)}',
            'gcash': f'{self.rng.randint(1000, 9999)} {self.rng.randint(100, 999)} {self.rng.randint(100000, 999999)}',
            'maya': f'MY{self.rng.randint(10**9, 10**10 - 1)}',
            'bank_transfer': f'BDO-{self.rng.randint(100000, 999999)}' if self.rng.random() < 0.6 else f'LBP-{self.rng.randint(100000, 999999)}',
            'check': f'CHK {self.rng.randint(1000000, 9999999)}',
        }[method]
        payment = SalesPayment.objects.create(kind=kind, sales_record=record, quotation=quotation, amount=money(amount),
                                              paid_on=day, method=method, reference=reference, recorded_by=admin)
        self._backdate(SalesPayment, payment.pk, recorded_at=self.jitter(self.at(day, 9), 0, 8 * 60))
        self.counts['payments'] += 1
        return payment

    def _rate(self, ticket, end, rated_share=0.8):
        if self.rng.random() > rated_share:
            return None, None
        rating = self.rng.choices([5, 4, 3, 2], weights=[58, 31, 8, 3])[0]
        return rating, self.rng.choice(FEEDBACK[rating])

    def _checklist(self, ticket, service_ids, tech, end, inspection=False, maintenance=False):
        from services.models import InspectionChecklist
        items, index = [], 0
        for sid in service_ids:
            for step, proc in enumerate(self.services[sid].procedures or []):
                items.append({'index': index, 'service_type_id': sid, 'service_type_name': self.services[sid].name,
                              'source_step_index': step, 'label': proc.get('title', f'Step {step + 1}'),
                              'description': proc.get('description', ''), 'requires_photo': False, 'photo_count': 0,
                              'completed': True})
                index += 1
        checklist = InspectionChecklist.objects.create(
            ticket=ticket, completed_at=end, completed_by=tech, submitted_by=tech, submitted_at=end, is_completed=True,
            site_accessible=True, electrical_available=True, electrical_adequate=self.rng.random() > 0.12,
            safety_equipment_present=True, recommendation='Approved' if inspection else 'Completed',
            roof_condition=self.rng.choice(['Good', 'Good', 'Fair']) if 1 in service_ids else None,
            maintenance_required=maintenance, service_type_label=', '.join(self.services[s].name for s in service_ids),
            procedure_source='dynamic', checklist_items=items,
        )
        self._backdate(InspectionChecklist, checklist.pk, created_at=end - timedelta(hours=self.rng.randint(1, 5)))
        return checklist

    # ── the jobs ─────────────────────────────────────────────────────────────
    def _make_history(self):
        self.bookings = []  # (booking day, plan) for maintenance visits, merged in date order
        for day, service_id in self._request_plan():
            self._book_due_maintenance(day)
            extra = None
            if service_id not in INSTALLS and self.rng.random() < 0.09:
                options = [b for a, b in PAIRS if a == service_id] + [a for a, b in PAIRS if b == service_id]
                extra = self.rng.choice(options) if options else None
            client = self._pick_client(day)
            requested_at = self.jitter(self.at(day, 7), 0, 13 * 60)
            outcome = self.rng.random()
            if outcome < 0.055:
                self._cancelled_early(client, service_id, requested_at)
            elif service_id in INSTALLS:
                self._install_job(client, service_id, requested_at)
            else:
                self._service_job(client, service_id, requested_at, extra)
        self._book_due_maintenance(self.today)
        self._fix_join_dates()

    def _cancelled_early(self, client, service_id, requested_at):
        from services.models import ServiceRequest
        request = self._new_request(client, service_id, requested_at, status='Cancelled')
        ServiceRequest.objects.filter(pk=request.pk).update(
            updated_at=self.jitter(requested_at, 60, 2 * 24 * 60), scheduling_notes=self.rng.choice(CANCEL_REASONS))
        request.service_items.update(status='Cancelled')
        self.counts['cancelled'] += 1

    def _approve(self, requested_at):
        approved_day = self.workday(requested_at.date() + timedelta(days=self.rng.choice([0, 0, 1, 1, 2])))
        approved_at = self.jitter(self.at(approved_day, 8), 30, 8 * 60)
        if approved_at <= requested_at:
            approved_at = requested_at + timedelta(minutes=self.rng.randint(20, 180))
        return approved_at

    def _service_job(self, client, service_id, requested_at, extra=None, maintenance_plan=None, scheduled_day=None):
        from services.models import ServiceRequest, ServiceTicket, TicketCrewAssignment
        services = [service_id] + ([extra] if extra else [])
        request = self._new_request(client, service_id, requested_at, extra_service=extra, maintenance_plan=maintenance_plan)
        admin = self.rng.choice(self.office)
        approved_at = self._approve(requested_at)
        day = scheduled_day or self.workday(max(request.preferred_date, approved_at.astimezone(self.tz).date() + timedelta(days=1)))
        if self.rng.random() < 0.12:
            day = self.add_workdays(day, self.rng.randint(1, 3))  # moved by the office
        if self.settled and day >= self.today:  # finished before today for a clean board
            day = self.workday(self.today - timedelta(days=1), False)
        if self.settled and approved_at.astimezone(self.tz).date() >= day:
            approved_at = max(requested_at + timedelta(minutes=25),
                              self.jitter(self.at(self.workday(day - timedelta(days=1), False), 8), 30, 6 * 60))
        slot = request.preferred_time_slot
        tech = self._pick_tech(service_id, day)
        duration = int(sum(self.services[s].estimated_duration for s in services) * self.rng.uniform(0.75, 1.35))
        ticket = ServiceTicket.objects.create(
            request=request, ticket_type='installation', technician=tech, assigned_admin=admin, scheduled_date=day,
            scheduled_time_slot=slot, status='Not Started', priority=request.priority, assigned_at=approved_at,
            auto_assigned=self.rng.random() < 0.35,
        )
        crew = []
        if len(services) > 1 and self.rng.random() < 0.5:
            mate = self._pick_tech(services[1], day, exclude=[tech])
            TicketCrewAssignment.objects.create(ticket=ticket, technician=mate)
            crew.append(mate)
        entries = [('Not Started', approved_at, admin, f'Assigned to {tech.get_full_name()}.')]

        if day >= self.today:  # booked recently for a date still ahead: stays on the board
            self._history(ticket, entries)
            self._backdate(ServiceTicket, ticket.pk, created_at=approved_at, updated_at=approved_at)
            ServiceRequest.objects.filter(pk=request.pk).update(status='Approved', auto_ticket_created=True, updated_at=approved_at)
            request.service_items.update(status='Approved')
            self.counts['open_scheduled'] += 1
            return ticket

        cancelled_late = self.rng.random() < 0.03
        if cancelled_late:
            moment = self.jitter(self.at(self.workday(day, False), 8), 0, 300)
            entries.append(('Cancelled', moment, admin, self.rng.choice(CANCEL_REASONS)))
            ticket.status = 'Cancelled'
            ticket.save(update_fields=['status'])
            self._history(ticket, entries)
            ServiceRequest.objects.filter(pk=request.pk).update(status='Cancelled', updated_at=moment)
            request.service_items.update(status='Cancelled')
            self._backdate(ServiceTicket, ticket.pk, created_at=approved_at, updated_at=moment)
            self.counts['cancelled'] += 1
            return None

        visit_day = day
        if self.rng.random() < 0.08 and self.add_workdays(day, 2) < self.today:  # held over: parts or weather
            visit_day = self.add_workdays(day, self.rng.randint(1, 2))
            entries.append(('On Hold', self.jitter(self.at(day, 15), 0, 120), tech,
                            self.rng.choice(['Waiting for replacement parts.', 'Heavy rain; work moved to the next day.',
                                             'Client not home; rescheduled with the client.'])))
        visit, start, end, travel = self._visit(ticket, tech, visit_day, slot, duration, admin, crew)
        entries += visit
        stock = []
        for sid in services:
            stock += self._issue_stock(ticket, sid, tech, end)
        rating, feedback = self._rate(ticket, end)
        warranty_days = {3: 90, 9: 30, 6: 30}.get(service_id)
        panels = self.rng.choice([8, 10, 12, 16])
        ticket.status = 'Completed'
        ticket.start_time, ticket.end_time, ticket.completed_date = start, end, end
        ticket.client_rating, ticket.client_feedback = rating, feedback
        ticket.completion_notes = COMPLETION_NOTES[service_id].format(panels=panels)
        ticket.route_distance = round(travel * self.rng.uniform(420, 650), 1)
        ticket.route_duration = travel * 60.0
        if warranty_days:
            ticket.warranty_status = 'active' if end.date() + timedelta(days=warranty_days) >= self.today else 'expired'
            ticket.warranty_period_days = warranty_days
            ticket.warranty_start_date = end.astimezone(self.tz).date()
            ticket.warranty_end_date = ticket.warranty_start_date + timedelta(days=warranty_days)
            ticket.warranty_notes = 'Workmanship warranty on parts replaced.' if service_id == 3 else 'Workmanship warranty.'
        ticket.save()
        self._checklist(ticket, services, tech, end, maintenance=service_id in (2, 8, 4))
        self._history(ticket, entries)
        self._backdate(ServiceTicket, ticket.pk, created_at=approved_at, updated_at=end + timedelta(minutes=self.rng.randint(5, 600)))
        ServiceRequest.objects.filter(pk=request.pk).update(status='Completed', auto_ticket_created=True, updated_at=end)
        request.service_items.update(status='Completed')
        recent = (self.today - end.astimezone(self.tz).date()).days
        plan = 'full'
        if self.settled:
            pass  # every balance settled
        elif recent <= 40 and self.rng.random() < 0.35:
            plan = self.rng.choice(['unpaid', 'partial'])
        elif client.is_business and self.rng.random() < 0.08:
            plan = 'partial'
        self._sale(ticket, client, services, stock, end, admin, pay_plan=plan)
        self._maybe_case(ticket, client, service_id, end, rating)
        self.counts['completed'] += 1
        return ticket

    def _install_job(self, client, service_id, requested_at):
        """Inspection visit -> quotation -> client answer -> deposit -> installation."""
        from services.models import (InstalledEquipment, QuotationRecord, ServiceRequest, ServiceTicket,
                                     TicketCrewAssignment)
        if self.settled and requested_at > timezone.now() - timedelta(days=45):
            requested_at -= timedelta(days=30)  # an installation takes weeks; start it early enough to finish
        request = self._new_request(client, service_id, requested_at)
        admin = self.rng.choice(self.office)
        approved_at = self._approve(requested_at)
        inspect_day = self.workday(max(request.preferred_date, approved_at.astimezone(self.tz).date() + timedelta(days=1)))
        tech = self._pick_tech(service_id, inspect_day)
        ticket = ServiceTicket.objects.create(
            request=request, ticket_type='inspection', technician=tech, assigned_admin=admin, scheduled_date=inspect_day,
            scheduled_time_slot=request.preferred_time_slot, status='For Inspection', priority=request.priority,
            assigned_at=approved_at,
        )
        entries = [('For Inspection', approved_at, admin, f'Site inspection assigned to {tech.get_full_name()}.')]
        if self.settled and inspect_day >= self.today:
            inspect_day = self.workday(self.today - timedelta(days=1), False)
            ticket.scheduled_date = inspect_day
            ticket.save(update_fields=['scheduled_date'])
        if inspect_day >= self.today:  # inspection still ahead
            self._history(ticket, entries)
            self._backdate(ServiceTicket, ticket.pk, created_at=approved_at, updated_at=approved_at)
            ServiceRequest.objects.filter(pk=request.pk).update(status='Approved', auto_ticket_created=True, updated_at=approved_at)
            request.service_items.update(status='Approved')
            self.counts['open_inspections'] += 1
            return
        visit, _, inspected_at, _ = self._visit(ticket, tech, inspect_day, request.preferred_time_slot,
                                                self.rng.randint(50, 110), admin, final_status='Inspection Completed', inspection=True)
        entries += visit
        self.counts['inspections'] += 1

        # Quotation, priced from the service's equipment list.
        size = self.rng.choice([6, 8, 8, 10, 12, 12, 16, 20]) if service_id == 1 else None
        units = self.rng.choices([1, 2, 3], weights=[62, 28, 10])[0] if service_id == 7 else 1
        bom, total = [], D('0')
        for n, req in enumerate(self.requirements.get(service_id, []), start=1):
            item = self.items[req.item_id]
            qty = int(req.quantity)
            if service_id == 1:
                qty = {1: size, 10: max(2, size // 2), 12: size, 3: size, 11: size + size // 2, 16: 4 * size}.get(item.id, qty)
            elif service_id == 7:
                qty *= units
            amount = money(item.unit_price * qty)
            total += amount
            bom.append({'id': f'quote-bom-{n}', 'itemNo': str(n), 'description': item.name, 'unit': item.unit_of_measurement or 'pc',
                        'qty': str(qty), 'unitPrice': f'{money(item.unit_price):,.2f}', 'amount': f'{amount:,.2f}'})
        labour = money(self.rng.randrange(*SERVICE_FEES[service_id], 500) * (units if service_id == 7 else 1))
        bom.append({'id': f'quote-bom-{len(bom) + 1}', 'itemNo': str(len(bom) + 1), 'description': 'Installation labor and testing',
                    'unit': 'lot', 'qty': '1', 'unitPrice': f'{labour:,.2f}', 'amount': f'{labour:,.2f}'})
        total = money(total + labour)
        service = self.services[service_id]
        deposit = money(total * service.deposit_value / 100) if service.deposit_policy == 'percentage' else D('0')
        sent_at = self.jitter(self.at(self.add_workdays(inspected_at.astimezone(self.tz).date(), self.rng.randint(0, 2)), 9), 0, 7 * 60)
        if sent_at < inspected_at:
            sent_at = inspected_at + timedelta(hours=2)
        quotation = QuotationRecord.objects.create(
            ticket=ticket, client=client, quotation_number=f'QUO-{ticket.id:04d}', total_amount=php(total),
            downpayment_amount=php(deposit) if deposit else None, balance_amount=php(total - deposit),
            deposit_policy=service.deposit_policy, deposit_value=service.deposit_value, required_deposit_amount=deposit,
            payment_terms='Terms of Payment: 30% down payment upon acceptance\n70% upon completion and turnover' if deposit
            else 'Terms of Payment: Full payment upon completion', warranty_terms='1 year workmanship; equipment per manufacturer warranty',
            validity_days=30, status='Sent', bill_of_materials=bom,
        )
        self._checklist(ticket, [service_id], tech, inspected_at, inspection=True)
        answered_at = self.jitter(sent_at, 3 * 60, self.rng.choice([1, 2, 4, 7]) * 24 * 60)
        if self.settled and answered_at >= timezone.now() - timedelta(hours=2):
            answered_at = sent_at + (timezone.now() - sent_at) / 4
        if answered_at >= timezone.now() - timedelta(hours=2):  # the client has not answered yet
            ticket.status = 'Inspection Completed'
            ticket.save(update_fields=['status'])
            self._history(ticket, entries)
            self._backdate(QuotationRecord, quotation.pk, created_at=sent_at - timedelta(minutes=45), updated_at=sent_at)
            self._backdate(ServiceTicket, ticket.pk, created_at=approved_at, updated_at=inspected_at)
            ServiceRequest.objects.filter(pk=request.pk).update(status='Approved', auto_ticket_created=True, updated_at=inspected_at)
            request.service_items.update(status='Approved')
            self.counts['quotations'] += 1
            self.counts['open_inspections'] += 1
            return
        accepted = self.rng.random() < 0.84
        quotation.status = 'Accepted' if accepted else 'Rejected'
        quotation.client_responded_at = answered_at
        if not accepted:
            quotation.client_response_note = self.rng.choice(REJECT_NOTES)
        quotation.save()
        self._backdate(QuotationRecord, quotation.pk, created_at=sent_at - timedelta(minutes=self.rng.randint(20, 240)), updated_at=answered_at)
        self.counts['quotations'] += 1

        if not accepted:
            entries.append(('Cancelled', answered_at + timedelta(hours=self.rng.randint(1, 30)), admin, 'Client declined the quotation.'))
            ticket.status = 'Cancelled'
            ticket.save(update_fields=['status'])
            self._history(ticket, entries)
            self._backdate(ServiceTicket, ticket.pk, created_at=approved_at, updated_at=entries[-1][1])
            ServiceRequest.objects.filter(pk=request.pk).update(status='Cancelled', updated_at=entries[-1][1])
            request.service_items.update(status='Cancelled')
            self.counts['cancelled'] += 1
            return

        ready_at = answered_at + timedelta(hours=self.rng.randint(2, 30))
        if deposit:
            paid_day = self.workday(answered_at.astimezone(self.tz).date() + timedelta(days=self.rng.randint(0, 5)))
            self._pay(None, quotation, deposit, min(paid_day, self.today), admin, 'deposit')
            ready_at = self.jitter(self.at(paid_day, 10), 0, 6 * 60)
        entries.append(('Ready for Service', ready_at, admin, 'Quotation accepted; service approved.'))
        install_day = self.add_workdays(ready_at.astimezone(self.tz).date(), self.rng.randint(2, 9))
        if ready_at >= timezone.now() - timedelta(hours=1):
            ready_at = timezone.now() - timedelta(hours=self.rng.randint(2, 20))
            entries[-1] = ('Ready for Service', ready_at, admin, 'Quotation accepted; service approved.')
        if self.settled and install_day >= self.today:
            latest = self.workday(self.today - timedelta(days=1), False)
            if latest > ready_at.astimezone(self.tz).date():
                install_day = latest
        lead = self._pick_tech(service_id, install_day)
        if install_day >= self.today:  # installation booked but not done yet
            assigned = min(self.jitter(ready_at, 30, 5 * 60), timezone.now() - timedelta(minutes=30))
            entries.append(('Not Started', assigned, admin, f'Installation assigned to {lead.get_full_name()}.'))
            ticket.ticket_type, ticket.technician, ticket.status = 'installation', lead, 'Not Started'
            ticket.scheduled_date, ticket.scheduled_time_slot, ticket.assigned_at = install_day, 'morning', assigned
            ticket.save()
            self._history(ticket, entries)
            self._backdate(ServiceTicket, ticket.pk, created_at=approved_at, updated_at=assigned)
            ServiceRequest.objects.filter(pk=request.pk).update(status='Approved', auto_ticket_created=True, updated_at=assigned)
            request.service_items.update(status='Approved')
            self.counts['open_scheduled'] += 1
            return
        mates = []
        crew_size = 2 if service_id == 1 else (1 if units > 1 else 0)
        for _ in range(crew_size):
            mate = self._pick_tech(service_id, install_day, exclude=[lead, *mates])
            TicketCrewAssignment.objects.create(ticket=ticket, technician=mate)
            mates.append(mate)
        entries.append(('Not Started', self.jitter(ready_at, 30, 5 * 60), admin, f'Installation assigned to {lead.get_full_name()}.'))
        duration = int(service.estimated_duration * (size / 8 if size else units) * self.rng.uniform(0.8, 1.2))
        duration = min(duration, 9 * 60)
        visit, start, end, travel = self._visit(ticket, lead, install_day, 'morning', duration, admin, mates)
        entries += visit
        stock = self._issue_stock(ticket, service_id, lead, end, size=size)
        if service_id == 7 and units > 1:
            stock = [(item, qty * units) for item, qty in stock]
            for tx in self.issues[-len(stock):]:
                tx.quantity *= units
        rating, feedback = self._rate(ticket, end, rated_share=0.88)
        done_day = end.astimezone(self.tz).date()
        ticket.ticket_type = 'installation'
        ticket.technician = lead
        ticket.scheduled_date = install_day
        ticket.scheduled_time_slot = 'morning'
        ticket.status = 'Completed'
        ticket.start_time, ticket.end_time, ticket.completed_date = start, end, end
        ticket.client_rating, ticket.client_feedback = rating, feedback
        ticket.completion_notes = COMPLETION_NOTES[service_id].format(panels=size or 0)
        ticket.route_distance = round(travel * self.rng.uniform(420, 650), 1)
        ticket.route_duration = travel * 60.0
        ticket.assigned_at = entries[-5][1]
        ticket.warranty_period_days = 365
        ticket.warranty_start_date = done_day
        ticket.warranty_end_date = done_day + timedelta(days=365)
        ticket.warranty_status = 'active' if ticket.warranty_end_date >= self.today else 'expired'
        ticket.warranty_notes = '1 year workmanship warranty. Equipment covered by manufacturer warranty.'
        ticket.project_details = {'system_size_kw': round(size * 0.55, 2)} if size else {'units': units}
        ticket.save()
        self._history(ticket, entries)
        self._backdate(ServiceTicket, ticket.pk, created_at=approved_at, updated_at=end + timedelta(minutes=self.rng.randint(10, 400)))
        ServiceRequest.objects.filter(pk=request.pk).update(status='Completed', auto_ticket_created=True, updated_at=end)
        request.service_items.update(status='Completed')

        for item, qty in stock:
            if item.id in (1, 2, 8):
                label = {1: 'Solar panel', 2: 'Hybrid inverter', 8: 'Split type air conditioner'}[item.id]
                count = 1 if item.id == 1 else qty
                for n in range(count):
                    equipment = InstalledEquipment.objects.create(
                        ticket=ticket, client=client, brand_model=f'{item.brand or ""} {item.model or item.name}'.strip(),
                        equipment_type=label, capacity=item.capacity or ('550W x %d' % qty if item.id == 1 else ''),
                        serial_number=f'{item.sku.split("-")[0]}{done_day:%y%m}{self.rng.randint(10000, 99999)}',
                        location=self.rng.choice(['Roof deck', 'Garage wall', 'Utility room']) if item.id != 8 else self.rng.choice(['Master bedroom', 'Living room', 'Office', 'Bedroom 2']),
                        warranty_start=done_day, warranty_end=done_day + timedelta(days=3650 if item.id == 1 else 1825 if item.id == 2 else 1095),
                    )
                    self._backdate(InstalledEquipment, equipment.pk, created_at=end, updated_at=end)
        recent = (self.today - done_day).days
        plan = 'partial' if not self.settled and recent <= 30 and self.rng.random() < 0.4 else 'full'
        self._sale(ticket, client, [service_id], stock, end, admin, quotation=quotation, agreed=total, pay_plan=plan)
        self._start_plan(ticket, client, service_id, done_day)
        self._maybe_case(ticket, client, service_id, end, rating, install=True)
        self.counts['completed'] += 1

    def _start_plan(self, ticket, client, service_id, done_day):
        """After an install, a maintenance plan; the client books the next visit around its due date."""
        from services.models import MaintenanceSchedule
        maintenance_service = 2 if service_id == 1 else 8
        interval = 180 if service_id == 1 else self.rng.choice([90, 120, 180])
        schedule = MaintenanceSchedule.objects.create(
            service_ticket=ticket, client=client, service_type_id=maintenance_service,
            maintenance_profile=self.rng.choice(['standard_area', 'standard_area', 'commercial_area', 'dust_free_area']),
            interval_days=interval, follow_up_window_days=14, last_service_date=done_day,
            next_due_date=done_day + timedelta(days=interval), notify_on_date=done_day + timedelta(days=interval - 7),
            status='scheduled',
            maintenance_notes='Clean panels and check connectors.' if maintenance_service == 2 else 'Clean filters, coils and drain line.',
        )
        self._backdate(MaintenanceSchedule, schedule.pk, created_at=ticket.completed_date, updated_at=ticket.completed_date)
        plan = {'schedule': schedule, 'client': client, 'service_id': maintenance_service, 'interval': interval, 'last': done_day}
        self.plans[ticket.id] = plan
        self._queue_booking(plan)

    def _queue_booking(self, plan):
        if self.rng.random() < 0.4:
            return  # this client lets the plan lapse
        due = plan['last'] + timedelta(days=plan['interval'])
        self.bookings.append((self.workday(due - timedelta(days=self.rng.randint(2, 12))), due, plan))

    def _book_due_maintenance(self, up_to):
        while True:
            ready = sorted((b for b in self.bookings if b[0] <= up_to), key=lambda b: b[0])
            if not ready:
                return
            booked, due, plan = ready[0]
            self.bookings.remove(ready[0])
            if booked >= self.today - timedelta(days=4):
                continue
            requested_at = self.jitter(self.at(booked, 8), 0, 10 * 60)
            visit_day = self.workday(due + timedelta(days=self.rng.randint(-3, 10)))
            if visit_day <= booked:
                visit_day = self.add_workdays(booked, 2)
            ticket = self._service_job(plan['client'], plan['service_id'], requested_at,
                                       maintenance_plan=plan['schedule'], scheduled_day=visit_day)
            if ticket and ticket.status == 'Completed':
                plan['last'] = ticket.completed_date.astimezone(self.tz).date()
                self.counts['maintenance_visits'] += 1
                self._queue_booking(plan)

    def _maybe_case(self, ticket, client, service_id, end, rating, install=False):
        from services.models import AfterSalesCase
        roll = self.rng.random()
        if rating is not None and rating <= 3 and roll < 0.7:
            case_type, summary = 'complaint', f'Client not fully satisfied with TKT-{ticket.id:04d}'
            details = ticket.client_feedback or 'Client called about the service quality.'
        elif install and roll < 0.35:
            case_type, summary = 'follow_up', f'Post-installation check for TKT-{ticket.id:04d}'
            details = 'Call the client a week after installation to confirm the system is working well.'
        elif service_id == 3 and roll < 0.15:
            case_type, summary = 'warranty', f'Inverter fault came back after repair (TKT-{ticket.id:04d})'
            details = 'Client reports the same error code. Check under the repair warranty.'
        else:
            return
        opened = end + timedelta(days=self.rng.randint(1, 9), hours=self.rng.randint(0, 8))
        age = (timezone.now() - opened).days
        if age < 0:
            return
        status = 'open' if age < 7 else self.rng.choices(['resolved', 'closed', 'in_progress'], weights=[55, 38, 7 if age < 40 else 0])[0]
        if self.settled and status in ('open', 'in_progress'):
            if opened > timezone.now() - timedelta(hours=6):
                return  # nothing raised yet
            status = 'resolved'
        resolved_at = opened + timedelta(days=self.rng.randint(1, 6)) if status in ('resolved', 'closed') else None
        if resolved_at and resolved_at > timezone.now() - timedelta(hours=1):
            resolved_at = opened + (timezone.now() - opened) / 2
        case = AfterSalesCase.objects.create(
            service_ticket=ticket, client=client, assigned_to=self.rng.choice(self.office), created_by=self.rng.choice(self.office),
            case_type=case_type, status=status, priority='high' if case_type != 'follow_up' else 'normal',
            creation_source='completion_flow' if case_type == 'follow_up' else 'manual', summary=summary, details=details,
            resolution_notes={'complaint': 'Called the client and apologized; scheduled a free recheck.',
                              'follow_up': 'Client confirmed the system works well.',
                              'warranty': 'Replaced the faulty part under warranty.'}[case_type] if resolved_at else '',
            requires_revisit=case_type != 'follow_up', customer_satisfaction=self.rng.choice([4, 5]) if resolved_at else None,
            due_date=(opened + timedelta(days=5)).date(), resolved_at=resolved_at,
        )
        self._backdate(AfterSalesCase, case.pk, created_at=opened, updated_at=resolved_at or opened)
        self.counts['after_sales_cases'] += 1

    # ── open work: what the office sees today ───────────────────────────────
    def _make_open_work(self):
        from services.models import QuotationRecord, ServiceRequest, ServiceTicket
        now = timezone.now()
        # New requests waiting for approval.
        for _ in range(6):
            sid = self._pick_service(self.today)
            day = self.today - timedelta(days=self.rng.randint(0, 3))
            moment = min(self.jitter(self.at(self.workday(day, False), 7), 0, 12 * 60), now - timedelta(minutes=40))
            self._new_request(self._pick_client(day), sid, moment)
            self.counts['open_pending'] += 1
        # Approved and scheduled in the next two weeks.
        for _ in range(12):
            sid = self.rng.choice([2, 3, 4, 5, 6, 8, 8, 8, 9])
            requested = self.workday(self.today - timedelta(days=self.rng.randint(1, 6)), False)
            moment = self.jitter(self.at(requested, 8), 0, 9 * 60)
            request = self._new_request(self._pick_client(requested), sid, moment, status='Approved')
            day = self.add_workdays(self.today, self.rng.randint(1, 10))
            admin = self.rng.choice(self.office)
            tech = self._pick_tech(sid, day)
            approved = min(self._approve(moment), now - timedelta(minutes=20))
            ticket = ServiceTicket.objects.create(request=request, technician=tech, assigned_admin=admin, scheduled_date=day,
                                                  scheduled_time_slot=request.preferred_time_slot, status='Not Started',
                                                  priority=request.priority, assigned_at=approved)
            self._history(ticket, [('Not Started', approved, admin, f'Assigned to {tech.get_full_name()}.')])
            self._backdate(ServiceTicket, ticket.pk, created_at=approved, updated_at=approved)
            ServiceRequest.objects.filter(pk=request.pk).update(auto_ticket_created=True, updated_at=approved)
            request.service_items.update(status='Approved')
            self.counts['open_scheduled'] += 1
        # Installations waiting on the inspection or on the client's answer to the quotation.
        for n in range(5):
            sid = self.rng.choice([1, 1, 7])
            requested = self.workday(self.today - timedelta(days=self.rng.randint(3, 9)), False)
            moment = self.jitter(self.at(requested, 8), 0, 9 * 60)
            request = self._new_request(self._pick_client(requested), sid, moment, status='Approved')
            admin = self.rng.choice(self.office)
            approved = self._approve(moment)
            if n < 2:
                day = self.add_workdays(self.today, self.rng.randint(1, 5))
                tech = self._pick_tech(sid, day)
                ticket = ServiceTicket.objects.create(request=request, ticket_type='inspection', technician=tech, assigned_admin=admin,
                                                      scheduled_date=day, scheduled_time_slot=request.preferred_time_slot,
                                                      status='For Inspection', priority=request.priority, assigned_at=approved)
                self._history(ticket, [('For Inspection', approved, admin, f'Site inspection assigned to {tech.get_full_name()}.')])
                self._backdate(ServiceTicket, ticket.pk, created_at=approved, updated_at=approved)
            else:
                day = self.workday(approved.astimezone(self.tz).date() + timedelta(days=1))
                if day >= self.today:
                    day = self.workday(self.today - timedelta(days=2), False)
                tech = self._pick_tech(sid, day)
                ticket = ServiceTicket.objects.create(request=request, ticket_type='inspection', technician=tech, assigned_admin=admin,
                                                      scheduled_date=day, scheduled_time_slot=request.preferred_time_slot,
                                                      status='For Inspection', priority=request.priority, assigned_at=approved)
                visit, _, inspected, _ = self._visit(ticket, tech, day, request.preferred_time_slot, 70, admin,
                                                     final_status='Inspection Completed', inspection=True)
                self._history(ticket, [('For Inspection', approved, admin, None)] + visit)
                self._checklist(ticket, [sid], tech, inspected, inspection=True)
                ticket.status = 'Inspection Completed'
                ticket.save(update_fields=['status'])
                self._backdate(ServiceTicket, ticket.pk, created_at=approved, updated_at=inspected)
                if n < 4:
                    size = self.rng.choice([8, 10, 12])
                    total = money(sum(self.items[r.item_id].unit_price * ({1: size, 10: size // 2, 12: size, 3: size, 11: size + size // 2, 16: 4 * size}.get(r.item_id, int(r.quantity)) if sid == 1 else int(r.quantity))
                                      for r in self.requirements[sid]) + D(self.rng.randrange(*SERVICE_FEES[sid], 500)))
                    service = self.services[sid]
                    deposit = money(total * service.deposit_value / 100) if service.deposit_policy == 'percentage' else D('0')
                    q = QuotationRecord.objects.create(
                        ticket=ticket, client=request.client, quotation_number=f'QUO-{ticket.id:04d}', total_amount=php(total),
                        downpayment_amount=php(deposit) if deposit else None, balance_amount=php(total - deposit),
                        deposit_policy=service.deposit_policy, deposit_value=service.deposit_value, required_deposit_amount=deposit,
                        payment_terms='Terms of Payment: 30% down payment upon acceptance\n70% upon completion and turnover' if deposit
                        else 'Terms of Payment: Full payment upon completion', validity_days=30, status='Sent',
                    )
                    self._backdate(QuotationRecord, q.pk, created_at=inspected + timedelta(hours=20), updated_at=inspected + timedelta(hours=20))
                    self.counts['quotations'] += 1
            ServiceRequest.objects.filter(pk=request.pk).update(auto_ticket_created=True, updated_at=approved)
            request.service_items.update(status='Approved')
            self.counts['open_inspections'] += 1
        self._fix_join_dates()

    # ── stock ────────────────────────────────────────────────────────────────
    def _finish_inventory(self):
        """Stock issued for jobs plus the monthly restocks that covered them. On-hand counts are not touched."""
        from inventory.models import InventoryTransaction
        used = defaultdict(int)
        for tx in self.issues:
            used[(tx.item_id, tx.transaction_date.astimezone(self.tz).date().replace(day=1))] += tx.quantity
        buyer = self.office[0]
        restocks = []
        for (item_id, month), qty in sorted(used.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            delivered = self.workday(month - timedelta(days=self.rng.randint(1, 6)))
            pack = 10 if qty >= 20 else 5 if qty >= 6 else 2
            order = ((qty + pack - 1) // pack) * pack
            restocks.append(InventoryTransaction(
                item_id=item_id, transaction_type='purchase', quantity=order, reference_number=f'PO-{delivered:%y%m}-{item_id:03d}',
                notes=f'Restock for {month:%B %Y}', performed_by=buyer,
                transaction_date=self.jitter(self.at(delivered, 9), 0, 6 * 60),
            ))
        rows = restocks + self.issues
        real_dates = [row.transaction_date for row in rows]  # auto_now_add overwrites them on insert
        created = InventoryTransaction.objects.bulk_create(rows)
        for row, moment in zip(created, real_dates):
            row.transaction_date = moment
        InventoryTransaction.objects.bulk_update(created, ['transaction_date'], batch_size=500)
        self.counts['stock_issues'] = len(self.issues)
        self.counts['stock_restocks'] = len(restocks)

    def _finish_maintenance_plans(self):
        from services.models import MaintenanceSchedule
        for plan in self.plans.values():
            next_due = plan['last'] + timedelta(days=plan['interval'])
            gap = (next_due - self.today).days
            status = 'due' if gap <= 0 else 'due_soon' if gap <= 14 else 'scheduled'
            notes = {}
            if gap < -60:  # the client never booked: the office closed the plan
                status = 'dismissed'
                notes = {'maintenance_notes': 'Client did not book the maintenance visit after follow-up calls; plan closed.'}
            MaintenanceSchedule.objects.filter(pk=plan['schedule'].pk).update(
                status=status, **notes, last_service_date=plan['last'], next_due_date=next_due,
                notify_on_date=next_due - timedelta(days=7), updated_at=self.at(plan['last'], 17))

    def _report(self):
        self.stdout.write(self.style.SUCCESS('Operations history added:'))
        for key in sorted(self.counts):
            self.stdout.write(f'  {key}: {self.counts[key]}')
        self.stdout.write(f'Generated accounts sign in with password {PASSWORD}')
