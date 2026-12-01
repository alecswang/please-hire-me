from types import SimpleNamespace

import pytest

from hireme.browser import Browser
from hireme.browser_agent import AdaptiveBrowser
from hireme.util import Blocked,digest
from hireme.workday_browser_posting import inspect_posting
from hireme.workday_site import asset_read

URL='https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/US-CA-Santa-Clara/Synthetic_JR12345'
TITLE='Software Engineer Intern Summer 2027'
DESCRIPTION='Build Python and TypeScript software in San Francisco, United States.'
HTML=f'''<h1>{TITLE}</h1><div data-automation-id=jobPostingDescription>{DESCRIPTION}</div><p>JR12345</p>
    <form><label>Full name<input name=name required></label><label>Email<input name=email type=email required></label>
    <label>Resume<input type=file required></label><button>Submit application</button></form>'''


@pytest.fixture
def posting_page(store):
    with Browser(store) as browser:
        browser.page.route('**/*',lambda route:route.fulfill(status=200,content_type='text/html',body=HTML))
        browser.page.goto(URL)
        yield browser.page


def test_rendered_workday_identity_verifies_without_a_separate_http_api(posting_page):
    assert inspect_posting(posting_page,{'url':URL,'title':TITLE},lambda:None)==DESCRIPTION


def test_posting_identity_waits_for_client_heading_to_settle_before_authorizing(posting_page):
    posting_page.locator('h1').evaluate('(node,title)=>{node.textContent="Loading previous view";setTimeout(()=>node.textContent=title,600)}',TITLE)
    assert inspect_posting(posting_page,{'url':URL,'title':TITLE},lambda:None)==DESCRIPTION


@pytest.mark.parametrize('rendered,valid',[('R_2121',True),('R_2121_EXTRA',False),('PREFIX_R_2121',False)])
def test_rendered_underscore_requisition_requires_its_complete_identifier(posting_page,rendered,valid):
    posting_page.locator('p').evaluate('(node,value)=>node.textContent=value',rendered)
    args=(posting_page,{'url':URL,'title':TITLE},lambda:None)
    if valid:assert inspect_posting(*args,identity={'requisition_id':'R_2121'})==DESCRIPTION
    else:
        with pytest.raises(Blocked,match='posting_inspection_review'):
            inspect_posting(*args,identity={'requisition_id':'R_2121'})


@pytest.mark.parametrize('change,reason',[
    ('title','posting_changed_review'),('req','posting_inspection_review'),('expired','expired_posting')])
def test_changed_or_expired_rendered_posting_does_not_authorize_application(posting_page,change,reason):
    if change=='title':posting_page.locator('h1').evaluate('e=>e.textContent="Different job"')
    elif change=='req':posting_page.locator('p').evaluate('e=>e.textContent="JR99999"')
    else:posting_page.set_content("<h1>Careers</h1><p>The page you are looking for doesn't exist.</p>")
    # A title change is established against the official record's title.
    identity={'requisition_id':'JR12345','title':TITLE}
    with pytest.raises(Blocked,match=reason):inspect_posting(posting_page,{'url':URL,'title':TITLE},lambda:None,identity=identity)


@pytest.mark.parametrize('tailored',[False,True])
def test_adaptive_workday_prepares_when_native_http_read_is_unavailable(store,monkeypatch,tailored):
    job={'id':digest(URL),'url':URL,'title':TITLE,'host':'nvidia.wd5.myworkdayjobs.com',
        'company':'Nvidia','location':'San Francisco, United States','source':'fixture','description':'Previous discovery summary: Python and TypeScript software.'}
    store.upsert_job(job)
    if tailored:
        store.put_history_entry('employment',{'organization':'Synthetic Employer','title':'Software Intern',
            'description':'Built Python software and tested TypeScript interfaces.'},source='Confirmed synthetic history',confirmed=True)
        store.update_settings({'tailored_resumes':True})
    def forbidden(*args,**kwargs):raise AssertionError('Adaptive Workday must use its rendered posting, not urllib')
    monkeypatch.setattr('hireme.net.Network.json',forbidden)
    monkeypatch.setattr('hireme.browser_identity.verify_workday_account',lambda agent:False)
    with AdaptiveBrowser(store) as browser:
        browser.page.route('**/*',lambda route:route.fulfill(status=200,content_type='text/html',body=HTML))
        assert browser.apply(job,live=False)=='prepared'
        assert browser.page.locator('input[type=file]').evaluate('e=>e.files.length')==0
    assert not store.db.execute('SELECT 1 FROM draft_operations').fetchone()


@pytest.mark.parametrize('resource_type',['script','fetch','xhr'])
def test_same_shard_workday_translation_assets_can_load(resource_type):
    request=SimpleNamespace(method='GET',url='https://wd5.myworkdaycdn.com/wday/asset/candidate-experience-jobs/compiled-lang/generic/en-US.json',resource_type=resource_type)
    assert asset_read('nvidia.wd5.myworkdayjobs.com',request)


