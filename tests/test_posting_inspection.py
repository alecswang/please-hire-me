"""Metadata-only listings need employer evidence, not optimistic fit points."""
from pathlib import Path
import json

import pytest

from hireme.browser import Browser
from hireme.job_holds import ready
from hireme.policy import eligible,listing_scope
from hireme.posting_inspection import inspect,needs_details
from hireme.util import Blocked,digest
from hireme.worker import cycle


def test_ashby_embedded_form_reads_the_same_public_posting_first():
    from hireme.ats_adapters import adapter_for
    base='https://jobs.ashbyhq.com/fixture/12345678-1234-1234-1234-123456789abc'
    job={'host':'jobs.ashbyhq.com','url':base+'/application?embed=true'}
    assert adapter_for(job).navigation(job)==(base,None)
    assert job['url']==base+'/application?embed=true'


def test_greenhouse_reports_the_exact_official_posting_as_closed(monkeypatch):
    from urllib.error import HTTPError
    from hireme.ats_adapters import adapter_for
    def unpublished(self,url):
        raise HTTPError(url,404,'not published',None,None)
    monkeypatch.setattr('hireme.net.Network.json',unpublished)
    job={'host':'job-boards.greenhouse.io','url':'https://job-boards.greenhouse.io/fixture/jobs/1234'}
    with pytest.raises(Blocked,match='expired_posting'):
        adapter_for(job).navigation(job)


@pytest.mark.parametrize('description',['','Sponsorship: Yes','Sponsorship: No'])
def test_metadata_is_not_a_low_fit_verdict_or_application_authority(store,job,description):
    item={**job,'description':description}
    assert needs_details(item)
    with pytest.raises(Blocked,match='posting_details_required'):eligible(item,store.settings(),store.facts())


def test_aggregator_terms_only_authorize_reading_details_not_submitting(store,job):
    store.update_settings({'seniority':['summer-internship']})
    item={**job,'title':'Software Engineering Intern','description':'','terms':['Summer 2027']}
    listing_scope(item,store.settings(),metadata=True)
    with pytest.raises(Blocked,match='internship_out_of_scope'):eligible(item,store.settings(),store.facts())


def test_sparse_ashby_internship_can_verify_omitted_season(store, job, monkeypatch):
    from hireme.discovery import posting
    from hireme.job_holds import hold

    store.update_settings({'seniority':['summer-internship']})
    url='https://jobs.ashbyhq.com/fixture/12345678-1234-1234-1234-123456789abc'
    item=posting(url,'Fixture','Software Engineering Intern, Data Products',job['location'],'consider:fixture')
    store.upsert_job(item)
    hold(store,item,'internship_out_of_scope',stage='discovery')
    store.db.execute("UPDATE job_holds SET dependency='prior-policy' WHERE job_id=?",(item['id'],))
    assert listing_scope(item,store.settings(),metadata=True)==('internship',False)
    for invalid in ({**item,'title':'Software Engineering Intern (Winter 2027)'},
                    {**item,'title':'Software Engineering Intern (2026)'},
                    {**item,'terms':['Fall 2027']}, {**item,'url':'https://jobs.ashbyhq.com/fixture'}):
        with pytest.raises(Blocked,match='internship_out_of_scope'):
            listing_scope(invalid,store.settings(),metadata=True)
    with pytest.raises(Blocked,match='internship_out_of_scope'):
        eligible(item,store.settings(),store.facts())

    reads=[]
    def read(_, candidate):
        reads.append(candidate['id'])
        return {**candidate,'description':'This is a Summer 2027 internship. Build Python software and APIs.',
                '_employer_posting_read':'2026-11-26'}

    class Application:
        def __init__(self,*args): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def apply(self,selected,live=True):
            assert selected['id']==item['id'] and not live
            assert eligible(selected,store.settings(),store.facts())[0]>0
            return 'prepared'

    monkeypatch.setattr('hireme.posting_inspection.inspect',read)
    result=cycle(store,Path.cwd(),discover=False,live=False,browser_factory=Application,job_ids=[item['id']],max_attempts=1)
    assert reads==[item['id']] and result['detail_reads']==result['prepared']==1


