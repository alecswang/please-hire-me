import pytest

from hireme.answers import _discovery_answer, _employer_authorization_support, field_key, page_requires_manual_work, resolve
from hireme.ats_adapters import ashby_remote_location, greenhouse_posting_text
from hireme.compensation import ashby_base_pay, posted_hourly_pay, verified_pay_minimum
from hireme.field_context import protected_from_model
from hireme.graduation import qualifies, required as required_graduation
from hireme.job_holds import hold, ready
from hireme.policy import _check_required_summer_dates, _check_required_technologies, _role_matches, _summer_2027, eligible, employment_kind, fit_score
from hireme.util import Blocked


def test_ashby_uses_base_salary_bounds_and_currency():
    base = {'compensationType': 'Salary', 'interval': '1 HOUR', 'currencyCode': 'USD',
            'minValue': 25, 'maxValue': 33}
    listing = {'summaryComponents': [base, {**base, 'minValue': 28, 'maxValue': 35},
                                    {'compensationType': 'Equity'}]}
    assert ashby_base_pay(listing) == {'min': 25, 'max': 35, 'currency': 'USD', 'period': 'hour'}
    assert ashby_base_pay({'summaryComponents': [base, {**base, 'currencyCode': 'CAD'}]}) is None
    assert ashby_base_pay({'summaryComponents': [{**base, 'minValue': '25'}]}) is None


@pytest.mark.parametrize(('description', 'location', 'low', 'high'), [
    ('Base pay: $25.50–$35 per hour.', 'Oakland, CA', 25.50, 35),
    ('The hourly rate for this internship is $55.00 for Durham and $60.00 for Emeryville.',
     'Durham, NC; Emeryville, CA', 55, 60),
    ('Compensation for this role is $30/hour.', 'Foster City, CA', 30, 30),
    ('First-year interns: $30 USD per hour. Second-year interns: $34 USD per hour.',
     'Palo Alto, CA', 30, 34),
    ('Pay Rate: $55.00 per hour + relocation stipend and transportation stipend.', 'New York, NY', 55, 55),
    ('A reasonable hourly rate estimate for this internship is $45 to $60.',
     'San Francisco, California', 45, 60),
    ('Hourly Pay Range\n\n$26—$33 USD', 'Needham, MA, United States', 26, 33),
    ('Hourly Rate in USD\n\n$40—$45 USD', 'Boston, MA', 40, 45),
    ('<div><span>Hourly Pay Range</span><div>$26—$33 USD</div></div>',
     'Needham, MA, United States', 26, 33),
    ('Compensation Range: From $30/hr - $36/hr.\nHourly Pay Range\n\n$27—$36 USD',
     'Needham, MA, United States', 27, 36),
])
def test_public_hourly_pay(description, location, low, high):
    assert posted_hourly_pay({'source': 'gh:board', 'location': location, 'description': description}) == {
        'min': low, 'max': high, 'currency': 'USD', 'period': 'hour',
    }


@pytest.mark.parametrize(('description', 'location'), [
    ('Up to $35/hour.', 'Oakland, CA'),
    ('Home office reimbursement of $30/hour.', 'Oakland, CA'),
    ('Pay Rate: Up to $55.00 per hour + relocation stipend.', 'New York, NY'),
    ('Relocation stipend capped at $55.00 per hour + transportation stipend.', 'New York, NY'),
    ('Compensation for this role is CAD $30/hour.', 'Remote, US'),
    ('Base pay: $30 CAD per hour.', 'Oakland, CA'),
    ('Base pay: $6,500 per month.', 'Oakland, CA'),
    ('Base pay: $30/hour.', 'Toronto, ON, Canada; New York, NY'),
    ('Hourly Pay Range\n$26—$33 CAD', 'Needham, MA, United States'),
    ('Hourly Pay Range\nEquipment allowance\n$26—$33 USD', 'Needham, MA, United States'),
])
def test_unknown_hourly_floor_stays_unknown(description, location):
    assert posted_hourly_pay({'source': 'lv:board', 'location': location, 'description': description}) is None


def test_pool_posting_cannot_supply_hourly_pay():
    assert posted_hourly_pay({'source': 'simplify:internships', 'location': 'Oakland, CA',
                              'description': 'Base pay: $30/hour.'}) is None


