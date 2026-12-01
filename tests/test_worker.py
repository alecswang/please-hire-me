from pathlib import Path
import json
import pytest
from hireme.worker import cycle
from hireme.util import Blocked,digest


def test_broad_screening_window_prioritizes_new_jobs_and_rotates_holds(store, job):
    from hireme.worker import _application_ids

    with store.transaction():
        for number in range(12):
            jid=f'job-{number:02d}'
            store.upsert_job({**job,'id':jid,'url':job['url']+str(number)})
            if number < 8:
                store.db.execute("UPDATE jobs SET status='blocked' WHERE id=?",(jid,))
    query="SELECT id,url,status FROM jobs WHERE id LIKE 'job-%'"
    first,excluded,deferred,cursor=_application_ids(store,query,(),[],budget=4)
    assert (len(first),excluded,deferred)==(4,0,8)
    assert all(jid >= 'job-08' for jid in first[:3])
    assert cursor['job_id']==first[3]=='job-00'
    store.event('screening_backlog_cursor','worker',cursor)
    second,_,_,cursor=_application_ids(store,query,(),[],budget=4)
    assert second[:3]==first[:3] and cursor['job_id']==second[3]=='job-01'


def test_backlog_window_reaches_changeable_holds_before_stable_exclusions(store, job):
    from hireme.worker import _application_ids

    with store.transaction():
        for number in range(40):
            jid=f'held-{number:02d}'
            store.upsert_job({**job,'id':jid,'url':job['url']+str(number)})
            store.db.execute("UPDATE jobs SET status='blocked' WHERE id=?",(jid,))
            reason='seniority_mismatch' if number<36 else 'ats_out_of_scope'
            store.db.execute("INSERT INTO job_holds VALUES(?,?,?,?,?,?,?,?)",(jid,'eligibility',reason,'',0,None,'{}','2026-01-01'))
        store.upsert_job({**job,'id':'new-0','url':job['url']+'new'})
    query=("SELECT id,url,status,(SELECT reason FROM job_holds WHERE job_id=jobs.id) AS hold_reason FROM jobs "
           "WHERE id LIKE 'held-%' OR id LIKE 'new-%'")
    ids,_,deferred,cursor=_application_ids(store,query,(),[],budget=9)
    # One new posting, all four changeable holds, then stable holds in rotation.
    assert ids[0]=='new-0' and set(ids[1:5])=={'held-36','held-37','held-38','held-39'}
    assert all(jid<'held-36' for jid in ids[5:]) and len(ids)==9 and deferred==32
    store.event('screening_backlog_cursor','worker',cursor)
    again,_,_,cursor=_application_ids(store,query,(),[],budget=9)
    assert set(again[1:5])=={'held-36','held-37','held-38','held-39'}
    assert again[5]>ids[-1] and cursor['stable_job_id']==again[-1]


def test_paused_workday_postings_cannot_fill_the_screening_window(store, job):
    from hireme.worker import _application_ids

    # Newer unread Workday postings would otherwise rank first by first_seen.
    with store.transaction():
        for number in range(3):
            url=f'https://jobs.ashbyhq.com/acme/{number:08d}-1111-4111-8111-111111111111'
            store.upsert_job({**job,'id':f'ashby-{number}','url':url,'host':'jobs.ashbyhq.com'})
        for number in range(6):
            url=f'https://acme.wd1.myworkdayjobs.com/en-US/careers/job/Remote/Intern_R{number}'
            store.upsert_job({**job,'id':f'workday-{number}','url':url,'host':'acme.wd1.myworkdayjobs.com'})
        store.db.execute("UPDATE jobs SET first_seen='2026-01-01' WHERE id LIKE 'ashby-%'")
        store.db.execute("UPDATE jobs SET first_seen='2026-02-01' WHERE id LIKE 'workday-%'")
        store.db.execute("UPDATE jobs SET status='blocked' WHERE id='workday-5'")
    query="SELECT id,url,status FROM jobs WHERE id LIKE 'ashby-%' OR id LIKE 'workday-%'"
    scope=['ashby','workday']
    normal,_,deferred,_=_application_ids(store,query,(),scope,budget=4)
    assert sum(jid.startswith('workday-') for jid in normal)==4 and deferred==5
    paused,_,deferred,_=_application_ids(store,query,(),scope,budget=4,paused_ats=('workday',))
    assert sorted(paused)==['ashby-0','ashby-1','ashby-2'] and deferred==6


