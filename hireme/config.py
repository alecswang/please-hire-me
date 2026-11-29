from __future__ import annotations

import copy
import json
import sqlite3
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULTS = {
    "schema_version": 1,
    "provider": "claude-cli",
    "provider_model": "sonnet",
    "model_effort": "medium",
    "model_escalation": False,
    "remote_drafts": False,
    "adaptive_browser": True,
    "allowed_application_ats": [],
    "uncertain_application_scope": "company",
    "rollout_stage": "manual",
    "stop_on_uncertain_outcome": False,
    "uncertain_stop_scope": "posting",
    "deployment": "local",
    "max_attempts_per_cycle": 10,
    "max_model_requests_per_cycle": 40,
    "max_model_requests_per_day": 100,
    "max_output_tokens": 2000,
    "tailored_writing": False,
    "tailored_resumes": False,
    "resume_style": {"template": "ats"},
    "contextual_preferences": False,
    "gmail_reports": False,
    "gmail_prior_applications": False,
    "gmail_confirmed_aliases": [],
    "gmail_verification": False,
    "gmail_feedback": False,
    "employer_accounts": False,
    "gmail_code_wait_seconds": 60,
    "cover_letters": False,
    "cover_letter_words": 250,
    "timezone": "America/Los_Angeles",
    "schedule_hours": 6,
    "target_per_cycle": 7,
    "max_per_cycle": 10,
    "target_per_day": 28,
    "max_per_day": 40,
    "max_per_company": 0,
    "company_cooldown_days": 0,
    "live_enabled": False,
    "onboarding_complete": False,
    "browser_channel": "chrome",
    "headless": False,
    "human_verification_wait_seconds": 300,
    "human_verification_handoff": False,
    "discovery_workers": 6,
    "summer_2027_locations": ["United States", "Remote (US)"],
    "school_locations": ["San Francisco Bay Area", "Remote (US)"],
    "prior_employers": [],
    "locations": ["San Francisco Bay Area", "New York", "Seattle", "Remote (US)"],
    "roles": ["software", "machine learning", "research", "developer", "technical staff"],
    "seniority": ["internship", "new-grad"],
    "min_annual_usd": 0,
    "min_hourly_usd": 0,
    "skip_companies": [],
    "interview_companies": [],
    "company_aliases": {},
    "signed_in_portals": [],
    "min_fit_score": 45,
    "max_years_required": 1,
    "model_timeout_seconds": 90,
    "cycle_timeout_seconds": 10800,
}


