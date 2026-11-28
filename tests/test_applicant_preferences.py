from pathlib import Path

import pytest

from hireme.answers import resolve, validate_package
from hireme.ats_adapters import GreenhouseAdapter
from hireme.discovery import posting, sweep_tech_internships
from hireme.policy import eligible, fit_score, listing_scope
from hireme.util import Blocked, digest
from hireme.worker import cycle


def field(label, *, options=None, **extra):
    return {'label':label,'type':'select','options':['Yes','No'] if options is None else options,'required':True,**extra}


def test_employer_history_matches_rephrased_and_confirmed_scope(store, job):
    store.put_facts({'worked_outside_resume':'No','contacts_outside_resume':'No'})
    work=field('Have you worked at Acme in the past in a Full-time, Part-time, contractor or Intern capacity?')
    assert resolve(store,job['host'],work,context=job)['value']=='No'
    family=field('Do you have any immediate family that work at Acme?')
    assert resolve(store,job['host'],family,context=job)['value']=='No'
    for label in ('Have you ever worked for Acme or its subsidiaries?',
                  'Have you ever been employed by a government contractor in a role that recommended Acme as part of government procurement?',
                  'Have you previously worked for Example Partners, which conducts evaluations for Acme?',
                  'Do any immediate family members work for a health care provider that uses Acme products?',
                  'Have you ever been debarred by the FDA or excluded by the OIG?'):
        with pytest.raises(Blocked):resolve(store,job['host'],field(label),context=job)
    store.put_history_entry('employment',{'organization':'Acme','title':'Engineer'},source='user',confirmed=True)
    with pytest.raises(Blocked):resolve(store,job['host'],work,context=job)


def test_workday_former_employee_requires_verified_employer_posting_scope(store,job):
    store.put_facts({'worked_outside_resume':'No'})
    question=field('Are you a former Employee/Contractor?*')
    host='acme.wd5.myworkdayjobs.com'
    item={**job,'host':host,'_workday_public_identity':{'requisition_id':'R123'}}
    assert resolve(store,host,question,context=item)['value']=='No'
    with pytest.raises(Blocked):resolve(store,job['host'],question,context=job)
    with pytest.raises(Blocked):resolve(store,host,question,context={**item,'_workday_public_identity':{}})


def test_confirmed_phone_and_prior_employment_match_exact_common_labels(store,job):
    store.put_facts({'worked_outside_resume':'No'})
    mobile=field('Mobile Number',options=[],type='tel')
    assert resolve(store,job['host'],mobile,context=job)['provenance']['fact_key']=='phone'
    history=field('Have you previously been employed with Acme?')
    assert resolve(store,job['host'],history,context=job)['value']=='No'
    history=field('Have you previously been employed with Acme or its affiliates?')
    with pytest.raises(Blocked):resolve(store,job['host'],history,context=job)


def test_citizenship_status_uses_exact_confirmed_us_category(store,job):
    question=field('What is your citizenship status?*',options=[
        'US citizen or National of the United States','US lawful permanent resident','Other'])
    store.put_facts({'citizenship':'Canada'})
    with pytest.raises(Blocked):
        resolve(store,job['host'],question,context=job)
    store.put_facts({'citizenship':'United States'})
    answer=resolve(store,job['host'],question,context=job)
    assert answer['value']==question['options'][0]
    assert answer['provenance']['citizenship_revision']==store.facts()['citizenship']['revision']
    with pytest.raises(Blocked):
        resolve(store,job['host'],{**question,'options':['US citizen with an active clearance','Other']},context=job)