def test_cycle_defers_workday_postings_while_reads_are_quiet(store, job, monkeypatch):
    import hireme.worker as worker
    seen={}
    real=worker._application_ids
    def spy(*args,**kwargs):
        seen['paused_ats']=kwargs.get('paused_ats')
        return real(*args,**kwargs)
    monkeypatch.setattr(worker,'_application_ids',spy)
    monkeypatch.setattr('hireme.discovery.workday_quiet_until',lambda store:4102444800)
    cycle(store,Path('.'),discover=False,live=False,limit=0)
    assert seen['paused_ats']==('workday',)
    monkeypatch.setattr('hireme.discovery.workday_quiet_until',lambda store:None)
    cycle(store,Path('.'),discover=False,live=False,limit=0)
    assert seen['paused_ats']==()


def test_cycle_budget_is_code_not_prompt(store,job,package):
    for i in range(15):
        j={**job,'id':digest(i),'url':job['url']+str(i),'company':'Company '+str(i)};store.upsert_job(j)
    class FakeBrowser:
        def __init__(self,s):self.s=s
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def apply(self,j,live=True):
            p={**package,'job_id':j['id'],'url':j['url']}
            aid=self.s.prepare(j,p);self.s.begin_submit(aid);self.s.finish(aid,'confirmed')
            return 'confirmed'
    result=cycle(store,Path('.'),discover=False,limit=7,browser_factory=FakeBrowser)
    assert result['confirmed']==7
    assert store.db.execute("SELECT count(*) FROM applications WHERE state='confirmed'").fetchone()[0]==7


def test_unknown_outcome_distinct_from_blocked(store,job,package):
    class FakeBrowser:
        def __init__(self,s):self.s=s
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def apply(self,j,live=True):
            aid=self.s.prepare(j,package);self.s.begin_submit(aid);self.s.finish(aid,'unknown');raise Blocked('submission_unknown')
    cycle(store,Path('.'),discover=False,browser_factory=FakeBrowser)
    assert store.db.execute('SELECT status FROM jobs').fetchone()[0]=='unknown'


def test_transport_quarantine_preserves_other_ats_and_persists(store, job, package):
    from hireme.application_evidence import quarantined_ats

    store.update_settings({'stop_on_uncertain_outcome':True,'uncertain_stop_scope':'ats'})
    postings=[
        {**job,'id':'uncertain','company':'First Ashby employer','host':'jobs.ashbyhq.com',
         'url':'https://jobs.ashbyhq.com/first/11111111-1111-4111-8111-111111111111'},
        {**job,'id':'held','company':'Second Ashby employer','host':'jobs.ashbyhq.com',
         'url':'https://jobs.ashbyhq.com/second/22222222-2222-4222-8222-222222222222'},
        {**job,'id':'other','company':'Greenhouse employer','host':'job-boards.greenhouse.io',
         'url':'https://job-boards.greenhouse.io/example/jobs/123456'},
    ]
    for index,posting in enumerate(postings):
        store.upsert_job(posting)
        store.db.execute('UPDATE jobs SET score=? WHERE id=?',(100-index,posting['id']))
    requested={posting['id'] for posting in postings}
    visited=[]

    class Browser:
        def __init__(self, s):self.store=s
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def apply(self, posting, live=True):
            visited.append(posting['id'])
            aid=self.store.prepare(posting,{**package,'job_id':posting['id'],'url':posting['url']})
            self.store.begin_submit(aid)
            if posting['id']=='uncertain':
                self.store.finish(aid,'unknown')
                raise Blocked('submission_unknown')
            self.store.finish(aid,'confirmed')
            return 'confirmed'

    completed=cycle(store,Path('.'),discover=False,browser_factory=Browser,job_ids=requested)
    assert completed['confirmed']==1 and visited==['uncertain','other']
    assert completed['screening_skips']['ats_verification_pending']==1
    assert store.settings()['live_enabled'] and quarantined_ats(store)=={'ashby'}
    following=cycle(store,Path('.'),discover=False,browser_factory=Browser,job_ids={'held'})
    assert following['attempts']==0 and following['screening_skips']['ats_verification_pending']==1


