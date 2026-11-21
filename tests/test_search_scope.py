import pytest
from pathlib import Path
from hireme.policy import eligible,employment_kind
from hireme.util import Blocked,digest
from hireme.worker import cycle

@pytest.mark.parametrize('title,description',[
 ('Software Engineer New Grad','Previous internship experience required.'),
 ('Summer 2027 Software Engineer - New Grad','Our internship program develops engineers.'),
 ('Member of Technical Staff (Early Career - Industry)','Internship experience is valued.'),
 ('Software Engineer','Mentor an intern and lead our internship program.'),
])
def test_internship_search_excludes_incidental_description_mentions(store,job,title,description):
    store.update_settings({'seniority':['internship','part-time','summer-internship']})
    with pytest.raises(Blocked,match='fulltime_out_of_scope'):
        eligible({**job,'title':title,'description':description},store.settings(),store.facts())

@pytest.mark.parametrize('changes,kind',[
 ({'title':'Software Engineer Intern','employment_type':'FullTime'},'internship'),
 ({'title':'Part-Time Software Developer'},'part-time'),
 ({'title':'Research Software Engineer','employment_type':'PartTime'},'part-time'),
 ({'title':'Software Engineer','description':'This position is a part-time role.'},'part-time'),
 ({'title':'Software Engineer','description':'This role is an internship for students.'},'internship'),
 ({'title':'Software Engineer','source':'simplify:internships'},'internship'),
 ({'title':'Software Engineer New Grad','source':'simplify:internships'},'new-grad'),
 ({'title':'NVIDIA 2027 Internships: Software Engineering','employment_type':'FullTime'},'internship'),
 ({'title':'Software Engineering Internships Summer 2027'},'internship'),
 ({'title':'Software Engineer','employment_type':'Internships'},'internship'),
 ({'title':'Software Engineer New Grad','employment_type':'Internships'},'new-grad'),
 ({'title':'Software Engineer New Grad - Internships Program'},'new-grad'),
 ({'title':'Software Engineer - Interns Team','description':'Mentor interns on the team.'},'new-grad'),
 ({'title':'Software Engineer','employment_type':'Interns'},'new-grad'),
 ({'title':'Software Engineer','description':'Our internships program hires students. You will mentor interns.'},'new-grad'),
])
def test_role_type_uses_advertised_title_and_structured_context(job,changes,kind):
    assert employment_kind({**job,**changes})==kind


def test_official_nvidia_2027_internships_software_title_is_eligible_without_fulltime_opt_in(store,job):
    # Official JR2023495 aggregates internships under the plural title.
    title='NVIDIA 2027 Internships: Software Engineering'
    store.update_settings({'seniority':['internship','summer-internship']})
    candidate={**job,'title':title,'employment_type':'FullTime'}
    assert eligible(candidate,store.settings(),store.facts())[0]>0
    # A year alone does not establish a summer-only placement.
    store.update_settings({'seniority':['summer-internship']})
    with pytest.raises(Blocked,match='internship_out_of_scope'):
        eligible(candidate,store.settings(),store.facts())


def test_part_time_scope_and_hourly_minimum(store,job):
    j={**job,'title':'Software Engineer Part-Time','compensation':{'currency':'USD','period':'hour','min':30}}
    with pytest.raises(Blocked,match='parttime_out_of_scope'):eligible(j,store.settings(),store.facts())
    store.update_settings({'seniority':['part-time'],'min_hourly_usd':25,'min_annual_usd':100000})
    eligible(j,store.settings(),store.facts())
    store.update_settings({'min_hourly_usd':35})
    with pytest.raises(Blocked,match='compensation_mismatch'):eligible(j,store.settings(),store.facts())


