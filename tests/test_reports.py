from pathlib import Path
import json
import pytest
from hireme.reports import queue_report,flush_reports
from hireme.worker import cycle
from hireme.util import Blocked


def finished(store):
    store.db.execute("INSERT INTO runs VALUES('run-one','2026-01-01T00:00:00Z','2026-01-01T00:00:05Z','finished',0,'{}')")
    queue_report(store,'run-one')


def test_each_batch_has_one_durable_report_even_when_disabled(store):
    finished(store);queue_report(store,'run-one')
    assert store.db.execute('SELECT count(*) FROM report_outbox').fetchone()[0]==1
    assert store.db.execute('SELECT state FROM report_outbox').fetchone()[0]=='disabled'


def test_mail_setup_failure_keeps_report_pending_without_application_retry(store):
    store.update_settings({'gmail_reports':True});finished(store)
    def missing(s):raise Blocked('gmail_not_connected')
    assert flush_reports(store,missing)['sent']==0
    assert store.db.execute('SELECT state FROM report_outbox').fetchone()[0]=='pending'
    assert not store.db.execute('SELECT * FROM applications').fetchone()


def test_ambiguous_mail_send_is_not_automatically_repeated(store):
    store.update_settings({'gmail_reports':True});finished(store)
    class Client:
        email='test@candidate.invalid';calls=0
        def __init__(self,s):pass
        def send_report(self,*args):Client.calls+=1;raise TimeoutError()
    flush_reports(store,Client);flush_reports(store,Client)
    assert Client.calls==1 and store.db.execute('SELECT state FROM report_outbox').fetchone()[0]=='uncertain'


def test_paused_cycle_still_records_batch_summary(store):
    store.update_settings({'live_enabled':False,'gmail_reports':True})
    import pytest
    with pytest.raises(Blocked,match='paused'):cycle(store,Path('.'),discover=False)
    row=store.db.execute('SELECT * FROM report_outbox').fetchone()
    assert 'paused' in row['body'] and 'Confirmed submissions: 0' in row['body']
    assert row['subject']=='Applications paused — earlier items need review'
    assert 'This schedule made no application attempts' in row['body']
    assert row['state']=='suppressed'
    def no_client(s):raise AssertionError('Idle paused schedules must not connect to Gmail')
    assert flush_reports(store,no_client)['sent']==0


def test_pause_after_an_attempt_still_queues_the_batch_email(store):
    store.update_settings({'gmail_reports':True})
    store.db.execute("INSERT INTO runs VALUES('paused-after-attempt','2026-01-01T00:00:00Z','2026-01-01T00:00:05Z','paused',0,?)",
                     (json.dumps({'attempts':1,'reason':'paused'}),))
    queue_report(store,'paused-after-attempt')
    assert store.db.execute('SELECT state FROM report_outbox').fetchone()[0]=='pending'


def test_uncertain_outcome_reports_that_automatic_submissions_paused(store):
    store.update_settings({'gmail_reports': True, 'live_enabled': False})
    store.db.execute(
        "INSERT INTO runs VALUES('uncertain-stop','2026-01-01T00:00:00Z','2026-01-01T00:00:05Z','blocked',0,?)",
        (json.dumps({'attempts': 1, 'reason': 'uncertain_outcome_stop: Automatic applications paused'}),),
    )
    queue_report(store, 'uncertain-stop')
    row = store.db.execute('SELECT subject,body,state FROM report_outbox').fetchone()
    assert row['subject'] == 'Applications paused — verify the latest submission'
    assert 'Automatic submissions paused after an unverified outcome.' in row['body']
    assert row['state'] == 'pending'


def test_preparation_report_does_not_imply_live_submission(store):
    store.db.execute("INSERT INTO runs VALUES('draft-run','2026-01-01T00:00:00Z','2026-01-01T00:00:05Z','finished',0,?)",
                     (json.dumps({'mode':'prepare','attempts':1}),))
    queue_report(store,'draft-run')
    row=store.db.execute('SELECT * FROM report_outbox').fetchone()
    assert row['subject']=='Draft preparation update'
    assert 'no applications were submitted' in row['body']
    model=json.loads(store.db.execute('SELECT model FROM report_models').fetchone()[0])
    assert any('no applications were submitted' in notice for notice in model['notices'])


def test_saved_report_dates_use_batch_start_in_applicant_timezone(store):
    from hireme.reports import _combined
    store.update_settings({'timezone':'America/Los_Angeles'})
    for index,started in enumerate(('2026-11-14T06:00:00Z','2026-11-15T06:00:00Z')):
        store.db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?)',
                         (f'delayed-{index}',started,started,'finished',0,'{}'))
        queue_report(store,f'delayed-{index}')
    rows=list(store.db.execute('SELECT * FROM report_outbox ORDER BY id'))
    subject,body=_combined(store,rows)
    assert subject=='Saved batch reports (2026-11-13 to 2026-11-14): 0 confirmed'
    assert 'America/Los_Angeles' in body and 'Delayed delivery: 2 saved batch reports' in body


