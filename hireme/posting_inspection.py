"""Anonymous, read-only employer detail checks before application selection."""
from __future__ import annotations

import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .util import Blocked,canonical_url,now


WORKDAY_READ_SPACING=20
CHALLENGED="Workday's edge challenged the automated browser"


def _wait(store,seconds):
    deadline=time.monotonic()+max(0,seconds)
    while time.monotonic()<deadline:
        store.checkpoint();time.sleep(min(1,deadline-time.monotonic()))


def needs_details(job):
    text=job.get('description','').strip()
    if not text or re.fullmatch(r'Sponsorship:[^\n]*',text):return True
    tokens=lambda value:set(re.findall(r'[a-z0-9+#]+',value.casefold()))
    metadata=tokens(' '.join(str(job.get(key,'')) for key in ('title','location','company')))
    metadata.update({'back','to','all','jobs','apply','for','this','job','at','share'})
    return bool(tokens(text)) and tokens(text)<=metadata


def greenhouse_discovery_read(job):
    return (job.get('source','') in {'simplify:internships','simplify:new-grad','tech-internships:summer'} and job.get('host') in {
        'job-boards.greenhouse.io','job-boards.eu.greenhouse.io'}
        and re.fullmatch(r'/[A-Za-z0-9_-]+/jobs/\d+/?',urlsplit(job['url']).path) is not None)


def inspect(store,job):
    from .ats_adapters import adapter_for
    adapter=adapter_for(job)
    public=getattr(adapter,'public_posting',None)
    if greenhouse_discovery_read(job):
        public=getattr(adapter,'read_discovered_posting',None)
    if public:
        official=public(job,checkpoint=store.checkpoint,deadline=getattr(store,'run_deadline',None))
        if official:
            store.checkpoint()
            return {**official,'_employer_posting_read':now()}
    workday=job['host'].endswith('.myworkdayjobs.com')
    navigation,text=((job['url'],None) if workday else
                     adapter.navigation(job,checkpoint=store.checkpoint,deadline=getattr(store,'run_deadline',None)))
    if not text:
        from .browser import Browser
        from .browser_agent_protocol import read_request
        from .browser_observation import observe
        class AnonymousStore:
            def settings(self):return {**store.settings(),'headless':True,'human_verification_wait_seconds':0,'human_verification_handoff':False}
            def __getattr__(self,name):return getattr(store,name)
        # A disposable profile cannot attach personal tabs or applicant sessions.
        with tempfile.TemporaryDirectory(prefix='.hireme-posting-read-',dir=store.root.parent) as directory:
            reader=Browser(AnonymousStore());reader.profile_directory=directory
            reader.current_host=job['host'];reader.preparing=True
            with reader:
                reader.context.unroute('**/*')
                def readonly(route):
                    if not read_request(route.request):return route.abort()
                    if workday:
                        from urllib.parse import urlsplit
                        from .net import public_host
                        from .workday_site import asset_read
                        parsed=urlsplit(route.request.url)
                        if asset_read(job['host'],route.request):
                            return route.continue_() if public_host(parsed.hostname) else route.abort()
                    reader._route(route)
                reader.context.route('**/*',readonly)
                loaded=reader.page.goto(navigation,wait_until='domcontentloaded',timeout=45000)
                if workday and loaded is not None and (loaded.status==429 or (loaded.headers or {}).get('cf-mitigated')=='challenge'):
                    # Workday's edge throttles by client address. Never wait
                    # out or answer its challenge; stop all Workday reads.
                    if loaded.status==429:
                        raise Blocked('workday_rate_limited','Workday is rate limiting this connection (HTTP 429 on the posting page); no request is retried')
                    raise Blocked('workday_rate_limited',CHALLENGED+' (posting page); no request is retried')
                if job['host'].endswith('.myworkdayjobs.com'):
                    from .workday_browser_posting import verified_posting
                    job=verified_posting(reader.page,job,store.checkpoint)
                    text=job['description']
                else:
                    reader.page.wait_for_function('()=>document.body&&document.body.innerText.trim().length>0',timeout=20000)
                    if canonical_url(reader.page.url)!=canonical_url(navigation):raise Blocked('posting_changed_review','The public posting moved to a different destination')
                    view=observe(reader.page);normalize=lambda value:' '.join(value.casefold().split())
                    if normalize(job['title']) not in {normalize(title) for title in view['headings']}:
                        # The official Ashby board is authoritative: a posting
                        # it no longer lists has closed, and an unreadable board
                        # is retried later instead of waiting on a review.
                        listing=getattr(adapter,'listing',None)
                        if listing=='absent':
                            raise Blocked('expired_posting','The employer no longer lists this Ashby posting')
                        if listing=='unavailable':
                            raise Blocked('posting_fetch_failed','The official Ashby board was unavailable')
                        raise Blocked('posting_changed_review','The public employer page did not verify the saved title')
                    text=adapter.posting_text(view['text'],page=reader.page)
    if not isinstance(text,str) or not text.strip():raise Blocked('posting_fetch_failed','The public posting body is unavailable')
    store.checkpoint()
    return {**job,'description':text,'_employer_posting_read':now()}


