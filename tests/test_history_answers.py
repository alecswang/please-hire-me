"""Answers derived from confirmed history, and the boundaries where they abstain."""
import pytest

from hireme.answers import employer_mentioned, field_key, resolve
from hireme.util import Blocked, digest


def field(label, options=('Yes', 'No'), **extra):
    return {'label': label, 'type': 'combobox', 'options': list(options), 'required': True, 'maxlength': -1, **extra}


def board_job(store, company, title='Software Engineer Intern, Summer 2027'):
    url = f'https://job-boards.greenhouse.io/{company}/jobs/1234'
    job = {'id': digest(url), 'url': url, 'host': 'job-boards.greenhouse.io', 'company': company, 'title': title,
           'location': 'San Francisco, CA', 'description': 'A Summer 2027 internship building Python services.',
           'source': f'gh:{company}'}
    store.upsert_job(job)
    return job


@pytest.mark.parametrize('label,company,named', [
    ('Have you previously worked for Lucid, or any of its entities, as a contractor?*', 'lucidmotors', True),
    ('Do you have any immediate family that work at Heartflow?*', 'heartflowinc', True),
    ('Have you ever applied to a full time or internship position with Akuna in the past?*', 'akunacapital', True),
    ('Have you worked for Voyager before?', 'voyagertechnologiesinc', True),
    # A brand word must be capitalized and the rest of the slug corporate words.
    ('Have you previously worked for lucid?', 'lucidmotors', False),
    ('Have you worked for Data before?', 'databricks', False),
    ('Have you worked for Lucid before?', 'lucidityhealthx', False),
])
def test_board_slug_brands_identify_only_this_employer(label, company, named):
    assert employer_mentioned(label, company) is named


def test_prior_work_negatives_use_the_brand_us_and_services_wording(store):
    store.put_facts({'worked_outside_resume': 'No', 'contacts_outside_resume': 'No'})
    lucid = board_job(store, 'lucidmotors')
    question = field('Have you previously worked for Lucid, or any of its entities, as a contractor?*',
                     ['Currently a contractor', 'Previously a contractor', 'Previously an employee',
                      'Never been a contractor or an employee'])
    assert resolve(store, lucid['host'], question, context=lucid)['value'] == 'Never been a contractor or an employee'
    amplify = board_job(store, 'amplify')
    services = field('Have you\xa0 ever previously been engaged to perform services for Amplify through a staffing agency, '
                     'as an independent contractor or consultant, or otherwise?')
    assert resolve(store, amplify['host'], services, context=amplify)['value'] == 'No'
    family = field('Do you have any immediate family that work at Heartflow?*')
    heartflow = board_job(store, 'heartflowinc')
    assert resolve(store, heartflow['host'], family, context=heartflow)['value'] == 'No'
    # Health-care, government and debarment questions stay with the applicant.
    for label in ('Are any of your immediate family members practicing health care professionals that may use or purchase Heartflow products?*',
                  'Have you ever been or currently debarred by the U.S. FDA or excluded by the OIG?*'):
        with pytest.raises(Blocked):
            resolve(store, heartflow['host'], field(label), context=heartflow)
    # A history entry at the employer vetoes the negative.
    store.put_history_entry('employment', {'organization': 'Lucid Group', 'title': 'Contractor'}, source='user', confirmed=True)
    with pytest.raises(Blocked):
        resolve(store, lucid['host'], question, context=lucid)


def test_affiliate_list_option_requires_no_listed_prior_employer(store):
    store.put_facts({'worked_outside_resume': 'No'})
    xai = board_job(store, 'xai')
    question = field('Have you worked with us before?*', [
        'I have never worked for SpaceXSI, SpaceX, SpaceXAI, xAI, X, or Twitter',
        'I am a current or former SpaceXSI, SpaceX, SpaceXAI, xAI, X, or Twitter Intern',
        'I am a current SpaceX employee'])
    assert resolve(store, xai['host'], question, context=xai)['value'].startswith('I have never worked')
    store.put_history_entry('employment', {'organization': 'Twitter', 'title': 'Intern'}, source='user', confirmed=True)
    with pytest.raises(Blocked):
        resolve(store, xai['host'], question, context=xai)


def test_without_the_negative_fact_prior_work_stays_queued(store):
    xai = board_job(store, 'xai')
    with pytest.raises(Blocked):
        resolve(store, xai['host'], field('Have you worked with us before?*'), context=xai)


