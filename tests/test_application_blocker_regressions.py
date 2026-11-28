import json
from pathlib import Path

import pytest

from hireme.answers import resolve, validate_package
from hireme.ats_adapters import AshbyPostingAdapter, GreenhouseAdapter
from hireme.graduation import required
from hireme.job_holds import annotate
from hireme.page_answers import plan
from hireme.util import Blocked, digest
from hireme.worker import cycle
from tests.test_ashby_alias_guard import marker, posting


def option_field(label, **extra):
    return {'label': label, 'type': 'select', 'options': ['Yes', 'No'], 'required': True, **extra}


@pytest.mark.parametrize('provider_name', ['claude-cli', 'codex-cli'])
def test_workshop_required_year_conflict_blocks_every_provider(store, job, package, provider_name, monkeypatch):
    store.update_settings({'provider': provider_name, 'tailored_writing': True})
    job = {**job, 'title': 'Software Engineer Intern (Summer 2027)'}
    field = option_field('Candidates must be in Omaha, NE for Summer 2026. Are you able to meet this requirement?')

    class Provider:
        def plan_form(self, *args):
            pytest.fail('The conflicting field must never be sent to a model')

    with pytest.raises(Blocked, match='posting_question_conflict'):
        resolve(store, job['host'], field, Provider(), context=job)
    pending = [(field, 'missing_fact')]
    assert plan(store, job['host'], [field], [], pending, Provider(), job) == ([], pending)
    with pytest.raises(Blocked, match='posting_question_conflict'):
        validate_package(store, job, {**package, 'answers': [
            {'field': field, 'value': 'Yes', 'provenance': {'page_plan': 2, 'sample_parts': []}}
        ]})

    greenhouse = {**job, 'url': 'https://job-boards.greenhouse.io/workshop/jobs/5237900007'}
    monkeypatch.setattr('hireme.net.Network.json', lambda *args: {'id': 5237900007, 'questions': [field]})
    with pytest.raises(Blocked, match='posting_question_conflict'):
        GreenhouseAdapter().check_public_questions(greenhouse)
    corrected = {**field, 'label': field['label'].replace('2026', '2027')}
    monkeypatch.setattr('hireme.net.Network.json', lambda *args: {'id': 5237900007, 'questions': [corrected]})
    GreenhouseAdapter().check_public_questions(greenhouse)


def test_sigma_agreement_requires_exact_posting_approval_even_with_old_model_answer(store, job, package):
    store.put_facts({'recruitment_data_consent': 'Yes'})
    field = option_field('Acknowledge, confirm, and agree to the following statements.',
                         help_text='I acknowledge the privacy notice and confirm the information is true and correct.',
                         help_links=[{'text': 'Notice', 'url': 'https://example.com/policy'}])
    host = job['host']
    old = {'field': field, 'value': 'Yes', 'provenance': {'page_plan': 2, 'sample_parts': []}}
    store.save_writing_answer(host, field['label'], field['options'], old)
    with pytest.raises(Blocked, match='application_agreement_review'):
        resolve(store, host, field, context=job)
    with pytest.raises(Blocked, match='application_agreement_review'):
        validate_package(store, job, {**package, 'answers': [old]})
    question = store.ask(job['id'], host, field['label'], field['options'], field=field, context=job)
    store.answer_question(question, 'Yes')
    answer = resolve(store, host, field, context=job)
    validate_package(store, job, {**package, 'answers': [*package['answers'],answer], 'facts_hash': digest(store.facts())})
    with pytest.raises(Blocked, match='application_agreement_review'):
        resolve(store, host, field, context={**job, 'id': 'another-requisition'})
    for changed in ({'help_text': 'I accept the updated policy.'}, {'help_links': []}):
        with pytest.raises(Blocked, match='application_agreement_review'):
            resolve(store, host, {**field, **changed}, context=job)


@pytest.mark.parametrize('value,reason', [('2027-11','graduation_mismatch'), ('2027-12',None),
                                         ('2028-05',None), ('2027','graduation_window_review')])
def test_sigma_exact_graduation_month_survives_html_and_initialism(value, reason):
    text = ('<ul><li>Applicants must be currently enrolled in a U.S. university undergraduate or graduate '
            'degree program with a graduation date of December 2027 or later.</li></ul>')
    if reason:
        with pytest.raises(Blocked, match=reason):required(text, value)
    else:required(text, value)


