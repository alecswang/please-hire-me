from __future__ import annotations

import json
from bisect import bisect_right
from contextlib import ExitStack
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from .browser import Browser
from .discovery import sweep_boards,sweep_lists,sweep_portals,sweep_simplify,sweep_tech_internships
from .policy import eligible
from .util import Blocked,now
from .store import worker_lock
from .job_holds import ready, hold, clear, safe_state as safe_job_state, mail_check_failed, LEGACY_MAIL_FAILURES

# Consecutive uncertain outcomes on one ATS before that ATS sits out the
# remainder of a cycle under the posting-only uncertainty scope.
UNCERTAIN_STREAK_LIMIT=3


def _recorded_outcome(store, job_id, fallback):
    # An adapter can fail after persisting an employer response. Cleanup and
    # cancellation errors must not replace that response in counts or reports.
    row = store.db.execute('SELECT state FROM applications WHERE job_id=?', (job_id,)).fetchone()
    state = row[0] if row else None
    if state == 'submitting': return 'unknown'
    return state if state in {'confirmed', 'not_submitted', 'unknown', 'awaiting_verification'} else fallback


# Holds that almost never change: a senior or full-time posting stays out of
# scope. They rotate through their own smaller share of the backlog window so
# that holds a settings, facts or policy change can release are seen sooner.
STABLE_HOLDS=frozenset({'seniority_mismatch','fulltime_out_of_scope'})


def _rotation(ids,cursor,count):
    ids.sort();count=min(count,len(ids))
    position=bisect_right(ids,cursor or '')
    return (ids[position:position+count]+ids[:max(0,count-len(ids)+position)])[:count]


