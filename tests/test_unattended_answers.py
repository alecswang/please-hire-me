import pytest

from hireme.answers import resolve, validate_package, _discovery_answer
from hireme.job_holds import hold, ready
from hireme.util import Blocked, digest


@pytest.mark.parametrize('source', ['gh:coinbase', 'official_board'])
def test_official_listing_can_supply_career_page_without_a_question(source):
    answer = _discovery_answer('How did you hear about this job?*', ['Career Page', 'Referral', 'Job Board'], {'source': source})
    assert answer == {'value': 'Career Page', 'provenance': {'job_source': source}}


def test_confirmed_imc_application_supersedes_the_earlier_no(store,job,monkeypatch):
    monkeypatch.setattr('hireme.util.now',lambda:'2026-11-18T08:00:00+00:00')
    from hireme.discovery import posting
    from tests.test_ledger import application
    question = {'label':'Have you applied to this role or another role @IMC within the last 12-18 months? *',
                'type':'select','options':['Yes','No'],'required':True}
    current = {**job,'company':'IMC'}
    store.upsert_job(current)
    qid = store.ask(current['id'],current['host'],question['label'],question['options'],field=question,context=current)
    store.answer_question(qid,'No')
    assert resolve(store,current['host'],question,context=current)['value']=='No'
    prior = posting('https://job-boards.greenhouse.io/imc/jobs/12345','IMC','Prior role','New York, NY','fixture')
    store.upsert_job(prior)
    application(store,prior,'2026-11-17T22:00:00+00:00',state='confirmed')
    assert resolve(store,current['host'],question,context=current)['value']=='Yes'


def question(label):
    return {'label': label, 'type': 'select', 'required': True,
            'options': ['Yes', 'No'], 'maxlength': -1}


def test_confirmed_age_answers_question_with_a_minimum_age_notice(store,job):
    store.put_facts({'over_18':'Yes'})
    field=question('Are you 18 years or older? If you are under 18, hire is subject to verification that you are of minimum and legal age*')
    answer=resolve(store,job['host'],field,context=job)
    assert answer['value']=='Yes'
    assert answer['provenance']['fact_key']=='over_18'


@pytest.mark.parametrize('preference',['No','Yes'])
def test_declining_sms_can_decline_combined_messaging_without_granting_consent(store,job,package,preference):
    store.put_facts({'sms':preference})
    field=question('Would you like to receive communications via SMS and/or WhatsApp to the number provided on your application? Message & data rates may apply.')
    if preference=='Yes':
        with pytest.raises(Blocked,match='missing_fact'):
            resolve(store,job['host'],field,context=job)
    else:
        answer=resolve(store,job['host'],field,context=job)
        assert answer['value']=='No'
        assert answer['provenance']['fact_key']=='sms'
        package.update(answers=[answer],steps=[],facts_hash=digest(store.facts()))
        validate_package(store,job,package)
        store.put_facts({'sms':'Yes'})
        with pytest.raises(Blocked):
            validate_package(store,job,package)


@pytest.mark.parametrize('label', ['Still Student?', 'Are you currently a student?'])
def test_current_student_uses_confirmed_history_and_revalidates(store, job, package, monkeypatch, label):
    monkeypatch.setattr('hireme.util.now', lambda: '2026-10-28T00:00:00+00:00')
    entry = store.put_history_entry('education', {
        'institution': 'Fixture University', 'current': True,
        'start': '2025-08', 'expected_end': '2028-05',
    }, source='applicant-confirmed fixture', confirmed=True)
    answer = resolve(store, job['host'], question(label), context=job)
    assert answer['value'] == 'Yes'
    assert answer['provenance']['current_student_history']['id'] == entry['id']
    package.update(answers=[answer], steps=[])
    validate_package(store, job, package)
    store.withdraw_history_entry(entry['id'])
    with pytest.raises(Blocked):
        validate_package(store, job, package)


@pytest.mark.parametrize('confirmed,current,start,end', [
    (False, True, '2025-08', '2028-05'),
    (True, False, '2025-08', '2028-05'),
    (True, True, '2027-08', '2028-05'),
    (True, True, '2024-08', '2025-05'),
])
def test_student_status_is_not_guessed(store, job, monkeypatch, confirmed, current, start, end):
    monkeypatch.setattr('hireme.util.now', lambda: '2026-10-28T00:00:00+00:00')
    store.put_history_entry('education', {
        'institution': 'Fixture University', 'current': current,
        'start': start, 'expected_end': end,
    }, source='fixture', confirmed=confirmed)
    class ForbiddenModel:
        def match_field(self,*args):raise AssertionError('Student status must not fall through to model inference')
        def context_answer(self,*args):raise AssertionError('Student status must not fall through to writing')
    with pytest.raises(Blocked,match='missing_fact'):
        resolve(store, job['host'], question('Still Student?'), ForbiddenModel(), context=job)