def refresh_candidates(store,rows,settings,limit):
    """Details reads are bounded separately and never count as applications."""
    import json
    from .ats_adapters import GreenhouseAdapter
    from .job_holds import ready,hold,pending_write_jobs
    from .ashby_guard import screening_snapshot
    from .policy import check_degree,employment_kind,listing_scope
    from .retry_authorization import safe_state
    read=0
    ashby_snapshot=screening_snapshot(store)
    pay_checked_after=(datetime.now(timezone.utc)-timedelta(hours=12)).isoformat()
    pending_writes=pending_write_jobs(store)
    from .discovery import record_workday_rate_limit,workday_quiet_until
    workday_paused=workday_quiet_until(store) is not None
    last_workday_read=None
    for row in rows:
        if read>=limit:break
        job=json.loads(row['payload'])
        workday=job['host'].endswith('.myworkdayjobs.com')
        if workday_paused and workday:continue
        stale=(job['host']=='jobs.ashbyhq.com' and store.db.execute(
            "SELECT 1 FROM job_holds WHERE job_id=? AND reason='posting_changed_review'",(job['id'],)).fetchone())
        if not (needs_details(job) or stale):
            # The ordinary eligibility pass already checked public listing text.
            # Read a separate rate disclosure only for a matching part-time role
            # held at screening by the applicant's hourly floor.
            if (settings['min_hourly_usd'] and job.get('source','').startswith('gh:')
                    and (job.get('_greenhouse_form_pay_checked') or '') < pay_checked_after
                    and employment_kind(job)=='part-time' and job['id'] not in pending_writes
                    and store.db.execute("""SELECT 1 FROM job_holds WHERE job_id=? AND reason='compensation_unknown'
                        AND category='eligibility' AND json_extract(evidence,'$.stage')='screening'""",(job['id'],)).fetchone()
                    and safe_state(store,job['id'])):
                store.checkpoint();read+=1
                try:
                    verified=GreenhouseAdapter().read_discovered_posting(job, form_pay=True,
                        checkpoint=store.checkpoint, deadline=getattr(store,'run_deadline',None))
                except Blocked as error:
                    if error.reason in {'paused','cycle_timeout'}:raise
                    store.event('posting_details_unavailable',job['id'],{'reason':error.reason})
                else:
                    if verified:
                        store.upsert_job({**verified,'_employer_posting_read':now()})
                        store.event('posting_details_read',job['id'],{'run_id':store.active_run_id,'source':'anonymous_employer_form_pay'})
            continue
        if not ready(store,job,ashby_snapshot=ashby_snapshot):continue
        try:
            listing_scope(job,settings,metadata=True)
            check_degree(job,store.facts(),title_only=True)
        except Blocked:continue
        if workday:
            # Space Workday reads apart; each loads a page and its API record.
            if last_workday_read is not None:
                _wait(store,last_workday_read+WORKDAY_READ_SPACING-time.monotonic())
            last_workday_read=time.monotonic()
        store.checkpoint();read+=1
        try:
            verified=inspect(store,job)
            store.upsert_job(verified)
            store.event('posting_details_read',job['id'],{'run_id':store.active_run_id,'source':'anonymous_employer_read'})
        except Blocked as error:
            if error.reason in {'paused','cycle_timeout'}:raise
            if error.reason=='workday_rate_limited':
                # Held as a transient read failure; the shared backoff decides
                # when any Workday tenant is contacted again.
                record_workday_rate_limit(store,'posting_details',
                    'challenge' if (error.detail or '').startswith(CHALLENGED) else 'http_429');workday_paused=True
                store.block(job['id'],'posting_fetch_failed',error.detail);hold(store,job,'posting_fetch_failed',error.detail,'screening')
                continue
            store.block(job['id'],error.reason,error.detail);hold(store,job,error.reason,error.detail,'screening')
        except Exception as error:
            store.checkpoint()
            store.block(job['id'],'posting_fetch_failed',type(error).__name__)
            hold(store,job,'posting_fetch_failed',stage='screening')
    return read