def test_shared_www_vendor_bundle_can_load():
    # Some tenants load their client vendors from www.myworkday.com; without
    # it the posting never renders and every read times out.
    request=SimpleNamespace(method='GET',url='https://www.myworkday.com/wday/asset/uic-shared-vendors/shared-vendors.min.js',resource_type='script')
    assert asset_read('statestreet.wd1.myworkdayjobs.com',request)


@pytest.mark.parametrize('url,method,resource_type',[
    ('https://www.myworkday.com/wday/cxs/account','GET','fetch'),
    ('https://www.myworkday.com/wday/asset/vendors.js','POST','script'),
    ('https://www.myworkday.com/wday/asset/vendors.js?next=/account','GET','script'),
    ('https://wd12.myworkdaycdn.com/wday/asset/generic/en-US.json','GET','fetch'),
    ('https://wd5.myworkdaycdn.com/wday/cxs/account','GET','fetch'),
    ('https://wd5.myworkdaycdn.com/wday/asset/../account','GET','fetch'),
    ('https://wd5.myworkdaycdn.com/wday/asset/generic/en-US.json','POST','fetch'),
    ('https://wd5.myworkdaycdn.com/wday/asset/generic/en-US.json','GET','document'),
    ('https://wd5.myworkdaycdn.com.attacker.invalid/wday/asset/en-US.json','GET','fetch'),
])
def test_asset_reads_do_not_grant_other_shards_or_writes(url,method,resource_type):
    assert not asset_read('nvidia.wd5.myworkdayjobs.com',SimpleNamespace(url=url,method=method,resource_type=resource_type))


def test_real_browser_self_read_carries_the_sites_csrf_token(posting_page,store):
    from hireme.browser_identity import verify_workday_account
    from hireme.workday_profiles import PROFILE_READ
    posting_page.evaluate('''()=>window.workday={tenant:'nvidia',siteId:'NVIDIAExternalCareerSite',token:'synthetic-csrf'}''',isolated_context=False)
    reads=[]
    def profile(route):
        reads.append((route.request.method,route.request.headers.get('x-calypso-csrf-token')))
        route.fulfill(status=200,json={'emailAddress':store.facts()['email']['value']})
    posting_page.route(PROFILE_READ,profile)
    assert verify_workday_account(SimpleNamespace(page=posting_page,job={'url':URL},store=store))
    assert reads==[('GET','synthetic-csrf')]


def test_sign_in_provider_choice_is_an_account_hold_before_password_fields(store):
    from hireme.browser_agent_protocol import origin
    with AdaptiveBrowser(store) as browser:
        browser.page.set_content('<h1>Sign In</h1><button>Sign in with email</button>')
        browser.allowed_origin=origin(browser.page.url);browser.denied_write=False;browser.owner_verified=False;browser.preparing=True
        with pytest.raises(Blocked,match='account_blocked'):browser._check()


def test_public_signed_out_workday_entry_needs_no_authenticated_profile_read(posting_page,store,monkeypatch):
    from hireme.browser_identity import initial_workday_account
    posting_page.evaluate("()=>window.workday={tenant:'nvidia',siteId:'NVIDIAExternalCareerSite'}",isolated_context=False)
    def forbidden(*args):pytest.fail('A signed-out public posting cannot make an authenticated profile read')
    monkeypatch.setattr('hireme.browser_identity.verify_workday_account',forbidden)
    assert initial_workday_account(SimpleNamespace(page=posting_page,job={'url':URL},store=store)) is False


@pytest.mark.parametrize('context',[
    {'tenant':'other','siteId':'NVIDIAExternalCareerSite'},
    {'tenant':'nvidia','siteId':'Other'},
    {'tenant':'nvidia','siteId':'NVIDIAExternalCareerSite','user':{'name':'Candidate'}},
    {'tenant':'nvidia','siteId':'NVIDIAExternalCareerSite','token':'fixture-token'},
])
def test_public_entry_cannot_skip_ownership_check_for_signed_in_or_foreign_context(posting_page,store,monkeypatch,context):
    from hireme.browser_identity import initial_workday_account
    posting_page.evaluate('value=>window.workday=value',context,isolated_context=False);checks=[]
    monkeypatch.setattr('hireme.browser_identity.verify_workday_account',lambda agent:checks.append(agent) or False)
    assert initial_workday_account(SimpleNamespace(page=posting_page,job={'url':URL},store=store)) is False
    assert len(checks)==1