def test_snowflake_title_refresh_requires_exact_ashby_urls(store, job, monkeypatch):
    item = posting(store, job, 'snowflake', suffix='/application')
    url = item['url'].removesuffix('/application')
    entry = {'id': url.rsplit('/', 1)[-1], 'title': 'Software Engineer Intern (AI / ML) - Summer 2027',
             'jobUrl': url, 'applyUrl': url + '/application', 'descriptionHtml': '<p>Build Python software.</p>',
             'location': 'Menlo Park, CA', 'secondaryLocations': [{'location': 'Bellevue, WA'}]}
    monkeypatch.setattr('hireme.net.Network.json', lambda *args: {'jobs': [entry]})
    fresh = AshbyPostingAdapter().public_posting(item)
    assert (fresh['id'], fresh['url'], fresh['title']) == (item['id'], item['url'], entry['title'])
    assert fresh['location'] == 'Menlo Park, CA; Bellevue, WA'
    entry['applyUrl'] = entry['applyUrl'].replace('/snowflake/', '/other/')
    with pytest.raises(Blocked, match='posting_changed_review'):
        AshbyPostingAdapter().public_posting(item)


@pytest.mark.parametrize('region', ['', '.eu'])
def test_greenhouse_discovery_uses_exact_employer_title_and_content(store, monkeypatch, region):
    from hireme.discovery import posting
    from hireme.posting_inspection import inspect
    host=f'job-boards{region}.greenhouse.io'
    url=f'https://{host}/fixture/jobs/8404052'
    item=posting(url,'Fixture','Research Intern - Climate Modeling','US','simplify:internships')
    entry={'id':8404052,'title':'Research Internship, Climate Modeling','absolute_url':url,
           'location':{'name':'Seattle, WA'},
           'content':'&lt;p&gt;Build Python climate models.&lt;/p&gt;&lt;p&gt;Summer 2027.&lt;/p&gt;'}
    def read(_, target):
        assert target==f'https://boards-api{region}.greenhouse.io/v1/boards/fixture/jobs/8404052?content=true'
        return entry
    monkeypatch.setattr('hireme.net.Network.json',read)
    fresh=inspect(store,item)
    assert (fresh['id'],fresh['url'],fresh['title'])==(item['id'],url,entry['title'])
    assert fresh['location']=='Seattle, WA'
    assert fresh['description'].split()==['Build','Python','climate','models.','Summer','2027.']
    entry['absolute_url']=url.replace('/fixture/','/other/')
    with pytest.raises(Blocked, match='posting_changed_review'):
        inspect(store,item)


def test_greenhouse_refresh_reopens_only_legacy_screening_holds(store):
    from hireme.discovery import posting
    from hireme.job_holds import hold, ready
    item=posting('https://job-boards.greenhouse.io/fixture/jobs/123','Fixture','Research Intern','US','simplify:internships')
    store.upsert_job(item)
    for stage in ('screening','application'):
        hold(store,item,'posting_changed_review','Employer title changed',stage)
        assert not ready(store,item)
        store.db.execute("UPDATE job_holds SET dependency='legacy' WHERE job_id=?",(item['id'],))
        assert ready(store,item)==(stage=='screening')
    embed=posting('https://job-boards.greenhouse.io/embed/job_app?token=123','Fixture','Research Intern','US','simplify:internships')
    store.upsert_job(embed)
    hold(store,embed,'posting_changed_review','Employer title changed','screening')
    store.db.execute("UPDATE job_holds SET dependency='legacy' WHERE job_id=?",(embed['id'],))
    assert not ready(store,embed)


@pytest.mark.parametrize('method',['read_discovered_posting','check_public_questions'])
def test_greenhouse_public_dns_failure_leaves_rendered_fallback_available(monkeypatch, method):
    adapter=GreenhouseAdapter()
    item={'url':'https://job-boards.eu.greenhouse.io/fixture/jobs/123'}
    def unresolved(*args):raise Blocked('network_error')
    monkeypatch.setattr('hireme.net.Network.json',unresolved)
    assert getattr(adapter,method)(item) is None
    def cancelled(*args):raise Blocked('paused')
    monkeypatch.setattr('hireme.net.Network.json',cancelled)
    with pytest.raises(Blocked,match='paused'):
        getattr(adapter,method)(item)


def test_cycle_explains_ashby_aliases_before_detail_reads(store, job, monkeypatch):
    original = posting(store, job)
    alias = posting(store, job, suffix='/application')
    marker(store, original)
    monkeypatch.setattr('hireme.posting_inspection.inspect', lambda *args: pytest.fail('Fenced alias reached a posting read'))
    result = cycle(store, Path('.'), discover=False, live=False, job_ids=[alias['id']])
    assert result['eligible'] == result['attempts'] == result['detail_reads'] == 0
    assert result['screening_skips'] == {'ashby_draft_uncertain': 1}
    row = annotate(store, [{**alias, 'status': 'discovered'}])[0]
    assert row['hold']['reason'] == 'ashby_draft_uncertain'
    assert row['display_status'] == 'blocked'
    from hireme.ledger import search_jobs
    assert alias['id'] in {j['id'] for j in search_jobs(store,status='blocked')['jobs']}
    assert alias['id'] not in {j['id'] for j in search_jobs(store,status='discovered')['jobs']}
    assert json.loads(store.db.execute('SELECT detail FROM runs').fetchone()[0])['screening_skips'] == result['screening_skips']