def test_verified_api_details_need_no_browser_or_model(store,job,monkeypatch):
    class Adapter:
        def navigation(self,*args,**kwargs):return job['url'],job['description']
    monkeypatch.setattr('hireme.ats_adapters.adapter_for',lambda item:Adapter())
    def forbidden(*args,**kwargs):pytest.fail('Verified API text should not launch a browser')
    monkeypatch.setattr('hireme.browser.Browser',forbidden)
    result=inspect(store,{**job,'description':''})
    assert result['description']==job['description'] and result['_employer_posting_read']
    assert not store.db.execute('SELECT 1 FROM model_requests').fetchone()


def test_anonymous_public_browser_never_uses_applicant_profile_or_sends_mutations(store,job,monkeypatch):
    class Adapter:
        def navigation(self,*args,**kwargs):return job['url'],None
        def posting_text(self,text,**kwargs):return text
    monkeypatch.setattr('hireme.ats_adapters.adapter_for',lambda item:Adapter())
    profile=store.root/'browser';profile.mkdir();sentinel=profile/'private-session-sentinel';sentinel.write_text('untouched')
    blocked=[];writes=[]
    class FixtureBrowser(Browser):
        def __enter__(self):
            assert self.store.settings()['headless'] is True
            assert Path(self.profile_directory)!=profile
            super().__enter__()
            self.context.on('requestfailed',lambda request:blocked.append(request.method) if request.method=='POST' else None)
            return self
        def _route(self,route):
            if route.request.method!='GET':writes.append(route.request.method);return route.abort()
            route.fulfill(status=200,content_type='text/html',body=f'''<h1>{job['title']}</h1><p>Build Python and TypeScript software.</p>
                <script>fetch('/save',{{method:'POST',body:'{{}}'}}).catch(()=>{{}})</script>''')
        def __exit__(self,*args):
            self.page.wait_for_timeout(150)
            return super().__exit__(*args)
    monkeypatch.setattr('hireme.browser.Browser',FixtureBrowser)
    result=inspect(store,{**job,'description':''})
    assert 'Python' in result['description']
    assert blocked==['POST'] and not writes
    assert sentinel.read_text()=='untouched' and list(profile.iterdir())==[sentinel]
    assert not store.db.execute('SELECT 1 FROM applications').fetchone()
    assert not store.db.execute('SELECT 1 FROM model_requests').fetchone()


@pytest.mark.parametrize('source', ['simplify:internships', 'consider:a16z'])
def test_sparse_aggregator_refresh_cannot_erase_employer_details(store,job,source):
    verified={**job,'source':source,'_employer_posting_read':'2026-01-01'}
    store.upsert_job(verified)
    store.upsert_job({**job,'source':source,'description':'Sponsorship: Unknown'})
    import json
    current=json.loads(store.db.execute('SELECT payload FROM jobs WHERE id=?',(job['id'],)).fetchone()[0])
    assert current['description']==job['description'] and current['_employer_posting_read']=='2026-01-01'
    assert not needs_details(current)

    store.upsert_job({**verified,'description':job['title'],'_employer_posting_read':'2026-01-02'})
    current=json.loads(store.db.execute('SELECT payload FROM jobs WHERE id=?',(job['id'],)).fetchone()[0])
    assert current['_employer_posting_read']=='2026-01-02' and needs_details(current)


def test_bounded_detail_reads_finish_before_application_screening_and_do_not_count_as_attempts(store,job,monkeypatch):
    reads=[]
    for i in range(3):
        item={**job,'id':digest(i),'url':job['url']+str(i),'description':''}
        store.upsert_job(item)
    def read(s,item):reads.append(item['id']);return {**item,'description':job['description'],'_employer_posting_read':'test'}
    monkeypatch.setattr('hireme.posting_inspection.inspect',read)
    class Application:
        def __init__(self,*args):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def apply(self,item,live=True):assert not needs_details(item);return 'prepared'
    result=cycle(store,Path.cwd(),discover=False,live=False,browser_factory=Application,max_attempts=1)
    assert len(reads)==1 and result['attempts']==1 and result['prepared']==1
    assert store.db.execute('SELECT count(*) FROM jobs WHERE reason LIKE ?',('low_fit%',)).fetchone()[0]==0