def test_formatting_fixed_program_dates_requires_verified_matching_placement(store,job):
    store.put_facts({'advertised_internship_dates':'Yes','advertised_work_schedule':'Yes','summer_2027_available':'Yes',
                     'internship_start':'2027-05-17','internship_end':'2027-08-27'})
    item={**job,'title':'Summer 2027: Software Engineering Intern',
          '_employer_posting_read':'fixture','description':'Be available full-time for the entire program, June 7 – August 13, 2027.'}
    availability=field('Are you available to work full-time (40 hours per week) between June 7, 2027 - August 13, 2027?')
    start=field('What is your earliest preferred start date if hired?',options=[],type='date')
    assert resolve(store,job['host'],availability,context=item)['value']=='Yes'
    assert resolve(store,job['host'],start,context=item)['value']=='2027-06-07'
    for changed in ({**item,'_employer_posting_read':None},
                    {**item,'description':item['description'].replace('June 7','June 14')},
                    {**item,'description':item['description'].replace('August 13','September 3')}):
        with pytest.raises(Blocked):resolve(store,job['host'],availability,context=changed)


def test_generic_engineering_intern_requires_software_duties(store,job):
    store.put_facts({'degree':'BS','skills':'Python, TypeScript, SQL'})
    item={**job,'title':'Engineering Intern (Summer 2027)',
          'description':'Build and test features for our web and mobile products. Experience in software engineering with Python, TypeScript, or SQL.'}
    assert eligible(item,store.settings(),store.facts())[0]>=45
    mechanical={**item,'description':'Mechanical engineering internship. Our company also has a software engineering department.'}
    with pytest.raises(Blocked,match='role_mismatch'):eligible(mechanical,store.settings(),store.facts())
    graduate={**item,'title':'AI-Native Development Platform Engineer Intern, MS - Summer 2027',
              'description':'Develop software in Python and TypeScript.'}
    with pytest.raises(Blocked,match='degree_mismatch'):eligible(graduate,store.settings(),store.facts())


def test_ai_scientist_intern_requires_matching_degree(store,job):
    store.put_facts({'degree':'BS','skills':'Python, SQL, AWS'})
    item={**job,'title':'Summer 2027: AI Scientist Intern',
          'description':'Current enrollment in an undergraduate or graduate degree program. Develop machine learning models using Python and SQL.'}
    assert eligible(item,store.settings(),store.facts())[0]>=45
    doctoral={**item,'description':item['description']+' Must be pursuing a PhD.'}
    with pytest.raises(Blocked,match='degree_mismatch'):eligible(doctoral,store.settings(),store.facts())


@pytest.mark.parametrize('location',['Washington, DC','Washington, D.C.','District of Columbia'])
def test_dc_within_nationwide_summer_scope_only(store,job,location):
    store.put_facts({'summer_2027_relocate':'Yes','degree':'BS','skills':'Python, SQL'})
    store.update_settings({'seniority':['summer-internship','part-time'],'summer_2027_locations':['United States'],
                           'school_locations':['San Francisco Bay Area']})
    item={**job,'title':'Software Engineering Intern (Summer 2027)','location':location,
          'description':'Build software applications with Python and SQL.'}
    settings=store.settings()
    assert eligible(item,settings,store.facts())[0]>=45
    with pytest.raises(Blocked,match='location_mismatch'):
        eligible({**item,'title':'Part-time Software Engineer'},settings,store.facts())


def test_workday_middle_dot_bullet_cannot_hide_masters_requirement(store,job):
    store.put_facts({'degree':'BS','skills':'Python, SQL'})
    item={**job,'title':'AI Developer Co-op - Graduate Program (9 Months)',
          'description':'Develop machine learning models using Python and SQL.\nRequired Qualifications\n'
                        '· Currently enrolled in a master’s program in Computer Science.'}
    from hireme.policy import check_degree
    with pytest.raises(Blocked,match='degree_mismatch'):check_degree(item,store.facts())
    alternate={**item,'description':item['description'].replace('a master’s program','a bachelor’s or master’s program')}
    check_degree(alternate,store.facts())


def test_generic_engineering_intern_is_eligible_for_posting_inspection_only(store,job):
    item={**job,'title':'Engineering Intern (Summer 2027)','description':'','source':'tech-internships:fixture'}
    listing_scope(item,store.settings(),metadata=True)
    with pytest.raises(Blocked,match='role_mismatch'):listing_scope(item,store.settings())