def test_summer_only_scope_does_not_enable_full_time_or_winter(store,job):
    store.update_settings({'seniority':['summer-internship']})
    eligible(job,store.settings(),store.facts())
    with pytest.raises(Blocked,match='internship_out_of_scope'):
        eligible({**job,'title':'Software Engineer Intern Winter 2027'},store.settings(),store.facts())
    with pytest.raises(Blocked,match='fulltime_out_of_scope'):
        eligible({**job,'title':'Software Engineer New Grad Summer 2027'},store.settings(),store.facts())

@pytest.mark.parametrize('state,confirmation,reason',[
 ('unknown','','company_uncertain'),
 ('awaiting_verification','','company_verification_pending'),
 ('not_submitted','Your application submission was flagged as possible spam.','company_submission_rejected'),
])
def test_company_hold_prevents_browser_and_model_even_through_alias(store,job,package,state,confirmation,reason):
    aid=store.prepare(job,package);store.begin_submit(aid);store.finish(aid,state,confirmation)
    store.update_settings({'company_aliases':{'Acme':'Acme Technologies'}})
    other={**job,'id':digest('another-job'),'url':job['url']+'-other','company':'Acme Technologies'}
    store.upsert_job(other)
    class ForbiddenBrowser:
        def __init__(self,*args):pytest.fail('Company held before opening browser')
    result=cycle(store,Path.cwd(),discover=False,browser_factory=ForbiddenBrowser)
    assert result['attempts']==0 and result['reasons'][reason]==1
    assert not store.db.execute('SELECT 1 FROM model_requests').fetchone()
    assert store.application_record(aid)['state']==state


def test_new_grad_false_positive_never_reaches_browser(store,job):
    store.update_settings({'seniority':['internship','part-time','summer-internship']})
    store.upsert_job({**job,'title':'Software Engineer New Grad','description':'Python TypeScript. Prior internship desirable.'})
    class ForbiddenBrowser:
        def __init__(self,*args):pytest.fail('Full-time role reached browser')
    result=cycle(store,Path.cwd(),discover=False,browser_factory=ForbiddenBrowser)
    assert result['attempts']==0 and result['reasons']=={'fulltime_out_of_scope':1}


def test_discovery_question_uses_actual_board_source_and_revalidates(store,job,package):
    from hireme.answers import resolve,validate_package
    from tests.test_answer_reuse import field
    j={**job,'company':'Gallup','source':'gh:gallup'}
    store.upsert_job(j)
    f=field('What led you to apply for this opportunity at Gallup? Select all that apply.','checkbox',['LinkedIn','Gallup Careers website','Other'])
    answer=resolve(store,j['host'],f,context=j)
    assert answer['value']=='Gallup Careers website' and answer['provenance']=={'job_source':'gh:gallup'}
    p={**package,'answers':[answer],'steps':[{'fields':[f]}]}
    validate_package(store,j,p)
    with pytest.raises(Blocked,match='unsupported_or_stale_answer'):
        validate_package(store,{**j,'source':'simplify:internships'},p)


@pytest.mark.parametrize('ats,data',[
 ('ash',{'jobs':[{'jobUrl':'https://jobs.ashbyhq.com/acme/part','title':'Software Engineer','location':'San Francisco','employmentType':'PartTime'}]}),
 ('lv',[{'hostedUrl':'https://jobs.lever.co/acme/part','text':'Software Engineer','categories':{'location':'San Francisco','commitment':'Part-time'}}]),
])
def test_discovery_retains_employment_type(ats,data):
    from hireme.discovery import probe
    class Network:
        def json(self,url):return data
    jobs=probe(Network(),ats,'acme')
    assert len(jobs)==1 and employment_kind(jobs[0])=='part-time'


