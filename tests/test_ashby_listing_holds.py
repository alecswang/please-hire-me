"""Official Ashby board state decides closed or unreadable postings, not a review."""
import json
from urllib.error import URLError

import pytest

from hireme.ats_adapters import AshbyPostingAdapter
from hireme.util import Blocked, digest

POSTING = '3fba1c39-c5cb-47d7-9ad2-1cec4d7e9d0c'


def ashby_job(store, title='Software Engineer Intern - Summer 2027'):
    url = f'https://jobs.ashbyhq.com/acme/{POSTING}/application?embed=true'
    job = {'id': digest(url), 'url': url, 'host': 'jobs.ashbyhq.com', 'company': 'Acme', 'title': title,
           'location': 'San Francisco, CA', 'description': '', 'source': 'simplify:internships'}
    store.upsert_job(job)
    return job


def board(monkeypatch, response):
    def json_read(self, url, data=None, retry=True):
        assert url.startswith('https://api.ashbyhq.com/posting-api/job-board/acme')
        if isinstance(response, Exception):
            raise response
        return response
    monkeypatch.setattr('hireme.net.Network.json', json_read)


def test_listing_state_distinguishes_closed_unreadable_and_listed(store, monkeypatch):
    job = ashby_job(store)
    board(monkeypatch, {'jobs': [{'id': 'another-posting', 'title': 'Other'}]})
    adapter = AshbyPostingAdapter()
    assert adapter.public_posting(job) is None and adapter.listing == 'absent'
    board(monkeypatch, URLError('offline'))
    adapter = AshbyPostingAdapter()
    assert adapter.public_posting(job) is None and adapter.listing == 'unavailable'
    entry = {'id': POSTING, 'title': 'Software Engineer Intern (Summer 2027)', 'descriptionPlain': 'Build things.',
             'jobUrl': f'https://jobs.ashbyhq.com/acme/{POSTING}', 'applyUrl': f'https://jobs.ashbyhq.com/acme/{POSTING}/application'}
    board(monkeypatch, {'jobs': [entry]})
    adapter = AshbyPostingAdapter()
    official = adapter.public_posting(job)
    # The employer's own title replaces the aggregator's wording.
    assert adapter.listing == 'listed' and official['title'] == 'Software Engineer Intern (Summer 2027)'


@pytest.mark.parametrize('listing,reason', [('absent', 'expired_posting'), ('unavailable', 'posting_fetch_failed'),
                                            ('listed', 'posting_changed_review')])
def test_unverified_title_follows_the_official_board(store, monkeypatch, listing, reason):
    from hireme import posting_inspection
    job = ashby_job(store)

    class Adapter(AshbyPostingAdapter):
        def public_posting(self, job, **kwargs):
            self.listing = listing
            return None

    class Page:
        url = f'https://jobs.ashbyhq.com/acme/{POSTING}'
        def goto(self, *args, **kwargs): pass
        def wait_for_function(self, *args, **kwargs): pass

    class Reader:
        def __init__(self, store): self.page = Page(); self.context = self
        def __enter__(self): return self
        def __exit__(self, *exc): return False
        def unroute(self, *args): pass
        def route(self, *args): pass

    monkeypatch.setattr('hireme.ats_adapters.adapter_for', lambda job: Adapter())
    monkeypatch.setattr('hireme.browser.Browser', Reader)
    monkeypatch.setattr('hireme.browser_observation.observe', lambda page: {'headings': ['Job not found'], 'text': ''})
    with pytest.raises(Blocked) as error:
        posting_inspection.inspect(store, job)
    assert error.value.reason == reason


def test_existing_posting_changed_holds_are_rechecked_once(store):
    from hireme import job_holds
    job = ashby_job(store)
    job_holds.hold(store, job, 'posting_changed_review', 'The public employer page did not verify the saved title', 'screening')
    row = store.db.execute('SELECT * FROM job_holds WHERE job_id=?', (job['id'],)).fetchone()
    assert row['dependency'] == job_holds.dependency(store, job, 'review', 'posting_changed_review')
    store.db.execute('UPDATE job_holds SET dependency=? WHERE job_id=?', ('before-the-listing-rules', job['id']))
    assert job_holds.ready(store, job)


def test_transcript_request_with_gpa_alternative_uses_the_transcript():
    from hireme.browser import _document_kind
    label = ('Please upload a copy of your transcript (unofficial is fine). If your school does not provide this, '
             'please upload a document stating your cumulative GPA. *')
    assert _document_kind({'label': label, 'required': True}) == 'transcript'
    assert _document_kind({'label': 'Please upload your transcript and a writing sample', 'required': True}) is None


def test_model_request_ceilings(store):
    store.update_settings({'max_model_requests_per_day': 1500, 'max_model_requests_per_cycle': 300})
    assert store.settings()['max_model_requests_per_day'] == 1500
    for changes in ({'max_model_requests_per_day': 2001}, {'max_model_requests_per_cycle': 401},
                    {'max_model_requests_per_day': 100, 'max_model_requests_per_cycle': 300}):
        with pytest.raises(ValueError):
            store.update_settings(changes)
