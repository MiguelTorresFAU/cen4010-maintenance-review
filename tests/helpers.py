"""Fictional test fixtures. Passwords are generated per run; nothing here is a real or shipped credential."""
import json
import secrets
from datetime import datetime, timezone
from types import SimpleNamespace

from service import MaintenanceService

SOURCE = 'Water is dripping beneath the kitchen sink. It started this morning.'
GOOD_DRAFT = {'summary': 'Resident reports water dripping under the kitchen sink since this morning.',
              'evidence': ['Water is dripping beneath the kitchen sink.'], 'questions': ['Is the leak active?']}


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


def fake_client(payload):
    """Stand-in for the Gemini SDK returning a fixed JSON payload."""
    return SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: SimpleNamespace(text=json.dumps(payload))))


def build(db=':memory:', real_clock=False):
    """Service with one staff account and two residents, all signed in.

    Service tests use a controllable clock. UI tests pass real_clock=True because app.py uses real time.
    """
    clock = (lambda: datetime.now(timezone.utc)) if real_clock else Clock()
    service = MaintenanceService(db, clock=clock)
    password = secrets.token_urlsafe(16)
    service.create_staff_account('staff_test', 'Fictional Coordinator', password)
    service.register_resident('resident_a', 'Fictional Resident A', password)
    service.register_resident('resident_b', 'Fictional Resident B', password)
    return SimpleNamespace(service=service, clock=clock, password=password,
                           staff=service.login('staff_test', password),
                           a=service.login('resident_a', password),
                           b=service.login('resident_b', password))


def recording_client(payload, during=None):
    """Fake SDK that records each prompt and can run `during()` mid-generation to simulate a concurrent change."""
    prompts = []

    def generate_content(**kwargs):
        prompts.append(json.loads(kwargs['contents']))
        if during:
            during()
        return SimpleNamespace(text=json.dumps(payload))
    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)), prompts
