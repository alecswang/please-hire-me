import json
from urllib.error import HTTPError

import pytest

from hireme import discovery
from hireme.portals import WORKDAY, collect


class PortalNetwork:
    """Synthetic portal transport: Workday answers with ``workday``; others are empty."""
    def __init__(self, workday):
        self.workday = workday
        self.workday_calls = []

    def json(self, url, data=None, retry=True):
        if '.myworkdayjobs.com/wday/cxs/' in url:
            assert retry is False
            self.workday_calls.append(url)
            return self.workday(url, len(self.workday_calls))
        return {}

    def fetch(self, url, data=None, retry=True):
        return ''


def rate_limited(url, n, retry_after='3600'):
    raise HTTPError(url, 429, 'Too Many Requests', {'Retry-After': retry_after}, None)


def test_workday_sweep_stops_at_first_rate_limit_and_never_retries():
    net = PortalNetwork(rate_limited)
    state = {}
    rows, errors = collect(net, workday_state=state, pause=lambda seconds: None)
    assert len(net.workday_calls) == 1
    assert state == {'checked': True, 'rate_limited': True, 'retry_after': 3600, 'requests': 1}
    assert any('HTTPError 429' in error for error in errors) and rows == []


def test_workday_requests_are_paced_and_stop_on_a_short_page():
    pauses = []
    net = PortalNetwork(lambda url, n: {'jobPostings': []})
    state = {}
    collect(net, workday_state=state, pause=pauses.append)
    # One request per tenant and query: an empty first page ends that query.
    assert len(net.workday_calls) == len(WORKDAY) * 3
    assert pauses == [1.0] * (len(net.workday_calls) - 1)
    net = PortalNetwork(lambda url, n: {'jobPostings': [{'title': 'Software Engineer Intern', 'postedOn': 'Posted Today',
                                                          'externalPath': f'/job/US-CA/Intern_{n}', 'locationsText': 'US, CA'}]})
    collect(net, workday_state={}, pause=lambda seconds: None)
    assert len(net.workday_calls) == len(WORKDAY) * 3  # a one-item page is the last page


def test_disabled_workday_sweep_makes_no_workday_requests():
    net = PortalNetwork(rate_limited)
    state = {}
    collect(net, workday=False, workday_state=state)
    assert net.workday_calls == [] and state['checked'] is False


@pytest.fixture
def portal_store(store, monkeypatch):
    clock = {'now': 1_000_000.0}
    monkeypatch.setattr(discovery.time, 'time', lambda: clock['now'])
    monkeypatch.setattr(discovery.time, 'sleep', lambda seconds: None)
    return store, clock


def workday_source(store):
    row = store.db.execute("SELECT status,payload FROM sources WHERE id='portals:workday'").fetchone()
    return row['status'], json.loads(row['payload'])


def test_rate_limit_backs_off_across_cycles(portal_store):
    store, clock = portal_store
    net = PortalNetwork(lambda url, n: rate_limited(url, n, retry_after=''))
    discovery.sweep_portals(store, net)
    status, payload = workday_source(store)
    assert status == 'error' and payload['failure_count'] == 1
    assert payload['next_check'] == clock['now'] + 6 * 3600
    # The next 2-hour cycle does not contact Workday at all.
    clock['now'] += 2 * 3600
    discovery.sweep_portals(store, net)
    assert len(net.workday_calls) == 1
    # Once due, a second rate limit doubles the wait.
    clock['now'] += 5 * 3600
    discovery.sweep_portals(store, net)
    status, payload = workday_source(store)
    assert len(net.workday_calls) == 2 and payload['failure_count'] == 2
    assert payload['next_check'] == clock['now'] + 12 * 3600


def test_retry_after_and_ceiling_bound_the_backoff(portal_store):
    store, clock = portal_store
    discovery.sweep_portals(store, PortalNetwork(lambda url, n: rate_limited(url, n, retry_after='86400')))
    assert workday_source(store)[1]['next_check'] == clock['now'] + 86400
    discovery.sweep_portals(store, PortalNetwork(lambda url, n: rate_limited(url, n)))  # not due: no request
    clock['now'] += 10 * 86400
    store.db.execute("UPDATE sources SET payload=json_set(payload,'$.failure_count',9) WHERE id='portals:workday'")
    discovery.sweep_portals(store, PortalNetwork(lambda url, n: rate_limited(url, n, retry_after='999999')))
    assert workday_source(store)[1]['next_check'] == clock['now'] + discovery.WORKDAY_PORTAL_MAX_BACKOFF


@pytest.mark.parametrize('scope,interval', [(['ashby', 'greenhouse'], 24 * 3600),
                                            (['ashby', 'greenhouse', 'workday'], 6 * 3600)])
def test_success_interval_depends_on_workday_scope(portal_store, scope, interval):
    store, clock = portal_store
    store.update_settings({'allowed_application_ats': scope})
    net = PortalNetwork(lambda url, n: {'jobPostings': []})
    discovery.sweep_portals(store, net)
    status, payload = workday_source(store)
    assert status == 'ok' and payload['failure_count'] == 0
    assert payload['next_check'] == clock['now'] + interval
    calls = len(net.workday_calls)
    clock['now'] += interval - 1
    discovery.sweep_portals(store, net)
    assert len(net.workday_calls) == calls