def test_excluded_role_questions_leave_action_queue_without_erasing_evidence(store,job):
    from hireme.ledger import summary
    from hireme.question_ledger import search_questions
    store.ask(job['id'],job['host'],'Current education status',['Student','Graduate'],'option_mismatch')
    assert summary(store)['question_count']==1
    original=[dict(row) for row in store.db.execute('SELECT * FROM questions')]
    store.block(job['id'],'fulltime_out_of_scope')
    assert summary(store)['question_count']==0 and summary(store)['attention_count']==0
    assert search_questions(store)['total']==0 and store.snapshot()['questions']==[]
    assert [dict(row) for row in store.db.execute('SELECT * FROM questions')]==original
    store.db.execute("UPDATE jobs SET status='discovered',reason='' WHERE id=?",(job['id'],))
    assert summary(store)['question_count']==1 and search_questions(store)['total']==1
    assert len(store.snapshot()['questions'])==1


@pytest.mark.parametrize('title',[
 'Backend Engineering Intern (2027 Summer Internship)',
 'Full Stack Engineering Intern (2027 Summer Internship)',
 'Fullstack Engineer Intern - Product Team',
 'Frontend Engineer Intern - Product & UX/UI',
 'AI/SWE Intern',
])
def test_software_scope_accepts_observed_standard_title_variants(store,job,title):
    eligible({**job,'title':title},store.settings(),store.facts())


def test_reverse_season_year_respects_availability(store,job):
    store.put_facts({'earliest_start':'2027-05'})
    store.update_settings({'seniority':['summer-internship']})
    eligible({**job,'title':'Software Intern (2027 Summer)'},store.settings(),store.facts())
    store.update_settings({'seniority':['internship']})
    with pytest.raises(Blocked,match='start_window_mismatch'):
        eligible({**job,'title':'Software Intern (2026 Summer)'},store.settings(),store.facts())


def test_live_hourly_rate_and_veteran_variants_reuse_confirmed_context(store,job,package):
    from hireme.answers import resolve,validate_package,category
    from tests.test_answer_reuse import field
    store.put_facts({'salary':'30/hr','veteran':'I am not a veteran'})
    f=field('Please indicate your hourly rate requirement:','number');f.update(min='0',step='any')
    a=resolve(store,job['host'],f,context=job)
    assert a['value']=='30' and a['provenance']['fact_key']=='salary'
    v=resolve(store,job['host'],field('Veteran Status*','select',['I am not a protected veteran','I identify as one or more of the classifications of a protected veteran',"I don't wish to answer"]),context=job)
    assert v['value']=='I am not a protected veteran'
    validate_package(store,job,{**package,'facts_hash':digest(store.facts()),'answers':[*package['answers'],a,v]})
    store.put_facts({'salary':'100000/year'})
    with pytest.raises(Blocked,match='missing_fact'):resolve(store,job['host'],f,context=job)
    assert category('What are your career plans?')=='motivation'
    assert category('What are your career aspirations?')=='motivation'


def test_named_campus_radius_uses_confirmed_enrollment_and_revalidates(store,job,package,monkeypatch):
    from hireme.answers import resolve,validate_package
    from tests.test_answer_reuse import field
    monkeypatch.setattr('hireme.util.now',lambda:'2026-10-04T12:00:00+00:00')
    store.put_facts({'school':'University of California, Berkeley','college_start':'2025-08','graduation':'2028-05'})
    f=field('Do you currently attend a college or university within an 80-mile radius of San Francisco, CA? *','select',['Yes','No'])
    a=resolve(store,job['host'],f,context=job)
    assert a['value']=='Yes' and a['provenance']['campus_radius']['school_revision']==store.facts()['school']['revision']
    validate_package(store,job,{**package,'facts_hash':digest(store.facts()),'answers':[*package['answers'],a]})
    store.put_facts({'school':'Different University'})
    with pytest.raises(Blocked):validate_package(store,job,{**package,'facts_hash':digest(store.facts()),'answers':[*package['answers'],a]})
    assert not store.db.execute('SELECT 1 FROM model_requests').fetchone()


