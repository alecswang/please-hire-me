from pathlib import Path
import pytest
from hireme.rollout import commission,check
from hireme.util import Blocked,digest
from hireme.worker import cycle


def test_dry_run_never_dispatches_even_if_caller_requests_live(store,job):
    store.update_settings({'allowed_application_ats':['lever','ashby']})
    commission(store,'dry_run')
    class Reader:
        def __init__(self,s):pass
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def apply(self,j,live=True):assert live is False;return 'prepared'
    result=cycle(store,Path('.'),discover=False,limit=1,browser_factory=Reader)
    assert result['mode']=='prepare' and result['confirmed']==0
    assert not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


def test_controlled_run_and_code_pin(store,job,monkeypatch):
    store.update_settings({'allowed_application_ats':['lever','ashby']})
    commission(store,'controlled')
    with pytest.raises(Blocked,match='rollout_controlled'):check(store,live=True,job_ids=[])
    assert check(store,live=True,job_ids=[job['id']])
    monkeypatch.setattr('hireme.rollout.code_fingerprint',lambda:'changed')
    with pytest.raises(Blocked,match='rollout_stale'):check(store,live=True,job_ids=[job['id']])


@pytest.mark.parametrize('stage',['dry_run','controlled','restricted'])
def test_paused_scheduled_run_does_not_require_current_rollout_authority(store,job,monkeypatch,stage):
    import json
    store.update_settings({'allowed_application_ats':['lever','ashby'],'rollout_stage':stage,'live_enabled':False})
    def forbidden(*args,**kwargs):pytest.fail('A paused schedule tried discovery, inference or browser work')
    monkeypatch.setattr('hireme.worker.sweep_lists',forbidden)
    monkeypatch.setattr('hireme.worker.sweep_portals',forbidden)
    monkeypatch.setattr('hireme.worker.sweep_boards',forbidden)
    with pytest.raises(Blocked,match='^paused$'):
        cycle(store,Path('.'),browser_factory=forbidden)
    run=store.db.execute('SELECT * FROM runs ORDER BY started DESC LIMIT 1').fetchone()
    assert run['status']=='paused' and run['submitted']==0
    assert json.loads(run['detail'])['attempts']==0
    assert not store.db.execute('SELECT 1 FROM applications').fetchone()
    assert not store.db.execute('SELECT 1 FROM model_requests').fetchone()
    assert not store.db.execute("SELECT 1 FROM events WHERE kind='rollout_commissioned'").fetchone()
    # Pausing never repairs or waives the evidence required for a live run.
    store.update_settings({'live_enabled':True})
    with pytest.raises(Blocked,match='rollout_stale'):
        cycle(store,Path('.'),browser_factory=forbidden)


def test_valid_dry_run_cannot_turn_a_paused_scheduled_run_into_preparation(store,job):
    store.update_settings({'allowed_application_ats':['lever','ashby']})
    commission(store,'dry_run');store.update_settings({'live_enabled':False})
    class Forbidden:
        def __init__(self,*args):pytest.fail('A normal paused schedule must not prepare applications')
    with pytest.raises(Blocked,match='^paused$'):
        cycle(store,Path('.'),discover=False,browser_factory=Forbidden)
    assert not store.db.execute('SELECT 1 FROM applications').fetchone()
    assert not store.db.execute('SELECT 1 FROM model_requests').fetchone()


def test_explicit_preparation_while_paused_still_requires_a_current_rollout_pin(store,job,monkeypatch):
    store.update_settings({'allowed_application_ats':['lever','ashby']})
    commission(store,'dry_run');store.update_settings({'live_enabled':False})
    class Reader:
        def __init__(self,*args):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def apply(self,item,live=True):assert live is False;return 'prepared'
    result=cycle(store,Path('.'),discover=False,live=False,limit=1,browser_factory=Reader)
    assert result['mode']=='prepare' and result['prepared']==1 and result['confirmed']==0
    monkeypatch.setattr('hireme.rollout.code_fingerprint',lambda:'changed')
    with pytest.raises(Blocked,match='rollout_stale'):
        cycle(store,Path('.'),discover=False,live=False,limit=1,browser_factory=Reader)


def test_paused_cli_returns_success_even_when_its_rollout_pin_is_stale(store,capsys):
    from hireme.cli import main
    store.update_settings({'allowed_application_ats':['lever','ashby'],'rollout_stage':'dry_run','live_enabled':False})
    assert main(['--data-dir',str(store.root),'run','--no-discovery'])==0
    assert capsys.readouterr().err.strip()=='paused'