@pytest.mark.parametrize('signed_in,expected',[(False,False),(True,'blocked')])
def test_public_profile_read_failure_never_establishes_ownership(posting_page,store,monkeypatch,signed_in,expected):
    from hireme.browser_identity import initial_workday_account
    posting_page.evaluate('signed=>window.workday={tenant:"nvidia",siteId:"NVIDIAExternalCareerSite",token:"fixture",user:signed?{name:"Candidate"}:null}',signed_in,isolated_context=False)
    def unavailable(*args):raise Blocked('browser_identity_unverified')
    monkeypatch.setattr('hireme.browser_identity.verify_workday_account',unavailable)
    agent=SimpleNamespace(page=posting_page,job={'url':URL},store=store)
    if expected=='blocked':
        with pytest.raises(Blocked,match='browser_identity_unverified'):initial_workday_account(agent)
    else:assert initial_workday_account(agent) is False


@pytest.mark.parametrize('resource_type',['fetch','xhr'])
def test_shared_workday_translation_cdn_is_a_read_only_asset_source(resource_type):
    url='https://www.myworkdaycdn.com/wday/asset/candidate-experience-jobs/compiled-lang/cxs_account_creation/en-US.json'
    assert asset_read('ntst.wd1.myworkdayjobs.com',SimpleNamespace(url=url,method='GET',resource_type=resource_type))
    assert not asset_read('ntst.wd1.myworkdayjobs.com',SimpleNamespace(url=url,method='POST',resource_type=resource_type))
    assert not asset_read('ntst.wd1.myworkdayjobs.com',SimpleNamespace(url=url,method='GET',resource_type='document'))
    assert not asset_read('ntst.wd1.myworkdayjobs.com',SimpleNamespace(url=url.replace('/wday/asset/','/wday/cxs/'),method='GET',resource_type=resource_type))
    assert not asset_read('ntst.wd1.myworkdayjobs.com',SimpleNamespace(url=url.replace('www.myworkdaycdn.com','www.myworkdaycdn.com.attacker.invalid'),method='GET',resource_type=resource_type))


def test_hyphenated_workday_hosts_use_the_underscore_tenant():
    from hireme.workday_site import site_for_url
    site=site_for_url('https://sallie-mae.wd5.myworkdayjobs.com/Careers/job/Newark-DE/Software-Engineering-Intern_R26_000688')
    assert site.tenant=='sallie_mae' and site.host=='sallie-mae.wd5.myworkdayjobs.com'


def test_aggregator_title_without_the_official_record_is_not_a_change(posting_page):
    # The saved title came from a listing site; the API was not read.
    with pytest.raises(Blocked,match='posting_fetch_failed'):
        inspect_posting(posting_page,{'url':URL,'title':'Software Engineering Intern'},lambda:None)
    identity={'requisition_id':'JR12345','title':TITLE}
    with pytest.raises(Blocked,match='posting_changed_review'):
        inspect_posting(posting_page,{'url':URL,'title':'Different job'},lambda:None,identity=identity)


@pytest.mark.parametrize('result,reason',[
    # Workday's own refusal of a private requisition.
    ({'status':403,'data':{'errorCode':'S22','httpStatus':403,'message':'permission denied'}},'expired_posting'),
    # An edge denial without Workday's record is read again later.
    ({'status':403,'data':None},'posting_fetch_failed'),
    ({'status':403,'data':None,'challenge':True},'workday_rate_limited'),
    ({'status':429,'data':None},'workday_rate_limited'),
])
def test_denied_workday_record_is_not_public(store,result,reason):
    from hireme.workday_browser_posting import verified_posting
    page=SimpleNamespace(evaluate=lambda *args,**kwargs:result)
    with pytest.raises(Blocked) as error:
        verified_posting(page,{'url':URL,'title':TITLE},lambda:None)
    assert error.value.reason==reason


def test_configured_employers_other_public_sites_and_locale_case():
    from hireme.workday_site import site_for_url
    internships=site_for_url('https://salesforce.wd12.myworkdayjobs.com/Futureforce_Internships/job/California---San-Francisco/Summer-2027-Intern---Software-Engineer_JR340771')
    assert internships.site=='Futureforce_Internships'
    intel=site_for_url('https://intel.wd1.myworkdayjobs.com/en-us/external/job/US-Oregon-Hillsboro/Software-Engineering---Intern--Graduate_JR0286836')
    assert intel.site=='External'
    # The reviewed native controller stays bound to its own career site.
    with pytest.raises(ValueError):
        site_for_url('https://nvidia.wd5.myworkdayjobs.com/Other_Site/job/US-CA-Santa-Clara/Synthetic_JR12345')


@pytest.mark.parametrize('result,signal',[
    ({'status':403,'data':None,'challenge':True},'challenged the automated browser'),
    ({'status':429,'data':None,'challenge':True},'challenged the automated browser'),
    ({'status':429,'data':None},'HTTP 429 on the posting record'),
])
def test_edge_challenge_and_rate_limit_stay_distinguishable(result,signal):
    from hireme.workday_browser_posting import verified_posting
    page=SimpleNamespace(evaluate=lambda *args,**kwargs:result)
    with pytest.raises(Blocked) as error:
        verified_posting(page,{'url':URL,'title':TITLE},lambda:None)
    assert error.value.reason=='workday_rate_limited' and signal in error.value.detail