def test_greenhouse_pay_widget_requires_an_explicit_hourly_note():
    widget = 'Position Pay Range\n\n$35—$35 USD'
    note = 'The displayed range represents the expected hourly rate for this position.'
    boilerplate = ('The displayed range represents the expected annual base salary / On-Target Earnings '
                   '(OTE) for this position. On-Target Earnings apply exclusively to sales roles.')
    job = {'source': 'gh:board', 'location': 'Boston, MA',
           'description': f'{note}\n\n{boilerplate}\n\n{widget}'}
    assert verified_pay_minimum(job, 'hour') == 35
    assert verified_pay_minimum({**job, 'description': f'{boilerplate}\n\n{widget}'}, 'hour') is None
    assert verified_pay_minimum({**job, 'source': 'lv:board'}, 'hour') is None
    assert verified_pay_minimum({**job, 'description': f'{note}\n{widget}\n{widget}'}, 'hour') is None
    from_feed = {**job, 'source': 'simplify:internships', 'host': 'job-boards.greenhouse.io'}
    assert verified_pay_minimum(from_feed, 'hour') is None
    verified = {**from_feed, '_employer_posting_read': '2026-11-26T08:00:00+00:00'}
    assert verified_pay_minimum(verified, 'hour') == 35
    assert verified_pay_minimum({**verified, 'host': 'jobs.lever.co'}, 'hour') is None


def test_greenhouse_content_decodes_before_screening():
    assert greenhouse_posting_text('&lt;p&gt;Base pay: $30/hour.&lt;/p&gt;') == 'Base pay: $30/hour.'


def test_data_science_matches_machine_learning_when_the_role_builds_models():
    job = {'title': 'Summer 2027: Data Science Intern (May to August)'}
    assert _role_matches({**job, 'description': 'Build and test machine learning models.'}, ['machine learning'])
    assert not _role_matches({**job, 'description': 'Build dashboards. Learn about machine learning models.'},
                             ['machine learning'])


def test_data_science_matches_machine_learning_when_backtesting_features_is_assigned():
    job = {'title': '2027 Data Science Intern'}
    duties = 'Generate features or signals and validate hypothesis through backtesting.'
    skills = 'Knowledge of Python. Proficiency with statistical and machine learning packages.'
    assert _role_matches({**job, 'description': f'{duties} {skills}'}, ['machine learning'])
    assert not _role_matches({**job, 'description': f'Produce reporting dashboards. {skills}'}, ['machine learning'])
    assert not _role_matches({**job, 'description': f'{duties} Knowledge of SQL.'}, ['machine learning'])


def test_data_engineering_intern_matches_software_when_building_pipelines():
    job = {'title': 'Data Engineering Intern'}
    assert _role_matches({**job, 'description': 'Develop ETL pipelines. Familiarity with Python and SQL.'},
                         ['software'])
    assert not _role_matches({**job, 'description': 'Monitor ETL pipelines. Familiarity with Python and SQL.'},
                             ['software'])
    assert not _role_matches({**job, 'description': 'Develop ETL pipelines using a no-code tool.'}, ['software'])


@pytest.mark.parametrize(('title', 'technical', 'nontechnical'), [
    ('Data Analytics Engineer Intern',
     'Build data products using dbt. Write modular SQL and Python code.',
     'Build executive dashboards. Familiarity with SQL is helpful.'),
    ('Data Governance Engineer Intern',
     'Build automated workflows that make managing metadata, data quality and lineage easier. Interest in Python.',
     'Maintain compliance documentation. Experience with Python is helpful.'),
    ('Summer Intern 2027 - Analytics Engineer Intern',
     'Automate data pipeline tasks. Build prototypes on top of dbt models.',
     'Build executive dashboards and document existing dbt models.'),
])
def test_specialized_data_engineering_intern_matches_software_with_coded_deliverables(title, technical, nontechnical):
    assert _role_matches({'title': title, 'description': technical}, ['software'])
    assert not _role_matches({'title': title, 'description': nontechnical}, ['software'])
    assert not _role_matches({'title': 'Product Data Analyst Intern', 'description': technical}, ['software'])


def test_platform_engineering_intern_matches_software_when_building_services():
    title = 'Engineering Intern, Security Platforms'
    description = ('Develop an API, analytics capability, backend service, or user interface.\n'
                   'Write maintainable code, troubleshoot issues, and improve reliability.')
    assert _role_matches({'title': title, 'description': description}, ['software'])
    assert not _role_matches({'title': title, 'description': 'Monitor alerts and document tooling.'}, ['software'])
    assert not _role_matches({'title': 'Engineering Intern, Mechanical', 'description': description}, ['software'])