def _ashby_postings(store, job, count, *, greenhouse=0):
    postings=[]
    for index in range(count+greenhouse):
        if index<count:
            posting={**job,'id':f'ashby{index}','company':f'Ashby employer {index}','host':'jobs.ashbyhq.com',
                     'url':f'https://jobs.ashbyhq.com/employer{index}/{index:08d}-1111-4111-8111-111111111111'}
        else:
            posting={**job,'id':f'gh{index}','company':f'Greenhouse employer {index}','host':'job-boards.greenhouse.io',
                     'url':f'https://job-boards.greenhouse.io/employer{index}/jobs/{100000+index}'}
        store.upsert_job(posting)
        store.db.execute('UPDATE jobs SET score=? WHERE id=?',(100-index,posting['id']))
        postings.append(posting)
    return postings


def _outcome_browser(package, uncertain, visited):
    class Browser:
        def __init__(self, s):self.store=s
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def apply(self, posting, live=True):
            visited.append(posting['id'])
            aid=self.store.prepare(posting,{**package,'job_id':posting['id'],'url':posting['url']})
            self.store.begin_submit(aid)
            if posting['id'] in uncertain:
                self.store.finish(aid,'unknown')
                raise Blocked('submission_unknown')
            self.store.finish(aid,'confirmed')
            return 'confirmed'
    return Browser


def test_posting_scope_is_default_and_holds_only_the_uncertain_posting(store, job, package):
    store.update_settings({'stop_on_uncertain_outcome':True})
    assert store.settings()['uncertain_stop_scope']=='posting'
    postings=_ashby_postings(store,job,3)
    visited=[]
    completed=cycle(store,Path('.'),discover=False,browser_factory=_outcome_browser(package,{'ashby0'},visited),
                    job_ids={p['id'] for p in postings})
    assert visited==['ashby0','ashby1','ashby2'] and completed['confirmed']==2
    assert store.settings()['live_enabled']
    held=store.db.execute("SELECT subject FROM events WHERE kind='uncertain_posting_held'").fetchall()
    assert len(held)==1
    assert not store.db.execute("SELECT 1 FROM events WHERE kind IN ('restricted_worker_stopped','ats_application_quarantined')").fetchone()
    # The uncertain posting is never retried by a later cycle.
    again=[]
    cycle(store,Path('.'),discover=False,browser_factory=_outcome_browser(package,set(),again),job_ids={'ashby0'})
    assert again==[]


def test_posting_scope_pauses_one_ats_for_the_cycle_after_consecutive_uncertainty(store, job, package):
    from hireme.worker import UNCERTAIN_STREAK_LIMIT
    store.update_settings({'stop_on_uncertain_outcome':True,'max_attempts_per_cycle':10,
                           'target_per_cycle':10,'max_per_cycle':10})
    postings=_ashby_postings(store,job,UNCERTAIN_STREAK_LIMIT+1,greenhouse=1)
    uncertain={f'ashby{i}' for i in range(UNCERTAIN_STREAK_LIMIT+1)}
    visited=[]
    completed=cycle(store,Path('.'),discover=False,browser_factory=_outcome_browser(package,uncertain,visited),
                    job_ids={p['id'] for p in postings})
    assert visited==[f'ashby{i}' for i in range(UNCERTAIN_STREAK_LIMIT)]+[f'gh{UNCERTAIN_STREAK_LIMIT+1}']
    assert completed['confirmed']==1 and store.settings()['live_enabled']
    assert store.db.execute("SELECT count(*) FROM events WHERE kind='ats_cycle_paused' AND subject='ashby'").fetchone()[0]==1
    # The pause is cycle-local: the next cycle reaches the remaining Ashby posting.
    following=[]
    cycle(store,Path('.'),discover=False,browser_factory=_outcome_browser(package,set(),following),
          job_ids={f'ashby{UNCERTAIN_STREAK_LIMIT}'})
    assert following==[f'ashby{UNCERTAIN_STREAK_LIMIT}']


