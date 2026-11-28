import json
import pytest
from hireme.answers import resolve, validate_package
from hireme.page_answers import plan, cached, cache_key
from hireme.util import Blocked,digest
from hireme.provider import ClaudeProvider


@pytest.fixture(autouse=True)
def enable_grounded_writing(store):
    store.update_settings({'tailored_writing':True})


def field(label,options=None,**extra):
    return {'label':label,'type':'select' if options else 'text','options':options or [],'required':True,'maxlength':-1,**extra}


class Planner:
    def __init__(self,answer,source=None):self.answer=answer;self.source=source;self.calls=0
    def plan_form(self,targets,sources,context):
        self.calls+=1
        assert 'all_questions' in context and 'confirmed_facts' in context
        source=next(s for s in sources if (s.get('template_id')==self.source if self.source else 'template_id' in s))
        return {'answers':[{'field_id':t['field_id'],'classification':'inferred','answer':self.answer,
                           'sentence_ids':[source['id']],'reason':'Supported by the approved note'} for t in targets]}


def test_page_plan_reuses_context_and_invalidates_when_source_changes(store,job,package):
    tid=store.put_template('project','I shipped Puzzle Lab, an interactive solver at https://puzzle.example.test/.')
    f=field('What can we look at?');provider=Planner('https://puzzle.example.test/',tid)
    answers,pending=plan(store,job['host'],[f],[],[(f,'missing_fact')],provider,job)
    assert not pending and provider.calls==1
    assert resolve(store,job['host'],f,context=job)==answers[0]
    package.update(answers=answers,steps=[],facts_hash=digest(store.facts()))
    validate_package(store,job,package)
    store.edit_template(tid,'project','I retired Puzzle Lab and replaced it with another project.')
    with pytest.raises(Blocked):validate_package(store,job,package)


def test_duplicate_wording_has_independent_section_caches(store,job,package):
    tid=store.put_template('experience','I can work onsite full-time during summer, but only part-time during school.')
    first=field('Can you work full-time?', ['Yes','No'],section='Summer 2027')
    second=field('Can you work full-time?', ['Yes','No'],section='School year')
    fields=[first,second]
    a,_=plan(store,job['host'],fields,[],[(first,'missing_fact')],Planner('Yes',tid),job)
    b,_=plan(store,job['host'],fields,a,[(second,'missing_fact')],Planner('No',tid),job)
    assert cached(store,job['host'],first,job)['value']=='Yes'
    assert cached(store,job['host'],second,job)['value']=='No'
    package.update(answers=a+b,steps=[],facts_hash=digest(store.facts()))
    validate_package(store,job,package)


def test_same_title_and_question_keep_separate_posting_answers(store,job,package):
    later_job={**job,'id':digest('another-posting'),'url':job['url']+'-2',
               'description':'Build TypeScript applications for a different team.'}
    tid=store.put_template('project','I built a solver and a medical chart.')
    f=field('Which project would you like to share?')
    first,_=plan(store,job['host'],[f],[],[(f,'missing_fact')],Planner('The solver.',tid),job)
    later,_=plan(store,job['host'],[f],[],[(f,'missing_fact')],Planner('The medical chart.',tid),later_job)
    assert cached(store,job['host'],f,job)['value']=='The solver.'
    assert cached(store,job['host'],f,later_job)['value']=='The medical chart.'
    package.update(answers=first,steps=[],facts_hash=digest(store.facts()))
    validate_package(store,job,package)
    validate_package(store,later_job,{**package,'job_id':later_job['id'],'url':later_job['url'],'answers':later})


def test_legacy_package_validates_against_its_original_cache_version(store,job,package):
    tid=store.put_template('project','I built a calculator and a calendar.')
    f=field('Which project would you like to share?')
    current,_=plan(store,job['host'],[f],[],[(f,'missing_fact')],Planner('A calculator.',tid),job)
    previous={**current[0],'provenance':{**current[0]['provenance'],'page_plan':3}}
    store.db.execute('INSERT INTO writing_answers VALUES(?,?,?)',(
        cache_key(job['host'],f,job,version=3),previous['value'],json.dumps(previous['provenance'])))
    current,_=plan(store,job['host'],[f],[],[(f,'missing_fact')],Planner('A calendar.',tid),job)
    assert cached(store,job['host'],f,job)['value']=='A calendar.'
    package.update(answers=[previous],steps=[],facts_hash=digest(store.facts()))
    validate_package(store,job,package)


