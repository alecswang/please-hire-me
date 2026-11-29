"""Standing applicant answers apply to every employer, and abstain without their facts."""
import pytest

from hireme import standing_answers
from hireme.answers import resolve
from hireme.util import Blocked, digest

STANDING = {'debarred': 'No', 'family_health_care_professionals': 'No', 'referred': 'No', 'conflict_disclosures': 'No',
            'government_official': 'No', 'math_competitions': 'No', 'act_taken': 'No', 'sat_score': '1540',
            'strongest_programming_language': 'Python', 'max_weekly_hours': '60', 'onsite': 'Yes',
            'advertised_work_schedule': 'Yes', 'relocate': 'Yes', 'relocation_assistance': 'No', 'city': 'Berkeley',
            'state': 'CA', 'citizenship': 'United States', 'temporary_work_authorization': 'No',
            'salary': '$30/hr', 'parttime_salary': '$20/hr'}


def field(label, options=('Yes', 'No'), kind='combobox', **extra):
    return {'label': label, 'type': kind, 'options': list(options), 'required': True, 'maxlength': -1, **extra}


def posting(store, company='acme', title='Software Engineer Intern (Summer 2027)', location='Torrance, CA'):
    url = f'https://job-boards.greenhouse.io/{company}/jobs/{digest(title)[:8]}'
    job = {'id': digest(url), 'url': url, 'host': 'job-boards.greenhouse.io', 'company': company, 'title': title,
           'location': location, 'description': 'A Summer 2027 internship building Python services.', 'source': f'gh:{company}'}
    store.upsert_job(job)
    return job


@pytest.fixture
def facts(store):
    store.put_facts(STANDING)
    return store


@pytest.mark.parametrize('label,options,expected', [
    ('Have you ever been or currently debarred by the U.S. FDA or excluded by the OIG?*', ('Yes', 'No'), 'No'),
    ('Are any of your immediate family members practicing health care professionals that may use or purchase Heartflow products?*',
     ('Yes', 'No'), 'No'),
    ('Are any of your immediate family members practicing health care professionals or government officials that may use or purchase Stryker products?*',
     ('Yes', 'No'), 'No'),
    ('To your knowledge, were you referred to this position by a senior leader or decision‑maker at a current or prospective '
     'institutional client, business partner, or vendor of Coinbase?*', ('Yes', 'No'), 'No'),
    ('To your knowledge, do you or a close relative currently hold a role, have a significant financial interest in, or maintain a '
     'close personal relationship with a senior leader at a company connected to Coinbase that could create an actual or perceived '
     'conflict of interest?*', ('Yes', 'No'), 'No'),
    ('Are you a close relative of a government official (i.e., child/step-child, spouse/partner, parent/guardian, aunt/uncle, '
     'first cousin, in-law)?*', ('Yes, I am a relative of a government official.', 'No, I am not a relative of a government official.'),
     'No, I am not a relative of a government official.'),
    ('Do you currently hold a Visa (including a student visa)?*', ('Yes', 'No'), 'No'),
    ('ACT Score*', ('Did not take', '36 out of 36', '35 out of 36'), 'Did not take'),
    ('Provide your best result on ACT:*', ("I don't have ACT score", '<30', '31'), "I don't have ACT score"),
    ('Select your Standardized Test score type:*', ('ACT', 'SAT', 'Other'), 'SAT'),
    ('What is your strongest coding language?*', ('C', 'C++', 'Python', 'Rust'), 'Python'),
    ('At Astranis, we value in-person collaboration and a strong work ethic. Are you comfortable with working onsite at our '
     'San Francisco HQ 5 days a week and commit to 55 hours per week?*', ('Yes', 'No'), 'Yes'),
])
def test_standing_facts_answer_each_employer(facts, label, options, expected):
    job = posting(facts)
    answer = resolve(facts, job['host'], field(label, options), context=job)
    assert answer['value'] == expected
    assert answer['provenance']['derived_from']


def test_math_competitions_select_the_none_choice(facts):
    job = posting(facts, 'aquatic')
    options = ['IMO or EGMO', 'USAMO, USAJMO, or foreign National Olympiad', 'Putnam', 'USACO, IOI, or ICPC',
               'I have not participated in any of these competitions']
    question = field('Have you participated in any of the following mathematics competitions?', options, kind='checkbox-group')
    assert resolve(facts, job['host'], question, context=job)['value'] == options[-1]
    # An unrecognized competition is not covered by the confirmed fact.
    unknown = field(question['label'], ['Science Bowl', options[-1]], kind='checkbox-group')
    assert standing_answers.math_competitions(facts, unknown) is None


def test_self_relocation_only_when_the_office_is_elsewhere(facts):
    options = ['I currently live in this location.',
               'I do not currently live in the location mentioned, but would plan to relocate myself for this role.',
               'I do not currently live in the location mentioned, and would need relocation assistance from Hadrian for this role.',
               'I am only available to work remotely.']
    question = field('This job will be physically based in the office location indicated on this job description. '
                     'Which of the following describes your current or future situation?', options, kind='radio')
    job = posting(facts, 'hadrian', location='Torrance, CA')
    assert resolve(facts, job['host'], question, context=job)['value'] == options[1]
    assert standing_answers.self_relocation(facts, question, {**job, 'location': 'Berkeley, CA'}) is None
    assert standing_answers.self_relocation(facts, question, {**job, 'location': 'Remote'}) is None