def _application_ids(store,query,selected,scope,prefer_internships=False,*,budget=None,paused_ats=()):
    """Choose this run's screening window: new postings first, then rotating holds.

    Returns (ids, excluded, deferred, cursor). ``paused_ats`` postings cannot be
    read or applied to in this run, so they are deferred instead of filling the
    window. ``cursor`` is the backlog position to record, or None.
    """
    from .application_evidence import ats_for
    priority="CASE WHEN source IN ('tech-internships:summer','simplify:internships') THEN 0 ELSE 1 END," if prefer_internships else ''
    rows=store.db.execute(query+' ORDER BY '+priority+'score DESC,first_seen DESC',selected)
    enabled=set(scope);paused=set(paused_ats)
    candidates=[];held=[];stable=[];excluded=0;waiting=0
    for row in rows:
        platform=ats_for(row['url'])
        if enabled and platform not in enabled:
            excluded+=1
        elif platform in paused:
            waiting+=1
        elif budget is not None and row['status']=='blocked':
            reason=row['hold_reason'] if 'hold_reason' in row.keys() else None
            (stable if reason in STABLE_HOLDS else held).append(row['id'])
        else:
            candidates.append(row['id'])
    if budget is None or len(candidates)+len(held)+len(stable)<=budget:
        return candidates+held+stable,excluded,waiting,None

    # New opportunities get the majority of each pass. Durable cursors let
    # unchanged holds age out of this window without losing their place.
    new_limit=budget-min(len(held)+len(stable),budget//4)
    current=candidates[:new_limit]
    remaining=budget-len(current)
    latest=store.db.execute("SELECT detail FROM events WHERE kind='screening_backlog_cursor' AND subject='worker' ORDER BY seq DESC LIMIT 1").fetchone()
    saved=json.loads(latest[0]) if latest else {}
    stable_slots=min(len(stable),remaining//4)
    volatile=_rotation(held,saved.get('job_id',''),remaining-stable_slots)
    settled=_rotation(stable,saved.get('stable_job_id',''),remaining-len(volatile))
    cursor={'job_id':volatile[-1] if volatile else saved.get('job_id',''),
            'stable_job_id':settled[-1] if settled else saved.get('stable_job_id','')}
    deferred=len(candidates)+len(held)+len(stable)-len(current)-len(volatile)-len(settled)+waiting
    return current+volatile+settled,excluded,deferred,cursor if volatile or settled else None


def _candidate_rows(store,ids):
    # Freeze the ranking via IDs. Keep only one batch of possibly large
    # posting bodies in memory and finish each SELECT before updating jobs.
    for offset in range(0,len(ids),100):
        batch=ids[offset:offset+100]
        placeholders=','.join('?' for _ in batch)
        rows={row['id']:row for row in store.db.execute(
            f'SELECT id,payload FROM jobs WHERE id IN ({placeholders})',batch)}
        for job_id in batch:
            if job_id in rows:yield rows[job_id]


def _browser_timeout(error):
    """Only the automation library's own timeout, never an arbitrary error named TimeoutError."""
    return type(error).__name__=='TimeoutError' and type(error).__module__.split('.')[0] in {'patchright','playwright'}


def cycle(store,repo,discover=True,live=True,limit=None,browser_factory=Browser,max_attempts=None,job_ids=None,requested_generation=None):
    with worker_lock(store.root):
        from .rollout import check as check_rollout
        requested_live=live
        paused_at_start=live and not store.settings()['live_enabled']
        # A normal paused schedule is a successful no-op, including after an
        # update invalidates its rollout pin. Explicit preparation and every
        # enabled run still need the current rollout checks.
        if not paused_at_start:
            live=check_rollout(store,live=live,job_ids=job_ids)
        store.recover()
        from .reports import recover_reports
        recover_reports(store)
        store.run_generation=store.control_generation() if live else None
        store.preparation_generation=(store.control_generation() if requested_generation is None else requested_generation) if not live else None
        rid=uuid.uuid4().hex; s=store.settings(); count=0; attempts=0; reasons={}; outcomes={}; start=time.monotonic();discovered_count=None;eligible_count=None
        from collections import Counter
        screening_skips=Counter();detail_reads=None;screening_deferred=0;phase_seconds={}
        focused=s['rollout_stage']=='restricted' and 'summer-internship' in s['seniority']
        store.run_deadline=start+s['cycle_timeout_seconds']
        store.active_run_id=rid
        store.prior_mail_checked=set()
        store.prior_mail_failures={}
        store.prior_mail_service_failure=None
        store.prior_mail_maintenance_scope=None
        max_attempts=min(max_attempts or s['max_attempts_per_cycle'],s['max_attempts_per_cycle'])
        store.prior_mail_check_limit=max_attempts
        store.db.execute("INSERT INTO runs(id,started,status,detail) VALUES(?,?,'running',?)",(rid,now(),json.dumps({'mode':'live' if live else 'prepare'})))
        phase_started=start

        def enter_phase(phase):
            nonlocal phase_started
            moment=time.monotonic()
            phase_started=moment
            store.db.execute("UPDATE runs SET detail=? WHERE id=?",(json.dumps({
                'mode':'live' if live else 'prepare','phase':phase,'phase_started':now(),
                'discovered':discovered_count,'eligible':eligible_count,'screening_deferred':screening_deferred,
                'phase_seconds':phase_seconds}),rid))

        def finish_phase(phase):
            phase_seconds[phase]=round(time.monotonic()-phase_started,3)

        try:
            if paused_at_start or requested_live and not s['live_enabled']:
                missing=store.missing_setup()
                if missing or not s['onboarding_complete']:
                    raise Blocked('setup_incomplete',', '.join(missing))
                raise Blocked('paused')
            from .workday_commission_state import bind_run
            bind_run(store,rid,job_ids=job_ids,live=live,discover=discover,limit=limit,
                     max_attempts=max_attempts,browser_factory=browser_factory)
            if store.missing_setup() or not s['onboarding_complete']:
                raise Blocked('setup_incomplete',', '.join(store.missing_setup()))
            store.checkpoint()
            from .storage import require_space
            try:require_space(store.root)
            except ValueError:raise Blocked('storage_low','Free disk space before starting another application batch') from None
            jobs_before=store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
            if discover:
                enter_phase('discovery')
                # Leave time to process saved candidates. Discovery has its own
                # shared budget instead of three independent long sweeps.
                from .net import Network
                discovery_deadline=min(store.run_deadline,time.monotonic()+300)
                net=Network(discovery_deadline,checkpoint=store.checkpoint)
                restricted=s['rollout_stage']=='restricted'
                if focused:
                    priority=Network(min(discovery_deadline,time.monotonic()+40),checkpoint=store.checkpoint)
                    sweep_simplify(store,priority,'internships',focused=True)
                    if time.monotonic()<discovery_deadline:
                        priority=Network(min(discovery_deadline,time.monotonic()+20),checkpoint=store.checkpoint)
                        sweep_tech_internships(store,priority)
                if restricted:
                    # Check boards that can feed this worker before broader sources
                    # consume the shared discovery budget. Leave time for lists.
                    ats=[key for name,key in (('ashby','ash'),('greenhouse','gh'),('lever','lv'))
                         if name in s['allowed_application_ats']]
                    remaining=discovery_deadline-time.monotonic()
                    if ats and remaining>0:
                        options={'prioritize_fit':True} if focused else {}
                        sweep_boards(store,repo,ats=ats,deadline_seconds=min(180,remaining),**options)
                store.checkpoint()
                if time.monotonic()<discovery_deadline:
                    if focused:sweep_lists(store,net,include_internships=False)
                    else:sweep_lists(store,net)
                store.checkpoint()
                if time.monotonic()<discovery_deadline:sweep_portals(store,net)
                store.checkpoint()
                remaining=discovery_deadline-time.monotonic()
                if not restricted and remaining>0:sweep_boards(store,repo,ats=None,deadline_seconds=remaining)
                store.checkpoint()
                if time.monotonic()<discovery_deadline:
                    from .platform_connections import sweep_connections
                    cycle_deadline=store.run_deadline
                    store.run_deadline=discovery_deadline
                    try:sweep_connections(store)
                    except Blocked as error:
                        if error.reason!='cycle_timeout' or time.monotonic()>=cycle_deadline:raise
                    finally:store.run_deadline=cycle_deadline
                finish_phase('discovery')
            discovered_count=store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]-jobs_before if discover else 0
            query=("SELECT id,url,status,(SELECT reason FROM job_holds WHERE job_id=jobs.id) AS hold_reason FROM jobs "
                   "WHERE status IN ('discovered','blocked','prepared') AND id NOT IN (SELECT job_id FROM job_decisions)")
            selected=tuple(job_ids or ())
            if selected:query+=' AND id IN ('+','.join('?' for _ in selected)+')'
            enter_phase('screening')
            budget=None if selected else max(192,min(640,24*max_attempts))
            from .discovery import workday_quiet_until
            paused_ats=('workday',) if not selected and workday_quiet_until(store) is not None else ()
            ids,excluded,screening_deferred,backlog_cursor=_application_ids(store,query,selected,s['allowed_application_ats'],focused,
                                                                            budget=budget,paused_ats=paused_ats)
            from .job_holds import upgrade_information_holds,upgrade_scope_holds
            upgrade_scope_holds(store,ids)
            upgrade_information_holds(store,ids)
            if excluded:reasons['ats_out_of_scope']=excluded
            from .application_quality import rescreen_scope
            for reason,excluded in rescreen_scope(store,_candidate_rows(store,ids),s).items():reasons[reason]=reasons.get(reason,0)+excluded
            from .posting_inspection import refresh_candidates,needs_details
            # No browser/model work occurs inside the screening transactions.
            detail_budget=2*max_attempts if focused and discover else max_attempts
            finish_phase('screening')
            enter_phase('posting_details')
            detail_reads=refresh_candidates(store,_candidate_rows(store,ids),s,0 if limit==0 else detail_budget)
            finish_phase('posting_details')
            enter_phase('ranking')
            ranked=[]
            from .application_quality import relevance
            confirmed_history=store.history_entries()
            # Screening only makes local decisions. Small bounded transactions
            # group their related writes, avoiding several SD-card fsyncs per
            # excluded job. Browser/model work remains outside transactions.
            pending=_candidate_rows(store,ids);screening_done=False
            while not screening_done:
                batch_started=time.monotonic()
                with store.transaction():
                    from .ashby_guard import screening_snapshot
                    ashby_snapshot=screening_snapshot(store)
                    for _ in range(100):
                        store.checkpoint()
                        try:row=next(pending)
                        except StopIteration:
                            screening_done=True;break
                        job=json.loads(row['payload'])
                        alias_reason=ashby_snapshot.reason(job)
                        if alias_reason:
                            screening_skips[alias_reason]+=1
                        elif needs_details(job):
                            existing=store.db.execute('SELECT reason FROM job_holds WHERE job_id=?',(job['id'],)).fetchone()
                            screening_skips[existing['reason'] if existing else 'posting_details_required']+=1
                        elif ready(store,job,ashby_snapshot=ashby_snapshot,selected_live=live and bool(selected)):
                            try:
                                store._check_budget(job,s)
                                score,evidence=eligible(job,s,store.facts())
                                score,quality=relevance(job,score,evidence,confirmed_history)
                                store.db.execute("UPDATE jobs SET score=?,reason='',status=CASE WHEN status='blocked' THEN 'discovered' ELSE status END WHERE id=? AND (score IS NOT ? OR reason!='' OR status='blocked')",(score,job['id'],score))
                                ranked.append((score,job))
                                job['_quality']=quality
                            except Blocked as e:
                                store.block(job['id'],e.reason,e.detail);hold(store,job,e.reason,e.detail,'screening');reasons[e.reason]=reasons.get(e.reason,0)+1
                                store.event('job_screening_blocked',job['id'],{'run_id':rid,'outcome':'blocked','reason':e.reason,'detail':e.detail})
                        else:
                            existing=store.db.execute('SELECT reason FROM job_holds WHERE job_id=?',(job['id'],)).fetchone()
                            screening_skips[existing['reason'] if existing else 'retained_application_or_draft']+=1
                        if time.monotonic()-batch_started>=.25:break
            from .util import application_history_keys
            unique=[];seen=set()
            for score,job in sorted(ranked,key=lambda entry:-entry[0]):
                identities=application_history_keys(job['url'],job.get('_greenhouse_internal_job_id'))
                if seen.intersection(identities):screening_skips['duplicate_listing']+=1
                else:unique.append((score,job))
                seen.update(identities)
            ranked=unique
            ats_holds=set()
            uncertain_streak={}
            from .rollout import PROBATION_ATTEMPTS,probation
            on_probation=probation(store) if live else set()
            probation_attempts={}
            if live and s['stop_on_uncertain_outcome'] and s['uncertain_stop_scope']=='ats':
                from .application_evidence import ats_for,quarantined_ats
                ats_holds=quarantined_ats(store)
                ready_ranked=[(score,job) for score,job in ranked if ats_for(job['url']) not in ats_holds]
                if len(ranked)!=len(ready_ranked):screening_skips['ats_verification_pending']+=len(ranked)-len(ready_ranked)
                ranked=ready_ranked
            eligible_count=len(ranked)
            if backlog_cursor:
                store.event('screening_backlog_cursor','worker',backlog_cursor)
            finish_phase('ranking')
            today=datetime.now(ZoneInfo(s['timezone'])).date()
            sent_today=sum(1 for r in store.db.execute("SELECT attempted FROM application_records WHERE state='confirmed'")
                          if r[0] and datetime.fromisoformat(r[0]).astimezone(ZoneInfo(s['timezone'])).date()==today)
            # A target is a ceiling on verified completions, not a quota to
            # catch up by consuming more marginal or blocked opportunities.
            target=min(s['max_per_cycle'],s['target_per_cycle'],s['max_per_day']-sent_today)
            if limit is not None:target=min(target,limit)
            if ranked and target>0:
                enter_phase('applications')
                if live:
                    from .prior_applications import advance_waiting_scan
                    advance_waiting_scan(store,(job for _,job in ranked))
                with ExitStack() as browser_lock_stack:
                    if browser_factory is Browser:
                        from .platform_browser import ConnectedBrowser
                        factory=ConnectedBrowser
                    else:factory=browser_factory
                    with ExitStack() as browser_stack:
                        browser=None
                        prepared_postings=set()
                        if not live and not selected:
                            # Reuse the requisition identity across feed aliases.
                            # Broad preparation spends its budget on new packets first.
                            prepared_postings={key for row in store.db.execute("""SELECT j.url,
                                CASE WHEN json_type(j.payload,'$._greenhouse_internal_job_id')='integer'
                                    THEN json_extract(j.payload,'$._greenhouse_internal_job_id') END AS internal_job_id
                                FROM applications a CROSS JOIN jobs j ON j.id=a.job_id WHERE a.state='prepared'""")
                                for key in application_history_keys(row['url'],row['internal_job_id'])}
                        # Failed checks rotate behind fresh candidates. Incomplete
                        # scans retain priority so they make progress next cycle.
                        failures=tuple(sorted(LEGACY_MAIL_FAILURES))
                        waiting={row['job_id']:row['updated'] for row in store.db.execute(
                            "SELECT job_id,reason,evidence,updated FROM job_holds WHERE reason LIKE 'prior_application_%' OR reason IN ("+','.join('?' for _ in failures)+')',failures)
                            if mail_check_failed(row)} if live else {}
                        if waiting:
                            from .prior_applications import require_recent_check
                            for _,job in ranked:
                                if job['id'] not in waiting:continue
                                try:require_recent_check(store,job)
                                except Exception:pass
                                else:waiting.pop(job['id'])
                        for _,job in sorted(ranked,key=lambda x:(x[1]['id'] in waiting,waiting.get(x[1]['id'],''),
                                not prepared_postings.isdisjoint(application_history_keys(
                                    x[1]['url'],x[1].get('_greenhouse_internal_job_id'))),-x[0])):
                            if count>=target or (max_attempts is not None and attempts>=max_attempts):break
                            store.checkpoint()
                            if ats_holds:
                                from .application_evidence import ats_for
                                if ats_for(job['url']) in ats_holds:
                                    screening_skips['ats_verification_pending']+=1
                                    continue
                            if live and job['host'].endswith('.myworkdayjobs.com'):
                                from .discovery import workday_backoff_until,workday_quiet_until
                                if workday_quiet_until(store) is not None:
                                    screening_skips['workday_rate_limited' if workday_backoff_until(store) is not None else 'workday_quiet']+=1
                                    continue
                            if live and on_probation:
                                from .application_evidence import ats_for
                                platform=ats_for(job['url'])
                                if platform in on_probation and probation_attempts.get(platform,0)>=PROBATION_ATTEMPTS:
                                    screening_skips['ats_probation']+=1
                                    continue
                            attempt_started=False
                            stage='screening'
                            try:
                                store.check_job_decision(job['id'])
                                store._check_budget(job,store.settings())
                                if live:
                                    stage='mail'
                                    from .prior_applications import preflight
                                    preflight(store,job)
                                stage='browser_start'
                                if browser is None:
                                    browser_lock_stack.enter_context(worker_lock(store.root,'browser'))
                                    browser=browser_stack.enter_context(factory(store))
                                attempts+=1
                                attempt_started=True
                                if live and on_probation:
                                    from .application_evidence import ats_for
                                    platform=ats_for(job['url'])
                                    if platform in on_probation:probation_attempts[platform]=probation_attempts.get(platform,0)+1
                                store.event('application_started',job['id'],{'run_id':rid,'attempt':attempts,'company':job['company'],'title':job['title'],'quality':job.pop('_quality',{})})
                                outcome=browser.apply(job,live=live)
                                if live and outcome=='confirmed' and _recorded_outcome(store,job['id'],None)!='confirmed':
                                    raise Blocked('confirmation_missing','The adapter returned success without a confirmed application record; review the employer result before retrying')
                                clear(store,job['id'])
                                outcomes[outcome]=outcomes.get(outcome,0)+1
                                store.event('application_finished',job['id'],{'run_id':rid,'outcome':outcome})
                                store.db.execute('UPDATE jobs SET status=? WHERE id=? AND id NOT IN (SELECT job_id FROM job_decisions)',(outcome,job['id']))
                                if outcome=='confirmed' or not live and outcome=='prepared':count+=1
                            except Blocked as e:
                                if not attempt_started:
                                    if stage=='browser_start':raise
                                    reasons[e.reason]=reasons.get(e.reason,0)+1
                                    if e.reason in ('paused','cycle_timeout'):raise
                                    if e.reason=='prior_application_check_budget':break
                                    store.block(job['id'],e.reason,e.detail);hold(store,job,e.reason,e.detail,'screening')
                                    store.event('job_screening_blocked',job['id'],{'run_id':rid,'outcome':'blocked','reason':e.reason,'detail':e.detail})
                                    continue
                                outcome=_recorded_outcome(store,job['id'],'blocked')
                                if outcome!='blocked':outcomes[outcome]=outcomes.get(outcome,0)+1
                                if live and outcome=='confirmed':count+=1
                                store.event('application_finished',job['id'],{'run_id':rid,'outcome':outcome,'reason':e.reason,'detail':e.detail})
                                if e.reason=='model_budget_exhausted' and safe_job_state(store,job['id']):
                                    store.block(job['id'],e.reason,e.detail);hold(store,job,e.reason,e.detail)
                                if e.reason in ('paused','cycle_timeout','model_budget_exhausted','provider_rate_limited'):raise
                                reasons[e.reason]=reasons.get(e.reason,0)+1
                                if safe_job_state(store,job['id']):
                                    store.block(job['id'],e.reason,e.detail);hold(store,job,e.reason,e.detail)
                            except Exception as e:
                                if not attempt_started:
                                    # Startup is a batch failure, not a per-job
                                    # browser outcome. Preserve its original
                                    # propagation and sanitized run reporting.
                                    if stage=='browser_start':raise
                                    store.checkpoint()
                                    reason='prior_application_mail_unavailable' if stage=='mail' else 'browser_error'
                                    reasons[reason]=reasons.get(reason,0)+1
                                    store.block(job['id'],reason,type(e).__name__);hold(store,job,reason,stage='screening')
                                    store.event('job_screening_blocked',job['id'],{'run_id':rid,'outcome':'blocked','reason':reason,'error':type(e).__name__})
                                    continue
                                # Browser call logs can contain filled values, signed
                                # URLs and credentials. Persist the failure category,
                                # never arbitrary exception text (also used in mail).
                                outcome=_recorded_outcome(store,job['id'],'error')
                                if outcome!='error':outcomes[outcome]=outcomes.get(outcome,0)+1
                                if live and outcome=='confirmed':count+=1
                                store.event('application_finished',job['id'],{'run_id':rid,'outcome':outcome,'error':type(e).__name__})
                                # Record the known outcome before cancellation can
                                # stop this run, including a pause during readback.
                                store.checkpoint()
                                # A browser timeout before any submit intent (for example
                                # when the host sleeps mid-form) sent no application; it
                                # retries on the bounded transient schedule. safe_state
                                # and ready() still exclude uncertain drafts and outcomes.
                                reason='browser_timeout' if _browser_timeout(e) else 'browser_error'
                                reasons[reason]=reasons.get(reason,0)+1
                                if safe_job_state(store,job['id']):
                                    store.block(job['id'],reason,type(e).__name__);hold(store,job,reason,type(e).__name__)
                            state=_recorded_outcome(store,job['id'],None) if live else None
                            if state=='unknown':
                                from .application_evidence import reconcile_unknowns
                                pending=store.db.execute("SELECT id FROM applications WHERE job_id=? AND state='unknown'",(job['id'],)).fetchone()
                                if pending:
                                    try:reconcile_unknowns(store,attempt_id=pending['id'])
                                    except Exception as error:
                                        store.event('application_reconciliation_failed',pending['id'],{'type':type(error).__name__})
                                    state=_recorded_outcome(store,job['id'],None)
                                    if state in {'confirmed','not_submitted'}:
                                        if outcomes.get('unknown'):
                                            outcomes['unknown']-=1
                                            if not outcomes['unknown']:del outcomes['unknown']
                                        outcomes[state]=outcomes.get(state,0)+1
                                        if state=='confirmed':count+=1
                            if state=='confirmed':
                                from .application_evidence import ats_for
                                uncertain_streak.pop(ats_for(job['url']),None)
                            current_policy=store.settings() if state in {'unknown','awaiting_verification'} else None
                            if current_policy and current_policy['stop_on_uncertain_outcome']:
                                scope=current_policy['uncertain_stop_scope']
                                from .application_evidence import ats_for
                                platform=ats_for(job['url'])
                                attempt=store.db.execute('SELECT id FROM applications WHERE job_id=? AND state=?',(job['id'],state)).fetchone()
                                if scope in {'ats','posting'} and attempt and platform in {'ashby','greenhouse','lever','workday'}:
                                    if scope=='ats':
                                        store.event('ats_application_quarantined',attempt['id'],{'ats':platform})
                                        ats_holds.add(platform)
                                        continue
                                    # The retained attempt already holds this posting
                                    # permanently (never retried). Other postings
                                    # continue; a run of uncertain outcomes on one
                                    # ATS pauses that ATS for the rest of this cycle
                                    # only, so a systemic break cannot spend the
                                    # backlog.
                                    uncertain_streak[platform]=uncertain_streak.get(platform,0)+1
                                    store.event('uncertain_posting_held',attempt['id'],
                                                {'ats':platform,'state':state,'consecutive':uncertain_streak[platform]})
                                    if uncertain_streak[platform]>=UNCERTAIN_STREAK_LIMIT:
                                        store.event('ats_cycle_paused',platform,{'reason':'consecutive_uncertain_outcomes',
                                                                                 'count':uncertain_streak[platform],'run_id':rid})
                                        ats_holds.add(platform)
                                    continue
                                store.update_settings({'live_enabled':False})
                                store.event('restricted_worker_stopped',job['id'],{'reason':'uncertain_outcome'})
                                raise Blocked('uncertain_outcome_stop','Automatic applications paused after an unverified outcome')
                finish_phase('applications')
            store.checkpoint()
            detail=json.dumps({'target':target,'attempts':attempts,'outcomes':outcomes,'confirmed':count if live else 0,'prepared':count if not live else 0,'shortfall':max(0,target-count),'reasons':reasons,'mode':'live' if live else 'prepare','discovered':discovered_count,'eligible':eligible_count,'detail_reads':detail_reads,'screening_skips':dict(screening_skips),'screening_deferred':screening_deferred,'phase_seconds':phase_seconds})
            store.db.execute("UPDATE runs SET finished=?,status='finished',submitted=?,detail=? WHERE id=?",(now(),count if live else 0,detail,rid))
            return json.loads(detail)
        except Exception as e:
            store.recover()
            status='paused' if isinstance(e,Blocked) and e.reason=='paused' else 'blocked'
            reason=str(e) if isinstance(e,Blocked) else type(e).__name__
            store.db.execute("UPDATE runs SET finished=?,status=?,submitted=?,detail=? WHERE id=?",(now(),status,count if live else 0,json.dumps({'confirmed':count if live else 0,'prepared':count if not live else 0,'attempts':attempts,'outcomes':outcomes,'reason':reason,'reasons':reasons,'mode':'live' if live else 'prepare','discovered':discovered_count,'eligible':eligible_count,'detail_reads':detail_reads,'screening_skips':dict(screening_skips),'screening_deferred':screening_deferred,'phase_seconds':phase_seconds}),rid))
            raise
        finally:
            store.run_generation=None
            store.preparation_generation=None
            store.run_deadline=None
            store.active_run_id=None
            store.prior_mail_checked=None
            store.prior_mail_failures=None
            store.prior_mail_service_failure=None
            store.prior_mail_maintenance_scope=None
            try:
                from .reports import queue_report,flush_reports
                queue_report(store,rid)
                if live:flush_reports(store)
            except Exception as e:
                store.event('batch_report_failed',rid,{'reason':getattr(e,'reason',type(e).__name__)})
            if live and store.settings()['gmail_feedback']:
                try:
                    from .recruiting_feedback import sync
                    store.event('recruiting_feedback_sync',rid,sync(store))
                except Exception as error:
                    store.event('recruiting_feedback_sync_failed',rid,{'reason':getattr(error,'reason',type(error).__name__)})


def daemon(store,repo):
    # Only one scheduling loop per shared identity ledger, including across clones.
    with worker_lock(store.root,'scheduler'):
        while True:
            try:cycle(store,repo)
            except Blocked as e:store.event('cycle_blocked','scheduler',{'reason':e.reason,'detail':e.detail})
            except Exception as e:store.event('cycle_failed','scheduler',{'type':type(e).__name__})
            seconds=store.settings()['schedule_hours']*3600
            for _ in range(seconds):time.sleep(1)