def test_standard_acknowledgment_is_recomputed_and_bound_to_actual_questions(store, job, package):
    label='Acknowledge, confirm, and agree to the following statements.'
    help_text=('1. I acknowledge Acme’s Candidate Privacy Notice, and I agree to the processing of my personal data '
               'in accordance with it.\n2. I confirm that all information provided as part of this application is true and '
               'correct. I understand that any willful dishonesty may lead to my application being disqualified.\n\n'
               'Please note that Acme will not be able to consider your application, if you do not acknowledge and agree to these statements.')
    question=field(label,options=['Yes, I acknowledge, agree, and confirm.','No, I do not acknowledge, agree, or confirm.'],help_text=help_text)
    store.put_facts({'recruitment_data_consent':'Yes'})
    with pytest.raises(Blocked):resolve(store,job['host'],question,context=job)
    store.put_facts({'standard_application_acknowledgment':'Yes'})
    answer=resolve(store,job['host'],question,context=job)
    assert answer['value']==question['options'][0]
    current={**package,'answers':[*package['answers'],answer],'facts_hash':digest(store.facts())}
    validate_package(store,job,current)
    for addendum in (' I waive my rights and consent to binding arbitration.', ' I attest that I personally completed this application.'):
        with pytest.raises(Blocked):resolve(store,job['host'],{**question,'help_text':help_text+addendum},context=job)
    with pytest.raises(Blocked):validate_package(store,{**job,'title':'Changed role'},current)
    checkbox=field('Acme will process your personal information in accordance with the Acme Candidate Privacy Notice.',
                   options=['I have read and agree to the Acme Candidate Privacy Notice.'],type='checkbox-group',
                   help_text='Acme Candidate Privacy Notice.')
    assert resolve(store,job['host'],checkbox,context=job)['value']==checkbox['options'][0]


@pytest.mark.parametrize(('host','control','options'), [
    ('acme.wd1.myworkdayjobs.com','checkbox',['Yes','No']),
    ('jobs.ashbyhq.com','radio',['I have read, understand, and agree to the terms.','I decline']),
    ('boards.greenhouse.io','select',['Yes, I accept','No, I do not accept']),
    ('jobs.lever.co','checkbox-group',['I accept the application terms.']),
])
def test_standing_terms_opt_in_requires_live_provenance(store,job,package,host,control,options):
    job={**job,'host':host,'url':f'https://{host}/acme/job-1'}
    question=field('Do you agree to the terms and conditions?',type=control,options=options,
                   help_text='The terms include a reference and background check.')
    with pytest.raises(Blocked):
        resolve(store,host,question,context=job)
    store.put_facts({'accept_employer_application_terms':'Yes'})
    answer=resolve(store,host,question,context=job)
    assert answer['value']==options[0]
    current={**package,'url':job['url'],'answers':[*package['answers'],answer],'facts_hash':digest(store.facts())}
    validate_package(store,job,current)
    store.put_facts({'accept_employer_application_terms':'No'})
    with pytest.raises(Blocked):
        validate_package(store,job,{**current,'facts_hash':digest(store.facts())})


@pytest.mark.parametrize('question', [
    field('I accept marketing SMS under the terms and conditions.',type='checkbox'),
    field('I agree to the terms and conditions and certify that I personally completed this application.'),
    field('I accept the terms and conditions.',help_text='AI-generated applications are prohibited.'),
    field('Does your employer sell products to our customers?',help_text='Agree to our applicant privacy policy before continuing.'),
    field('Application terms and conditions',options=['I do not agree']),
    field('Agree to the application terms',type='checkbox-group',options=['I agree','Sign up for job alerts']),
])
def test_terms_opt_in_does_not_sign_unrelated_or_personal_disclosures(store,job,question):
    from hireme.application_preferences import employer_application_terms

    store.put_facts({'accept_employer_application_terms':'Yes'})
    assert employer_application_terms(question,job,store.facts()) is None


