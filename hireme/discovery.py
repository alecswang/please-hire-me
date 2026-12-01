from __future__ import annotations

import concurrent.futures
import html
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from .net import Network,SafeRedirect
from .util import canonical_url,digest,now,Blocked

ATS_HOSTS={"jobs.ashbyhq.com","boards.greenhouse.io","job-boards.greenhouse.io","boards.eu.greenhouse.io",
 "job-boards.eu.greenhouse.io","jobs.lever.co","jobs.eu.lever.co","apply.workable.com","jobs.smartrecruiters.com"}
PORTAL_HOSTS={"www.amazon.jobs","amazon.jobs","www.google.com","www.deshaw.com","apply.deshaw.com",
 "careers.twosigma.com","bloomberg.avature.net","apply.careers.microsoft.com","careers.qualcomm.com",
 "explore.jobs.netflix.net","career.mlp.com","careers.amd.com","careers-amd.icims.com","jobs.uber.com",
 "www.rentec.com","jobs.apple.com","nvidia.wd5.myworkdayjobs.com","salesforce.wd12.myworkdayjobs.com",
 "intel.wd1.myworkdayjobs.com","arrowstreetcapital.wd5.myworkdayjobs.com","gresearch.wd103.myworkdayjobs.com"}


def posting(url,company,title,location,source,description="",**extra):
    url=canonical_url(url); host=urlsplit(url).hostname
    if host not in ATS_HOSTS|PORTAL_HOSTS:
        from .workday_site import is_workday_url
        if not is_workday_url(url):raise ValueError("Unapproved application host")
    if not all(isinstance(x,str) and x.strip() for x in (company,title)):
        raise ValueError("Invalid company/title")
    # Req URL, not title or slug guesses, is the durable identity. Alias URLs can be explicitly reconciled.
    return {"id":digest(url),"url":url,"host":host,"company":company[:200],"title":title[:500],
            "location":location[:1000],"source":source,"description":html.unescape(re.sub(r"<[^>]+>"," ",description))[:100000],**extra}


def board_sources(repo,ats=None,limit=None,store=None):
    from .resources import discovery_text
    slugs=set()
    for line in discovery_text(repo,'boards.md').splitlines():
        if line.startswith("|"):
            slugs.update(re.findall(r"`([A-Za-z0-9._-]+)`",line))
    for line in discovery_text(repo,'slug-candidates.txt').splitlines():
        if re.fullmatch(r"[A-Za-z0-9._-]{1,100}",line.strip()): slugs.add(line.strip())
    if store:
        for row in store.db.execute("SELECT url FROM jobs"):
            p=urlsplit(row[0]);parts=p.path.strip("/").split("/")
            if p.hostname in ATS_HOSTS and parts and re.fullmatch(r"[A-Za-z0-9._-]{1,100}",parts[0]):slugs.add(parts[0])
    if limit: slugs=set(sorted(slugs)[:limit])
    return [(a,s) for s in sorted(slugs) for a in (ats or ("ash","gh","lv"))]


