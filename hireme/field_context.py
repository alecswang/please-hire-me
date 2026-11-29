"""Context-scoped semantic bindings and canonical answer presentation."""
from __future__ import annotations
import calendar
import json
import re
from decimal import Decimal,InvalidOperation
from .util import Blocked, digest, now
from .answer_context import GENERIC_WORK_COUNTRY, selected_employment_country

MAPPING_VERSION = 27
ADAPTER_VERSION = 59
CAPTCHA_DETECTION_VERSION = 4
OFFICE_COMMUTE = re.compile(r'\bcommut(?:able|ing) distance (?:to|of|from)\b', re.I)
FLEXIBLE_START_CHOICES = re.compile(
    r'^what would be your preferred start date\?\s*please select one of the two options below\s*'
    r'\(or both, if you[’\']re available for either\)\.?[ *✱]*$',re.I)
SENSITIVE_IDENTITY = re.compile(r'(?:transgender|LGBTQ(?:IA)?\+?) identity[? *✱]*', re.I)
DESIRED_TOTAL_COMPENSATION = re.compile(
    r'(?:what is your )?(?:desired|expected) total compensation(?: range)?[? *✱:]*', re.I)
APPLICANT_VIDEO_LINK = re.compile(
    r'\b(?:YouTube|Vimeo|Loom)\s+(?:link|URL)\b|'
    r'\b(?:link|URL)\s+(?:to|for)\s+your\s+(?:application|introduction|project|work.sample)\s+video\b',
    re.I,
)
EMPLOYEE_REFERRAL_FOLLOWUP = re.compile(
    r'^\s*if ["“]employee referral["”]\s+was selected for\s+'
    r'["“](?P<source>how did you hear about (?:this job|this role|us)\?)["”]\s+'
    r'please type the full name of the referring employee\.\s+if not,? please type in ["“]n/a["”]\.?[ *✱]*$',
    re.I,
)

def requires_application_approval(field):
    if field.get('application_agreement_job'):
        return True
    label = field['label']
    # The dedicated Ashby transport checks the exact SMS wording, official
    # policy links, and wire value before any write. It uses the confirmed SMS
    # preference and never asks a model to grant consent.
    if (field.get('ashby_texting_consent')=='sms' and field.get('type')=='radio'
            and label=='Consent to receiving text messages'
            and field.get('ref',{}).get('name') in {'communicationConsent','smsConsent'}):
        return False
    options = (value for value in (field.get('options') or []) if isinstance(value,str))
    links = (link.get('text','') for link in (field.get('help_links') or []) if isinstance(link,dict))
    declaration = ' '.join((label, field.get('help_text') or '', *options, *links))
    return bool(
        re.search(r'\b(?:acknowledge|confirm|agree)\b.{0,65}\bfollowing (?:statements|terms)\b', label, re.I)
        or re.search(r'\b(?:binding arbitration|privacy[ -](?:policy|notice|statement)|(?:application|applicant) (?:terms|agreement)|terms (?:and conditions|& conditions|of (?:use|service))|conditions of employment|'
                     r'information.{0,100}\b(?:true and correct|true and accurate|complete and accurate))\b', declaration, re.I)
        and re.search(r'\b(?:consent|accept|acknowledg\w*|certif\w*|agree|confirm|attest)\b', declaration, re.I)
    )


def availability_conflict(field, job):
    question = ' '.join((field['label'], field.get('help_text') or ''))
    if not re.search(r'\b(?:availab\w*|able to|relocat\w*|must be (?:in|onsite)|work (?:in|during)|start|commit)\b', question, re.I):
        return False
    season = r'\b(?:summer|spring|fall|autumn|winter)\s+(20\d{2})\b'
    question_years = set(re.findall(season, question, re.I))
    if not question_years:
        return False
    posting_years = set(re.findall(season, job.get('title', ''), re.I))
    if not posting_years:
        from .policy import _summer_2027
        if _summer_2027(job):
            posting_years = {'2027'}
    return bool(posting_years and question_years.isdisjoint(posting_years))