def test_weekly_hours_above_the_confirmed_maximum_abstain(facts):
    question = field('Are you comfortable committing to 70 hours per week?*')
    assert standing_answers.weekly_hours(facts, question) is None
    assert standing_answers.weekly_hours(facts, field('Are you comfortable committing to 50 hours per week?*'))['value'] == 'Yes'
    assert standing_answers.weekly_hours(facts, field('Are you willing to travel 50 hours per week?*')) is None
    assert standing_answers.weekly_hours(facts, field('Are you able to work 40 hours per week during the school year?*')) is None
    assert standing_answers.weekly_hours(facts, field('Are you able to work 15 hours per week during the school year?*'))['value'] == 'Yes'


def test_annual_compensation_from_confirmed_hourly_rates(facts):
    job = posting(facts, 'aquatic')
    question = field('What are your annualized total compensation expectations?', (), kind='text', maxlength=255)
    assert resolve(facts, job['host'], question, context=job)['value'] == '$62,400 ($30/hour at 40 hours a week)'
    part_time = posting(facts, 'acme', title='Software Engineer (Part-Time, School Year)', location='Berkeley, CA')
    assert standing_answers.annual_compensation(facts, question, part_time)['value'].startswith('$41,600')
    new_grad = posting(facts, 'acme', title='Software Engineer, New Grad')
    assert standing_answers.annual_compensation(facts, question, new_grad) is None


def test_part_time_hourly_rate_uses_its_own_fact(facts):
    job = posting(facts, 'acme', title='Software Engineer (Part-Time, School Year)', location='Berkeley, CA')
    answer = resolve(facts, job['host'], field('What is your desired hourly rate?', (), kind='text'), context=job)
    assert answer['value'] == '20' and answer['provenance']['source_fact'] == 'parttime_salary'
    summer = posting(facts, 'acme')
    assert resolve(facts, summer['host'], field('What is your desired hourly rate?', (), kind='text'), context=summer)['value'] == '30'


def test_county_from_a_city_inside_one_county(facts):
    assert standing_answers.county(facts, field('County*', (), kind='text'))['value'] == 'Alameda'
    facts.put_facts({'city': 'Springfield'})
    assert standing_answers.county(facts, field('County*', (), kind='text')) is None


@pytest.mark.parametrize('rule,label', [
    (standing_answers.debarment, 'Have you ever been or currently debarred by the U.S. FDA or excluded by the OIG?*'),
    (standing_answers.referral, 'Were you referred to this position by a current employee?'),
    (standing_answers.act_score, 'ACT Score*'),
])
def test_rules_abstain_without_the_confirmed_fact(store, rule, label):
    store.put_facts({'citizenship': 'United States'})
    assert rule(store, field(label, ('Yes', 'No', 'Did not take'))) is None


def test_criminal_wording_is_never_a_debarment_answer(facts):
    label = 'Have you ever been convicted of a crime or debarred by the U.S. FDA or excluded by the OIG?'
    assert standing_answers.debarment(facts, field(label)) is None


def test_netsmart_client_wording_uses_the_customer_fact(store):
    from hireme.application_preferences import employer_relationship_disclosure
    store.put_facts({'current_employer_without_customer_relationships': 'Foundation Industries'})
    store.put_history_entry('employment', {'organization': 'Foundation Industries', 'title': 'Engineer', 'start': '2025-01',
                                           'current': True}, source='user', confirmed=True)
    job = posting(store, 'Netsmart')
    question = field('Are you currently employed by any organization that is a client or customer of Netsmart?*')
    assert employer_relationship_disclosure(store, question, job)['value'] == 'No'


def test_gpa_between_listed_points_uses_the_value_below():
    from hireme.answers import _option_value, field_key
    options = ['%.2f' % (5 - 0.05 * i) for i in range(41)] + ['Below 3.0']
    assert field_key('GPA (Undergraduate)*') == 'gpa'
    assert _option_value('gpa', '3.762/4.00', options) == '3.75'
    # Uneven or coarse lists are not a uniform scale and stay unresolved.
    with pytest.raises(Blocked):
        _option_value('gpa', '3.762/4.00', ['4.0', '3.5', '3.0', '2.5', '2.0', '1.5'])


def test_sat_options_with_a_scale_or_a_range():
    from hireme.answers import _option_value
    assert _option_value('sat_score', '1540', ['Did not take', '1560 out of 1600', '1540 out of 1600']) == '1540 out of 1600'
    assert _option_value('sat_superscore', '1560', ["I don't have SAT score", '<1200', '1201 - 1300', '1501 - 1600']) == '1501 - 1600'


def test_relocate_to_the_postings_city_from_confirmed_relocation(facts):
    label = ('This position requires you to work 5 days per week for the duration of the internship. '
             'Are you currently located in, or willing to relocate to Pleasanton?✱')
    job = posting(facts, 'veeva', title='Intern Software Engineer (Summer 2027)', location='California - Pleasanton; United States')
    # Summer roles use the Summer 2027 relocation fact.
    assert standing_answers.relocate_to_posting(facts, field(label), job) is None
    facts.put_facts({'summer_2027_relocate': 'Yes'})
    answer = resolve(facts, job['host'], field(label), context=job)
    assert answer['value'] == 'Yes' and 'onsite' in answer['provenance']['derived_from']
    # A city other than the posting's, unknown requirement wording, or a declined premise abstains.
    assert standing_answers.relocate_to_posting(facts, field(label.replace('Pleasanton', 'Boston')), job) is None
    assert standing_answers.relocate_to_posting(facts, field('You must travel weekly. ' + label.split('. ', 1)[1]), job) is None
    facts.put_facts({'onsite': 'No'})
    assert standing_answers.relocate_to_posting(facts, field(label), job) is None
    plain = 'Are you currently located in, or willing to relocate to Pleasanton?'
    assert standing_answers.relocate_to_posting(facts, field(plain), job)['value'] == 'Yes'