def probe(net,ats,slug):
    out=[]
    if ats=="ash":
        from .ats_adapters import ashby_remote_location
        from .compensation import ashby_base_pay
        d=net.json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
        for j in d.get("jobs",[]):
            if not j.get("isListed",True): continue
            locations=[j,*j.get('secondaryLocations',[])]
            parts=[];countries=[]
            for location in locations:
                address=(location.get('address') or {}).get('postalAddress') or {}
                country=address.get('addressCountry','')
                country={'US':'United States','CA':'Canada','GB':'United Kingdom'}.get(country,country)
                parts.extend(x for x in (location.get('location',''),address.get('addressRegion',''),country) if isinstance(x,str) and x)
                countries.append(country)
            location=ashby_remote_location(j,'; '.join(dict.fromkeys(parts)))
            out.append(posting(j["jobUrl"],slug,j["title"],location,f"ash:{slug}",j.get("descriptionPlain", ""),
                               compensation=ashby_base_pay(j.get('compensation')),
                               **({'employment_countries':list(dict.fromkeys(countries))} if all(countries) else {}),
                               **({'employment_type':j['employmentType']} if isinstance(j.get('employmentType'),str) else {})))
    elif ats=="gh":
        from .ats_adapters import greenhouse_posting_location,greenhouse_posting_text
        from .util import application_identity
        d=net.json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
        for j in d.get("jobs",[]):
            url=j["absolute_url"]
            if urlsplit(url).hostname not in ATS_HOSTS:
                # The official board API identifies the same requisition even when its
                # public link points at a custom careers website.
                if not str(j.get("id","")).isdigit(): raise ValueError("Invalid Greenhouse requisition ID")
                url=f"https://job-boards.greenhouse.io/{slug}/jobs/{j['id']}"
            content = greenhouse_posting_text(j.get("content", ""))
            exact=application_identity(url)==('job-boards.greenhouse.io',slug,str(j.get('id','')))
            out.append(posting(url,slug,j["title"],greenhouse_posting_location(j,content),f"gh:{slug}",content,
                               _greenhouse_internal_job_id=j.get('internal_job_id') if exact else None))
    elif ats=="lv":
        from .ats_adapters import lever_posting_text
        d=net.json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
        if not isinstance(d,list): raise ValueError("Invalid Lever response")
        for j in d:
            sr=j.get("salaryRange") or {}
            comp={"min":sr.get("min"),"max":sr.get("max"),"currency":sr.get("currency"),"period":sr.get("interval")} if sr else None
            location=j.get("categories",{}).get("location", "")
            country=j.get('country')
            country={'US':'United States','CA':'Canada','GB':'United Kingdom'}.get(country) if isinstance(country,str) else None
            if country:
                location='; '.join(part for part in (location,country) if part)
            out.append(posting(j.get("hostedUrl") or j["applyUrl"],slug,j["text"],location,f"lv:{slug}",lever_posting_text(j),compensation=comp,
                               **({'employment_type':j['categories']['commitment']} if isinstance(j.get('categories',{}).get('commitment'),str) else {})))
    elif ats=="sr":
        offset=0
        while offset<1000:
            d=net.json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={offset}")
            for j in d.get("content",[]):
                loc=j.get("location") or {}
                out.append(posting(f"https://jobs.smartrecruiters.com/{slug}/{j['id']}",slug,j["name"],"; ".join(str(loc.get(k) or "") for k in ("city","region","country")),f"sr:{slug}"))
            if len(d.get("content",[]))<100: break
            offset+=100
    elif ats=="wk":
        d=net.json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true")
        for j in d.get("jobs",[]):
            out.append(posting(j.get("url") or j["application_url"],slug,j["title"],"; ".join(str(j.get(k) or "") for k in ("city","state","country")),f"wk:{slug}",(j.get("description") or "")+" "+(j.get("requirements") or "")))
    else: raise ValueError("Unsupported ATS")
    return out


def _source_failure(error):
    """Fixed diagnostics: response bodies, signed URLs and headers stay private."""
    if isinstance(error, HTTPError):
        code=error.code
        kind=('not_found' if code in {404,410} else 'rate_limited' if code==429
              else 'upstream_unavailable' if 500<=code<600 else 'access_review')
        return kind, f'{kind.replace("_", " ").capitalize()} (HTTP {code})', code
    if isinstance(error, (TimeoutError, URLError, ConnectionError)):
        return 'connection_failed', 'Source connection did not complete', None
    if isinstance(error, BaseException) and not isinstance(error, Blocked):
        return 'source_changed', type(error).__name__, None
    return 'review', str(error or '')[:500], None