def test_product_security_intern_matches_software_when_building_developer_automation():
    title = 'Summer Intern 2027 - Product Security Engineering Intern'
    technical = 'Build or improve automation for security checks in CI/CD and developer workflows.'
    assert _role_matches({'title': title, 'description': technical}, ['software'])
    assert not _role_matches({'title': title, 'description': 'Triage static analysis alerts in CI/CD.'}, ['software'])
    assert not _role_matches({'title': 'Physical Security Intern', 'description': technical}, ['software'])


def test_fit_matches_testing_and_ci_experience_in_specialized_roles():
    analytics = {'title': 'Analytics Engineer Intern',
                 'description': 'Automate data pipeline tasks such as testing and monitoring.'}
    security = {'title': 'Product Security Engineering Intern',
                'description': 'Build security automation for our CI/CD pipelines.'}
    assert fit_score(analytics, {'skills': {'value': 'Automated testing'}}) == (48, ['automated testing'])
    assert fit_score(security, {'skills': {'value': 'GitHub Actions'}}) == (48, ['github actions'])
    assert fit_score(analytics, {'skills': {'value': 'React'}}) == (25, [])


def test_summer_scope_uses_explicit_internship_month_window_without_a_season_in_title():
    title = 'Software Development Engineer Intern (Full Stack)'
    description = 'This full-time opportunity (40 hours per week) runs from June through August 2027.'
    assert _summer_2027({'title': title, 'description': description})
    assert not _summer_2027({'title': title + ' - Winter 2027', 'description': description})
    assert not _summer_2027({'title': title, 'description': 'Our launch runs from June through August 2027.'})
    assert not _summer_2027({'title': title, 'description': description.replace('August', 'October')})


@pytest.mark.parametrize(('title','description','expected'), [
    ('2027 Software Engineering Intern',
     'Join a 10-week immersive internship program from June 7, 2027, to August 13, 2027.', True),
    ('Software Engineering Intern', 'You will join our team as a summer intern from June 14th–August 20th 2027.', True),
    ('Software Engineering Intern', 'You will join our team as a summer intern from June 14th-August 20th\u00a02027.', True),
    ('Software Engineering Intern', 'Join a 10-week internship program from June 7, 2026, to August 13, 2027.', False),
    ('Software Engineering Intern', 'You will join our team as a summer intern from June 31–August 20, 2027.', False),
    ('Software Engineering Intern', 'You will join our team as a summer intern from June 14–August 20.', False),
    ('Software Engineering Intern', 'Our launch runs from June 14th–August 20th 2027.', False),
    ('Winter 2027 Software Engineering Intern', 'Join a 10-week internship program from June 7, 2027, to August 13, 2027.', False),
])
def test_summer_scope_reads_explicit_internship_date_ranges(title,description,expected):
    assert _summer_2027({'title':title,'description':description}) is expected


def test_employer_timetable_establishes_summer_for_neutrally_titled_internships():
    months = {'title': 'Intern, Data Engineering', 'description': 'Time frame: June – August 2027'}
    days = {'title': '2027 Internship - Frontend Engineer (UI)',
            'description': 'Dates: 10 week program, starting June 7th, 2027 - August 13th, 2027 (with flexibility if needed)'}
    assert _summer_2027(months)
    assert _summer_2027(days)
    assert not _summer_2027({**months, 'title': 'Winter Intern, Data Engineering'})
    assert not _summer_2027({**months, 'title': 'Data Engineer'})
    assert not _summer_2027({**months, 'description': 'Product launch: June – August 2027'})
    assert not _summer_2027({**days, 'description': days['description'].replace('June 7th', 'June 31st')})
    assert not _summer_2027({**days, 'description': days['description'].replace('August 13th, 2027', 'August 13th, 2028')})


def test_employer_internship_section_supplies_season_for_year_in_title():
    posting = {
        'title': '2027 Platform Engineering Intern',
        'description': 'Our Internship\u00a0\n\nKick-start your career in finance with the Schonfeld Summer Internship! '
                       'Over the course of 10 weeks, you will have a dedicated mentor.',
    }
    assert _summer_2027(posting)
    assert not _summer_2027({**posting, 'title': '2027 Winter Platform Engineering Intern'})
    assert not _summer_2027({**posting, 'title': 'Platform Engineering Intern'})
    assert not _summer_2027({**posting, 'description': 'Our team previously supported a summer internship.'})
    assert not _summer_2027({**posting, 'description': posting['description'] + ' This is for Summer 2026.'})


def test_research_and_development_internship_can_be_technical_and_part_time():
    job = {'title': 'R&D Intern (Fall 2026/Spring-Summer 2027)',
           'description': 'You will work on software development. Work Schedule: This is a part-time internship requiring 20 hours per week.'}
    assert employment_kind(job) == 'part-time'
    assert _role_matches(job, ['research'])
    assert not _role_matches({**job, 'description': 'Analyze vendor contracts.'}, ['research'])


