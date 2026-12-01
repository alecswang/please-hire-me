"""A Workday 429 pauses every Workday read: Workday throttles by client address."""
from types import SimpleNamespace

import pytest

from hireme import posting_inspection
from hireme.discovery import record_workday_rate_limit, workday_backoff_until
from hireme.util import Blocked, digest


def workday_job(store, tenant):
    url = f'https://{tenant}.wd1.myworkdayjobs.com/External/job/Boston-MA/Software-Engineer-Intern--Summer-2027-_R100'
    job = {'id': digest(url), 'url': url, 'host': f'{tenant}.wd1.myworkdayjobs.com', 'company': tenant.title(),
           'title': 'Software Engineer Intern (Summer 2027)', 'location': 'Boston, MA', 'description': '',
           'source': 'simplify:internships'}
    store.upsert_job(job)
    return job


def rows(store, jobs):
    return [store.db.execute('SELECT * FROM jobs WHERE id=?', (job['id'],)).fetchone() for job in jobs]


def test_first_429_stops_every_later_workday_read(store, monkeypatch):
    store.update_settings({'allowed_application_ats': ['ashby', 'greenhouse', 'workday']})
    jobs = [workday_job(store, 'alpha'), workday_job(store, 'beta')]
    read = []

    def inspect(s, job):
        read.append(job['host'])
        raise Blocked('workday_rate_limited', 'Workday is rate limiting this connection (HTTP 429); no request is retried')
    monkeypatch.setattr(posting_inspection, 'inspect', inspect)
    posting_inspection.refresh_candidates(store, rows(store, jobs), store.settings(), 10)
    assert read == ['alpha.wd1.myworkdayjobs.com']
    assert workday_backoff_until(store) is not None
    held = store.db.execute('SELECT reason FROM job_holds WHERE job_id=?', (jobs[0]['id'],)).fetchone()
    assert held['reason'] == 'posting_fetch_failed'
    # A later cycle inside the backoff contacts no Workday tenant at all.
    store.db.execute('DELETE FROM job_holds')
    posting_inspection.refresh_candidates(store, rows(store, jobs), store.settings(), 10)
    assert read == ['alpha.wd1.myworkdayjobs.com']




def test_backoff_state_is_shared_with_the_portal_sweep(store):
    import json
    assert workday_backoff_until(store) is None
    record_workday_rate_limit(store, 'posting_details')
    first = workday_backoff_until(store)
    payload = json.loads(store.db.execute("SELECT payload FROM sources WHERE id='portals:workday'").fetchone()[0])
    assert payload['failure_kind'] == 'rate_limited' and payload['next_check'] == first
    record_workday_rate_limit(store, 'posting_details')
    assert workday_backoff_until(store) > first


def test_api_429_is_a_rate_limit_not_a_closed_posting():
    from hireme.workday_browser_posting import verified_posting
    url = 'https://alpha.wd1.myworkdayjobs.com/External/job/Boston-MA/Software-Engineer-Intern--Summer-2027-_R100'
    page = SimpleNamespace(evaluate=lambda script, arg: {'status': 429, 'data': None})
    with pytest.raises(Blocked) as error:
        verified_posting(page, {'url': url, 'title': 'Software Engineer Intern'}, lambda: None)
    assert error.value.reason == 'workday_rate_limited'


def test_no_workday_read_follows_a_portal_sweep_inside_the_quiet_window(store, monkeypatch):
    import time
    from hireme import discovery
    store.update_settings({'allowed_application_ats': ['ashby', 'greenhouse', 'workday']})
    jobs = [workday_job(store, 'alpha')]
    read = []
    monkeypatch.setattr(posting_inspection, 'inspect', lambda s, job: read.append(job['host']) or job)
    _, previous = discovery._workday_portal_due(store, time.time())
    discovery._record_workday_portal(store, {'rate_limited': False, 'requests': 12}, previous, time.time())
    assert discovery.workday_backoff_until(store) is None and discovery.workday_quiet_until(store) is not None
    posting_inspection.refresh_candidates(store, rows(store, jobs), store.settings(), 10)
    assert read == []
    # Once the window passes, the reads resume.
    monkeypatch.setattr(discovery, 'WORKDAY_SWEEP_QUIET', 0)
    assert discovery.workday_quiet_until(store) is None
    posting_inspection.refresh_candidates(store, rows(store, jobs), store.settings(), 10)
    assert read == ['alpha.wd1.myworkdayjobs.com']


def test_a_sweep_without_workday_requests_opens_no_quiet_window(store):
    import time
    from hireme import discovery
    _, previous = discovery._workday_portal_due(store, time.time())
    discovery._record_workday_portal(store, {'rate_limited': False, 'requests': 0}, previous, time.time())
    assert discovery.workday_quiet_until(store) is None


def test_consecutive_workday_reads_are_spaced(store, monkeypatch):
    store.update_settings({'allowed_application_ats': ['ashby', 'greenhouse', 'workday']})
    jobs = [workday_job(store, 'alpha'), workday_job(store, 'beta')]
    waits = []
    monkeypatch.setattr(posting_inspection, '_wait', lambda s, seconds: waits.append(seconds))
    monkeypatch.setattr(posting_inspection, 'inspect', lambda s, job: job)
    posting_inspection.refresh_candidates(store, rows(store, jobs), store.settings(), 10)
    assert len(waits) == 1 and 0 < waits[0] <= posting_inspection.WORKDAY_READ_SPACING


@pytest.mark.parametrize('detail,signal', [
    ("Workday's edge challenged the automated browser (posting record); no request is retried", 'challenge'),
    ('Workday is rate limiting this connection (HTTP 429 on the posting page); no request is retried', 'http_429'),
])
def test_rate_limit_event_records_which_signal_fired(store, monkeypatch, detail, signal):
    import json
    store.update_settings({'allowed_application_ats': ['ashby', 'greenhouse', 'workday']})
    jobs = [workday_job(store, 'alpha')]

    def inspect(s, job): raise Blocked('workday_rate_limited', detail)
    monkeypatch.setattr(posting_inspection, 'inspect', inspect)
    posting_inspection.refresh_candidates(store, rows(store, jobs), store.settings(), 10)
    event = json.loads(store.db.execute("SELECT detail FROM events WHERE kind='workday_rate_limited'").fetchone()[0])
    assert event['signal'] == signal and workday_backoff_until(store) is not None