def source_result(store,sid,jobs=None,error=None):
    previous=store.db.execute('SELECT payload FROM sources WHERE id=?',(sid,)).fetchone()
    try:previous=json.loads(previous['payload']) if previous else {}
    except (ValueError,TypeError):previous={}
    if not isinstance(previous,dict):previous={}
    checked=time.time()
    payload={'jobs':len(jobs or []),'last_success':previous.get('last_success')}
    if error:
        kind,message,code=_source_failure(error)
        failures=previous.get('failure_count',0)
        failures=min(failures+1,100) if type(failures) is int and failures>=0 else 1
        delay=(7*86400 if kind=='not_found' else 86400 if kind=='access_review'
               else min(21600,900*2**min(failures-1,5)))
        if kind=='rate_limited':
            try:delay=max(delay,min(86400,max(0,int(error.headers.get('Retry-After','0')))))
            except (ValueError,TypeError,AttributeError):pass
        payload.update(failure_kind=kind,http_status=code,failure_count=failures,next_check=checked+delay)
        error=message
    else:
        payload.update(failure_count=0,next_check=checked+6*3600,last_success=now())
    # Full snapshots eliminate lossy global timestamp watermarks; partial failures keep existing jobs.
    if jobs is not None:
        from .policy import listing_scope
        from .job_holds import hold,clear,safe_state,category,dependency,pending_write_jobs,UNCERTAIN_WRITE_REASONS
        pending_writes=pending_write_jobs(store)
        scope_reasons={'seniority_mismatch','role_mismatch','internship_out_of_scope','fulltime_out_of_scope','parttime_out_of_scope'}
        pending=iter(jobs);done=False
        while not done:
            started=time.monotonic()
            with store.transaction():
                settings=store.settings()
                for _ in range(100):
                    store.checkpoint()
                    try:job=next(pending)
                    except StopIteration:
                        done=True;break
                    key=store.upsert_job(job)
                    job=json.loads(store.db.execute('SELECT payload FROM jobs WHERE id=?',(key,)).fetchone()[0])
                    # Recorded outcomes and manual decisions remain authoritative.
                    if safe_state(store,key) and not store.db.execute('SELECT 1 FROM job_decisions WHERE job_id=?',(key,)).fetchone():
                        if key in pending_writes:continue
                        try:listing_scope(job,settings,metadata=True)
                        except Blocked as exclusion:
                            previous=store.db.execute('SELECT * FROM job_holds WHERE job_id=?',(key,)).fetchone()
                            if previous and previous['reason'] in UNCERTAIN_WRITE_REASONS:continue
                            saved=store.db.execute('SELECT status,reason FROM jobs WHERE id=?',(key,)).fetchone()
                            reason=exclusion.reason+(': '+exclusion.detail if exclusion.detail else '')
                            unchanged=(previous and previous['reason']==exclusion.reason
                                and previous['category']==category(exclusion.reason)
                                and previous['dependency']==dependency(store,job,previous['category'],exclusion.reason)
                                and saved['status']=='blocked' and saved['reason']==reason)
                            # A source refresh is an observation, not another
                            # application attempt. Keep unchanged holds and their
                            # original evidence without growing the event journal.
                            if not unchanged:
                                store.block(key,exclusion.reason,exclusion.detail)
                                hold(store,job,exclusion.reason,exclusion.detail,'discovery')
                        else:
                            previous=store.db.execute('SELECT reason FROM job_holds WHERE job_id=?',(key,)).fetchone()
                            if previous and previous['reason'] in scope_reasons:
                                clear(store,key)
                                store.db.execute("UPDATE jobs SET status='discovered',reason='' WHERE id=? AND status='blocked'",(key,))
                    if time.monotonic()-started>=.25:break
    store.db.execute("INSERT INTO sources VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,checked=excluded.checked,error=excluded.error,payload=excluded.payload",
                     (sid,"error" if error else "ok",now(),str(error or "")[:500],json.dumps(payload)))
    results=getattr(store,'discovery_results',None)
    if results is not None:results[sid]='error' if error else 'ok'