def test_it_internship_matches_software_when_the_assigned_work_includes_coding():
    job = {'title': 'IT and Security Intern – Summer 2027'}
    duties = 'Reconcile assets using scripts or AI-assisted tooling to automate the comparison.'
    coding = {**job, 'description': duties + '\nExperience using Python to build working code.'}
    assert _role_matches(coding, ['software'])
    assert fit_score(coding, {'skills': {'value': 'Python'}}) == (48, ['python'])
    assert not _role_matches({**job, 'description': 'Audit equipment and use AI to summarize support requests.'}, ['software'])


def test_silicon_test_internship_matches_software_when_the_role_writes_test_code():
    job = {'title': 'Silicon Validation & Test Automation, Intern Summer 2027'}
    coding = {**job, 'description': 'Maintain automation suites and write instrument control code in Python.'}
    assert _role_matches(coding, ['software'])
    assert fit_score(coding, {'skills': {'value': 'Python'}}) == (48, ['python'])
    assert not _role_matches({**job, 'description': 'Observe existing lab tests and file reports.'}, ['software'])


def test_software_systems_validation_internship_matches_software():
    assert _role_matches({'title': 'Software Systems Validation Intern (Summer 2027)'}, ['software'])


def test_maps_internship_matches_software_when_the_role_develops_routing_code():
    job = {'title': 'Maps Intern (Summer 2027)'}
    coding = {**job, 'description': 'Develop a path planning service. Proficient coding in Python.'}
    assert _role_matches(coding, ['software'])
    assert fit_score(coding, {'skills': {'value': 'Python'}}) == (48, ['python'])
    assert not _role_matches({**job, 'description': 'Update map labels and verify location names.'}, ['software'])


def test_employer_board_can_be_reported_as_other_job_board():
    label = 'Tell us how you heard about Zipline and this job!'
    options = ['LinkedIn', 'Other Job Board', 'Other']
    job = {'company': 'Zipline', 'source': 'gh:flyzipline'}
    assert _discovery_answer(label, options, job)['value'] == 'Other Job Board'
    assert _discovery_answer(label, options, {**job, 'source': 'user'}) is None
    assert _discovery_answer(label, ['Other Job Board'], {**job, 'source': 'portal:zipline'}) is None


def test_referral_followup_uses_the_actual_source_answer(store):
    label = ('If "Employee Referral" was selected for "How did you hear about this job?" '
             'please type the full name of the referring employee. If not, please type in "N/A".')
    field = {'label': label, 'type': 'text', 'required': True, 'options': []}
    parent = {'field': {'label': 'How did you hear about this job?*',
                        'options': ['LinkedIn', 'Employee Referral', 'Other']}, 'value': 'Other'}
    host = 'job-boards.greenhouse.io'
    job = {'company': 'iCapital', 'source': 'gh:icapitalnetwork', 'url': f'https://{host}/icapitalnetwork/jobs/1'}
    assert _discovery_answer(label, [], job) is None
    assert protected_from_model(field)
    assert resolve(store, host, field, context={**job, 'previous_answers': [parent]})['value'] == 'N/A'
    for answers in ([], [{**parent, 'value': 'Employee Referral'}]):
        with pytest.raises(Blocked, match='missing_fact'):
            resolve(store, host, field, context={**job, 'previous_answers': answers})


def test_current_city_with_mandatory_suffix_uses_confirmed_residence(store):
    location = 'Berkeley, California, United States'
    store.put_facts({'location': location})
    label = 'What city are you currently located in? (MANDATORY)'
    assert field_key(label) == 'location'
    field = {'label': label, 'type': 'combobox', 'required': True,
             'options': [location, 'Berkeley, Missouri, United States']}
    assert resolve(store, 'jobs.ashbyhq.com', field)['value'] == location
    assert field_key('What city are you willing to relocate to? (MANDATORY)') != 'location'


def test_application_model_cannot_choose_an_unconfirmed_start_date():
    field = {'label': 'If you were to join OpenArt, how soon would you be able to start?',
             'type': 'textarea', 'required': True}
    assert protected_from_model(field)