def protected_from_model(field):
    label=field['label']
    if (OFFICE_COMMUTE.search(label) or SENSITIVE_IDENTITY.fullmatch(label.strip())
            or DESIRED_TOTAL_COMPENSATION.fullmatch(label.strip())
            or FLEXIBLE_START_CHOICES.fullmatch(label.strip()) or APPLICANT_VIDEO_LINK.search(label)):
        return True
    from .compensation import disclosed_hourly_rate
    if disclosed_hourly_rate(label) is not None:return True
    return bool(EMPLOYEE_REFERRAL_FOLLOWUP.match(label)) or requires_application_approval(field) or bool(re.search(
        r'\b(?:consent|certif\w*|attest\w*|acknowledg\w*|arbitrat\w*|visa|citizenship|'
        r'sponsor\w*|work authoriz\w*|authoriz\w* to work|hispanic|latino|ethnic\w*|race|gender|pronouns?|veteran|'
        r'disabil\w*|criminal|security clearance|debar\w*|excluded by (?:the )?OIG|'
        r'immediate family|family members?|relatives?|friends?|conflicts? of interest|dates indicated above|'
        r'government procurement|state[- ]owned enterprise|auditor independence|former employee\s*/\s*contractor|'
        r'restrictive covenants?|non[- ]?compete|non[- ]?solicitation|employed by.{0,70}(?:customer|partner)|'
        r'availability for a winter/spring internship)\b', label, re.I)) or bool(
        re.search(r'\b(?:work(?:ed|ing)?|experience)\b.{0,60}\bdirectly with (?:customers|clients)\b|'
                  r'\bexperience\b.{0,60}\bbusiness development\b',label,re.I)) or bool(
        re.search(r'^\s*do you (?:genuinely )?enjoy\b|\bis this the type of work you actively want to do\?'
                  r'|^\s*are you applying (?:for|to) more than one internship\b'
                  r'|\bhow soon (?:would|could) you (?:be able to )?start\b'
                  r'|\bhow many (?:hours|hrs) (?:per|a) week (?:can|could|would|will) you (?:be available to )?work\b',
                  label,re.I)) or bool(
        re.fullmatch(r'How did you hear about us\?[ *✱]*',label.strip(),re.I)) or bool(
        re.search(r'\b(?:\d+|one|two|three|four|five)\s+(?:days?|hours?)\b',label,re.I)
        and re.search(r'\b(?:on.?site|in.?office|in.?person|per week|each week)\b',label,re.I)) or bool(
        re.search(r'\b(?:have you|did you|were you)\b.{0,80}\b(?:work(?:ed)?|employed)\b',label,re.I)
        and re.search(r'\b(?:in the past|previously|ever|contract(?:or|ing))\b',label,re.I))


# Protected questions the page planner still never answers: no confirmed fact
# can ground them, or answering would attest that a person (not this agent)
# completed the application.
NEVER_MODEL = re.compile(
    r'\b(?:criminal|convict\w*|felon\w*|debar\w*|excluded by (?:the )?OIG|government officials?|bribery|'
    r'personally (?:completed|prepared|written|filled)|not (?:been )?(?:filled out|completed|written)[^.]{0,80}\b(?:AI|automat\w*|bots?|tools?|others?|third part\w*)|'
    r'(?:AI|automat\w*|bots?)[^.]{0,40}\b(?:did not|didn.t|was not|were not) used)\b', re.I)
# Standing applicant approvals that can ground an acceptance control.
AGREEMENT_FACTS = frozenset({'accept_employer_application_terms', 'standard_application_acknowledgment',
                             'recording', 'recruitment_data_consent'})
GROUNDING_PREFIXES = ('fact:', 'history:')


def model_derivable(field):
    """Protected questions the page planner may answer from confirmed sources.

    The applicant authorized derivations from confirmed facts and history and
    standing acceptance of routine application terms. Such an answer must cite
    only `fact:`/`history:` sources (never resume or sample prose), and an
    acceptance control must cite a standing approval fact; page_answers enforces
    both before anything is cached.
    """
    if not protected_from_model(field):return False
    text=' '.join((field['label'],field.get('help_text') or ''))
    if APPLICANT_VIDEO_LINK.search(field['label']) or NEVER_MODEL.search(text):return False
    # Pay answers come only from the confirmed salary fact, deterministically.
    from .compensation import disclosed_hourly_rate
    return not (DESIRED_TOTAL_COMPENSATION.fullmatch(field['label'].strip())
                or disclosed_hourly_rate(field['label']) is not None)


def grounded_parts(field, parts):
    """True when cited parts satisfy the protected-question grounding rule."""
    if not parts or any(not (part.get('fact_key') or part.get('history_source_id')) for part in parts):
        return False
    if requires_application_approval(field):
        return bool({part.get('fact_key') for part in parts} & AGREEMENT_FACTS)
    return True