def test_confirmed_ashby_alias_is_visible_without_rewriting_evidence(store, job, package):
    original = posting(store, job)
    alias = posting(store, job, suffix='/application')
    aid = store.prepare(original, {**package, 'job_id': original['id'], 'url': original['url']})
    store.begin_submit(aid)
    store.finish(aid, 'confirmed')
    marker(store, original)
    output = annotate(store, [{**alias, 'status': 'discovered'}])[0]
    assert output['display_status'] == 'confirmed'
    assert output['hold']['reason'] == 'already_applied_alias'
    from hireme.ledger import search_jobs
    assert alias['id'] in {j['id'] for j in search_jobs(store,status='confirmed')['jobs']}
    assert store.db.execute('SELECT state FROM applications WHERE id=?',(aid,)).fetchone()[0] == 'confirmed'
    assert not store.db.execute('SELECT 1 FROM applications WHERE job_id=?',(alias['id'],)).fetchone()


def test_restricted_summer_cycle_checks_internship_feed_before_broad_boards(store, monkeypatch):
    visited = []
    store.update_settings({'rollout_stage': 'restricted', 'seniority': ['summer-internship'],
                           'allowed_application_ats': ['ashby', 'greenhouse']})
    monkeypatch.setattr('hireme.rollout.check', lambda *args, **kwargs: False)
    monkeypatch.setattr('hireme.worker.sweep_simplify', lambda s, net, name, focused: visited.append((name, focused)))
    monkeypatch.setattr('hireme.worker.sweep_boards', lambda *args, **kwargs: visited.append('boards'))
    monkeypatch.setattr('hireme.worker.sweep_lists', lambda s, net, include_internships: visited.append(('lists', include_internships)))
    monkeypatch.setattr('hireme.worker.sweep_portals', lambda *args: None)
    monkeypatch.setattr('hireme.platform_connections.sweep_connections', lambda *args: None)
    cycle(store, Path('.'), live=False, limit=0)
    assert visited == [('internships', True), 'boards', ('lists', False)]


def test_sigma_visa_fields_use_explicit_citizenship_and_employer_wording(store, job):
    job = {**job, 'location': 'San Francisco, CA, United States'}
    store.put_facts({'citizenship': 'United States', 'needs_sponsorship': 'No'})
    status = {'label':'What is your current visa status?', 'type':'text', 'required':True,
              'help_text':'Please list either U.S. Citizen or specific visa'}
    sponsorship = option_field('Would you require a new H-1B sponsorship to work with us?*')
    assert resolve(store, job['host'], status, context=job)['value'] == 'U.S. Citizen'
    assert resolve(store, job['host'], sponsorship, context=job)['value'] == 'No'
    with pytest.raises(Blocked, match='missing_fact'):
        resolve(store, job['host'], {**status, 'help_text':'List a specific visa and its expiration date'}, context=job)
    store.put_facts({'citizenship':'Canada'})
    with pytest.raises(Blocked, match='missing_fact'):
        resolve(store, job['host'], status, context=job)


@pytest.mark.parametrize('with_remote_history', [False,True])
def test_official_ashby_refresh_retires_only_local_prepared_package(store, job, package, with_remote_history):
    item = posting(store, job)
    aid = store.prepare(item, {**package, 'job_id':item['id'], 'url':item['url']})
    if with_remote_history:marker(store,item)
    store.upsert_job({**item, 'title': 'Updated Software Engineering Intern', '_employer_posting_read': '2026-11-21'})
    current=store.db.execute('SELECT state FROM applications WHERE id=?',(aid,)).fetchone()
    assert bool(current) == with_remote_history


@pytest.mark.parametrize('label', [
    'Have you ever been or currently debarred by the U.S. FDA or excluded by the OIG?',
    'By agreeing below, I certify that I personally completed this application and that it was not filled out by AI tools.',
])
def test_ungroundable_disclosures_never_use_model_inference(store, job, label):
    store.update_settings({'tailored_writing':True})
    field=option_field(label)
    pending=[(field,'missing_fact')]

    class Provider:
        def plan_form(self,*args):pytest.fail('Ungroundable disclosure reached the model')

    assert plan(store,job['host'],[field],[],pending,Provider(),job)==([],pending)


class _CitingProvider:
    def __init__(self, prefix):self.prefix=prefix;self.calls=0
    def plan_form(self, targets, sources, context):
        self.calls+=1
        cited=next(s['id'] for s in sources if s['id'].startswith(self.prefix))
        return {'answers':[{'field_id':t['field_id'],'answer':'No','classification':'inferred',
                            'sentence_ids':[cited]} for t in targets]}