def test_us_authorization_status_uses_exact_option_and_current_facts(store):
    selected = 'I am legally authorized to work for any employer in the United States.'
    field = {'label': 'Please provide details on your current work authorization status in the United States:*',
             'options': [selected, 'I am not currently authorized to work in the United States.']}
    context = {'location': 'South San Francisco, California, USA'}
    store.put_facts({'work_authorized_us': 'Yes', 'unrestricted_authorization': 'Yes', 'needs_sponsorship': 'No'})
    assert _employer_authorization_support(store, field, context)['value'] == selected
    assert _employer_authorization_support(store, {**field, 'options': []}, context) is None
    store.put_facts({'unrestricted_authorization': 'No'})
    assert _employer_authorization_support(store, field, context) is None


@pytest.mark.parametrize('label', [
    'This internship focuses on systems testing. Is this the type of work you actively want to do?',
    'Do you enjoy debugging complex issues by digging through logs, metrics, and code?*',
    'This is a paid internship with an hourly rate of $30. Would you be comfortable moving forward at this rate?',
])
def test_application_does_not_infer_a_personal_work_preference(label):
    assert protected_from_model({'label': label, 'options': ['Yes', 'No'], 'type': 'radio'})


def test_application_does_not_infer_weekly_availability():
    assert protected_from_model({
        'label': 'How many hours per week would you be available to work for the remainder of 2026, and how many hours per week in 2027?',
        'type': 'textarea', 'required': True,
    })


def test_application_video_requires_an_exact_applicant_supplied_link(store, job):
    field = {
        'label': 'Please include a shareable YouTube link to your Creative Project submission (required).',
        'type': 'text', 'required': True, 'options': [],
    }
    store.put_facts({'website': 'https://portfolio.example.test'})
    assert protected_from_model(field)
    assert not protected_from_model({'label': 'Personal website link'})
    with pytest.raises(Blocked, match='missing_fact'):
        resolve(store, job['host'], field, provider=object(), context=job)
    question = store.ask(job['id'], job['host'], field['label'], [], field=field, context=job)
    video = 'https://www.youtube.com/watch?v=abcDEF12345'
    store.answer_question(question, video)
    answer = resolve(store, job['host'], field, context=job)
    assert answer['value'] == video
    assert answer['provenance']['answer_id'] == question


@pytest.mark.parametrize(('reason', 'old_category'), [('compensation_unknown', 'review'), ('role_mismatch', 'eligibility')])
def test_older_screening_holds_use_current_pay_and_role_policy(store, job, reason, old_category):
    store.upsert_job(job)
    hold(store, job, reason, stage='screening')
    assert not ready(store, job)
    store.db.execute('UPDATE job_holds SET category=?,dependency=? WHERE job_id=?',
                     (old_category, 'old-policy-fingerprint', job['id']))
    assert ready(store, job)


def test_older_pay_review_from_application_stage_stays_held(store, job):
    store.upsert_job(job)
    hold(store, job, 'compensation_unknown')
    store.db.execute("UPDATE job_holds SET category='review',dependency='old-pay-fingerprint' WHERE job_id=?", (job['id'],))
    assert not ready(store, job)


def test_school_year_contract_with_explicit_weekly_hours():
    assert employment_kind({'title': 'Contract Student Worker - Software Engineer (20/hrs week)',
                            'employment_type': 'Contract'}) == 'part-time'
    assert employment_kind({'title': 'Contract Student Worker - Software Engineer (40hrs/wk)',
                            'employment_type': 'Contract'}) == 'new-grad'


def test_school_year_intern_can_explicitly_offer_part_time():
    assert employment_kind({'title': 'Software Engineering Intern', 'employment_type': 'Intern',
                            'description': 'Details\n - Hours: Full or part time\n - Location: remote'}) == 'part-time'


def test_explicit_part_time_software_internship_can_offer_us_remote_work(store, job):
    listing = {
        **job,
        'title': 'Spring 2027 Undergraduate Intern, Technology and Analytics Department',
        'location': 'Remote/Hybrid- New York City',
        'description': ('We seek an undergraduate Software Engineering intern. This internship is part-time. '
                        'Applicants must be based in the U.S. for the full duration. Build Python and TypeScript software.'),
    }
    settings = {**store.settings(), 'seniority': ['part-time'], 'locations': ['Remote (US)'],
                'school_locations': ['Remote (US)'], 'roles': ['software'], 'min_hourly_usd': 0}
    assert employment_kind(listing) == 'part-time'
    assert _role_matches(listing, ['software'])
    eligible(listing, settings, store.facts())
    with pytest.raises(Blocked, match='location_mismatch'):
        eligible({**listing, 'location': 'Hybrid - New York City'}, settings, store.facts())
    with pytest.raises(Blocked, match='location_mismatch'):
        eligible({**listing, 'description': listing['description'].replace('U.S.', 'Canada')}, settings, store.facts())
    assert employment_kind({**listing, 'description': 'Part-time internships are also offered.'}) == 'internship'
    assert not _role_matches({**listing, 'description': 'You will shadow a software engineering intern.'}, ['software'])