def test_flexible_greenhouse_internship_can_reach_preparation_using_public_form_pay(store, monkeypatch):
    from hireme.compensation import verified_pay_minimum
    from hireme.discovery import posting
    from hireme.ats_adapters import GreenhouseAdapter
    from hireme.job_holds import hold

    store.update_settings({'seniority': ['part-time'], 'min_hourly_usd': 25, 'locations': ['Remote (US)']})
    url = 'https://job-boards.greenhouse.io/fixture/jobs/1234'
    title = 'Software Engineering Intern'
    description = ('Build Python and TypeScript software.\n\n'
                   'Availability of at least 20 hours per week for at least 6 months\n\n'
                   'Paid internship with flexible scheduling.')
    item = posting(url, 'Fixture', title, 'Remote - United States', 'gh:fixture', description)
    store.upsert_job(item)
    hold(store, item, 'internship_out_of_scope', stage='screening')
    store.db.execute("UPDATE job_holds SET dependency='prior-policy' WHERE job_id=?", (item['id'],))

    rate_label = 'This is a paid internship with an hourly rate of $30. Would you be comfortable moving forward at this rate?'
    question = {'label': rate_label, 'required': True, 'fields': [{'type': 'multi_value_single_select',
                'values': [{'label': 'Yes'}, {'label': 'No'}]}]}
    response = {'id': 1234, 'title': title, 'absolute_url': url, 'location': {'name': item['location']},
                'content': ''.join(f'<p>{line}</p>' for line in description.split('\n\n')), 'questions': [question]}
    reads = []

    def fetch(_, endpoint):
        reads.append(endpoint)
        assert endpoint == 'https://boards-api.greenhouse.io/v1/boards/fixture/jobs/1234?questions=true'
        return response

    class Application:
        def __init__(self, *args): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def apply(self, selected, live=True):
            assert selected['id'] == item['id'] and live is False
            assert verified_pay_minimum(selected, 'hour') == 30
            return 'prepared'

    monkeypatch.setattr('hireme.net.Network.json', fetch)
    result = cycle(store, Path.cwd(), discover=False, live=False, job_ids=[item['id']], browser_factory=Application)
    assert result['detail_reads'] == result['attempts'] == result['prepared'] == len(reads) == 1
    fresh = json.loads(store.db.execute('SELECT payload FROM jobs WHERE id=?', (item['id'],)).fetchone()[0])
    store.upsert_job(item)
    rediscovered = json.loads(store.db.execute('SELECT payload FROM jobs WHERE id=?', (item['id'],)).fetchone()[0])
    assert verified_pay_minimum(rediscovered, 'hour') == 30

    question['label'] = rate_label.replace('$30', '$20')
    assert verified_pay_minimum(GreenhouseAdapter().check_public_questions(fresh), 'hour') == 20
    question['required'] = False
    assert verified_pay_minimum(GreenhouseAdapter().check_public_questions(fresh), 'hour') is None
    question['required'] = True
    response['absolute_url'] = url.replace('1234', '4321')
    assert verified_pay_minimum(GreenhouseAdapter().check_public_questions(fresh), 'hour') is None


def test_failed_details_read_is_not_an_application_or_model_attempt(store,job,monkeypatch):
    store.upsert_job({**job,'description':''})
    def failure(*args):raise Blocked('posting_fetch_failed')
    monkeypatch.setattr('hireme.posting_inspection.inspect',failure)
    class Forbidden:
        def __init__(self,*args):pytest.fail('No complete posting was eligible')
    result=cycle(store,Path.cwd(),discover=False,browser_factory=Forbidden)
    assert result['attempts']==0 and result['confirmed']==0
    assert not store.db.execute('SELECT 1 FROM model_requests').fetchone()
    assert not ready(store,job)


def test_zero_attempt_screening_does_not_open_a_detail_browser(store,job,monkeypatch):
    store.upsert_job({**job,'description':''})
    def forbidden(*args):pytest.fail('A zero-attempt local screening requested an employer read')
    monkeypatch.setattr('hireme.posting_inspection.inspect',forbidden)
    result=cycle(store,Path.cwd(),discover=False,live=False,limit=0)
    assert result['attempts']==0
    assert not store.db.execute('SELECT 1 FROM model_requests').fetchone()