def test_resume_during_paused_start_cannot_bypass_a_stale_rollout_pin(store,monkeypatch):
    store.update_settings({'allowed_application_ats':['lever','ashby'],'rollout_stage':'controlled','live_enabled':False})
    recover=store.recover
    def resume_during_recovery():
        recover();store.update_settings({'live_enabled':True})
    monkeypatch.setattr(store,'recover',resume_during_recovery)
    class Forbidden:
        def __init__(self,*args):pytest.fail('Resuming raced past rollout validation')
    with pytest.raises(Blocked,match='^paused$'):
        cycle(store,Path('.'),discover=False,browser_factory=Forbidden)
    assert store.settings()['live_enabled'] is True
    assert not store.db.execute('SELECT 1 FROM applications').fetchone()
    with pytest.raises(Blocked,match='rollout_stale'):
        cycle(store,Path('.'),discover=False,browser_factory=Forbidden)


def test_restricted_rollout_rejects_local_confirmed_flag_without_native_proof(store,job,package):
    store.update_settings({'allowed_application_ats':['lever','ashby']})
    aid=store.prepare(job,package);store.begin_submit(aid);store.finish(aid,'confirmed','Synthetic button click')
    with pytest.raises(ValueError,match='verified native'):commission(store,'restricted')


@pytest.mark.parametrize('limits,accepted',[
    ({'max_per_cycle':3,'max_per_day':10,'max_attempts_per_cycle':8},True),
    ({'max_per_cycle':10,'max_per_day':100,'max_attempts_per_cycle':20},True),
    ({'max_per_cycle':11,'max_per_day':100,'max_attempts_per_cycle':20},False),
    ({'max_per_cycle':10,'max_per_day':100,'max_attempts_per_cycle':21},False),
])
def test_restricted_rollout_retains_submission_and_attempt_ceilings(store,job,package,monkeypatch,limits,accepted):
    store.update_settings({'allowed_application_ats':['lever'],'stop_on_uncertain_outcome':True,
                           'target_per_cycle':3,'target_per_day':10,**limits})
    aid=store.prepare(job,package);store.begin_submit(aid);store.finish(aid,'confirmed','Synthetic receipt')
    monkeypatch.setattr('hireme.application_evidence.snapshot',lambda s,identity:{'ats':'lever','verification_method':'native_ats_acknowledgement','attempt_id':identity})
    if not accepted:
        with pytest.raises(ValueError,match='100 submissions per day'):commission(store,'restricted')
    else:
        record=commission(store,'restricted')
        assert record['proofs']=={'lever':aid}
        monkeypatch.setattr('hireme.connections.status',lambda *a,**k:{'ready':True})
        monkeypatch.setattr('hireme.gmail.check_connection',lambda s:None)
        assert check(store,live=True,job_ids=None)
        store.update_settings({'max_per_cycle':11})
        with pytest.raises(Blocked,match='rollout_limits'):
            check(store,live=True,job_ids=None)


def test_uncertain_outcome_pauses_before_next_role(store,job,package):
    store.update_settings({'stop_on_uncertain_outcome':True,'uncertain_application_scope':'posting',
                           'uncertain_stop_scope':'worker'})
    other={**job,'id':digest('other'),'url':job['url']+'-other'};store.upsert_job(other)
    visited=[]
    class Browser:
        def __init__(self,s):self.s=s
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def apply(self,j,live=True):
            visited.append(j['id']);p={**package,'job_id':j['id'],'url':j['url']}
            aid=self.s.prepare(j,p);self.s.begin_submit(aid);self.s.finish(aid,'unknown');return 'unknown'
    with pytest.raises(Blocked,match='uncertain_outcome_stop'):
        cycle(store,Path('.'),discover=False,browser_factory=Browser)
    assert len(visited)==1 and not store.settings()['live_enabled']


def test_restricted_worker_can_complete_two_ten_submission_cycles(store,job,package,monkeypatch):
    store.update_settings({'allowed_application_ats':['lever'],'stop_on_uncertain_outcome':True,
                           'target_per_cycle':10,'max_per_cycle':10,'target_per_day':20,'max_per_day':20,
                           'max_attempts_per_cycle':20})
    proof=store.prepare(job,package)
    store.begin_submit(proof)
    store.finish(proof,'confirmed','Synthetic commissioning receipt')
    store.db.execute("UPDATE applications SET attempted='2026-01-01T00:00:00+00:00' WHERE id=?",(proof,))
    monkeypatch.setattr('hireme.application_evidence.snapshot',lambda s,identity:{
        'ats':'lever','verification_method':'native_ats_acknowledgement','attempt_id':identity})
    monkeypatch.setattr('hireme.connections.status',lambda *a,**k:{'ready':True})
    monkeypatch.setattr('hireme.gmail.check_connection',lambda s:None)
    commission(store,'restricted')
    for i in range(21):
        store.upsert_job({**job,'id':digest(i),'url':job['url']+'-'+str(i),'company':'Company '+str(i)})
    visited=set()

    class FixtureBrowser:
        def __init__(self,s):self.store=s
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def apply(self,selected,live=True):
            assert live and selected['id'] not in visited
            visited.add(selected['id'])
            aid=self.store.prepare(selected,{**package,'job_id':selected['id'],'url':selected['url']})
            self.store.begin_submit(aid)
            self.store.finish(aid,'confirmed','Synthetic employer receipt')
            return 'confirmed'

    for _ in range(2):
        run=cycle(store,Path('.'),discover=False,browser_factory=FixtureBrowser)
        assert (run['confirmed'],run['attempts'],run['shortfall'])==(10,10,0)
    assert len(visited)==20
    assert cycle(store,Path('.'),discover=False,browser_factory=FixtureBrowser)['attempts']==0