def test_same_school_and_degree_synonyms_choose_known_equivalent_without_model(store,job):
    from hireme.answers import resolve
    from tests.test_answer_reuse import field
    store.put_facts({'school':'University of California, Berkeley','degree':'B.S.'})
    options=['University of California - Berkeley','University of California Berkeley','Berkeley College']
    a=resolve(store,job['host'],field('School*','select',options),context=job)
    assert a['value'] in options[:2] and a['provenance']['fact_key']=='school'
    d=resolve(store,job['host'],field('Degree*','select',['Bachelors',"Bachelor's Degree",'Masters']),context=job)
    assert d['value']=='Bachelors' and d['provenance']['fact_key']=='degree'
    assert not store.db.execute('SELECT 1 FROM model_requests').fetchone()


def test_coding_interview_preference_uses_opt_in_confirmed_skills(store,job):
    from hireme.answers import resolve
    from tests.test_answer_reuse import field
    store.update_settings({'contextual_preferences':True})
    f=field('If you were to join us for a technical interview, what is your preferred coding language when answering general coding questions?','select',['Java','Python','C++'])
    a=resolve(store,job['host'],f,context=job)
    assert a['value']=='Python' and 'contextual_preference' in a['provenance']
    store.update_settings({'contextual_preferences':False})
    with pytest.raises(Blocked):resolve(store,job['host'],f,context=job)


@pytest.mark.parametrize('option',['2028 - Spring','Spring 2028','May 2028','2028-05'])
def test_graduation_choice_formats_preserve_confirmed_month(store,job,option):
    from hireme.answers import resolve
    f={'label':'Expected graduation.*','type':'combobox','required':True,'options':[option,'2028 - Fall','Other'],'maxlength':-1}
    assert resolve(store,job['host'],f,context=job)['value']==option


def test_free_text_discovery_uses_recorded_board_without_model(store,job):
    from hireme.answers import resolve
    f={'label':'How did you hear about us? If Other, please specify','type':'text','required':True,'options':[],'maxlength':255}
    a=resolve(store,job['host'],f,context={**job,'source':'gh:acme'})
    assert a['value']=='Your Greenhouse careers page.' and a['provenance']=={'job_source':'gh:acme'}
    with pytest.raises(Blocked,match='missing_fact'):resolve(store,job['host'],f,context={**job,'source':'user'})


def test_completed_resume_history_maps_never_worked_only_to_the_named_employer(store,job):
    from hireme.answers import resolve
    store.put_facts({'worked_outside_resume':'No'})
    f={'label':'Have you ever worked for Acme as an employee, intern or contractor?','type':'combobox','required':True,
       'options':['I currently work at Acme','I have never worked at Acme'],'maxlength':-1}
    assert resolve(store,job['host'],f,context=job)['value']=='I have never worked at Acme'
    with pytest.raises(Blocked):resolve(store,job['host'],{**f,'options':['I have never worked at Another Company']},context=job)
    with pytest.raises(Blocked):resolve(store,job['host'],{**f,'options':['I have never worked at Acme and have no family relationships']},context=job)


def test_disability_scope_is_never_broadened_to_unconfirmed_past_history(store,job):
    from hireme.answers import resolve
    f={'label':'Disability status','type':'select','required':True,'options':["No, I don't have a disability"],'maxlength':-1}
    store.put_facts({'disability':'No, I do not have a disability and have not had one in the past'})
    assert resolve(store,job['host'],f,context=job)['value']==f['options'][0]
    store.put_facts({'disability':'No, I do not have a disability or have had one in the past'})
    assert resolve(store,job['host'],f,context=job)['value']==f['options'][0]
    with pytest.raises(Blocked):resolve(store,job['host'],{**f,'options':['No, I do not have a disability and have not had one in the past']},context=job)
    store.put_facts({'disability':'No, I do not have a disability'})
    with pytest.raises(Blocked):resolve(store,job['host'],{**f,'options':['No, I do not have a disability and have not had one in the past']},context=job)