def test_confirmation_resets_the_uncertain_streak(store, job, package):
    from hireme.worker import UNCERTAIN_STREAK_LIMIT
    store.update_settings({'stop_on_uncertain_outcome':True,'max_attempts_per_cycle':10,
                           'target_per_cycle':10,'max_per_cycle':10})
    total=2*UNCERTAIN_STREAK_LIMIT
    postings=_ashby_postings(store,job,total)
    # Alternate confirmed postings break every run of uncertainty.
    uncertain={f'ashby{i}' for i in range(total) if i%UNCERTAIN_STREAK_LIMIT}
    visited=[]
    cycle(store,Path('.'),discover=False,browser_factory=_outcome_browser(package,uncertain,visited),
          job_ids={p['id'] for p in postings})
    assert len(visited)==total
    assert not store.db.execute("SELECT 1 FROM events WHERE kind='ats_cycle_paused'").fetchone()


def test_worker_scope_setting_is_stored_and_posting_default_is_omitted(store):
    import json
    store.update_settings({'uncertain_stop_scope':'worker'})
    assert json.loads(store.db.execute('SELECT value FROM settings_extension').fetchone()[0])['uncertain_stop_scope']=='worker'
    store.update_settings({'uncertain_stop_scope':'posting'})
    assert 'uncertain_stop_scope' not in json.loads(store.db.execute('SELECT value FROM settings_extension').fetchone()[0])
    assert store.settings()['uncertain_stop_scope']=='posting'


def test_pause_during_application_stops_cycle_and_retains_count(store,job,package):
    class FakeBrowser:
        def __init__(self,s):self.s=s
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def apply(self,j,live=True):
            self.s.update_settings({'live_enabled':False})
            self.s.checkpoint()
    with pytest.raises(Blocked,match='paused'):
        cycle(store,Path('.'),discover=False,browser_factory=FakeBrowser)
    run=store.db.execute('SELECT * FROM runs').fetchone()
    assert run['status']=='paused' and json.loads(run['detail'])['attempts']==1
    assert not store.settings()['live_enabled']


def test_pause_then_resume_does_not_revive_old_cycle(store):
    store.run_generation=store.control_generation()
    store.update_settings({'live_enabled':False})
    store.update_settings({'live_enabled':True})
    with pytest.raises(Blocked,match='paused'):store.checkpoint()


def test_preparation_is_not_reported_as_confirmed_submission(store,job):
    class FakeBrowser:
        def __init__(self,s):pass
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def apply(self,j,live=True):assert not live;return 'prepared'
    result=cycle(store,Path('.'),discover=False,live=False,limit=1,browser_factory=FakeBrowser)
    assert result['confirmed']==0 and result['prepared']==1 and result['shortfall']==0
    assert store.db.execute('SELECT submitted FROM runs').fetchone()[0]==0


def test_observed_cycle_has_hard_attempt_limit_and_job_selection(store,job):
    selected=[]
    for i in range(5):
        j={**job,'id':digest(i),'url':job['url']+str(i),'company':'Company '+str(i)}
        store.upsert_job(j)
        selected.append(j['id'])
    visited=[]
    class FakeBrowser:
        def __init__(self,s):pass
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def apply(self,j,live=True):visited.append(j['id']);raise Blocked('missing_answers')
    result=cycle(store,Path('.'),discover=False,max_attempts=2,job_ids=set(selected[:2]),browser_factory=FakeBrowser)
    assert result['attempts']==2 and set(visited)==set(selected[:2]) and result['confirmed']==0