def test_batch_email_separates_screening_from_browser_attempts(store,job,package,monkeypatch):
    from hireme.util import digest
    jobs = []
    for outcome in ('confirmed', 'blocked', 'screened'):
        url = job['url'] + '-' + outcome
        item = {**job, 'id': digest(url), 'url': url, 'company': outcome}
        store.upsert_job(item)
        jobs.append(item)

    def screen(item,*args):
        if item['company'] == 'screened':
            raise Blocked('location_mismatch', 'Review the location before applying')
        return 1, []

    class Browser:
        def __init__(self,s):self.store=s
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def apply(self,item,live=True):
            if item['company'] == 'blocked':
                raise Blocked('captcha', 'Complete the employer CAPTCHA')
            aid=self.store.prepare(item,{**package,'job_id':item['id'],'url':item['url']})
            self.store.begin_submit(aid);self.store.finish(aid,'confirmed','Synthetic employer receipt')
            return 'confirmed'

    monkeypatch.setattr('hireme.worker.eligible',screen)
    cycle(store,Path('.'),discover=False,browser_factory=Browser,job_ids=[j['id'] for j in jobs])
    body = store.db.execute('SELECT body FROM report_outbox').fetchone()[0]
    for item in jobs[:2]:
        assert body.count(item['url']) == 1
    assert body.count(jobs[2]['url']) == 1
    assert 'Pre-application holds recorded this batch — no browser attempt' in body
    assert 'Applied successfully' in body
    assert 'Blocked — review or apply manually' in body
    assert 'location_mismatch' not in body and 'Complete the employer CAPTCHA' in body
    assert 'choose Applied manually' in body
    assert 'check with the employer before applying again' in body
    assert store.db.execute("SELECT count(*) FROM applications WHERE state='confirmed'").fetchone()[0] == 1


def test_report_does_not_include_other_runs_job_links(store,job):
    store.event('job_screening_blocked',job['id'],{'run_id':'another-run','outcome':'blocked','reason':'location_mismatch'})
    finished(store)
    body = store.db.execute('SELECT body FROM report_outbox').fetchone()[0]
    assert job['url'] not in body


def test_closed_posting_does_not_request_answers_from_an_earlier_run(store, job):
    store.ask(job['id'], job['host'], 'Current clearance', [], 'missing_fact')

    class Browser:
        def __init__(self, store):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def apply(self, job, live=True):
            raise Blocked('expired_posting')

    cycle(store, Path('.'), discover=False, browser_factory=Browser, job_ids=[job['id']])
    body = store.db.execute('SELECT body FROM report_outbox').fetchone()[0]
    assert 'Closed postings — no action needed' in body
    assert 'Human interventions: 0' in body
    assert 'Current clearance' not in body
    assert 'Blocked — review or apply manually' not in body


@pytest.mark.parametrize('state', ['unknown', 'awaiting_verification', 'submitting', 'confirmed', 'not_submitted'])
@pytest.mark.parametrize('error', [Blocked('submission_unknown'), RuntimeError('private browser details')])
def test_post_click_error_keeps_durable_outcome_and_never_invites_reapplication(store,job,package,state,error):
    class Browser:
        calls=0
        def __init__(self,s):self.store=s
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def apply(self,item,live=True):
            Browser.calls+=1
            aid=self.store.prepare(item,package)
            self.store.begin_submit(aid)
            if state!='submitting':self.store.finish(aid,state,'Fixture outcome')
            raise error

    result=cycle(store,Path('.'),discover=False,browser_factory=Browser,job_ids=[job['id']])
    expected='unknown' if state=='submitting' else state
    event=store.db.execute("SELECT detail FROM events WHERE kind='application_finished' ORDER BY seq DESC LIMIT 1").fetchone()
    assert json.loads(event[0])['outcome']==expected
    assert result['outcomes']=={expected:1} and result['confirmed']==int(state=='confirmed')
    body=store.db.execute('SELECT body FROM report_outbox').fetchone()[0]
    assert ('Applied successfully' if state=='confirmed' else
            'Not submitted — review the saved result' if state=='not_submitted' else
            'Other outcomes — review before retrying') in body
    assert 'Blocked — review or apply manually' not in body
    if expected in {'unknown','awaiting_verification'}:
        assert ('Submission outcome is uncertain.' if expected=='unknown' else 'Email verification is pending.') in body
    assert f'Confirmed submissions: {int(state=="confirmed")}' in body
    assert 'private browser details' not in body
    cycle(store,Path('.'),discover=False,browser_factory=Browser,job_ids=[job['id']])
    assert Browser.calls==1