def test_current_field_retires_old_question_scope_for_same_requisition_without_reusing_approval(store,job):
    from hireme.answers import resolve
    store.put_facts({'school':'UC Berkeley'})
    f={'label':'School','type':'combobox','required':True,'options':['UC Berkeley'],'maxlength':-1}
    store.ask(job['id'],job['host']+'|acme-old',f['label'],f['options'],'missing_fact',field=f,context=job)
    assert store.db.execute('SELECT resolved FROM questions').fetchone()[0]==0
    assert resolve(store,job['host']+'|acme',f,context=job)['value']=='UC Berkeley'
    assert store.db.execute('SELECT resolved FROM questions').fetchone()[0]==1
    assert store.db.execute('SELECT count(*) FROM answers').fetchone()[0]==0


def test_current_school_retires_legacy_dynamic_choices_but_preserves_other_jobs_and_dates(store,job):
    from hireme.answers import resolve
    store.put_facts({'school':'UC Berkeley'})
    legacy=store.ask(job['id'],job['host'],'School*',['Old lookup choice'],'option_mismatch')
    other=store.ask('another-job',job['host'],'School*',['Other lookup choice'],'option_mismatch')
    date=store.ask(job['id'],job['host'],'End date year',[],'mapping_review')
    f={'label':'School*','type':'combobox','required':True,'options':['UC Berkeley'],'maxlength':-1,'section':'education'}
    assert resolve(store,job['host'],f,context=job)['value']=='UC Berkeley'
    assert store.db.execute('SELECT resolved FROM questions WHERE id=?',(legacy,)).fetchone()[0]==1
    assert all(store.db.execute('SELECT resolved FROM questions WHERE id=?',(qid,)).fetchone()[0]==0 for qid in (other,date))
    assert store.db.execute('SELECT count(*) FROM answers').fetchone()[0]==0


def test_summer_search_question_uses_explicit_filters_without_model_or_availability_promise(store,job):
    from hireme.answers import resolve
    store.update_settings({'contextual_preferences':True,'seniority':['summer-internship']})
    context={**job,'title':'Software Engineering Intern, Summer 2027'}
    field={'label':'Are you looking for a summer internship?*','type':'radio','required':True,'options':['Yes','No'],'maxlength':-1}
    answer=resolve(store,job['host'],field,context=context)
    assert answer['value']=='Yes' and answer['provenance']['contextual_preference']['seniority']==['summer-internship']
    for label in ('Are you available for the entire summer internship?', 'Are you looking for a summer internship and willing to relocate?'):
        with pytest.raises(Blocked):resolve(store,job['host'],{**field,'label':label},context=context)
    with pytest.raises(Blocked):resolve(store,job['host'],field,context={**context,'title':'Software Intern, Fall 2027'})
    store.update_settings({'seniority':['part-time']})
    with pytest.raises(Blocked):resolve(store,job['host'],field,context=context)
    store.update_settings({'seniority':['summer-internship'],'contextual_preferences':False})
    with pytest.raises(Blocked):resolve(store,job['host'],field,context=context)


def test_next_internship_motivation_uses_writing_sources_not_fact_matching(store,job):
    from hireme.answers import resolve,category
    store.update_settings({'tailored_writing':True})
    tid=store.put_template('project','I built an operational dashboard using Python.')
    class Model:
        def match_field(self,*args):raise AssertionError('Motivation went through fact matching')
        def context_answer(self,*args):raise AssertionError('Motivation went through factual extraction')
        def draft_answer(self,label,choices,context,maxlength):
            source=next(x for x in choices if x.get('template_id')==tid)
            return {'answer':source['text'],'sentence_ids':[source['id']]}
    field={'label':'What are you most excited to work on in your next internship?','type':'textarea','required':True,'options':[],'maxlength':-1}
    assert category(field['label'])=='motivation'
    assert resolve(store,job['host'],field,Model(),context=job)['provenance']['tailored']