def test_preparation_can_start_paused_without_enabling_submissions(store, job, package):
    store.update_settings({'live_enabled': False})
    class FakeBrowser:
        def __init__(self, s): self.s = s
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def apply(self, selected, live=True):
            assert not live
            self.s.checkpoint(); self.s.prepare(selected, package)
            return 'prepared'
    result = cycle(store, Path('.'), discover=False, live=False, limit=1, browser_factory=FakeBrowser)
    assert result['prepared'] == 1
    assert not store.settings()['live_enabled'] and store.preparation_generation is None
    row = store.db.execute('SELECT * FROM runs').fetchone()
    assert row['submitted'] == 0 and json.loads(row['detail'])['mode'] == 'prepare'
    assert store.db.execute('SELECT state FROM applications').fetchone()[0] == 'prepared'


@pytest.mark.parametrize('explicit', [False, True])
def test_preparation_prioritizes_new_postings_in_the_unattended_queue(store, job, package, explicit):
    alias = {**job, 'id': digest('prepared-alias'), 'url': job['url'] + '/apply'}
    fresh = {**job, 'id': digest('unprepared-posting'), 'url': job['url'] + '-fresh',
             'company': 'Second company', 'description': 'Build Python software and test new application features.'}
    for posting in (alias, fresh):
        store.upsert_job(posting)
    store.prepare(job, package)
    visited = []

    class RecordingBrowser:
        def __init__(self, current_store):
            self.store = current_store

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def apply(self, posting, live):
            assert not live
            visited.append(posting['id'])
            self.store.prepare(posting, {**package, 'job_id': posting['id'], 'url': posting['url']})
            return 'prepared'

    result = cycle(store, Path('.'), discover=False, live=False, limit=1, browser_factory=RecordingBrowser,
                   job_ids={alias['id']} if explicit else None)

    assert visited == [alias['id'] if explicit else fresh['id']]
    assert result['prepared'] == 1 and result['confirmed'] == 0


def test_worker_groups_greenhouse_posts_by_verified_internal_job_id(store, job):
    store.decide_job(job['id'], 'skipped')
    for board, posting_id, internal_id in [('primary', 80001, 1000), ('mirror', 80002, 1000), ('primary', 80003, 2000)]:
        url = f'https://job-boards.greenhouse.io/{board}/jobs/{posting_id}'
        store.upsert_job({**job, 'id': digest(url), 'url': url, 'host': 'job-boards.greenhouse.io',
                          '_greenhouse_internal_job_id': internal_id})
    visited = []

    class RecordingBrowser:
        def __init__(self, _store):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def apply(self, posting, live):
            assert not live
            visited.append(posting['_greenhouse_internal_job_id'])
            return 'prepared'

    result = cycle(store, Path('.'), discover=False, live=False, limit=3, browser_factory=RecordingBrowser)

    assert sorted(visited) == [1000, 2000]
    assert result['screening_skips']['duplicate_listing'] == 1


@pytest.mark.parametrize('limit', [1, 2])
def test_pause_during_preparation_preserves_prepared_count_and_stops_future_work(store, job, package, limit):
    store.update_settings({'live_enabled': False})
    second = {**job, 'id': digest('second-preparation'), 'url': job['url'] + '-second', 'company': 'Other Company'}
    store.upsert_job(second)
    visited = []
    class FakeBrowser:
        def __init__(self, s): self.s = s
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def apply(self, selected, live=True):
            visited.append(selected['id'])
            self.s.prepare(selected, {**package, 'job_id': selected['id'], 'url': selected['url']})
            self.s.update_settings({'live_enabled': False})
            return 'prepared'
    with pytest.raises(Blocked, match='paused'):
        cycle(store, Path('.'), discover=False, live=False, limit=limit, browser_factory=FakeBrowser)
    row = store.db.execute('SELECT * FROM runs').fetchone(); detail = json.loads(row['detail'])
    assert len(visited) == 1 and row['status'] == 'paused' and row['submitted'] == 0
    assert detail['prepared'] == 1 and detail['confirmed'] == 0
    assert store.db.execute("SELECT COUNT(*) FROM applications WHERE state='prepared'").fetchone()[0] == 1
    assert not store.settings()['live_enabled'] and store.preparation_generation is None