def test_customer_partner_answer_requires_both_confirmed_employers(store,job):
    job={**job,'company':'Q2'}
    history={'organization':'Current Company','title':'Engineer','current':True}
    entry=store.put_history_entry('employment',history,source='user',confirmed=True)
    store.put_facts({'employer_relationship_disclosures':'Current Company | Q2 | No',
                     'current_employer_without_customer_relationships':'Current Company'})
    question=field('Are you currently employed by a Q2 customer or business partner? Please answer below.')
    assert resolve(store,job['host'],question,context=job)['value']=='No'
    customer=field('Are you currently employed by a Different Company customer?')
    assert resolve(store,job['host'],customer,context={**job,'company':'Different Company'})['value']=='No'
    with pytest.raises(Blocked):
        resolve(store,job['host'],{**customer,'label':customer['label'].replace('customer','customer or business partner')},
                context={**job,'company':'Different Company'})
    with pytest.raises(Blocked):
        resolve(store,job['host'],question,context={**job,'company':'Another Company'})
    store.put_history_entry('employment',{**history,'organization':'New Employer'},source='user',
                            confirmed=True,entry_id=entry['id'])
    with pytest.raises(Blocked):
        resolve(store,job['host'],question,context=job)
    with pytest.raises(Blocked):
        resolve(store,job['host'],customer,context={**job,'company':'Different Company'})


def test_combined_customer_experience_does_not_imply_either_individual_experience(store,job):
    store.put_facts({'customer_or_business_development_experience':'Yes','employment_restrictions':'No'})
    combined=field('Do you have experience working directly with customers or in business development?')
    assert resolve(store,job['host'],combined,context=job)['value']=='Yes'
    restrictions=field('Are you subject to a restrictive covenant or non-compete agreement?')
    assert resolve(store,job['host'],restrictions,context=job)['value']=='No'
    for label in ('Do you have experience working directly with customers?',
                  'Do you have experience in business development?'):
        with pytest.raises(Blocked):
            resolve(store,job['host'],field(label),context=job)


def test_past_form_cohort_uses_verified_posting_with_applicant_opt_in(store, monkeypatch):
    import hireme.application_preferences as preferences
    from datetime import date

    class Clock(date):
        @classmethod
        def today(cls):return cls(2026,11,21)
    monkeypatch.setattr(preferences,'date',Clock)
    item=posting('https://job-boards.greenhouse.io/workshop/jobs/5237900007','Workshop',
                 'Software Engineer Intern (Summer 2027)','Omaha, Nebraska, United States','simplify:internships')
    label='For this role, candidates must be in Omaha, NE for Summer 2026. Are you able to meet this requirement? (Please note- housing is not provided)'
    question=field(label)
    store.put_facts(dict.fromkeys(('advertised_internship_dates','advertised_work_schedule','onsite',
                                   'summer_2027_relocate','summer_2027_available'),'Yes'))
    store.update_settings({'summer_2027_locations':['United States']})
    public_form={'id':5237900007,'questions':[{'label':label,'required':True,'fields':[{'values':[{'label':'Yes'},{'label':'No'}]}]}]}
    posting_data={'id':5237900007,'absolute_url':item['url'],'title':item['title'],
                  'content':'<p>Build software in Omaha for Summer 2027.</p>','location':{'name':item['location']}}
    monkeypatch.setattr('hireme.net.Network.json',lambda _,url:public_form if 'questions=true' in url else posting_data)
    verified=GreenhouseAdapter().check_public_questions(item,facts=store.facts(),settings=store.settings())
    assert resolve(store,item['host'],question,context=verified)['value']=='Yes'
    with pytest.raises(Blocked):resolve(store,item['host'],question,context=item)
    for changed in ('Chicago, IL','Omaha, NE'):
        adjusted={**question,'label':label.replace('Omaha, NE',changed).replace('2026','2025' if changed.startswith('Omaha') else '2026')}
        with pytest.raises(Blocked):resolve(store,item['host'],adjusted,context=verified)