@pytest.mark.parametrize('state', ['confirmed', 'not_submitted', 'unknown', 'awaiting_verification', 'submitting'])
@pytest.mark.parametrize('error', [Blocked('paused'), RuntimeError('private browser details')])
def test_pause_during_post_click_error_preserves_outcome_and_batch_count(store, job, package, state, error):
    class Browser:
        def __init__(self, s): self.store = s
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def apply(self, item, live=True):
            aid = self.store.prepare(item, package)
            self.store.begin_submit(aid)
            if state != 'submitting': self.store.finish(aid, state, 'Fixture outcome')
            self.store.update_settings({'live_enabled': False})
            raise error

    with pytest.raises(Blocked, match='paused'):
        cycle(store, Path('.'), discover=False, browser_factory=Browser)
    expected = 'unknown' if state == 'submitting' else state
    run = store.db.execute('SELECT * FROM runs').fetchone()
    assert run['status'] == 'paused' and run['submitted'] == int(state == 'confirmed')
    assert json.loads(run['detail'])['confirmed'] == int(state == 'confirmed')
    assert json.loads(run['detail'])['outcomes'] == {expected: 1}
    assert store.db.execute('SELECT state FROM applications').fetchone()[0] == expected
    event = store.db.execute("SELECT detail FROM events WHERE kind='application_finished' ORDER BY seq DESC LIMIT 1").fetchone()
    assert event and json.loads(event[0])['outcome'] == expected
    body = store.db.execute('SELECT body FROM report_outbox').fetchone()[0]
    assert f'Confirmed submissions: {int(state == "confirmed")}' in body
    assert job['url'] in body and 'private browser details' not in body
    assert not store.settings()['live_enabled']


@pytest.mark.parametrize('error', [Blocked('submission_unknown'), RuntimeError('cleanup failed')])
def test_post_confirmation_error_still_stops_at_the_batch_submission_limit(store, job, package, error):
    from hireme.util import digest
    second = {**job, 'id': digest('second-company'), 'company': 'Another Company', 'url': job['url'] + '-second'}
    store.upsert_job(second)
    visited = []
    class Browser:
        def __init__(self, s): self.store = s
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def apply(self, item, live=True):
            visited.append(item['id'])
            aid = self.store.prepare(item, {**package, 'job_id': item['id'], 'url': item['url']})
            self.store.begin_submit(aid);self.store.finish(aid, 'confirmed', 'Fixture receipt')
            raise error
    result = cycle(store, Path('.'), discover=False, limit=1, browser_factory=Browser)
    assert len(visited) == 1 and result['confirmed'] == 1 and result['shortfall'] == 0
    assert result['outcomes'] == {'confirmed': 1}
    assert store.db.execute('SELECT submitted FROM runs').fetchone()[0] == 1


def test_blocked_questions_are_listed_one_per_line_with_reasons(store,job):
    compound=('Do you have:\na) any Personal/Familial Relationships (current Acme employees); b) any Outside Business Activities '
              'that you wish to continue; c) any investment that is greater than 5% of the outstanding shares of a publicly-traded company?*')
    essay='Tell us about a technical project you are most proud of. What did you build, and what impact did it have?'
    store.ask(job['id'],job['host'],compound,['Yes','No'],'missing_fact')
    store.ask(job['id'],job['host'],essay,[],'writing_unsupported')
    store.event('writing_reviewed',job['id'],{'question':essay,'supported':False,'reason':'The impact metric is not in any cited source.'})
    store.event('application_finished',job['id'],{'run_id':'run-one','outcome':'blocked','reason':'missing_answers','detail':compound+'; '+essay})
    finished(store)
    body=store.db.execute('SELECT body FROM report_outbox').fetchone()[0]
    lines=[line for line in body.splitlines() if line.startswith('  • ')]
    assert len(lines)==2
    assert lines[0].startswith('  • Do you have: a) any Personal/Familial') and '…' in lines[0] and lines[0].endswith('A personal answer is missing')
    assert 'did not pass its source check (review: The impact metric is not in any cited source.)' in lines[1]
    assert '; Tell us' not in body
    assert f"{job['company']} — {job['title']}: Some answers are needed" in body and 'missing_answers' not in body