def test_resume_cannot_revive_cancelled_preparation_or_reserve_another_request(store):
    store.preparation_generation = store.control_generation()
    store.update_settings({'live_enabled': False}); store.update_settings({'live_enabled': True})
    with pytest.raises(Blocked, match='paused'): store.reserve_model_request()
    assert store.db.execute('SELECT COUNT(*) FROM model_requests').fetchone()[0] == 0


def test_preparation_requested_before_pause_cannot_start_later(store,monkeypatch):
    store.update_settings({'live_enabled':False})
    generation=store.control_generation()
    store.update_settings({'live_enabled':False})
    monkeypatch.setattr('hireme.worker.sweep_lists',lambda s:pytest.fail('Cancelled queued preparation must not discover'))
    with pytest.raises(Blocked,match='paused'):
        cycle(store,Path('.'),live=False,requested_generation=generation)
    row=store.db.execute('SELECT * FROM runs').fetchone()
    assert row['status']=='paused' and row['submitted']==0
    assert store.db.execute('SELECT COUNT(*) FROM model_requests').fetchone()[0]==0
    assert store.preparation_generation is None and store.run_deadline is None


def test_time_budget_stops_discovery_before_the_next_source(store, monkeypatch):
    clock = [100.0]; visited = []
    monkeypatch.setattr('hireme.worker.time.monotonic', lambda: clock[0])
    store.update_settings({'cycle_timeout_seconds': 1})
    def lists(s,net=None):
        visited.append('lists'); clock[0] += 1
    monkeypatch.setattr('hireme.worker.sweep_lists', lists)
    monkeypatch.setattr('hireme.worker.sweep_portals', lambda s,net=None: visited.append('portals'))
    monkeypatch.setattr('hireme.worker.sweep_boards', lambda s,r,**kwargs: visited.append('boards'))
    with pytest.raises(Blocked, match='cycle_timeout'):
        cycle(store, Path('.'))
    run = store.db.execute('SELECT * FROM runs').fetchone()
    assert visited == ['lists'] and run['status'] == 'blocked' and run['submitted'] == 0
    assert store.settings()['live_enabled'] and store.run_deadline is None
    assert store.db.execute('SELECT COUNT(*) FROM model_requests').fetchone()[0] == 0


@pytest.mark.parametrize('live', [True, False])
def test_time_budget_preserves_completed_work_and_stops_the_next_application(store, job, package, monkeypatch, live):
    clock = [100.0]; visited = []
    monkeypatch.setattr('hireme.worker.time.monotonic', lambda: clock[0])
    store.update_settings({'cycle_timeout_seconds': 1, 'live_enabled': live})
    store.upsert_job({**job, 'id': digest('timed-second'), 'url': job['url'] + '-second', 'company': 'Other Company'})
    class FakeBrowser:
        def __init__(self, s): self.s = s
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def apply(self, selected, live=True):
            visited.append(selected['id'])
            aid = self.s.prepare(selected, {**package, 'job_id': selected['id'], 'url': selected['url']})
            if live:
                self.s.begin_submit(aid); self.s.finish(aid, 'confirmed')
            clock[0] += 1
            return 'confirmed' if live else 'prepared'
    with pytest.raises(Blocked, match='cycle_timeout'):
        cycle(store, Path('.'), discover=False, live=live, limit=2, browser_factory=FakeBrowser)
    run = store.db.execute('SELECT * FROM runs').fetchone(); detail = json.loads(run['detail'])
    assert len(visited) == 1 and run['status'] == 'blocked' and run['submitted'] == int(live)
    assert detail['confirmed' if live else 'prepared'] == 1
    assert store.db.execute('SELECT state FROM applications').fetchone()[0] == ('confirmed' if live else 'prepared')
    assert store.settings()['live_enabled'] == live and store.run_deadline is None
    # The deadline belongs to this run; it must not block later owner actions.
    store.checkpoint()


def test_expired_budget_cannot_reserve_a_model_request_and_pause_has_priority(store, monkeypatch):
    monkeypatch.setattr('hireme.store.time.monotonic', lambda: 10.0)
    store.run_deadline = 10.0
    with pytest.raises(Blocked, match='cycle_timeout'): store.reserve_model_request()
    assert store.db.execute('SELECT COUNT(*) FROM model_requests').fetchone()[0] == 0
    store.run_generation = store.control_generation()
    store.update_settings({'live_enabled': False})
    with pytest.raises(Blocked, match='paused'): store.checkpoint()