def test_queue_review_keeps_unknown_attempt_and_uncertain_draft(store,job,package,monkeypatch):
    from hireme.queue_review import revalidate
    from hireme.job_holds import hold
    hold(store,job,'missing_answers')
    aid=store.prepare(job,package);store.begin_submit(aid);store.finish(aid,'unknown')
    store.db.execute("UPDATE jobs SET status='blocked' WHERE id=?",(job['id'],))
    monkeypatch.setattr('hireme.posting_inspection.inspect',lambda *a:pytest.fail('Attempted posting was reopened'))
    report=revalidate(store)
    assert report['counts']=={'duplicate_or_uncertain':1}
    assert store.application_record(aid)['state']=='unknown'


def test_queue_review_refreshes_then_requires_form_preparation(store,job,monkeypatch):
    from hireme.queue_review import revalidate
    from hireme.job_holds import hold
    hold(store,job,'missing_answers');seen=[]
    def inspect(s,j):seen.append(j['id']);return {**j,'description':j['description']+' New employer text.'}
    monkeypatch.setattr('hireme.posting_inspection.inspect',inspect)
    report=revalidate(store)
    assert seen==[job['id']] and report['forms_pending']==1
    assert not store.db.execute('SELECT 1 FROM applications').fetchone()
    assert not store.db.execute('SELECT 1 FROM job_holds').fetchone()


def _restricted_proof(store,job,package,monkeypatch):
    store.update_settings({'allowed_application_ats':['lever'],'stop_on_uncertain_outcome':True,
                           'target_per_cycle':3,'target_per_day':10,'max_per_cycle':3,
                           'max_per_day':10,'max_attempts_per_cycle':8})
    aid=store.prepare(job,package);store.begin_submit(aid);store.finish(aid,'confirmed','Synthetic fixture receipt')
    monkeypatch.setattr('hireme.application_evidence.snapshot',lambda s,identity:{
        'ats':'lever','verification_method':'native_ats_acknowledgement','attempt_id':identity})
    commission(store,'restricted')
    return aid


@pytest.mark.parametrize('outer_transaction',[False,True])
def test_restricted_final_intent_paces_gmail_before_atomic_transaction(store,job,package,monkeypatch,outer_transaction):
    from hireme.gmail_quota import reserve
    _restricted_proof(store,job,package,monkeypatch)
    other={**job,'id':digest('fresh restricted fixture'),'company':'Another fixture employer',
           'url':'https://jobs.lever.co/fixture-employer/another-fixture-posting'}
    store.upsert_job(other)
    packet={**package,'job_id':other['id'],'url':other['url']}
    aid=store.prepare(other,packet);calls=[]
    monkeypatch.setattr('hireme.connections.status',lambda *a,**k:{'ready':True})
    def paced_check(s):
        assert not s.db.in_transaction
        reserve(s,1);calls.append('gmail')
    monkeypatch.setattr('hireme.gmail.check_connection',paced_check)
    if outer_transaction:
        from hireme.rollout import check_connections
        check_connections(store)
        with store.transaction():store.begin_submit(aid)
    else:store.begin_submit(aid)
    assert calls==['gmail'] and store.application_record(aid)['state']=='submitting'
    assert store.db.execute('SELECT 1 FROM gmail_api_quota').fetchone()


def test_restricted_outer_transaction_needs_fresh_unchanged_connection_proof(store,job,package,monkeypatch):
    from hireme.rollout import check_connections
    _restricted_proof(store,job,package,monkeypatch)
    calls=[]
    monkeypatch.setattr('hireme.connections.status',lambda *a,**k:{'ready':True})
    monkeypatch.setattr('hireme.gmail.check_connection',lambda s:calls.append(s.db.in_transaction))
    with store.transaction():
        with pytest.raises(Blocked,match='rollout_connection_check_required'):check_connections(store)
    assert calls==[]
    check_connections(store)
    with store.transaction():check_connections(store)
    assert calls==[False]
    proof=store.rollout_connection_proof
    store.rollout_connection_proof=(proof[0]-61,proof[1])
    with store.transaction():
        with pytest.raises(Blocked,match='rollout_connection_check_required'):check_connections(store)
    check_connections(store)
    store.update_settings({'headless':False})
    with store.transaction():
        with pytest.raises(Blocked,match='rollout_connection_check_required'):check_connections(store)
    assert calls==[False,False]