def test_military_status_from_veteran_fact_and_complete_history(store, job):
    store.put_facts({'veteran': 'I am not a military veteran', 'worked_outside_resume': 'No'})
    assert resolve(store, job['host'], field('Are you a transitioning service member?'), context=job)['value'] == 'No'
    status = field('What is your military status?*', ['I am on active duty', 'I have never served in the military',
                                                     "I don't wish to answer"])
    assert resolve(store, job['host'], status, context=job)['value'] == 'I have never served in the military'
    store.put_history_entry('employment', {'organization': 'US Army Reserve', 'title': 'Specialist'}, source='user', confirmed=True)
    with pytest.raises(Blocked):
        resolve(store, job['host'], field('Are you a transitioning service member?'), context=job)


def test_military_status_needs_every_employer_on_record(store, job):
    store.put_facts({'veteran': 'I am not a military veteran'})
    with pytest.raises(Blocked):
        resolve(store, job['host'], field('Are you a transitioning service member?'), context=job)


def test_internship_count_counts_completed_confirmed_internships(store, job):
    store.put_facts({'worked_outside_resume': 'No'})
    store.put_history_entry('employment', {'organization': 'Example Health', 'title': 'Founding Engineering Intern',
                                           'start': '2026-03', 'end': '2026-05', 'current': False}, source='user', confirmed=True)
    store.put_history_entry('employment', {'organization': 'Example Startup', 'title': 'Founding Engineer',
                                           'start': '2025-12', 'end': '2026-03', 'current': False}, source='user', confirmed=True)
    question = field('How many prior internship(s) and/or co-op(s) have you completed in software engineering, AI, '
                     'machine learning or related fields?*', ['None', '1', '2', '3', '3+'])
    assert resolve(store, job['host'], question, context=job)['value'] == '1'
    store.put_history_entry('employment', {'organization': 'Ongoing Lab', 'title': 'Research Intern',
                                           'start': '2026-09', 'current': True}, source='user', confirmed=True)
    with pytest.raises(Blocked):
        resolve(store, job['host'], question, context=job)


def test_fixed_length_internship_fits_the_confirmed_window(store, job):
    store.put_facts({'summer_2027_available': 'Yes', 'advertised_work_schedule': 'Yes',
                     'internship_start': '2027-05-14', 'internship_end': '2027-08-25'})
    question = field('Are you available for a 12-week full-time (40 hours per week) internship during your select term(s)?*')
    assert resolve(store, job['host'], question, context=job)['value'] == 'Yes'
    longer = field('Are you available for a 16-week full-time (40 hours per week) internship during your select term(s)?*')
    with pytest.raises(Blocked):
        resolve(store, job['host'], longer, context=job)


def test_resume_format_acknowledgment_checks_the_uploaded_file(store, job):
    store.put_facts({'standard_application_acknowledgment': 'Yes'})
    question = field('I acknowledge that my resume must be submitted in PDF format to be considered.*')
    assert resolve(store, job['host'], question, context=job)['value'] == 'Yes'
    store.db.execute("UPDATE documents SET filename='resume.docx' WHERE kind='resume'")
    with pytest.raises(Blocked):
        resolve(store, job['host'], question, context=job)


def test_graduation_month_maps_to_season_and_year_choices(store, job):
    store.put_facts({'high_school_graduation': '2025-06'})
    seasons = field('Please confirm the month and year that most accurately reflects your high school (or equivalent) graduation:*',
                    ['Spring/Summer 2025', 'Spring/Summer 2024', 'Earlier than the above options'])
    assert field_key(seasons['label']) == 'high_school_graduation'
    assert resolve(store, job['host'], seasons, context=job)['value'] == 'Spring/Summer 2025'
    years = field('When did you graduate from High School?*', ['Before 2021', '2024', '2025', '2026'])
    assert resolve(store, job['host'], years, context=job)['value'] == '2025'


@pytest.mark.parametrize('label,key', [
    ('What pronouns do you use?', 'pronouns'),
    ('What are your preferred pronouns?*', 'pronouns'),
    ('What is your Github username?', 'github'),
    ('We follow a flexible hybrid model that requires you in our SF office four days per week. Are you ok with this requirement?', 'onsite'),
    ('Are you comfortable with working onsite at our San Francisco HQ?', 'onsite'),
    ('What is your earliest preferred start date if hired?', 'internship_start'),
    ('If offered a position, what is your ideal start-date?', 'internship_start'),
])
def test_common_wordings_map_to_confirmed_facts(label, key):
    assert field_key(label) == key