def sweep_boards(store,repo,ats=None,limit=None,deadline_seconds=1800,*,prioritize_fit=False):
    deadline=time.monotonic()+deadline_seconds
    sources=board_sources(repo,ats,limit,store)
    checks={r['id']:dict(r) for r in store.db.execute('SELECT * FROM sources')}
    current=time.time()
    def due(source):
        row=checks.get(':'.join(source))
        if not row:return True
        try:retry=json.loads(row['payload']).get('next_check')
        except (ValueError,TypeError,AttributeError):retry=None
        return not isinstance(retry,(int,float)) or retry<=current
    sources=[source for source in sources if due(source)]
    # Revisit working boards before speculative slug probes. Rotate within each
    # group by age, so a large candidate list cannot starve known good sources.
    sources.sort(key=lambda x:(0 if checks.get(':'.join(x),{}).get('status')=='ok' else 1,
                              checks.get(':'.join(x),{}).get('checked','')))
    if prioritize_fit:
        from .util import application_identity
        prefixes={'ashby':'ash','job-boards.greenhouse.io':'gh','jobs.lever.co':'lv'}
        rows=store.db.execute("SELECT url FROM jobs WHERE score>=? AND lower(title) LIKE '%intern%' "
                              'ORDER BY score DESC,first_seen DESC LIMIT 200',(store.settings()['min_fit_score'],))
        preferred=set()
        for row in rows:
            identity=application_identity(row['url'])
            if identity[0] in prefixes:preferred.add((prefixes[identity[0]],identity[1]))
        # Give recently useful employers one small head start and keep the
        # existing rotation for the rest of the discovery budget.
        first=[source for source in sources if source in preferred][:12]
        first_set=set(first)
        sources=first+[source for source in sources if source not in first_set]
    net=Network(deadline)
    n=0
    with concurrent.futures.ThreadPoolExecutor(max_workers=store.settings()["discovery_workers"]) as pool:
        for offset in range(0,len(sources),store.settings()["discovery_workers"]):
            store.checkpoint()
            if time.monotonic()>net.deadline: break
            batch={pool.submit(probe,net,a,s):(a,s) for a,s in sources[offset:offset+store.settings()["discovery_workers"]]}
            for future in concurrent.futures.as_completed(batch):
                store.checkpoint()
                sid=":".join(batch[future])
                try:
                    jobs=future.result(); source_result(store,sid,jobs); n+=len(jobs)
                except Exception as e: source_result(store,sid,error=e)
    return n


def sweep_simplify(store,net,name,*,focused=False):
    repos={'new-grad':'New-Grad-Positions','internships':'Summer2027-Internships'}
    store.checkpoint()
    sid='simplify:'+name
    settings=store.settings() if focused else None
    from .application_evidence import ats_for
    from .policy import listing_scope
    try:
        data=net.json(f"https://raw.githubusercontent.com/SimplifyJobs/{repos[name]}/dev/.github/scripts/listings.json")
        jobs=[]
        for row in data:
            if not row.get('active') or not row.get('is_visible',True):continue
            try:
                job=posting(row['url'],row['company_name'],row['title'],'; '.join(row.get('locations') or []),sid,
                            '',terms=row.get('terms') or [],sponsorship_metadata=str(row.get('sponsorship') or ''))
                if settings:
                    if ats_for(job['url']) not in settings['allowed_application_ats']:continue
                    listing_scope(job,settings,metadata=True)
            except (ValueError,KeyError,TypeError,Blocked):continue
            jobs.append(job)
        source_result(store,sid,jobs)
    except Blocked as error:
        if error.reason in {'paused','cycle_timeout'}:raise
        source_result(store,sid,error=error)
    except Exception as error:source_result(store,sid,error=error)