def field_context(host, field, context=None):
    context = context or {}
    options = field.get('options', [])
    values = field.get('option_values', options)
    if field.get('type')=='checkbox' and options==['Yes','No'] and isinstance(values,list) and len(values)==1:
        # One native checkbox transmits its value only when checked. Its No
        # answer is absence, not a second HTML control or guessed wire value.
        values=[values[0],'']
    if len(values) != len(options):
        raise Blocked('invalid_option_metadata', field['label'])
    constraints={key:field.get(key) for key in ('required','min','max','step','pattern','multiple')}
    if field.get('date_format'):constraints['date_format']=field['date_format']
    if field.get('type')=='number':constraints['step_base']=field.get('step_base')
    employment_country=selected_employment_country(context)
    native_name=field.get('ref',{}).get('name','')
    lever_card=ats(host)=='Lever' and re.fullmatch(
        r'cards\[[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\]\[field[0-9]+\]',native_name,re.I)
    agreement = (field.get('application_agreement_job') or context.get('id')) if requires_application_approval(field) else None
    return {'version': MAPPING_VERSION, 'ats': ats(host), 'scope': host,
            'employer': context.get('company', ''),
            **({'application_agreement_job':agreement} if agreement else {}),
            **({'workday_source_job':context.get('id'), 'workday_source_group':field['workday_source_group']}
               if 'workday_source_group' in field else {}),
            'role': context.get('title',''), 'job_location': context.get('location',''), 'section': field.get('section', ''),
            **({'lever_card_field':native_name} if lever_card else {}),
            **({'section_entry':field['section_entry']} if 'section_entry' in field else {}),
            **({'communication_channel':field['ashby_texting_consent']} if field.get('ashby_texting_consent') else {}),
            **({'employment_country':employment_country} if GENERIC_WORK_COUNTRY.search(field['label']) and employment_country else {}),
            **({'employment_countries':sorted(context['employment_countries'])} if GENERIC_WORK_COUNTRY.search(field['label']) and context.get('employment_countries') else {}),
            **({'date_component':field['history_date_part']} if field.get('history_date_part') else {}),
            'label': ' '.join(field['label'].casefold().split()).rstrip(' *?:'),
            **({'help_text':field['help_text']} if field.get('help_text') else {}),
            **({'help_links':field['help_links']} if field.get('help_links') else {}),
            'widget': field.get('type', ''), 'maxlength': field.get('maxlength', -1),
            'constraints': constraints,
            'options': sorted(zip(options, values))}

def approval_context(metadata):
    """Approval identity excludes display limits; resolve enforces current limits."""
    return {k:v for k,v in metadata.items() if k not in {'version','maxlength'}}

def ats(host):
    host = host.split('|', 1)[0]
    if 'greenhouse' in host: return 'Greenhouse'
    if 'ashby' in host: return 'Ashby'
    if 'lever' in host: return 'Lever'
    if 'myworkdayjobs' in host or 'myworkdaysite' in host: return 'Workday'
    if host.casefold().endswith('.icims.com'): return 'iCIMS'
    return 'Other'

def source_revision(store, key=None, template_id=None):
    source = store.facts().get(key) if key else next((t for t in store.templates() if t['id'] == template_id), None)
    return source['revision'] if source else None

def binding(store, host, field, context):
    fingerprint = digest(field_context(host, field, context))
    row = store.db.execute('SELECT * FROM field_bindings_v2 WHERE id=?', (fingerprint,)).fetchone()
    if row and row['source_revision'] == source_revision(store, row['fact_key'], row['template_id']):
        return dict(row)
    return None

def save_binding(store, host, field, context, key=None, template_id=None):
    revision = source_revision(store, key, template_id)
    if revision is None or bool(key) == bool(template_id): raise Blocked('invalid_binding_source')
    data = field_context(host, field, context)
    store.db.execute('INSERT OR REPLACE INTO field_bindings_v2 VALUES(?,?,?,?,?,?,?)',
        (digest(data), json.dumps(data), key, template_id, revision, MAPPING_VERSION, now()))