def test_advertised_office_choice_uses_approved_schedule_and_confirmed_city(store, job):
    store.put_facts({'advertised_work_schedule':'Yes','summer_2027_available':'Yes','onsite':'Yes','location':'Berkeley, CA'})
    verified={**job,'title':'Software Engineer Intern Summer 2027','_employer_posting_read':'2026-11-21'}
    question=field('Are you open to working 4 days onsite in our San Francisco, CA or New York, NY office?',options=['NYC','SF','London','Remote only'])
    assert resolve(store,job['host'],question,context=verified)['value']=='SF'
    hours=field('Please confirm the number of hours per week you can work and be present in the office location specified in the job description (full-time is 40 hours per week)',
                options=[],type='number')
    verified.update(description='Full-time internships work onsite from the US office.',location='US-CA-Menlo Park')
    assert resolve(store,job['host'],hours,context=verified)['value']=='40'
    with pytest.raises(Blocked):resolve(store,job['host'],hours,context={**verified,'description':'Part-time internships work onsite.'})


def test_winter_spring_field_and_schedule_follow_the_confirmed_summer_dates(store,job,package):
    store.put_facts({'advertised_internship_dates':'Yes','advertised_work_schedule':'Yes','onsite':'Yes',
                     'summer_2027_available':'Yes','summer_2027_relocate':'Yes',
                     'internship_start':'2027-05-14','internship_end':'2027-08-25'})
    store.update_settings({'summer_2027_locations':['United States']})
    item={**job,'title':'Embedded Software Intern (Summer 2027)','location':'Somerville, MA','_employer_posting_read':'test',
          'description':'Internship Term: Summer (May/June - August)\nCommitment: Full-time\nLocation: Onsite in Somerville, MA'}
    dates=field('What is your availability for a winter/spring internship (approximate dates)?',options=[],type='text')
    hours=field('Are you available to work full-time (40 hours per week) during dates indicated above?')
    onsite=field('Are you available to work onsite (in-person) in Somerville, MA during the dates indicated above?')
    expected=resolve(store,item['host'],dates,context=item)
    assert expected['value']=='For the advertised Summer 2027 internship, I am available May 14 through August 25, 2027.'
    context={**item,'previous_answers':[expected]}
    answers=[resolve(store,item['host'],question,context=context) for question in (hours,onsite)]
    assert [answer['value'] for answer in answers]==['Yes','Yes']
    assert all('prior_dates_field' in a['provenance']['application_preference'] for a in answers)
    validate_package(store,item,{**package,'answers':[*package['answers'],expected,*answers],'facts_hash':digest(store.facts())})
    with pytest.raises(Blocked):resolve(store,item['host'],hours,context=item)
    with pytest.raises(Blocked):resolve(store,item['host'],{**onsite,'label':onsite['label'].replace('Somerville, MA','London')},context=context)


def test_embedded_feature_answer_is_a_technical_choice_without_an_experience_claim(store,job):
    store.put_facts({'skills':'C, Python'})
    store.update_settings({'contextual_preferences':True})
    question=field('What is your favorite C++ feature?',options=[],type='textarea')
    item={**job,'title':'Embedded Software Intern Summer 2027'}
    assert resolve(store,item['host'],question,context=item)['value'].startswith('I’d choose RAII.')
    store.put_facts({'skills':'Python'})
    with pytest.raises(Blocked):resolve(store,item['host'],question,context=item)