def validate_settings(changes: dict, current: dict | None = None) -> dict:
    if not isinstance(changes, dict) or set(changes) - set(DEFAULTS):
        raise ValueError("Unknown settings keys")
    s = copy.deepcopy(DEFAULTS)
    s.update(copy.deepcopy(current or {}))
    s.update(changes)
    if type(s['adaptive_browser']) is not bool:raise ValueError('Invalid adaptive_browser')
    from .resume_styles import validate_style
    # Stored as the applicant chose it; readers expand template defaults.
    validate_style(s['resume_style'])
    if s['rollout_stage'] not in ('manual','dry_run','controlled','restricted'):raise ValueError('Invalid rollout stage')
    if type(s['stop_on_uncertain_outcome']) is not bool:raise ValueError('Invalid uncertainty stop setting')
    if s['uncertain_stop_scope'] not in ('posting','ats','worker'):raise ValueError('Invalid uncertainty stop scope')
    if s['uncertain_application_scope'] not in ('posting','company'):
        raise ValueError('Uncertain applications must hold their posting or company')
    if (not isinstance(s['allowed_application_ats'],list) or len(s['allowed_application_ats'])>6
            or any(a not in ('lever','ashby','greenhouse','workday','icims','other') for a in s['allowed_application_ats'])):
        raise ValueError('Choose supported ATS names for the application scope')
    if len(set(s['allowed_application_ats']))!=len(s['allowed_application_ats']):
        raise ValueError('Choose each ATS only once')
    import re
    aliases=s['gmail_confirmed_aliases']
    if (not isinstance(aliases,list) or len(aliases)>30 or any(not isinstance(a,str)
            or len(a)>254 or not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+',a) for a in aliases)):
        raise ValueError('Use explicitly confirmed application email aliases')
    wait=s['human_verification_wait_seconds']
    if type(wait) is not int or not 0<=wait<=600:
        raise ValueError('Human verification wait must be between 0 and 600 seconds')
    if wait and s['headless']:
        raise ValueError('Turn off background application browsing before enabling human verification waiting')
    if type(s['human_verification_handoff']) is not bool or s['human_verification_handoff'] and (not wait or s['headless']):
        raise ValueError('Challenge handoff needs a visible browser and an enabled bounded wait')
    if s['model_effort'] not in ('low','medium','high'):raise ValueError('Invalid model effort')
    if s['provider'] not in ('claude-cli','codex-cli','anthropic-api','openai-api'):raise ValueError('Unsupported provider')
    if s['deployment'] not in ('local','pi'):raise ValueError('Choose local or pi')
    import re
    if not isinstance(s['provider_model'],str) or (s['provider_model'] and not re.fullmatch(r'[A-Za-z0-9._:/-]{1,100}',s['provider_model'])):raise ValueError('Invalid model identifier')
    for key,ceiling in [('max_attempts_per_cycle',50),('max_model_requests_per_cycle',400),('max_model_requests_per_day',2000),('max_output_tokens',8000)]:
        if type(s[key]) is not int or not 1<=s[key]<=ceiling:raise ValueError('Invalid '+key)
    if s['max_model_requests_per_cycle']>s['max_model_requests_per_day']:raise ValueError('Cycle model limit exceeds daily limit')
    for key in ("max_per_company", "company_cooldown_days"):
        if type(s[key]) is not int or not 0 <= s[key] <= 86400:
            raise ValueError(f"Invalid {key}")
    for key in ("schedule_hours", "target_per_cycle", "max_per_cycle", "target_per_day", "max_per_day",
                "discovery_workers", "model_timeout_seconds",
                "cycle_timeout_seconds", "cover_letter_words", "gmail_code_wait_seconds"):
        if type(s[key]) is not int or not 1 <= s[key] <= 86400:
            raise ValueError(f"Invalid {key}")
    if s["discovery_workers"] > 16 or s["max_per_cycle"] > 50 or s["max_per_day"] > 100:
        raise ValueError("Worker or submission limit too high")
    if s["target_per_cycle"] > s["max_per_cycle"] or s["target_per_day"] > s["max_per_day"]:
        raise ValueError("Targets exceed ceilings")
    for key in ("live_enabled", "onboarding_complete", "headless", "tailored_writing", "tailored_resumes", "contextual_preferences", "cover_letters", "gmail_reports", "gmail_verification", "gmail_feedback", "gmail_prior_applications", "employer_accounts", "model_escalation", "remote_drafts"):
        if type(s[key]) is not bool:
            raise ValueError(f"Invalid {key}")
    if s["gmail_code_wait_seconds"]>120:raise ValueError("Gmail verification wait must be at most 120 seconds")
    if not 100<=s["cover_letter_words"]<=350:raise ValueError("Cover letters must use 100–350 words")
    if s["cover_letters"] and not s["tailored_writing"]:raise ValueError("Cover letters require tailored writing")
    for key in ("min_annual_usd", "min_hourly_usd", "max_years_required", "min_fit_score"):
        import math
        if type(s[key]) not in (int, float) or not math.isfinite(s[key]) or s[key] < 0:
            raise ValueError(f"Invalid {key}")
    if s["min_fit_score"] > 100:
        raise ValueError("Fit score must be 0–100")
    for key in ("locations", "summer_2027_locations", "school_locations", "prior_employers", "roles", "seniority", "skip_companies", "interview_companies", "signed_in_portals"):
        if not isinstance(s[key], list) or any(not isinstance(x, str) or not x.strip() or len(x) > 200 for x in s[key]):
            raise ValueError(f"Invalid {key}")
    if not s["locations"] or not s["roles"] or not s["seniority"]:
        raise ValueError("Targets cannot be empty")
    if not isinstance(s["company_aliases"], dict) or any(not isinstance(k, str) or not isinstance(v, str) for k,v in s["company_aliases"].items()):
        raise ValueError("Invalid aliases")
    if s["browser_channel"] not in ("chrome", "chromium", "system-chromium"):
        raise ValueError("Unsupported browser channel")
    timezone = s["timezone"]
    if not isinstance(timezone, str) or not timezone:
        raise ValueError("Choose a valid IANA time zone")
    try:
        ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Choose a valid IANA time zone") from None
    return s


@lru_cache(maxsize=4)
def _validated_settings(saved_json, extension_json):
    saved = json.loads(saved_json)
    if extension_json is not None:
        saved.update(json.loads(extension_json))
    if saved.get('headless'):
        # Profiles predating manual waits may only have the background setting.
        saved.setdefault('human_verification_wait_seconds',0)
    return validate_settings(saved)


def read_settings(db):
    """Read the complete configuration without initialization or expiry writes."""
    try:
        row = db.execute('''SELECT config.value, settings_extension.value FROM config
            LEFT JOIN settings_extension ON settings_extension.id=config.id WHERE config.id=1''').fetchone()
    except sqlite3.OperationalError as error:
        if str(error) != 'no such table: settings_extension':
            raise
        row = db.execute('SELECT value, NULL FROM config WHERE id=1').fetchone()
    if not row:
        raise ValueError('settings_unavailable')
    # Read both current rows together. Reuse validation only for identical bytes
    # and give each caller independent copies of lists and dictionaries.
    return copy.deepcopy(_validated_settings(row[0], row[1]))


# No citizenship, authorization, GPA, experience or preference defaults.
FACTS = {
    "full_name": "Full legal name", "first_name": "First name", "last_name": "Last name",
    "preferred_name": "Preferred name", "name_pronunciation": "How to pronounce your name, in your own spelling",
    "email": "Personal email", "alternate_email": "Alternate email (different from personal email)", "phone": "Phone",
    "phone_type": "Phone type (Mobile or Landline)",
    "location": "Current city / state", "street": "Street address", "city": "City",
    "state": "State", "postal_code": "Postal code", "country": "Country of residence",
    "linkedin": "LinkedIn URL", "github": "GitHub URL", "website": "Website",
    "high_school": "High school attended", "high_school_graduation_year": "High school graduation year (YYYY)", "school": "University", "degree": "Degree in progress", "major": "Major",
    "high_school_graduation": "High school graduation (YYYY-MM)",
    "sat_score": "SAT total score (single sitting)", "sat_superscore": "SAT superscore",
    "graduation": "Expected graduation (YYYY-MM)", "college_start": "College start (YYYY-MM)",
    "highest_completed_degree": "Highest completed degree", "gpa": "GPA",
    "work_authorized_us": "Currently authorized to work in the US (Yes / No)",
    "needs_sponsorship": "Need sponsorship now or in future (Yes / No)",
    "citizenship": "Country of citizenship", "us_person": "US person for export controls (Yes / No)",
    "unrestricted_authorization": "Unrestricted work authorization (Yes / No)",
    "earliest_start": "Earliest start (YYYY-MM)", "latest_start": "Latest start (YYYY-MM)",
    "internship_start": "Available internship start (YYYY-MM-DD)",
    "internship_end": "Available internship end (YYYY-MM-DD)",
    "active_top_secret": "Currently hold active US Top Secret clearance (Yes / No)",
    "clearance_eligible": "Eligible to obtain and maintain a US government security clearance (Yes / No)",
    "professional_years": "Years of qualifying professional experience",
    "skills": "Verified skills (comma separated)", "race": "Race / ethnicity answer",
    "gender": "Gender answer", "pronouns": "Pronouns answer", "veteran": "Veteran status answer", "disability": "Disability answer",
    "salary": "Desired compensation answer", "notice_period": "Notice period",
    "relocate": "Willing to relocate (Yes / No)", "onsite": "Willing to work onsite (Yes / No)",
    "recording": "Consent to interview recording (Yes / No)", "background_check": "Consent to background check (Yes / No)",
    "sms": "Consent to SMS (Yes / No)", "native_name": "Legal name in native script",
    "worked_outside_resume": "Worked for employers not on resume (Yes / No)",
    "contacts_outside_resume": "Know people at employers not on resume (Yes / No)",
    "standard_application_acknowledgment": "Accept standard recruiting privacy and application accuracy acknowledgments (Yes / No)",
    "accept_employer_application_terms": "Automatically accept employer application terms on my behalf (Yes / No)",
    "customer_or_business_development_experience": "Have worked directly with customers or in business development (Yes / No)",
    "employment_restrictions": "Subject to a non-compete, confidentiality or other agreement that restricts accepting or performing employment (Yes / No)",
    "outstanding_offers": "Have outstanding job offers or offer/recruiting deadlines (Yes / No)",
    "women_program_interest": "Interested in women-only programs such as women's winternships (Yes / No)",
    "ip_assignment_obligations": "Bound by confidentiality, non-compete, patent or IP-assignment obligations to a current or former employer (Yes / No)",
    "current_employer_without_customer_relationships": "Name of current employer with no customer relationships to prospective employers",
    "employer_relationship_disclosures": "Customer or partner disclosures (current employer | hiring company | Yes or No)",
    "advertised_work_schedule": "Accept advertised onsite schedules for compatible jobs (Yes / No)",
    "advertised_internship_dates": "Use verified internship dates when a form repeats an expired cohort (Yes / No)",
    "summer_2027_relocate": "Willing to relocate for summer 2027 (Yes / No)",
    "summer_2027_available": "Available for a Summer 2027 internship starting May/June (Yes / No)",
    "outside_business_activity": "Currently provide services to another business or organization (Yes / No)",
    "business_activity_details": "Approved current business/contract activity and potential overlap disclosure",
    "recruitment_data_consent": "Consent to storing/processing data for employment application consideration (Yes / No)",
    "temporary_work_authorization": "Currently hold temporary US work authorization, such as F-1/OPT/CPT/H-1B (Yes / No)",
    "programming_proficiency": "Self-assessed programming proficiency (Beginner / Intermediate / Advanced / Expert)",
    "hispanic_latino": "Hispanic / Latino response (separate from race)",
    "conflict_disclosures": "Have a conflict-of-interest disclosure for employers you apply to: relationships with their staff or vendors, outside business activity, investments over 5% or in their competitors/partners, or retained IP (Yes / No)",
    "government_official": "Within 5 years, a government official or holder of a prominent public function (PEP), referred by one, or closely related to one (Yes / No)",
    "finra_registered": "Currently registered with FINRA (Yes / No)",
    "securities_licenses": "Actively maintain securities licenses (Yes / No)",
    "demographic_data_consent": "Consent to employers storing/processing your voluntary demographic survey responses (Yes / No)",
    "over_18": "Currently 18 or older (Yes / No)",
    "fulltime_start": "Earliest permanent full-time start (YYYY-MM-DD)",
    "nights_weekends": "Willing and able to work nights and weekends (Yes / No)",
    "robots_experience": "Direct experience working with robots (Yes / No)",
    "humanoids_experience": "Direct experience working with humanoid robots (Yes / No)",
    "decline_unanswered_demographics": "Use an offered decline choice for required demographic questions with no supplied answer (Yes / No)",
    "debarred": "Ever debarred by the FDA or excluded by the OIG (Yes / No)",
    "family_health_care_professionals": "Immediate family members are practicing health care professionals (Yes / No)",
    "referred": "Referred to applications by an employee, leader, client, vendor or official (Yes / No)",
    "math_competitions": "Participated in math or programming olympiads such as IMO, USAMO, Putnam, USACO, IOI or ICPC (Yes / No)",
    "act_taken": "Took the ACT (Yes / No)",
    "strongest_programming_language": "Strongest programming language",
    "max_weekly_hours": "Most hours per week you will commit to (for example 60)",
    "relocation_assistance": "Need relocation assistance from the employer (Yes / No)",
    "parttime_salary": "Desired hourly pay for part-time roles during the school year (for example $20/hr)",
}
REQUIRED = {"full_name", "first_name", "last_name", "email", "phone", "location", "graduation",
            "work_authorized_us", "needs_sponsorship", "us_person", "professional_years", "skills"}
BOOLEANS = {"work_authorized_us", "needs_sponsorship", "us_person", "unrestricted_authorization",
            "relocate", "onsite", "recording", "background_check", "sms", "worked_outside_resume", "contacts_outside_resume", "summer_2027_relocate", "summer_2027_available", "outside_business_activity", "recruitment_data_consent", "temporary_work_authorization", "conflict_disclosures", "government_official", "demographic_data_consent"}
BOOLEANS |= {'over_18','nights_weekends','robots_experience','humanoids_experience','decline_unanswered_demographics'}
BOOLEANS |= {'finra_registered','securities_licenses'}
BOOLEANS |= {'active_top_secret'}
BOOLEANS |= {'standard_application_acknowledgment','advertised_work_schedule','advertised_internship_dates'}
BOOLEANS |= {'clearance_eligible'}
BOOLEANS |= {'accept_employer_application_terms','customer_or_business_development_experience','employment_restrictions'}
BOOLEANS |= {'outstanding_offers','women_program_interest','ip_assignment_obligations'}
BOOLEANS |= {'debarred','family_health_care_professionals','referred','math_competitions','act_taken','relocation_assistance'}


def validate_fact(key: str, value: str) -> str:
    import re
    if key not in FACTS or not isinstance(value, str) or not value.strip() or len(value) > 4000:
        raise ValueError("A known fact and nonempty value are required")
    value = value.strip()
    if re.search(r"\[(?:your|value|answer)|example\.com|Firstname|Your University|123 Example", value, re.I):
        raise ValueError("Replace placeholder values")
    if key in BOOLEANS and value not in ("Yes", "No"):
        raise ValueError("Answer exactly Yes or No")
    if key=='employer_relationship_disclosures':
        pairs=set()
        for line in value.splitlines():
            columns=[part.strip() for part in line.split('|')]
            if len(columns)!=3 or not all(columns) or columns[2] not in {'Yes','No'}:
                raise ValueError('Use one current employer | hiring company | Yes or No entry per line')
            pair=tuple(part.casefold() for part in columns[:2])
            if pair in pairs:raise ValueError('Enter one disclosure per employer pair')
            pairs.add(pair)
    if key=='phone_type' and value not in ('Mobile','Landline'):
        raise ValueError('Answer exactly Mobile or Landline')
    if key=='high_school_graduation_year' and not re.fullmatch(r'(?:19|20)\d{2}',value):
        raise ValueError('Use a four-digit high school graduation year')
    if key in {"graduation", "college_start", "earliest_start", "latest_start", "high_school_graduation"} and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise ValueError("Use YYYY-MM")
    if key in {'fulltime_start','internship_start','internship_end'}:
        from datetime import date
        try:
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):raise ValueError
            date.fromisoformat(value)
        except ValueError:raise ValueError('Use a valid YYYY-MM-DD date') from None
    if key in {'sat_score','sat_superscore'} and (not re.fullmatch(r'\d{3,4}',value) or not 400<=int(value)<=1600 or int(value)%10):
        raise ValueError('Use a SAT total from 400 to 1600, in increments of 10')
    if key in {"email", "alternate_email"} and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        raise ValueError("Invalid email")
    if key == 'max_weekly_hours' and (not re.fullmatch(r'\d{2}', value) or not 10 <= int(value) <= 80):
        raise ValueError('Use a whole number of hours from 10 to 80')
    if key == 'parttime_salary' and not re.fullmatch(r'\$\d{1,3}(?:\.\d{1,2})?/hr', value):
        raise ValueError('Use an hourly amount such as $20/hr')
    if key == 'strongest_programming_language' and not re.fullmatch(r'[A-Za-z][A-Za-z0-9+#. -]{0,30}', value):
        raise ValueError('Name one programming language')
    if key == "professional_years" and (not re.fullmatch(r"\d+(?:\.\d+)?", value) or float(value) > 80):
        raise ValueError("Invalid experience")
    if key == "gpa" and not re.fullmatch(r"\d(?:\.\d+)?(?:\s*/\s*\d(?:\.\d+)?)?", value):
        raise ValueError("Use the exact GPA, optionally including its scale")
    return value