def test_branded_careers_source_uses_posting_provenance():
    context = {'company': 'grow-therapy', 'source': 'ash:grow-therapy'}
    options = ['LinkedIn', 'Grow website/careers page', 'Grow Engineering Blog', 'Other - Please describe']
    answer = _discovery_answer('How did you hear about this role?', options, context)
    assert answer == {'value': 'Grow website/careers page',
                      'provenance': {'job_source': 'ash:grow-therapy'}}


@pytest.mark.parametrize('option',['Corporate Website','Other (none of the above)'])
def test_board_discovery_can_pick_a_compatible_source_choice(option):
    context={'source':'gh:acme','company':'Acme'}
    assert _discovery_answer('How did you hear about this job?',['Referral',option],context)=={
        'value':option,'provenance':{'job_source':'gh:acme'}}


def test_closest_graduation_uses_month_distance_only_when_requested(store,job):
    store.put_facts({'graduation':'2028-05'})
    field={**question('When do you expect to graduate? (Select the closest date.)'),
           'options':['Before 2027','December 2027','June 2028','December 2028']}
    answer=resolve(store,job['host'],field,context=job)
    assert answer['value']=='June 2028'
    with pytest.raises(Blocked,match='option_mismatch'):
        resolve(store,job['host'],{**field,'options':['April 2028','June 2028']},context=job)


def test_summer_term_selection_requires_the_availability_fact_and_matching_posting(store,job):
    store.update_settings({'contextual_preferences':True})
    store.put_facts({'earliest_start':'2027-05','summer_2027_available':'Yes'})
    summer='Summer (May - September 2027)'
    field={**question('Which term(s) are you available to intern?'),
           'options':['Winter/Spring (January - May 2027)',summer]}
    assert resolve(store,job['host'],field,context=job)['value']==summer
    with pytest.raises(Blocked,match='missing_fact'):
        resolve(store,job['host'],field,context={**job,'title':'Software Engineer Intern Winter 2027'})


def test_citizenship_answers_exact_us_student_visa_question(store,job):
    store.put_facts({'citizenship':'United States'})
    field=question('Are you a student in F-1 status who plans to work pursuant to curricular practical training (CPT), or optional practical training (OPT)?')
    assert resolve(store,job['host'],field,context=job)['value']=='No'
    store.put_facts({'temporary_work_authorization':'Yes'})
    with pytest.raises(Blocked,match='mapping_review'):
        resolve(store,job['host'],field,context=job)


def test_returning_to_school_uses_confirmed_enrollment_and_internship_dates(store,job,monkeypatch):
    monkeypatch.setattr('hireme.util.now',lambda:'2026-11-21T20:00:00+00:00')
    store.put_facts({'school':'Example University','college_start':'2025-08','internship_end':'2027-08-25'})
    field=question('Are you currently enrolled in a university or program and will return to the program upon completion of internship?')
    assert resolve(store,job['host'],field,context=job)['value']=='Yes'
    store.put_facts({'graduation':'2027-08'})
    with pytest.raises(Blocked,match='missing_fact'):
        resolve(store,job['host'],field,context=job)


@pytest.mark.parametrize('choice',['Job Board Not Listed','Other Job Board'])
def test_unlisted_job_board_requires_actual_board_discovery(choice):
    options=['Company Career Site','LinkedIn',choice,'Previously worked here']
    assert _discovery_answer('How Did You Hear About Us?*',options,{'source':'simplify:internships'})=={
        'value':choice,'provenance':{'job_source':'simplify:internships'}}
    assert _discovery_answer('How Did You Hear About Us?*',[choice],{'source':'portal:acme'}) is None
    assert _discovery_answer('How Did You Hear About Us?*',[choice],{'source':'user'}) is None


@pytest.mark.parametrize('source,company,options', [
    ('user', 'grow-therapy', ['Grow website/careers page']),
    ('ash:grow-therapy', 'grow-therapy', ['Growly website/careers page']),
    ('ash:grow-therapy', 'grow-therapy', ['Grow Engineering Blog', 'Employee referral']),
    ('gh:the-brattle-group', 'the-brattle-group', ['The website/careers page']),
    ('ash:grow-therapy', 'grow-therapy', ['Grow website/careers page', 'Grow website / careers page']),
])
def test_source_choice_does_not_guess_or_select_ambiguous_options(source, company, options):
    assert _discovery_answer('How did you hear about us?', options,
                             {'source': source, 'company': company}) is None