def test_total_compensation_requires_a_confirmed_answer(store,job,package):
    tid=store.put_template('project','I built a calculator.')
    f=field('Desired Total Compensation?')
    provider=Planner('250000',tid)
    answers,pending=plan(store,job['host'],[f],[],[(f,'missing_fact')],provider,job)
    assert not answers and pending and provider.calls==0
    with pytest.raises(Blocked,match='missing_fact'):
        resolve(store,job['host'],f,context=job)
    store.put_facts({'salary':'Flexible. Open to the advertised compensation.'})
    answer=resolve(store,job['host'],f,context=job)
    assert answer['value']=='Flexible. Open to the advertised compensation.'
    assert answer['provenance']['fact_key']=='salary'
    validate_package(store,job,{**package,'answers':[answer],'steps':[],'facts_hash':digest(store.facts())})


@pytest.mark.parametrize('bad',['unlisted','unknown_source','unknown_field','duplicate'])
def test_invalid_page_plan_cannot_become_an_answer(store,job,bad):
    tid=store.put_template('experience','I can work full-time onsite during summer 2027.')
    f=field('Can you work full time onsite?', ['Yes','No'])
    class Bad(Planner):
        def plan_form(self,*args):
            result=super().plan_form(*args);item=result['answers'][0]
            if bad=='unlisted':item['answer']='Probably'
            if bad=='unknown_source':item['sentence_ids']=['invented']
            if bad=='unknown_field':item['field_id']='999'
            if bad=='duplicate':result['answers'].append(dict(item))
            return result
    try:answers,pending=plan(store,job['host'],[f],[],[(f,'missing_fact')],Bad('Yes',tid),job)
    except Blocked:answers=[]
    assert not answers and cached(store,job['host'],f,job) is None


def test_onsite_alone_does_not_answer_compound_hours_question(store,job):
    store.put_facts({'onsite':'Yes'})
    with pytest.raises(Blocked):resolve(store,job['host'],field('Are you willing to work on-site full-time?', ['Yes','No']),context=job)


@pytest.mark.parametrize('prefix',[
    'Do you currently require employer-sponsored work authorization (e.g., employer visa sponsorship) to work in',
    'If currently authorized to work legally in the country or location to which you are applying, will you in the future require employer-sponsored work authorization (e.g., employer visa sponsorship) to continue working in',
])
def test_country_or_location_sponsorship_reuses_fact_with_country_scope(store,job,prefix):
    f=field(prefix+' the country or location where this role is based?*',['Yes','No'])
    answer=resolve(store,job['host'],f,context={**job,'location':'Chicago, IL'})
    assert answer['value']=='No'
    with pytest.raises(Blocked):resolve(store,job['host'],f,context={**job,'location':'Toronto, Canada'})


def test_country_for_the_position_uses_only_confirmed_local_authorization(store,job):
    question=field('Are you authorized to work lawfully in the country for the position in which you are applying within Fixture?',
                   ['Yes','No'])
    store.put_facts({'work_authorized_us':'Yes'})
    us_job={**job,'location':'Sunnyvale, California, United States'}
    answer=resolve(store,job['host'],question,context=us_job)
    assert answer['value']=='Yes' and answer['provenance']['fact_key']=='work_authorized_us'
    for context in ({**job,'location':'Toronto, Canada'}, {**us_job,'employment_countries':['United States','Canada']}):
        with pytest.raises(Blocked,match='missing_fact'):
            resolve(store,job['host'],question,context=context)


@pytest.mark.parametrize('label,help_text',[
    ('If you have a current work authorization/status, when does it expire? (Please enter N/A if you do not require work authorization.)',''),
    ('If applicable, please list any extension options for your current work authorization status.',
     'Please enter N/A if you do not require work authorization.'),
])
def test_visa_expiry_or_extension_uses_explicit_us_citizen_fallback(store,job,label,help_text):
    question={'label':label,'help_text':help_text,'type':'text','required':True,'options':[]}
    store.put_facts({'citizenship':'United States','work_authorized_us':'Yes','needs_sponsorship':'No'})
    us={**job,'location':'Chicago, IL'}
    answer=resolve(store,job['host'],question,context=us)
    assert answer['value']=='N/A'
    assert answer['provenance']['citizenship_revision']==store.facts()['citizenship']['revision']
    with pytest.raises(Blocked,match='missing_fact'):
        resolve(store,job['host'],question,context={**job,'location':'Toronto, Canada'})
    store.put_facts({'temporary_work_authorization':'Yes'})
    with pytest.raises(Blocked,match='mapping_review'):
        resolve(store,job['host'],question,context=us)