def test_github_username_is_the_confirmed_profile_handle(store, job):
    store.put_facts({'github': 'https://github.com/example-person'})
    question = {'label': 'What is your Github username?', 'type': 'text', 'options': [], 'required': True, 'maxlength': -1}
    assert resolve(store, job['host'], question, context=job)['value'] == 'example-person'


def test_onsite_hours_commitment_stays_with_the_applicant(store, job):
    store.put_facts({'onsite': 'Yes'})
    label = 'Are you comfortable with working onsite at our San Francisco HQ 5 days a week and commit to 55 hours per week?*'
    with pytest.raises(Blocked):
        resolve(store, job['host'], field(label), context=job)


def test_single_confirmation_choice_accepts_standing_terms_approval(store, job):
    store.put_facts({'accept_employer_application_terms': 'Yes'})
    question = field('Please confirm receipt of the above linked Global Data Privacy Notice and US Arbitration Agreement.*', ['Confirmed'])
    assert resolve(store, job['host'], question, context=job)['value'] == 'Confirmed'


def test_employer_board_source_uses_job_board_choice_without_a_website_choice(store):
    neros = board_job(store, 'nerostechnologies')
    question = field('How did you hear about Neros?*', ['LinkedIn', 'Other Job Board', 'Search Engine', 'Referral'])
    assert resolve(store, neros['host'], question, context=neros)['value'] == 'Other Job Board'
    website = field('How did you hear about Neros?*', ['LinkedIn', 'Company Website', 'Other Job Board'])
    assert resolve(store, neros['host'], website, context=neros)['value'] == 'Company Website'


def test_clearance_eligibility_question_uses_the_confirmed_fact(store, job):
    question = field('Are you eligible to obtain and maintain a U.S. Government Clearance (Requires U.S Citizenship)?*')
    with pytest.raises(Blocked):
        resolve(store, job['host'], question, context=job)
    store.put_facts({'clearance_eligible': 'Yes'})
    assert resolve(store, job['host'], question, context=job)['value'] == 'Yes'


@pytest.mark.parametrize('text,held', [
    ('Must be a U.S. Person; U.S. clearance eligibility may be required depending on program.', False),
    ('The selected candidate must be a US Citizen and obtain and maintain a security clearance at the TS/SCI level.', False),
    ('Must be a US citizen and must hold an active TS/SCI clearance.', True),
])
def test_clearance_postings_need_eligibility_and_no_active_clearance(store, job, text, held):
    from hireme.policy import eligible
    store.put_facts({'citizenship': 'United States', 'us_person': 'Yes'})
    posting = {**job, 'description': job['description'] + ' ' + text}
    with pytest.raises(Blocked, match='citizenship_or_clearance_review'):
        eligible(posting, store.settings(), store.facts())
    store.put_facts({'clearance_eligible': 'Yes'})
    if held:
        with pytest.raises(Blocked, match='citizenship_or_clearance_review'):
            eligible(posting, store.settings(), store.facts())
    else:
        eligible(posting, store.settings(), store.facts())


def test_leading_acronym_names_the_employer_only_in_capitals(store):
    store.put_facts({'worked_outside_resume': 'No'})
    ttm = board_job(store, 'TTM Technologies')
    question = field('Have you ever worked for TTM? If so, please answer the questions below. If not, continue to the next page.*')
    assert resolve(store, ttm['host'], question, context=ttm)['value'] == 'No'
    # Lowercase wording is an ordinary word, not this employer's acronym.
    with pytest.raises(Blocked):
        resolve(store, ttm['host'], field('Have you ever worked for ttm?'), context=ttm)
    store.put_history_entry('employment', {'organization': 'TTM Technologies', 'title': 'Intern'}, source='user', confirmed=True)
    with pytest.raises(Blocked):
        resolve(store, ttm['host'], question, context=ttm)


def test_public_internship_list_source_is_another_job_board():
    from hireme.answers import _discovery_answer
    options = ['American Banking Association', 'CareerBuilder', 'Glassdoor', 'Handshake', 'Indeed',
               'Other Job Board', 'Simply Hired', 'ZipRecruiter']
    job = {'source': 'tech-internships:summer', 'company': 'The Federal Reserve System'}
    assert _discovery_answer('How Did You Hear About Us?*', options, job)['value'] == 'Other Job Board'
    # Named boards are never claimed for a listing they did not supply.
    assert _discovery_answer('How Did You Hear About Us?*', ['Indeed', 'Glassdoor', 'Handshake'], job) is None