def test_pending_batches_are_sent_as_one_email(store):
    store.update_settings({'gmail_reports':True})
    for i,(mode,submitted) in enumerate((('prepare',0),('prepare',0),('live',2))):
        store.db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?)',(f'run-{i}',f'2026-01-01T0{i}:00:00Z',f'2026-01-01T0{i}:05:00Z','finished',submitted,'{"mode":"%s"}'%mode))
        queue_report(store,f'run-{i}')
    class Client:
        email='test@candidate.invalid';sent=[]
        def __init__(self,s):pass
        def send_report(self,subject,body,message_id,html=None):Client.sent.append((subject,body));return 'one'
    assert flush_reports(store,Client)=={'sent':1,'enabled':True,'batches':3}
    (subject,body),=Client.sent
    assert subject=='Saved batch reports (2025-12-31): 2 confirmed'
    assert 'Delayed delivery: 3 saved batch reports' in body
    assert 'not applications made by the current schedule' in body
    assert body.startswith('Confirmed submissions: 2\nDelayed delivery:')
    assert all(f'Application batch run-{i}' in body for i in range(3))
    assert body.count('Open HireMeMaybe on the computer running the worker')==1
    assert {r[0] for r in store.db.execute('SELECT state FROM report_outbox')}=={'sent'}
    assert flush_reports(store,Client)['sent']==0 and len(Client.sent)==1


def test_failed_combined_send_marks_every_batch_uncertain(store):
    store.update_settings({'gmail_reports':True})
    for i in range(2):
        store.db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?)',(f'run-{i}',f'2026-01-01T0{i}:00:00Z',f'2026-01-01T0{i}:05:00Z','finished',0,'{}'))
        queue_report(store,f'run-{i}')
    class Client:
        email='test@candidate.invalid';calls=0
        def __init__(self,s):pass
        def send_report(self,*args):Client.calls+=1;raise TimeoutError()
    flush_reports(store,Client);flush_reports(store,Client)
    assert Client.calls==1
    assert {r[0] for r in store.db.execute('SELECT state FROM report_outbox')}=={'uncertain'}


def test_limit_waits_are_not_listed_as_blocked(store,job):
    store.event('application_finished',job['id'],{'run_id':'run-one','outcome':'blocked','reason':'company_same_day'})
    finished(store)
    body=store.db.execute('SELECT body FROM report_outbox').fetchone()[0]
    assert 'Waiting for a company or daily limit — no action needed' in body and 'Blocked — review' not in body


def test_report_activity_does_not_relabel_old_work_as_new(store,job):
    from hireme.job_holds import hold
    from hireme.reports import preview_report
    hold(store,job,'missing_answers','Old missing answer')
    store.event('job_screening_blocked',job['id'],{'run_id':'old-run','reason':'missing_answers'})
    store.db.execute("INSERT INTO runs VALUES('current','2026-01-01T00:00:00Z','2026-01-01T00:00:05Z','finished',0,?)",
        (json.dumps({'discovered':2,'eligible':3,'attempts':0}),))
    queue_report(store,'current')
    preview=preview_report(store,'current')
    for rendered in (preview['text'],preview['html']):
        assert 'newly discovered roles: 2; eligible after screening: 3; browser attempts: 0; pre-application holds: 0' in rendered
        assert 'Earlier unresolved items (not new failures): 1 human interventions; 0 unconfirmed submissions' in rendered
        assert 'Eligible roles may include older postings' in rendered
    assert 'Outstanding human interventions from earlier batches' in preview['text']


def test_screening_is_run_scoped_deduplicated_and_not_backlog(store,job):
    from hireme.job_holds import hold
    hold(store,job,'missing_answers','Missing answer','screening')
    for _ in range(2):
        store.event('job_screening_blocked',job['id'],{'run_id':'current','reason':'missing_answers'})
    store.db.execute("INSERT INTO runs VALUES('current','2026-01-01T00:00:00Z','2026-01-01T00:00:05Z','finished',0,?)",
        (json.dumps({'discovered':0,'eligible':0,'attempts':0}),))
    queue_report(store,'current')
    row=store.db.execute('SELECT body FROM report_outbox').fetchone()
    assert 'pre-application holds: 1' in row['body']
    assert 'Earlier unresolved items (not new failures): 0 human interventions' in row['body']
    assert 'Outstanding human interventions from earlier batches' not in row['body']
    assert row['body'].count(job['url'])==1


def test_legacy_missing_activity_counts_are_unknown_not_zero(store):
    finished(store)
    body=store.db.execute('SELECT body FROM report_outbox').fetchone()[0]
    assert 'newly discovered roles: not recorded; eligible after screening: not recorded; browser attempts: not recorded' in body


def test_terminal_outcome_supersedes_screening_hold_in_same_batch(store,job):
    store.event('job_screening_blocked',job['id'],{'run_id':'current','reason':'missing_answers'})
    store.event('application_finished',job['id'],{'run_id':'current','outcome':'blocked','reason':'captcha'})
    store.db.execute("INSERT INTO runs VALUES('current','2026-01-01T00:00:00Z','2026-01-01T00:00:05Z','finished',0,?)",
        (json.dumps({'discovered':0,'eligible':1,'attempts':1}),))
    queue_report(store,'current')
    body=store.db.execute('SELECT body FROM report_outbox').fetchone()[0]
    assert 'pre-application holds: 0' in body
    assert 'Pre-application holds recorded this batch — no browser attempt' not in body
    assert body.count(job['url'])==1