def present(key, value, field):
    """Format confirmed facts without deriving citizenship or legal status."""
    label = field['label'].casefold()
    part=field.get('history_date_part')
    if (part in {'month_number','year','day_number'} and key in {
            'college_start','graduation','earliest_start','latest_start','high_school_graduation',
            'fulltime_start','internship_start','internship_end'}
            and re.fullmatch(r'\d{4}-\d{2}(?:-\d{2})?',value)):
        from datetime import date
        if part=='day_number' and len(value)==7:
            raise Blocked('missing_fact','Confirm an exact day; the approved month does not establish it')
        try:parsed=date.fromisoformat(value if len(value)==10 else value+'-01')
        except ValueError:raise Blocked('invalid_date_answer',field['label']) from None
        number={'month_number':parsed.month,'year':parsed.year,'day_number':parsed.day}[part]
        if part=='month_number' and field.get('options'):return calendar.month_name[number]
        return str(number) if field.get('type')=='number' or field.get('options') or part=='year' else f'{number:02d}'
    if field.get('date_format'):
        from datetime import datetime
        parsed=None
        for pattern in ('%Y-%m-%d','%m/%d/%Y','%B %d, %Y','%b %d, %Y'):
            try:parsed=datetime.strptime(value,pattern).date();break
            except ValueError:pass
        if parsed is None:raise Blocked('missing_fact','Confirm an exact date ('+field['date_format']+'); a month alone does not establish the day')
        return parsed.isoformat() if field['date_format']=='YYYY-MM-DD' else parsed.strftime('%m/%d/%Y')
    if key in {'fulltime_start','internship_start','internship_end'} and re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
        if re.search(r'\bwhat year\b',label):return value[:4]
        if field.get('type') in {'text','textarea'} and not field.get('options'):
            from datetime import date
            day=date.fromisoformat(value)
            return f'{calendar.month_name[day.month]} {day.day}, {day.year}'
    if key in {'college_start', 'graduation', 'earliest_start', 'latest_start', 'high_school_graduation'} and re.fullmatch(r'\d{4}-\d{2}', value):
        year, month = value.split('-')
        if not 1 <= int(month) <= 12: raise Blocked('invalid_date_answer', field['label'])
        both = re.search(r'\bmonth\b', label) and re.search(r'\byear\b', label)
        # Free text reads as a person would write it, unless the label asks for a format.
        text = field.get('type') in ('text', 'textarea') and not field.get('options')
        if text and (re.search(r'\bmm\s*/\s*yyyy\b', label) or both and re.search(r'month\s*/\s*year', label)): return f'{month}/{year}'
        if text and re.search(r'\byyyy-mm\b', label): return value
        if text and both: return f'{calendar.month_name[int(month)]} {year}'
        if key in {'college_start', 'graduation'}:
            # "Month/year" choices such as "May 2028" are matched from the full date.
            if field.get('options') and both: return value
            if re.search(r'\byear\b', label): return year
            if re.search(r'\bmonth\b', label): return str(int(month)) if field.get('type')=='number' else calendar.month_name[int(month)]
        if text and re.search(r'\b(?:semester|term|season)\b', label):
            return ('Spring' if int(month) <= 5 else 'Summer' if int(month) <= 8 else 'Fall') + ' ' + year
        if text: return f'{calendar.month_name[int(month)]} {year}'
    if key == 'gpa' and field.get('type') == 'number': return value.split('/', 1)[0].strip()
    if key == 'github' and re.search(r'\b(?:user ?name|handle)\b', label):
        handle = re.fullmatch(r'(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/?', value.strip())
        if not handle: raise Blocked('missing_fact', field['label'])
        return handle[1]
    if key == 'phone' and re.search(r'(?:country|dial|calling).*(?:code)|country.*phone', label):
        # +1 is a calling code shared by multiple countries, never a country answer.
        if re.fullmatch(r'\+?1\d{10}', re.sub(r'[ ()-]', '', value)): return '+1'
        raise Blocked('phone_country_review', field['label'])
    if key == 'phone' and field.get('type') == 'number':
        # A numeric phone control accepts digits only, never punctuation.
        digits = re.sub(r'\D', '', value)
        if 10 <= len(digits) <= 15: return digits
        raise Blocked('phone_country_review', field['label'])
    if key == 'phone' and (field.get('phone_component') == 'national' or field.get('maxlength') == 10):
        digits = re.sub(r'\D', '', value)
        if len(digits) == 10:return digits
        if len(digits) == 11 and digits.startswith('1'): return digits[1:]
        raise Blocked('phone_country_review', field['label'])
    return value


def validate_numeric(value,field):
    if field.get('type')!='number' and field.get('workday_numeric') is not True:return
    if not re.fullmatch(r'-?\d+(?:\.\d+)?',value):raise Blocked('numeric_answer_needed',field['label'])
    try:
        number=Decimal(value)
        lower=Decimal(field['min']) if field.get('min') else None
        upper=Decimal(field['max']) if field.get('max') else None
        if any(v is not None and not v.is_finite() for v in (lower,upper)):raise InvalidOperation
        if lower is not None and number<lower or upper is not None and number>upper:raise Blocked('numeric_answer_out_of_range',field['label'])
        if field.get('step') and str(field['step']).casefold()!='any':
            step=Decimal(field['step'])
            if not step.is_finite() or step<=0:raise InvalidOperation
            base=lower if lower is not None else Decimal(field.get('step_base') or '0')
            if not base.is_finite():raise InvalidOperation
            if (number-base)%step:raise Blocked('numeric_answer_out_of_range',field['label'])
    except (InvalidOperation,ValueError,TypeError):raise Blocked('mapping_review',field['label']) from None