def test_discovery_budget_leaves_cached_candidates_available_for_applications(store,job,monkeypatch):
    clock=[100.0];visited=[]
    monkeypatch.setattr('hireme.worker.time.monotonic',lambda:clock[0])
    def lists(s,net):
        assert net.deadline==400
        visited.append('lists');clock[0]=401
    monkeypatch.setattr('hireme.worker.sweep_lists',lists)
    def forbidden(*args,**kwargs):pytest.fail('Discovery exceeded its shared budget')
    monkeypatch.setattr('hireme.worker.sweep_portals',forbidden)
    monkeypatch.setattr('hireme.worker.sweep_boards',forbidden)
    monkeypatch.setattr('hireme.platform_connections.sweep_connections',forbidden)
    class Reader:
        def __init__(self,s):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def apply(self,j,live=True):
            assert not live;visited.append(j['id']);return 'prepared'
    result=cycle(store,Path('.'),live=False,limit=1,browser_factory=Reader)
    assert result['prepared']==1 and visited==['lists',job['id']]
    assert result['shortfall']==0 and store.run_deadline is None


def test_restricted_board_discovery_prioritizes_enabled_ats_within_shared_budget(store,monkeypatch):
    clock=[100.0];nets=[];visited=[]
    store.update_settings({'rollout_stage':'restricted','allowed_application_ats':['ashby']})
    monkeypatch.setattr('hireme.rollout.check',lambda s,**kwargs:kwargs['live'])
    monkeypatch.setattr('hireme.worker.time.monotonic',lambda:clock[0])
    def lists(s,net):nets.append(net);visited.append('lists');clock[0]+=100
    def portals(s,net):nets.append(net);visited.append('portals');clock[0]+=20
    def boards(s,repo,**kwargs):
        assert kwargs=={'ats':['ash'],'deadline_seconds':180}
        visited.append('boards');clock[0]+=170
    monkeypatch.setattr('hireme.worker.sweep_lists',lists)
    monkeypatch.setattr('hireme.worker.sweep_portals',portals)
    monkeypatch.setattr('hireme.worker.sweep_boards',boards)
    def connections(s):
        assert s.run_deadline==400
        visited.append('connections')
        clock[0]=401;s.checkpoint()
    monkeypatch.setattr('hireme.platform_connections.sweep_connections',connections)
    result=cycle(store,Path('.'),limit=0)
    assert result['mode']=='live' and result['attempts']==0
    assert nets[0] is nets[1] and nets[0].deadline==400
    assert visited==['boards','lists','portals','connections']
    assert store.run_deadline is None


def test_disabled_ats_never_consumes_detail_reads_or_application_attempts(store,job,monkeypatch):
    enabled={**job,'id':digest('enabled-ashby'),'url':'https://jobs.ashbyhq.com/acme/enabled',
             'host':'jobs.ashbyhq.com'}
    store.upsert_job(enabled)
    store.update_settings({'allowed_application_ats':['ashby']})
    seen=[]
    def refresh(s,rows,settings,limit):
        assert [row['id'] for row in rows]==[enabled['id']]
    monkeypatch.setattr('hireme.posting_inspection.refresh_candidates',refresh)
    class Reader:
        def __init__(self,s):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def apply(self,j,live=True):
            assert not live;seen.append(j['id']);return 'prepared'
    result=cycle(store,Path('.'),discover=False,live=False,limit=1,browser_factory=Reader)
    assert seen==[enabled['id']] and result['prepared']==1 and result['attempts']==1
    assert result['reasons']=={'ats_out_of_scope':1}
    assert not store.db.execute('SELECT 1 FROM job_holds WHERE job_id=?',(job['id'],)).fetchone()
    assert store.db.execute('SELECT status FROM jobs WHERE id=?',(job['id'],)).fetchone()[0]=='discovered'