def test_title_only_cached_text_requires_details_instead_of_a_low_fit_verdict(store,job):
    item={**job,'description':job['title']+'\n'+job['location']+'\nBack to all jobs'}
    assert needs_details(item)
    with pytest.raises(Blocked,match='posting_details_required'):eligible(item,store.settings(),store.facts())


def test_top_apply_link_keeps_job_text_and_excludes_form_eligibility_questions(store,job):
    from hireme.ats_adapters import SingleStepAdapter
    with Browser(store) as browser:
        browser.page.set_content(f'''<h1>{job['title']}</h1><a href="/apply">Apply for this job</a>
            <p>{job['description']}</p><div style="display:none">PhD required</div>
            <h2>Apply for this job</h2><form><p>You must graduate before September 2027.</p>
            <label>Education<input></label></form>''')
        text=SingleStepAdapter().posting_text(browser.page.inner_text('body'),page=browser.page)
    assert job['description'] in text and 'graduate before' not in text and 'PhD required' not in text
    assert eligible({**job,'description':text},store.settings(),store.facts())[0]>=45


def test_anonymous_workday_refresh_preserves_exact_official_identity(store,monkeypatch):
    import json
    from urllib.parse import urlsplit
    url='https://synthetic.wd5.myworkdayjobs.com/External/job/US/Software-Intern_R123-2'
    job={'id':digest(url),'url':url,'host':'synthetic.wd5.myworkdayjobs.com','company':'Synthetic',
         'title':'Discovery title','description':'','source':'fixture','location':'San Francisco, United States'}
    canonical='Software Engineering Intern Summer 2027'
    class FixtureBrowser(Browser):
        def _route(self,route):
            assert route.request.method=='GET'
            if urlsplit(route.request.url).path.startswith('/wday/cxs/'):
                return route.fulfill(status=200,json={'jobPostingInfo':{'externalUrl':url,'jobPostingId':'Software-Intern_R123-2',
                    'jobPostingSiteId':'External','jobReqId':'R123','title':canonical,'posted':True,'canApply':True}})
            route.fulfill(status=200,content_type='text/html',body=f'<h1>{canonical}</h1><p>R123</p><div data-automation-id=jobPostingDescription>Build Python and TypeScript software.</div>')
    monkeypatch.setattr('hireme.browser.Browser',FixtureBrowser)
    result=inspect(store,job)
    assert result['title']==canonical and result['_workday_public_identity']['requisition_id']=='R123'
    assert result['description']=='Build Python and TypeScript software.'
    assert not store.db.execute('SELECT 1 FROM applications').fetchone()


@pytest.mark.parametrize('url,source', [
    ('https://job-boards.greenhouse.io/fixture/jobs/4012345', 'simplify:internships'),
    ('https://jobs.lever.co/fixture/12345678-1234-1234-1234-123456789abc', 'simplify:internships'),
    ('https://fixture.wd5.myworkdayjobs.com/External/job/Austin-TX/Software-Engineer-Intern_R1234', 'simplify:internships'),
    ('https://fixture.wd1.myworkdayjobs.com/en-US/External/job/US-CA/Software-Engineer-Intern_R9', 'consider:fixture'),
])
def test_unspecified_term_on_an_exact_requisition_is_read_not_excluded(store, job, url, source):
    from hireme.discovery import posting
    store.update_settings({'seniority': ['summer-internship']})
    item = {**posting(url, 'Fixture', 'Software Engineer Intern', job['location'], source), 'terms': ['N/A']}
    assert needs_details(item)
    assert listing_scope(item, store.settings(), metadata=True) == ('internship', False)
    # Reading is not eligibility: the employer posting must establish Summer 2027.
    with pytest.raises(Blocked, match='internship_out_of_scope'):
        eligible(item, store.settings(), store.facts())
    for invalid in ({**item, 'terms': ['Fall 2026']}, {**item, 'title': 'Software Engineer Intern (Spring)'},
                    {**item, 'title': "Software Engineer Intern '26"}, {**item, 'description': 'A Fall 2026 internship building APIs.'},
                    {**item, 'url': 'https://example.com/jobs/1', 'host': 'example.com'}):
        with pytest.raises(Blocked, match='internship_out_of_scope'):
            listing_scope(invalid, store.settings(), metadata=True)