def test_software_internship_feed_filters_redirects_and_graduate_titles(store, monkeypatch):
    store.update_settings({'seniority':['summer-internship'],'allowed_application_ats':['greenhouse']})
    store.put_facts({'degree':'B.S.'})
    row={'category':'Software','title':'Summer 2027 Software Engineer Intern','season':'Summer 2027',
         'program':'Internship','season_inferred':False,'company':'Acme','location':'San Francisco, CA',
         'url':'https://job-boards.greenhouse.io/acme/jobs/123'}
    class Net:
        def json(self,url):
            return {'jobs':[row,row,{**row,'url':'https://applyguy.ai/job/123'},
                            {**row,'title':'PhD Software Engineer Intern Summer 2027','url':row['url']+'4'}]}
    sweep_tech_internships(store,Net())
    assert [tuple(r) for r in store.db.execute('SELECT url,source FROM jobs')]==[(row['url'],'tech-internships:summer')]


def test_degree_and_resume_skills_are_screened_before_detail_reads(store, job, monkeypatch):
    store.put_facts({'degree':'BS','skills':'PostgreSQL, TensorFlow/Keras, LLM APIs (OpenAI, Claude, Gemini), C'})
    assert fit_score({**job,'description':'Use Postgres, Keras, large language model APIs and C++.'},store.facts())[1]==[
        'postgresql','tensorflow/keras','llm apis (openai, claude, gemini)']
    for qualification in ('Minimum qualifications:\nMaster of Engineering degree in computer science',
                          'Minimum requirements:\nMEng degree in computer science'):
        with pytest.raises(Blocked,match='degree_mismatch'):
            eligible({**job,'description':qualification+'\nWork with Postgres.'},store.settings(),store.facts())
    store.upsert_job({**job,'title':'Software Engineer Intern Summer 2027 - PhD','description':''})
    def forbidden(*args):pytest.fail('Graduate-only roles should not consume the posting detail budget')
    monkeypatch.setattr('hireme.posting_inspection.inspect',forbidden)
    result=cycle(store,Path.cwd(),discover=False,live=False)
    assert result['attempts']==result['detail_reads']==0
    assert result['reasons']['degree_mismatch']==1


@pytest.mark.parametrize('label,options,key', [
    ('Do you have any outstanding offers or deadlines?*', ['Yes', 'No'], 'outstanding_offers'),
    ('Do you currently have any offers from other firms or deadlines we should be aware of?*', ['Yes', 'No'], 'outstanding_offers'),
    ('Do you currently have an offer? If so, what is your deadline to make a decision by?', None, 'outstanding_offers'),
    ("Are you interested in our Women's Winternship program?*", ['Yes', 'No'], 'women_program_interest'),
    ('Are you prohibited or limited in your performance of any job duties for a company by any restrictive covenants '
     'not to compete, confidentiality agreements or any other contractual obligations?*', ['Yes', 'No'], 'employment_restrictions'),
    ('Are you subject to any agreements with any current or former employers or third parties (such as non-competition, '
     'non-solicitation, or confidentiality agreements) that might restrict your ability to work for Amplify?', ['Yes', 'No'], 'employment_restrictions'),
    ('Are you subject to any non-compete or non-solicitation agreements with your current or most recent employer which '
     'would restrict your ability to perform the job for which you are applying?*', ['Yes', 'No'], 'employment_restrictions'),
])
def test_confirmed_offer_program_and_restriction_answers_cover_employer_wordings(store, job, label, options, key):
    question=field(label,options=options) if options else field(label)
    with pytest.raises(Blocked):
        resolve(store,job['host'],question,context=job)
    store.put_facts({key:'No'})
    assert resolve(store,job['host'],question,context=job)['value']=='No'


def test_ip_assignment_obligations_need_their_own_confirmation(store, job):
    store.put_facts({'employment_restrictions':'No'})
    stryker=field('Are you bound by any confidentiality, non-disclosure, non-compete or patent agreements or any other '
                  'employment agreements or obligations limiting your work or requiring you to obtain approvals from or '
                  'assign intellectual property to a current or former employer?*',options=['Yes','No'])
    with pytest.raises(Blocked):
        resolve(store,job['host'],stryker,context=job)
    store.put_facts({'ip_assignment_obligations':'No'})
    assert resolve(store,job['host'],stryker,context=job)['value']=='No'