def test_independent_page_review_rejects_unsupported_inference():
    p=object.__new__(ClaudeProvider);p.observer=None
    responses=iter([{'answers':[{'field_id':'0','classification':'inferred','answer':'Yes','sentence_ids':['note'],'reason':''}]},
                    {'reviews':[{'field_id':'0','supported':False,'reason':'Only summer availability supplied; question is about winter.'}]}]*2)
    p.request=lambda *args:next(responses)
    result=p.plan_form([{'field_id':'0','field':field('Can you work during winter?',['Yes','No'])}],[{'id':'note','text':'Summer only.'}],{})
    assert result['answers'][0]['classification']=='missing' and result['answers'][0]['answer'] is None


def test_page_review_repairs_an_overstatement_before_asking_again():
    p=object.__new__(ClaudeProvider);p.observer=None;calls=[]
    def answer(value):
        return {'answers':[{'field_id':'0','classification':'inferred','answer':value,'sentence_ids':['note'],'reason':'Supported scope'}]}
    responses=iter([answer('Expert'),{'reviews':[{'field_id':'0','supported':False,'reason':'Comfortable debugging does not establish expert mastery.'}]},
                    answer('Comfortable'),{'reviews':[{'field_id':'0','supported':True,'reason':'Matches the explicit assessment.'}]}])
    def request(instruction,data,schema):
        calls.append(data);return next(responses)
    p.request=request
    result=p.plan_form([{'field_id':'0','field':field('Your proficiency?',['Comfortable','Expert'])}],
                       [{'id':'note','text':'I am comfortable tracing and debugging this flow.'}],{})
    assert result['answers'][0]['answer']=='Comfortable'
    assert len(calls)==4 and calls[2]['repair_feedback'][0]['field_id']=='0'
    assert calls[3]['proposed']['answers'][0]['answer']=='Comfortable'


def test_page_repair_requires_complete_independent_review():
    p=object.__new__(ClaudeProvider);p.observer=None
    draft={'answers':[{'field_id':'0','classification':'inferred','answer':'Yes','sentence_ids':['note'],'reason':''}]}
    responses=iter([draft,{'reviews':[{'field_id':'0','supported':False,'reason':'Unsupported'}]},draft,{'reviews':[]}])
    p.request=lambda *args:next(responses)
    with pytest.raises(Blocked,match='Incomplete page review'):
        p.plan_form([{'field_id':'0','field':field('Can you work winters?',['Yes','No'])}],[{'id':'note','text':'Summer only.'}],{})


def test_current_notes_survive_a_large_library_of_older_writing(store,job):
    from hireme.materials import save_basic_context
    from hireme.answers import _approved_sentences
    for n in range(8):store.put_template('experience',('I built Python software infrastructure for internship work. '*150)+str(n))
    save_basic_context(store,'Employment restrictions: I am not subject to any non-compete or non-solicitation restrictions.',0)
    sources=_approved_sentences(store,{**job,'field_context':{'label':'What legal restrictions apply?'}})
    assert any('non-compete' in s['text'] for s in sources)


def test_resume_hyperlinks_are_grounded_sources(store,job):
    from io import BytesIO
    from reportlab.pdfgen.canvas import Canvas
    from hireme.answers import _approved_sentences,_validate_writing
    import hashlib
    data=BytesIO();canvas=Canvas(data);canvas.drawString(50,700,'Puzzle Lab project')
    canvas.linkURL('https://puzzle.example.test/',(50,690,180,715));canvas.save()
    raw=data.getvalue();sha=hashlib.sha256(raw).hexdigest();name=sha+'.pdf'
    (store.root/'documents'/name).write_bytes(raw)
    store.db.execute("UPDATE documents SET hash=?,filename=? WHERE kind='resume'",(sha,name))
    sources=_approved_sentences(store,job)
    assert any(s['text']=='Resume link: https://puzzle.example.test/' and s['resume_hash']==sha for s in sources)


def test_missing_page_answers_only_recheck_after_approved_inputs_change(store,job):
    class Abstaining:
        calls=0
        def plan_form(self,targets,sources,context):
            self.calls+=1
            return {'answers':[{'field_id':targets[0]['field_id'],'classification':'missing','answer':None,
                                'sentence_ids':[],'reason':'No confirmed evidence for the requested project link.'}]}
    model=Abstaining()
    question=field('Which recent project should we look at?',type='url')
    pending=[(question,'missing_fact')]
    assert plan(store,job['host'],[question],[],pending,model,job)==([],pending)
    assert plan(store,job['host'],[question],[],pending,model,job)==([],pending)
    assert model.calls==1
    store.put_history_entry('project',{'name':'Tool','url':'https://example.test/tool','description':'Built a testing tool.'},
                            source='Applicant notes',confirmed=True)
    assert plan(store,job['host'],[question],[],pending,model,job)==([],pending)
    assert model.calls==2