@pytest.mark.parametrize('line', [
    'Please refrain from using AI-powered chatbots, search engines, or real-time tools to generate your CV.',
    'Avoid using artificial intelligence to draft a cover letter.',
    'Please refrain from using AI tools to prepare your writing sample.',
])
def test_applicant_ai_restrictions_include_application_materials(line):
    assert page_requires_manual_work(line)
    assert not page_requires_manual_work('We encourage candidates to use AI to draft a cover letter.')
    assert not page_requires_manual_work('Avoid using AI tools to generate the production build.')


@pytest.mark.parametrize('line,restricted', [
    ('AI tools may be used for basic preparation, grammar, and research, but should not be used '
     'to generate or assist with submitted content or live interview responses.', True),
    ('AI tools may be used for basic preparation, grammar, and research,\n'
     'but should not be used to generate or assist with submitted content.', True),
    ('Artificial intelligence must not be used to prepare your cover letter.', True),
    ('AI tools may be used for preparation. We may use AI to review submitted content.', False),
    ('AI tools may be used for research, but should not be used to generate source code.', False),
    ('AI tools should not be used to predict candidate performance.', False),
])
def test_passive_applicant_ai_restriction_on_submitted_materials(line, restricted):
    assert page_requires_manual_work(line) == restricted


@pytest.mark.parametrize('description,software', [
    ('Ship AI-powered features across our NestJS backend and React frontend to production.', True),
    ('Assist with building user-facing interfaces using JavaScript, TypeScript, and React.', True),
    ('Develop mechanical product components and improve manufacturing tolerances. Python exposure is welcome.', False),
    ('Conduct user interviews and help prioritize which features the React engineering team should build.', False),
    ('Our engineers ship features across a React frontend.\nYou will run manufacturing tests.',
     False),
])
def test_product_engineering_internship_requires_building_software(description, software):
    job = {'title': 'Product Engineering Internship', 'description': description}
    assert _role_matches(job, ['software']) == software


def test_winter_internship_duration_can_establish_part_time_work(store):
    job = {
        'title': "Software Engineering Intern (Winter '27)",
        'company': 'Education Software',
        'location': 'San Francisco, CA',
        'description': ('Build TypeScript and Python software.\nLogistics\n'
                        ' - Start date: Jan 2027 (flexible ±2 weeks)\n'
                        ' - Duration: 12 weeks, part-time\n'
                        ' - Location: San Francisco (in-person 2 days per week)'),
    }
    settings = {**store.settings(), 'seniority': ['part-time', 'summer-internship'],
                'locations': ['San Francisco Bay Area'], 'school_locations': ['San Francisco Bay Area'],
                'roles': ['software'], 'min_hourly_usd': 0, 'min_fit_score': 0}
    assert employment_kind(job) == 'part-time'
    eligible(job, settings, store.facts())
    unrelated_duration = job['description'].replace('12 weeks, part-time', '12 weeks, part-time mentors')
    assert employment_kind({**job, 'description': unrelated_duration}) == 'internship'
    assert employment_kind({**job, 'title': 'Senior Software Engineer'}) == 'new-grad'


def test_flexible_internship_needs_explicit_weekly_floor_and_no_full_time_requirement():
    weekly = 'Availability of at least 20 hours per week for at least 6 months'
    flexible = 'Paid internship with flexible scheduling.'
    job = {'title': 'Data Engineering Intern', 'description': f'{weekly}\n{flexible}'}
    assert employment_kind(job) == 'part-time'
    assert employment_kind({**job, 'title': job['title'] + ' (Summer 2027)'}) == 'internship'
    assert employment_kind({**job, 'description': job['description'] + '\nYou must work full-time.'}) == 'internship'
    assert employment_kind({**job, 'description': job['description'].replace('20 hours', '35 hours')}) == 'internship'
    assert employment_kind({**job, 'description': weekly}) == 'internship'
    assert employment_kind({**job, 'description': flexible}) == 'internship'