def test_separate_explicit_spring_and_summer_cohorts_can_select_summer_only(store,job):
    store.update_settings({'seniority':['summer-internship']})
    store.put_facts({'earliest_start':'2027-05','latest_start':'2027-06'})
    candidate={**job,'title':'Software Engineering Intern - Spring/Summer 2027',
        'description':job['description']+'\nSpring: Around 16 weeks (January - April)\nSummer: Around 12 weeks (May - August)\n'}
    assert eligible(candidate,store.settings(),store.facts())[0]>0


@pytest.mark.parametrize('title,description',[
    ('Spring/Summer 2027','Learn about our Summer 2027 program.'),
    ('Spring & Summer 2027','Spring: Around 16 weeks (January - April)\nSummer: Around 12 weeks (May - August)'),
    ('Spring/Summer 2026','Spring: Around 16 weeks (January - April)\nSummer: Around 12 weeks (May - August)'),
    ('Spring/Summer 2027','Spring: Around 16 weeks (January - April)\nSummer: Around 12 weeks (May - August)\nMust commit to both Spring and Summer.'),
    ('Spring/Summer 2027','Spring: Around 16 weeks (January - April)\nSummer: Around 24 weeks (May - October)'),
])
def test_season_choices_require_exact_separate_summer_cohort_evidence(store,job,title,description):
    store.update_settings({'seniority':['summer-internship']})
    with pytest.raises(Blocked,match='internship_out_of_scope'):
        eligible({**job,'title':'Software Intern - '+title,'description':job['description']+'\n'+description},store.settings(),store.facts())


@pytest.mark.parametrize('title,dates,accepted',[
    ('Backend Engineer Intern','The internship program will run from June 1 through August 31, 2027.',True),
    ('Software Developer Intern (2027)','The internship lasts 10 weeks, from June 7 to August 13.',True),
    ('Software Developer Intern','The internship lasts 10 weeks, from June 7 to August 13.',False),
    ('Backend Engineer Intern (2028)','The internship program runs from June 1 to August 31, 2027.',False),
    ('Backend Engineer Intern','The internship application period runs from June 1 to August 31, 2027.',False),
    ('Backend Engineer Intern','The internship program runs from June 31 to August 31, 2027.',False),
    ('Backend Engineer Intern','The internship program runs from June 1 to August 31, 2026.',False),
    ('Backend Engineer Intern','The internship program runs from June 1 to December 31, 2027.',False),
    ('Backend Engineer Intern (Winter 2027)','The internship program runs from June 1 to August 31, 2027.',False),
])
def test_summer_scope_uses_explicit_placement_dates(store,job,title,dates,accepted):
    store.update_settings({'seniority':['summer-internship']})
    candidate={**job,'title':title,'description':job['description']+'\n'+dates,'terms':['Summer 2027']}
    if accepted:
        assert eligible(candidate,store.settings(),store.facts())[0]>0
    else:
        with pytest.raises(Blocked,match='internship_out_of_scope'):
            eligible(candidate,store.settings(),store.facts())


@pytest.mark.parametrize('title,description,accepted',[
    ('Software Engineer Intern (2027)', '<h3>Available Terms</h3><li>Winter/Spring (January - May 2027)</li><li>Summer (<strong>May – September 2027</strong>)</li>', True),
    ('Software Engineer - 2027 Interns', 'Example Labs is seeking software engineering summer interns to join our team in 2027.', True),
    ('Software Engineer Intern - Summer', 'Looking for summer interns to join our engineering team in 2027.', True),
    ('Software Engineer Intern (2028)', 'Seeking summer interns to join our team in 2027.', False),
    ('Software Engineer Intern - Winter 2027', 'Seeking summer interns to join our team in 2027.', False),
    ('Software Engineer Intern', 'Summer (May - September 2026)', False),
    ('Software Engineer Intern', 'Read our blog written by summer interns who joined our team in 2027.', False),
    ('Software Engineer Intern', 'Summer (May - September 2026)\nSummer (May - September 2027)', False),
])
def test_summer_scope_reads_named_cohorts_from_the_employer(job,title,description,accepted):
    from hireme.policy import listing_scope
    candidate={**job,'title':title,'description':description,'employment_type':'Intern'}
    settings={'seniority':['summer-internship'],'roles':['software']}
    if accepted:
        assert listing_scope(candidate,settings)==('internship',True)
    else:
        with pytest.raises(Blocked,match='internship_out_of_scope'):
            listing_scope(candidate,settings)