def test_direct_applicant_verification_is_never_filled_by_the_model(store,job):
    question=field('Confirm this application is submitted directly by the applicant.', ['Yes','No'])
    with pytest.raises(Blocked,match='human_work_sample'):
        resolve(store,job['host'],question,context=job)
    planner=Planner('Yes')
    pending=[(question,'missing_fact')]
    assert plan(store,job['host'],[question],[],pending,planner,job)==([],pending)
    assert planner.calls==0


def test_optional_writing_waits_when_a_required_answer_needs_the_applicant(store,job):
    availability=field('Have you ever been debarred by the U.S. FDA or excluded by the OIG?')
    optional=field('Which project should we look at?',type='url')
    optional['required']=False
    provider=Planner('https://puzzle.example.test/')
    pending=[(availability,'missing_fact'),(optional,'missing_fact')]
    assert plan(store,job['host'],[availability,optional],[],pending,provider,job)==([],pending)
    assert provider.calls==0

    store.put_template('project','I shipped Puzzle Lab at https://puzzle.example.test/.')
    required=field('Which work sample can we look at?',type='url')
    answers,remaining=plan(store,job['host'],[availability,optional,required],[],
                           [*pending,(required,'missing_fact')],provider,job)
    assert [answer['field'] for answer in answers]==[required]
    assert remaining==pending and provider.calls==1


@pytest.mark.parametrize('widget',['radio','checkbox-group'])
def test_start_choice_uses_the_whole_advertised_summer_period(store,job,widget):
    from hireme.field_context import protected_from_model

    options=['Monday, May 31st, 2027','Monday, June 7th, 2027']
    question=field('What would be your preferred start date? Please select one of the two options below (or both, if you’re available for either).',
                   options,type=widget)
    context={**job,'description':'Length of program: 10–12 weeks (Summer 2027 roughly June through August).'}
    store.put_facts({'internship_start':'2027-05-14','internship_end':'2027-08-25'})
    assert protected_from_model(question)
    assert protected_from_model(field('Are you applying for more than one internship at Fixture? If so, why?'))
    answer=resolve(store,job['host'],question,context=context)
    assert answer['value']==options[0] and answer['provenance']['summer_start_dates']['maximum_weeks']==12
    with pytest.raises(Blocked,match='missing_fact'):
        resolve(store,job['host'],question,context={**context,'description':'Summer 2027 internship.'})
    store.put_facts({'internship_end':'2027-09-02'})
    with pytest.raises(Blocked,match='missing_fact'):
        resolve(store,job['host'],question,context=context)


def test_browser_plans_required_gaps_before_asking_or_filling(store,monkeypatch):
    from tests.test_browser import ats,local_job
    from hireme.browser import Browser
    # Use a browser-local page; no employer traffic or final submission.
    from patchright.sync_api import sync_playwright
    store.put_template('experience','I can work full-time onsite during summer 2027.')
    calls=[]
    class PageModel:
        def __init__(self,*args,**kwargs):pass
        def plan_form(self,targets,sources,context):
            calls.append(targets)
            assert not store.db.execute('SELECT 1 FROM questions WHERE resolved=0').fetchone()
            source=next(s for s in sources if 'template_id' in s)
            return {'answers':[{'field_id':t['field_id'],'classification':'inferred','answer':'Yes','sentence_ids':[source['id']]} for t in targets]}
    monkeypatch.setattr('hireme.provider.LazyProvider',PageModel)
    with sync_playwright() as p:
        chrome=p.chromium.launch(headless=True);page=chrome.new_page()
        html='''<h1>Software Engineer Intern Summer 2027</h1><p>Build Python software in San Francisco, United States.</p>
        <form><label>Email<input type=email name=email required></label><label>Full name<input name=name required></label>
        <label>Resume<input name=resume type=file required></label><label>Can you work full-time onsite during summer?
        <select name=availability required><option value="">Choose</option><option>Yes</option><option>No</option></select></label>
        <button type=submit>Submit application</button></form>'''
        page.route('http://fixture.invalid/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html))
        b=Browser(store,test_url='http://fixture.invalid');b.page=page;b.preparing=True
        j={'id':digest('page-plan-fixture'),'url':'http://fixture.invalid/application','host':'fixture.invalid','company':'Fixture',
           'title':'Software Engineer Intern Summer 2027','location':'San Francisco, United States','description':'Build Python software','source':'fixture'}
        store.upsert_job(j)
        assert b.apply(j,live=False)=='prepared'
        assert page.locator('select').input_value()=='Yes' and len(calls)==1
        assert not store.db.execute('SELECT 1 FROM questions WHERE resolved=0').fetchone()
        chrome.close()