def sweep_tech_internships(store,net):
    """Use public employer links as leads, and verify all posting details downstream."""
    from .application_evidence import ats_for
    from .policy import check_degree,listing_scope
    from .util import application_identity

    source='tech-internships:summer'
    settings=store.settings()
    facts=store.facts()
    try:
        data=net.json('https://zshah101.github.io/Automated-List-Of-Summer-2027-and-Fall-2026-Tech-Internships/api/jobs.json')
        if not isinstance(data,dict) or not isinstance(data.get('jobs'),list):
            raise ValueError('Internship feed response is not recognized')
        jobs={}
        for row in data['jobs']:
            store.checkpoint()
            if (not isinstance(row,dict) or row.get('category') not in {'Software','Data & ML/AI','Security'}
                    or row.get('program')!='Internship'):continue
            season=row.get('season') if row.get('season_inferred') is False else None
            try:
                job=posting(row['url'],row['company'],row['title'],row.get('location') or '',source,
                            terms=[season] if isinstance(season,str) else [])
                identity=application_identity(job['url'])
                if identity[0]=='url' or ats_for(job['url']) not in settings['allowed_application_ats']:continue
                listing_scope(job,settings,metadata=True)
                check_degree(job,facts,title_only=True)
            except (KeyError,ValueError,TypeError,Blocked):continue
            jobs.setdefault(identity,job)
        source_result(store,source,list(jobs.values()))
    except Blocked as error:
        if error.reason in {'paused','cycle_timeout'}:raise
        source_result(store,source,error=error)
    except Exception as error:source_result(store,source,error=error)


def sweep_lists(store,net=None,*,include_internships=True):
    import http.cookiejar
    import urllib.request
    net=net or Network(time.monotonic()+600,checkpoint=store.checkpoint)
    if include_internships:sweep_simplify(store,net,'internships')
    sweep_simplify(store,net,'new-grad')
    boards=(("a16z","portfoliojobs.a16z.com","andreessen-horowitz"),("Sequoia","jobs.sequoiacap.com","sequoia-capital"),
        ("Lightspeed","jobs.lsvp.com","lightspeed"),("Kleiner Perkins","jobs.kleinerperkins.com","kleiner-perkins"),
        ("GV","jobs.gv.com","gv"),("Bessemer","jobs.bvp.com","bessemer-ventures"))
    for label,host,board in boards:
        store.checkpoint()
        sid="consider:"+label; jobs=[]
        try:
            jar=http.cookiejar.CookieJar()
            op=urllib.request.build_opener(SafeRedirect(),urllib.request.HTTPCookieProcessor(jar),urllib.request.HTTPSHandler(context=net.context))
            page=net.fetch(f"https://{host}/jobs",opener=op)
            token=re.search(r'"csrfToken":"([^"]+)"',page)
            if not token: raise ValueError("CSRF token missing; source changed")
            seq=None
            for _ in range(20):
                store.checkpoint()
                body={"meta":{"size":100,**({"sequence":seq} if seq else {})},"board":{"id":board,"isParent":True},"query":{},"grouped":False}
                d=json.loads(net.fetch(f"https://{host}/api-boards/search-jobs",body,{"x-csrf-token":token[1]},op))
                for j in d.get("jobs") or []:
                    try:
                        sal=j.get("salary") or {}; period=(sal.get("period") or {}).get("value")
                        jobs.append(posting(j.get("applyUrl") or j["url"],j["companyName"],j["title"],"; ".join(j.get("locations") or []),sid,
                           j.get("description") or "",min_years=j.get("minYearsExp"),compensation={"min":sal.get("minValue"),"max":sal.get("maxValue"),"period":period,"currency":sal.get("currency")}))
                    except (ValueError,KeyError,TypeError): continue
                # Persist every page, even if the next page fails.
                source_result(store,sid,jobs); jobs=[]
                next_seq=(d.get("meta") or {}).get("sequence")
                if not next_seq or next_seq==seq or not d.get("jobs"): break
                seq=next_seq
        except Blocked as e:
            if e.reason=="paused":raise
            source_result(store,sid,jobs,error=e)
        except Exception as e: source_result(store,sid,jobs,error=e)


WORKDAY_PORTAL_SOURCE='portals:workday'
# Workday throttles by client address across every tenant. Sweep its search API
# every 6 hours while Workday applications are enabled and daily otherwise;
# after a 429 wait for Retry-After or an exponential backoff (6h..48h).
WORKDAY_PORTAL_INTERVAL={True:6*3600,False:24*3600}
WORKDAY_PORTAL_MAX_BACKOFF=48*3600
# Workday throttles by client address. Right after a portal sweep, the next
# detail read reliably trips its limit, so no other Workday traffic follows a
# sweep until this quiet window passes; the sweep itself runs every 6 hours.
WORKDAY_SWEEP_QUIET=30*60