def test_year_round_product_builder_intern_can_work_part_time_in_the_bay_area(store, job):
    posting = {
        **job,
        'title': 'Early Adopter & Product Builder Intern, Creative AI',
        'employment_type': 'FullTime',
        'location': 'San Carlos, California, USA',
        'description': ('Year-round internship with rolling start dates: full-time in summer, '
                        'part-time (15–20 hrs/week) during the fall and spring semesters. '
                        'You have engineering skills such as Python and TypeScript. '
                        'Turn ideas into features: prototype them and work with engineers to ship them.'),
    }
    settings = {**store.settings(), 'seniority': ['part-time'], 'locations': ['San Francisco Bay Area'],
                'roles': ['software']}
    assert employment_kind(posting) == 'part-time'
    assert _role_matches(posting, ['software'])
    eligible(posting, settings, store.facts())
    assert employment_kind({**posting, 'description': 'Year-round internship, not part-time during the school year.'}) == 'internship'
    assert not _role_matches({**posting, 'description': 'Interview users and report on product adoption.'}, ['software'])


def test_explicit_spring_or_summer_offer_can_supply_the_summer_cohort():
    posting = {'title': 'Software Engineering Internship, Embedded Systems (Spring or Summer 2027)'}
    description = 'Spring interns should be available to pause academic commitments.'
    assert _summer_2027({**posting, 'description': description})
    assert not _summer_2027(posting)
    assert not _summer_2027({**posting, 'description': description + ' You must complete both terms, spring and summer.'})
    assert not _summer_2027({**posting, 'title': posting['title'].replace(' or ', ' and '), 'description': description})


def test_embedded_role_accepts_c_when_it_explicitly_allows_either_language():
    facts = {'skills': {'value': 'C, Python'}}
    _check_required_technologies('Proficiency in programming language C++/C is required.', facts)
    with pytest.raises(Blocked, match='technical_requirement_review'):
        _check_required_technologies('Proficiency in programming languages C++ and C is required.', facts)
    with pytest.raises(Blocked, match='technical_requirement_review'):
        _check_required_technologies('Proficiency in programming language C++/C is required.', {'skills': {'value': 'C#'}})
    _check_required_technologies('Proficiency in Python is required to build software for C-level leaders.',
                                 {'skills': {'value': 'Python'}})


def test_finance_named_internship_matches_software_with_programming_and_assigned_api_work():
    description = ('The Platform Engineering team delivers enterprise-grade software.\n'
                   'Work on components with a focus on developer-friendly APIs and accessibility.\n'
                   'Experience in programming with one or more of Java and Python.')
    posting = {'title': 'SI and Annuities - Summer 2027 Intern', 'description': description}
    assert _role_matches(posting, ['software'])
    no_coding = description.replace('Work on components with a focus on developer-friendly APIs and accessibility.',
                                    'Observe demos while engineering builds APIs.')
    assert not _role_matches({**posting, 'description': no_coding}, ['software'])


def test_graduation_screening_checks_explicit_class_years_and_ignores_career_outlook():
    description = ('Contribute to projects and potentially jumpstart your career with us after graduation.\n'
                   'Eligibility:\n'
                   'A rising junior (graduating 2029) or senior (graduating 2028) in a U.S. bachelor’s program.')
    required_graduation(description, '2028-05')
    required_graduation(description, '2029')
    with pytest.raises(Blocked, match='graduation_mismatch'):
        required_graduation(description, '2027-12')


def test_hard_floor_respects_lower_official_published_range():
    job = {'source': 'ash:company', 'location': 'Remote, United States',
           'compensation': {'min': 30, 'max': 30, 'currency': 'USD', 'period': 'hour'},
           'description': 'WHAT WE OFFER\n - $20-$30/hr'}
    assert verified_pay_minimum(job, 'hour') == 20


def test_ashby_remote_location_does_not_convert_hybrid_work():
    assert ashby_remote_location({'workplaceType': 'Remote', 'isRemote': True},
                                 'United States') == 'Remote, United States'
    assert ashby_remote_location({'workplaceType': 'Hybrid', 'isRemote': True},
                                 'United States') == 'United States'


def test_nationwide_search_uses_employer_country_for_city_only_label(store, job):
    store.put_facts({'summer_2027_relocate': 'Yes'})
    settings = {**store.settings(), 'seniority': ['summer-internship'], 'summer_2027_locations': ['United States']}
    posting = {**job, 'title': 'Software Engineer Intern (Summer 2027)', 'location': 'Los Angeles',
               'employment_countries': ['United States']}
    eligible(posting, settings, store.facts())
    with pytest.raises(Blocked, match='location_mismatch'):
        eligible({**posting, 'employment_countries': None}, settings, store.facts())
    with pytest.raises(Blocked, match='location_mismatch'):
        eligible(posting, {**settings, 'summer_2027_locations': ['San Francisco Bay Area']}, store.facts())


