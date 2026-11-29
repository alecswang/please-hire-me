import copy

import pytest

from hireme.util import Blocked
from hireme.workday_browser_posting import public_identity,verified_posting


def test_franklin_candidate_home_and_published_career_sites_share_a_requisition():
    from hireme.util import application_history_keys, application_identity

    home='https://franklintempleton.wd5.myworkdayjobs.com/en-US/'
    name='Intern---GCG-Strategy-and-Analytics_870100'
    primary=home+'Primary-External-1/job/'+name
    invited=home+'Invitation-Only/job/Stamford-Connecticut-United-States-of-America/'+name
    assert application_identity(primary)!=application_identity(invited)
    primary_keys=set(application_history_keys(primary))
    assert primary_keys.intersection(application_history_keys(invited))
    assert not primary_keys.intersection(application_history_keys(invited.replace('870100','870101')))
    assert not primary_keys.intersection(application_history_keys(invited.replace('Invitation-Only','Internal')))
from hireme.workday_browser_receipt import received_record

URL='https://synthetic.wd5.myworkdayjobs.com/External/job/California/Compiler-Intern_R123-2'
JOB={'url':URL,'title':'Old listing title'}
INFO={'jobPostingInfo':{'externalUrl':URL,'jobPostingId':'Compiler-Intern_R123-2',
    'jobPostingSiteId':'External','jobReqId':'R123','title':'Compiler Intern',
    'posted':True,'canApply':True}}


def test_official_identity_resolves_title_and_requisition_variant():
    identity=public_identity(JOB,INFO)
    assert identity['requisition_id']=='R123' and identity['title']=='Compiler Intern'
    job={**JOB,'title':identity['title'],'_workday_public_identity':identity}
    application={'applicationId':'remote','jobPostingAnchorId':'Compiler-Intern_R123-2',
        'jobRequisitionId':'R123','postingTitle':'Compiler Intern','draft':False,'active':True,
        'applicationType':'EXTERNAL','status':'Application Received','dateApplied':'November 15, 2026'}
    assert received_record(job,'remote',{'application':application})
    application['jobPostingAnchorId']='Compiler-Intern_R123'
    assert not received_record(job,'remote',{'application':application})


@pytest.mark.parametrize('req',['R_2121','R_DEPT_2121'])
def test_requisition_underscores_are_verified_as_a_complete_authoritative_suffix(req):
    anchor='Software-Intern_'+req
    url=URL.rsplit('/',1)[0]+'/'+anchor
    info=copy.deepcopy(INFO)
    info['jobPostingInfo'].update(externalUrl=url,jobPostingId=anchor,jobReqId=req)
    identity=public_identity({'url':url},info)
    assert identity and identity['requisition_id']==req
    job={'url':url,'title':identity['title'],'_workday_public_identity':identity}
    record={'applicationId':'remote','jobPostingAnchorId':anchor,'jobRequisitionId':req,
        'postingTitle':identity['title'],'draft':False,'active':True,'applicationType':'EXTERNAL',
        'status':'Application Received','dateApplied':'November 15, 2026'}
    assert received_record(job,'remote',{'application':record})
    record['jobRequisitionId']='R_OTHER_2121'
    assert not received_record(job,'remote',{'application':record})


@pytest.mark.parametrize('field,value',[
    ('externalUrl',URL.replace('R123-2','R123-3')),('jobReqId','R12'),
    ('jobPostingSiteId','Other'),('jobPostingId','Compiler-Intern_R123'),
    ('posted',False),('canApply',False),('title','<script>')])
def test_official_identity_does_not_allow_unrelated_or_unavailable_posting(field,value):
    data=copy.deepcopy(INFO);data['jobPostingInfo'][field]=value
    assert public_identity(JOB,data) is None