@pytest.mark.parametrize('apostrophe',["'",'’'])
def test_short_summer_year_requires_full_posting_year_and_checks_availability(store,job,apostrophe):
    store.update_settings({'seniority':['summer-internship']})
    candidate={**job,'title':f'Software Engineering Intern - Summer {apostrophe}27'}
    with pytest.raises(Blocked,match='internship_out_of_scope'):
        eligible(candidate,store.settings(),store.facts())
    candidate['description']+='\nThis is a Summer 2027 placement.'
    assert eligible(candidate,store.settings(),store.facts())[0]>0
    with pytest.raises(Blocked,match='internship_out_of_scope'):
        eligible({**candidate,'title':candidate['title']+' (2026)'},store.settings(),store.facts())
    store.put_facts({'earliest_start':'2027-09'})
    with pytest.raises(Blocked,match='start_window_mismatch'):
        eligible(candidate,store.settings(),store.facts())


def test_graduate_program_requirement_does_not_mask_a_real_graduation_cutoff(store,job):
    store.put_facts({'graduation':'2028-06'})
    candidate={**job,'description':job['description']+
        '\nMust be enrolled in a bachelor’s degree or graduate program.'}
    assert eligible(candidate,store.settings(),store.facts())[0]>0
    candidate['description']+='\nMust graduate by December 2027.'
    with pytest.raises(Blocked,match='graduation_mismatch'):
        eligible(candidate,store.settings(),store.facts())


@pytest.mark.parametrize('posting',[
    '<li style="font-size: 12pt;">Expected to graduate by <strong>Summer 2028</strong></li>',
    '<li>Expected to graduate between <strong>Fall 2027 &amp; Summer&nbsp;2028</strong></li>',
])
def test_graduation_cutoffs_survive_employer_html(posting):
    from hireme.graduation import required
    required(posting,'2028-05')
    with pytest.raises(Blocked,match='graduation_mismatch'):
        required(posting,'2028-09')


def test_optional_postgraduate_employment_does_not_hide_candidate_cutoffs():
    from hireme.graduation import required
    optional='High-performing interns may be considered for full-time roles after graduation.'
    required(optional,'2028-05')
    with pytest.raises(Blocked,match='graduation_mismatch'):
        required(optional+' Applicants must graduate by December 2027.','2028-05')
    with pytest.raises(Blocked,match='graduation_window_review'):
        required('Applicants must graduate before the internship starts.','2028-05')


def test_masters_without_apostrophe_is_still_a_graduate_requirement(store,job):
    store.put_facts({'degree':'BS'})
    candidate={**job,'title':'Machine Learning Intern (Masters) - Summer 2027'}
    with pytest.raises(Blocked,match='degree_mismatch'):
        eligible(candidate,store.settings(),store.facts())


@pytest.mark.parametrize('specialty,accepted',[('Software',True),('Hardware',False),('Software Sales',False)])
def test_reverse_engineering_intern_title_preserves_exact_software_specialty(store,job,specialty,accepted):
    store.update_settings({'roles':['software'],'seniority':['summer-internship']})
    item={**job,'title':f'Engineer Intern - {specialty} (Summer 2027)'}
    if accepted:assert eligible(item,store.settings(),store.facts())[0]>0
    else:
        with pytest.raises(Blocked,match='role_mismatch'):eligible(item,store.settings(),store.facts())