def test_failed_connection_check_never_retains_a_reusable_atomic_proof(store,job,package,monkeypatch):
    from hireme.rollout import check_connections
    _restricted_proof(store,job,package,monkeypatch)
    monkeypatch.setattr('hireme.connections.status',lambda *a,**k:{'ready':True})
    monkeypatch.setattr('hireme.gmail.check_connection',lambda s:None)
    check_connections(store)
    def unavailable(s):raise Blocked('gmail_reconnect_required')
    monkeypatch.setattr('hireme.gmail.check_connection',unavailable)
    with pytest.raises(Blocked,match='gmail_reconnect_required'):check_connections(store)
    assert store.rollout_connection_proof is None
    with store.transaction():
        with pytest.raises(Blocked,match='rollout_connection_check_required'):check_connections(store)


def test_daily_submissions_cannot_exceed_one_hundred(store):
    from hireme.rollout import MAX_DAILY
    assert MAX_DAILY==100
    with pytest.raises(ValueError):
        store.update_settings({'max_per_day':101})


def test_unproven_lever_runs_on_probation_one_attempt_per_cycle(store,job,package,monkeypatch):
    """An enabled Lever with no verified submission is capped until its first proof."""
    from hireme.rollout import probation
    store.update_settings({'allowed_application_ats':['greenhouse','lever'],'stop_on_uncertain_outcome':True,
                           'target_per_cycle':5,'max_per_cycle':5,'max_attempts_per_cycle':10})
    url='https://job-boards.greenhouse.io/acme/jobs/1'
    board={**job,'id':digest(url),'url':url,'host':'job-boards.greenhouse.io'};store.upsert_job(board)
    proof=store.prepare(board,{**package,'job_id':board['id'],'url':url})
    store.begin_submit(proof);store.finish(proof,'confirmed','Synthetic receipt')
    store.db.execute("UPDATE applications SET attempted='2026-01-01T00:00:00+00:00' WHERE id=?",(proof,))
    proven=set()
    def snapshot(s,identity):
        lever=identity in proven
        return {'ats':'lever' if lever else 'greenhouse','attempt_id':identity,
                'verification_method':'native_ats_acknowledgement' if lever or identity==proof else 'adapter_confirmation'}
    monkeypatch.setattr('hireme.application_evidence.snapshot',snapshot)
    monkeypatch.setattr('hireme.connections.status',lambda *a,**k:{'ready':True})
    monkeypatch.setattr('hireme.gmail.check_connection',lambda s:None)
    record=commission(store,'restricted')
    assert record['proofs']=={'greenhouse':proof} and record['probation']==['lever']
    assert check(store,live=True,job_ids=None) and probation(store)=={'lever'}
    for i in range(4):
        store.upsert_job({**job,'id':digest(i),'url':job['url']+'-'+str(i),'company':'Company '+str(i)})
    visited=[]

    class FixtureBrowser:
        def __init__(self,s):self.store=s
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def apply(self,selected,live=True):
            visited.append(selected['id'])
            aid=self.store.prepare(selected,{**package,'job_id':selected['id'],'url':selected['url']})
            self.store.begin_submit(aid);self.store.finish(aid,'not_submitted','Synthetic CAPTCHA timeout')
            return 'not_submitted'

    run=cycle(store,Path('.'),discover=False,browser_factory=FixtureBrowser)
    assert run['attempts']==1 and len(visited)==1
    # The first verified Lever submission lifts the cap without recommissioning.
    store.db.execute("UPDATE applications SET state='confirmed' WHERE job_id=?",(visited[0],))
    proven.add(store.db.execute('SELECT id FROM applications WHERE job_id=?',(visited[0],)).fetchone()[0])
    assert probation(store)==set()


def test_ashby_and_greenhouse_still_need_a_verified_submission(store,job,package,monkeypatch):
    store.update_settings({'allowed_application_ats':['ashby','lever'],'stop_on_uncertain_outcome':True})
    with pytest.raises(ValueError,match='verified native'):commission(store,'restricted')
    store.update_settings({'allowed_application_ats':['lever','workday']})
    # Probation never replaces every proof: one proven ATS is required.
    with pytest.raises(ValueError,match='verified native'):commission(store,'restricted')