@pytest.mark.parametrize('result,reason',[
    ({'status':404,'data':None},'expired_posting'),
    ({'status':410,'data':None},'expired_posting'),
    ({'status':200,'data':{'jobPostingInfo':{'posted':False}}},'expired_posting'),
    ({'status':200,'data':{'jobPostingInfo':{'canApply':False}}},'expired_posting'),
    ({'status':200,'data':{'jobPostingInfo':{'title':'Other'}}},'posting_changed_review'),
])
def test_explicit_api_failure_never_falls_back_to_stale_dom(monkeypatch,result,reason):
    from types import SimpleNamespace
    page=SimpleNamespace(evaluate=lambda *args:result)
    monkeypatch.setattr('hireme.workday_browser_posting.inspect_posting',lambda *a,**k:pytest.fail('Stale DOM fallback'))
    with pytest.raises(Blocked,match=reason):verified_posting(page,JOB,lambda:None)


def test_verified_official_record_refreshes_canonical_title_before_dom_check(monkeypatch):
    from types import SimpleNamespace
    page=SimpleNamespace(evaluate=lambda *args:{'status':200,'data':INFO})
    def inspect(page,job,checkpoint,identity):
        assert job['title']=='Compiler Intern' and identity==public_identity(JOB,INFO)
        return 'Official description'
    monkeypatch.setattr('hireme.workday_browser_posting.inspect_posting',inspect)
    current=verified_posting(page,JOB,lambda:None)
    assert current['description']=='Official description' and JOB['title']=='Old listing title'


@pytest.mark.parametrize('change,ignored',[
    ('none',True),('tenant',False),('site',False),('host',False),('query',False),('resource',False),('method',False),
])
def test_optional_seek_bootstrap_is_suppressed_only_for_exact_current_site(change,ignored):
    from types import SimpleNamespace
    from hireme.workday_site import optional_provider_bootstrap
    url='https://synthetic.wd5.myworkdayjobs.com/wday/calypso/cxs/jobapplication/synthetic/External/seek/v2/button'
    if change=='tenant':url=url.replace('/synthetic/','/other/')
    if change=='site':url=url.replace('/External/','/Other/')
    if change=='host':url=url.replace('synthetic.wd5','other.wd5')
    if change=='query':url+='?different=true'
    if change=='resource':url=url.replace('/button','/submit')
    request=SimpleNamespace(url=url,method='GET' if change=='method' else 'POST')
    assert optional_provider_bootstrap(JOB,request) is ignored


@pytest.mark.parametrize('external,site_id,valid',[
    # Site ids are case-insensitive: a lowercase saved link is the same site.
    ('https://synthetic.wd5.myworkdayjobs.com/EXTERNAL/job/California/Compiler-Intern_R123-2','EXTERNAL',True),
    # The shared myworkdaysite.com form names the same tenant and shard.
    ('https://wd5.myworkdaysite.com/recruiting/synthetic/External/job/California/Compiler-Intern_R123-2','External',True),
    ('https://wd5.myworkdaysite.com/en-US/recruiting/synthetic/External/job/California/Compiler-Intern_R123-2','External',True),
    ('https://wd5.myworkdaysite.com/recruiting/synthetic/External/job/California/Compiler-Intern_R123-2?x=1','External',False),
    ('https://wd5.myworkdaysite.com/recruiting/othertenant/External/job/California/Compiler-Intern_R123-2','External',False),
    ('https://wd1.myworkdaysite.com/recruiting/synthetic/External/job/California/Compiler-Intern_R123-2','External',False),
    ('https://wd5.myworkdaysite.com/recruiting/synthetic/Internal/job/California/Compiler-Intern_R123-2','External',False),
    ('https://wd5.myworkdaysite.com/recruiting/synthetic/External/job/Texas/Compiler-Intern_R123-2','External',False),
    ('https://synthetic.wd5.myworkdayjobs.com/External/job/California/Compiler-Intern_R123-2','Internal',False),
])
def test_equivalent_workday_url_forms_share_an_identity(external,site_id,valid):
    info=copy.deepcopy(INFO)
    info['jobPostingInfo'].update(externalUrl=external,jobPostingSiteId=site_id)
    identity=public_identity(JOB,info)
    assert bool(identity) is valid
    if valid:assert identity['host']=='synthetic.wd5.myworkdayjobs.com' and identity['site']=='External'