def test_summer_relocation_does_not_satisfy_a_current_residence_requirement(store, job):
    store.put_facts({'summer_2027_relocate': 'Yes', 'location': 'Berkeley, CA'})
    settings = {**store.settings(), 'seniority': ['summer-internship'], 'summer_2027_locations': ['United States']}
    posting = {**job, 'title': 'Software Engineer Intern (Summer 2027)', 'location': 'Los Angeles, CA',
               'description': job['description']+'\nLocation: you must be Los Angeles based to be considered for this role.'}
    with pytest.raises(Blocked, match='current_location_review'):
        eligible(posting, settings, store.facts())
    eligible({**posting, 'description': job['description']+'\nYou must be able to relocate or be Los Angeles based to be considered.'},
             settings, store.facts())
    store.upsert_job(posting)
    hold(store, posting, 'current_location_review', stage='screening')
    assert not ready(store, posting)
    store.put_facts({'location': 'Los Angeles, CA'})
    assert ready(store, posting)
    eligible(posting, settings, store.facts())


def test_graduation_range_with_winter_boundary():
    rule = 'Expected to graduate between Winter 2027 and Summer 2028.'
    assert qualifies('2028-05', rule) is True
    assert qualifies('2028-10', rule) is False
    with pytest.raises(Blocked, match='graduation_window_review'):
        qualifies('2027-04', rule)


def test_role_description_of_code_review_keeps_real_assessments_protected():
    role = 'Assess problem fairness: Could a skilled engineer solve this with only the given context?'
    assert not page_requires_manual_work(role)
    assert page_requires_manual_work(role + '\nNow solve this coding challenge.')
    assert page_requires_manual_work('Could you solve this with only the given context?')


def test_primary_work_city_uses_confirmed_home_for_us_remote_role(store):
    store.put_facts({'location': 'Berkeley, CA'})
    field = {'label': 'Where will you primarily be working from if hired?', 'type': 'combobox',
             'required': True, 'options': ['Berkeley, California, United States']}
    assert field_key(field['label']) == 'location'
    answer = resolve(store, 'jobs.ashbyhq.com', field, context={'location': 'Remote, United States'})
    assert answer['value'] == field['options'][0]
    with pytest.raises(Blocked):
        resolve(store, 'jobs.ashbyhq.com', field, context={'location': 'New York, NY'})


def test_industry_experience_requires_an_answer_specific_to_that_question(store):
    store.put_facts({'professional_years': '3'})
    field = {'label': 'How many years of industry experience do you have?', 'type': 'number',
             'required': True, 'options': []}
    with pytest.raises(Blocked, match='missing_fact'):
        resolve(store, 'jobs.ashbyhq.com', field)


def test_team_average_does_not_bypass_own_experience_requirement(store, job):
    store.put_facts({'professional_years': '1'})
    description = job['description'] + '\nOur engineers average more than 16 years of experience.'
    eligible({**job, 'description': description}, store.settings(), store.facts())
    with pytest.raises(Blocked, match='experience_mismatch'):
        eligible({**job, 'description': description + '\nCandidates must have 5 years of experience.'},
                 store.settings(), store.facts())


def test_explicit_may_or_june_starts_establish_the_cohort():
    posting = {'title': 'AI-Based Scale & Performance Test Automation Intern',
               'description': 'This is a 12 week internship program beginning on May 24th 2027 or June 21st 2027.'}
    assert _summer_2027(posting)
    assert not _summer_2027({**posting, 'title': 'Fall 2027 Test Automation Intern'})


def test_month_only_placement_starts_establish_the_summer_cohort():
    posting = {'title': '2027 - Software Engineering Intern, AMER',
               'description': 'This is a 12-week internship starting in May or June 2027.'}
    assert _summer_2027(posting)
    assert not _summer_2027({**posting, 'description': posting['description'].replace('June', 'September')})
    assert not _summer_2027({**posting, 'description': posting['description'].replace('2027', '2028')})
    assert not _summer_2027({**posting, 'title': 'Fall 2027 Software Engineering Intern'})


@pytest.mark.parametrize('description', [
    'Able to commit to the full 12-week program, June 7th, 2027 - August 27th, 2027',
    'Available to work full-time from June 7, 2026 to August 13, 2026',
    'Work Period: January 2027 to June 2027',
])
def test_mandatory_dates_must_fit_the_confirmed_window(description):
    facts = {'internship_start': {'value': '2027-05-14'}, 'internship_end': {'value': '2027-08-25'}}
    with pytest.raises(Blocked, match='start_window_mismatch'):
        _check_required_summer_dates(description, facts)
    _check_required_summer_dates(
        'Able to commit to the full 12-week program, June 1st, 2027 - August 23rd, 2027', facts)