def test_answer_fix_reconsiders_unattempted_holds_without_releasing_uncertainty(store, job, package, monkeypatch):
    monkeypatch.setattr('hireme.answers.AUTOMATIC_ANSWER_VERSION', 1)
    hold(store, job, 'missing_answers')
    assert not ready(store, job)
    monkeypatch.setattr('hireme.answers.AUTOMATIC_ANSWER_VERSION', 2)
    assert ready(store, job)
    aid = store.prepare(job, package)
    store.begin_submit(aid)
    store.finish(aid, 'unknown')
    assert not ready(store, job)








@pytest.mark.parametrize('location,allowed',[('San Francisco, CA',True),('Toronto, Canada',False)])
def test_descriptive_work_authorization_needs_us_posting_evidence(store,job,location,allowed):
    f=question('Are you legally authorized to work in the country where the job is located?*')
    f['options']=['Yes, I am currently legally authorized to work in the country where the jobs is located.',
                  'No, I am not currently legally authorized to work in the country where the job is located.']
    store.put_facts({'work_authorized_us':'Yes'})
    context={**job,'location':location}
    if allowed:
        assert resolve(store,job['host'],f,context=context)['value']==f['options'][0]
    else:
        with pytest.raises(Blocked):resolve(store,job['host'],f,context=context)


@pytest.mark.parametrize('text',[
    'I certify that I personally completed this application and that it was not filled out, in whole or in part, by another person or by an artificial intelligence (AI) tool on my behalf.',
    'I confirm this application was not written by an AI tool.',
    'I confirm this application has not been prepared by artificial intelligence.',
])
def test_applicant_only_attestations_require_manual_work(text):
    from hireme.answers import page_requires_manual_work
    assert page_requires_manual_work(text)


def test_employer_ai_work_description_is_not_an_applicant_attestation():
    from hireme.answers import page_requires_manual_work
    assert not page_requires_manual_work('Build AI tools and develop well-tested systems. AI-assisted development experience is welcome.')


def test_company_first_awareness_is_not_inferred_from_discovery():
    with pytest.raises(Blocked,match='missing_fact'):
        _discovery_answer('How did you first learn about Grow Therapy?',
                          ['Grow website/careers page'],{'company':'grow-therapy','source':'ash:grow-therapy'})


def test_year_only_graduation_overlap_requires_month_precision():
    from hireme.graduation import matches,endpoint
    with pytest.raises(Blocked,match='graduation_window_review'):
        matches('2028',(endpoint('May 2028')[0],endpoint('June 2028')[1]))


@pytest.mark.parametrize('binding',['template','fact'])
def test_valid_student_history_overrides_legacy_bindings(store,job,monkeypatch,binding):
    monkeypatch.setattr('hireme.util.now',lambda:'2026-10-28T00:00:00+00:00')
    f=question('Still Student?')
    store.put_facts({'school':'Fixture University'})
    store.put_history_entry('education',{'institution':'Fixture University','current':True,
        'start':'2025-08','expected_end':'2028-05'},source='fixture',confirmed=True)
    if binding=='template':
        tid=store.put_template('experience','I am currently a student at Fixture University.')
        store.bind_field(job['host'],f['label'],f['options'],template_id=tid)
    else:store.bind_field(job['host'],f['label'],f['options'],fact_key='school')
    a=resolve(store,job['host'],f,context=job)
    assert a['value']=='Yes' and 'current_student_history' in a['provenance']


@pytest.mark.parametrize('cache',['writing','saved','binding'])
def test_legacy_student_answers_cannot_bypass_expired_history(store,job,monkeypatch,cache):
    monkeypatch.setattr('hireme.util.now',lambda:'2026-10-28T00:00:00+00:00')
    f=question('Still Student?')
    store.put_history_entry('education',{'institution':'Fixture University','current':True,
        'start':'2024-08','expected_end':'2025-05'},source='fixture',confirmed=True)
    if cache=='writing':store.save_writing_answer(job['host'],f['label'],f['options'],{'value':'Yes','provenance':{'sample_parts':[]}})
    elif cache=='saved':
        qid=store.ask(job['id'],job['host'],f['label'],f['options'],'missing_fact',field=f,context=job)
        store.answer_question(qid,'Yes')
    else:
        tid=store.put_template('experience','I am currently a student at Fixture University.')
        store.bind_field(job['host'],f['label'],f['options'],template_id=tid)
    with pytest.raises(Blocked,match='missing_fact'):resolve(store,job['host'],f,context=job)