@pytest.mark.parametrize('label', [
    'Are any of your immediate family members practicing health care professionals that may use our products?',
    'Have you worked at Snowflake in the past in a Full-time, Part-time, contractor or Intern capacity?',
])
def test_derivable_disclosures_reach_the_model_but_need_fact_citations(store, job, label):
    store.update_settings({'tailored_writing':True})
    store.put_facts({'contacts_outside_resume':'No','worked_outside_resume':'No'})
    field=option_field(label)
    pending=[(field,'missing_fact')]
    resolved,remaining=plan(store,job['host'],[field],[],pending,_CitingProvider('fact:'),job)
    assert [a['value'] for a in resolved]==['No'] and remaining==[]
    assert resolved[0]['provenance']['grounded_protected']
    # The grounded answer is reused by deterministic resolution and validation.
    assert resolve(store,job['host'],field,context=job)['value']=='No'
    # A fact revision invalidates it.
    store.put_facts({'contacts_outside_resume':'Yes'})
    with pytest.raises(Blocked):
        resolve(store,job['host'],field,context=job)


def test_protected_answers_citing_resume_prose_are_rejected(store, job, monkeypatch):
    store.update_settings({'tailored_writing':True})
    store.put_facts({'worked_outside_resume':'No'})
    field=option_field('Have you worked at Snowflake in the past in a Full-time, Part-time, contractor or Intern capacity?')
    pending=[(field,'missing_fact')]
    import hireme.answers as answers
    original=answers._approved_sentences
    monkeypatch.setattr(answers,'_approved_sentences',lambda s,c:[{'id':'resume:0','text':'Intern at Example','resume_hash':'x'},*original(s,c)])
    resolved,remaining=plan(store,job['host'],[field],[],pending,_CitingProvider('resume:'),job)
    assert resolved==[] and remaining==pending


def _prior_question(company):
    return option_field(f'Have you applied to this role at {company} previously?')


def test_prior_company_application_needs_ledger_and_mail_evidence(store, job, monkeypatch):
    from hireme.answers import _prior_company_application
    context={**job,'company':'Akuna Capital','id':'new-akuna'}
    field=_prior_question('Akuna')
    # Without the mail scan setting there is no evidence for "No".
    store.update_settings({'gmail_prior_applications':False})
    assert _prior_company_application(store,field,context) is None
    store.update_settings({'gmail_prior_applications':True})
    monkeypatch.setattr('hireme.prior_applications.require_recent_check',lambda s,j:None)
    monkeypatch.setattr('hireme.prior_applications.check_saved',lambda s,j:None)
    assert _prior_company_application(store,field,context)['value']=='No'
    # A stale or failed mail check abstains.
    def stale(s,j):raise Blocked('prior_application_check_required')
    monkeypatch.setattr('hireme.prior_applications.require_recent_check',stale)
    assert _prior_company_application(store,field,context) is None
    # Another employer's name is not this question.
    assert _prior_company_application(store,_prior_question('Jane Street'),context) is None


def test_prior_company_application_uses_recorded_outcomes(store, job, package, monkeypatch):
    from hireme.answers import _prior_company_application
    earlier={**job,'id':'akuna-earlier','company':'Akuna Capital','url':job['url']+'-earlier'}
    store.upsert_job(earlier)
    aid=store.prepare(earlier,{**package,'job_id':earlier['id'],'url':earlier['url']})
    context={**job,'company':'Akuna Capital','id':'akuna-new'}
    store.update_settings({'gmail_prior_applications':True})
    monkeypatch.setattr('hireme.prior_applications.require_recent_check',lambda s,j:None)
    monkeypatch.setattr('hireme.prior_applications.check_saved',lambda s,j:None)
    # A local draft was never sent.
    assert _prior_company_application(store,_prior_question('Akuna'),context)['value']=='No'
    store.begin_submit(aid);store.finish(aid,'unknown')
    assert _prior_company_application(store,_prior_question('Akuna'),context) is None
    store.db.execute("UPDATE applications SET state='confirmed' WHERE id=?",(aid,))
    assert _prior_company_application(store,_prior_question('Akuna'),context)['value']=='Yes'


def test_manual_work_stop_quotes_the_employer_ai_restriction():
    from hireme.answers import manual_work_detail, page_requires_manual_work
    text="Why does this role interest you (please don't use AI)?\nResume"
    assert page_requires_manual_work(text)
    detail=manual_work_detail(text)
    assert "please don't use AI" in detail and 'yourself' in detail
    assert 'without AI' in manual_work_detail('In a few sentences without using AI, why Prophet?')
    assert manual_work_detail('Complete this coding challenge.').startswith('The employer asks for a test')