def _workday_portal_due(store,checked):
    row=store.db.execute('SELECT payload FROM sources WHERE id=?',(WORKDAY_PORTAL_SOURCE,)).fetchone()
    try:payload=json.loads(row['payload']) if row else {}
    except (ValueError,TypeError):payload={}
    if not isinstance(payload,dict):payload={}
    retry=payload.get('next_check')
    return (not isinstance(retry,(int,float)) or retry<=checked),payload


def _record_workday_portal(store,state,previous,checked):
    in_scope='workday' in store.settings()['allowed_application_ats']
    if state['rate_limited']:
        failures=previous.get('failure_count',0)
        failures=min(failures+1,100) if type(failures) is int and failures>=0 else 1
        delay=min(WORKDAY_PORTAL_MAX_BACKOFF,WORKDAY_PORTAL_INTERVAL[True]*2**min(failures-1,3))
        if state.get('retry_after'):delay=max(delay,min(WORKDAY_PORTAL_MAX_BACKOFF,state['retry_after']))
        payload={'failure_kind':'rate_limited','http_status':429,'failure_count':failures,
                 'last_success':previous.get('last_success'),'requests':state['requests'],'next_check':checked+delay}
        status,error='error','Rate limited (HTTP 429)'
    else:
        payload={'failure_count':0,'last_success':now(),'requests':state['requests'],
                 'next_check':checked+WORKDAY_PORTAL_INTERVAL[in_scope]}
        if state['requests']:payload['swept_at']=time.time()
        status,error='ok',''
    store.db.execute("INSERT INTO sources VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,checked=excluded.checked,error=excluded.error,payload=excluded.payload",
                     (WORKDAY_PORTAL_SOURCE,status,now(),error,json.dumps(payload)))


def workday_backoff_until(store):
    """While Workday is rate limiting this client, no tenant is contacted."""
    due,payload=_workday_portal_due(store,time.time())
    if due or payload.get('failure_kind')!='rate_limited':return None
    return payload['next_check']


def workday_quiet_until(store):
    """When Workday may next be contacted: the 429 backoff or the post-sweep quiet window."""
    backoff=workday_backoff_until(store)
    if backoff is not None:return backoff
    _,payload=_workday_portal_due(store,time.time())
    swept=payload.get('swept_at')
    if isinstance(swept,(int,float)) and swept+WORKDAY_SWEEP_QUIET>time.time():return swept+WORKDAY_SWEEP_QUIET
    return None


def record_workday_rate_limit(store,source,signal=None):
    """Any Workday 429 or edge challenge backs off every Workday read: both apply by client address."""
    _,previous=_workday_portal_due(store,time.time())
    _record_workday_portal(store,{'rate_limited':True,'retry_after':None,'requests':0},previous,time.time())
    detail={'source':source,'until':workday_backoff_until(store)}
    if signal in {'http_429','challenge'}:detail['signal']=signal
    store.event('workday_rate_limited',WORKDAY_PORTAL_SOURCE,detail)


def sweep_portals(store,net=None):
    from .portals import collect
    net=net or Network(time.monotonic()+600,checkpoint=store.checkpoint)
    store.checkpoint()
    checked=time.time()
    workday_due,workday_previous=_workday_portal_due(store,checked)
    workday_state={}
    rows,errors=collect(net,workday=workday_due,workday_state=workday_state)
    if workday_state.get('checked'):_record_workday_portal(store,workday_state,workday_previous,checked)
    store.checkpoint()
    jobs=[]
    for r in rows:
        store.checkpoint()
        try: jobs.append(posting(r[5],r[0],r[3],r[4],"portal:"+r[0]))
        except (ValueError,TypeError): continue
    source_result(store,"portals",jobs,error="; ".join(errors) if errors else None)
