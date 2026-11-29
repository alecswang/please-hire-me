"""Answers derived from confirmed history and facts, never from a guess.

Each answer cites the confirmed premises it depends on. A premise that is
missing, unconfirmed or contradicted abstains so the question is queued.
"""
from __future__ import annotations

from datetime import date
import re

from .util import digest

MILITARY = (r'\b(?:army|navy|naval|air force|marines?|marine corps|coast guard|national guard|reserves?|military|'
            r'armed forces|space force|usmc|usaf|usn|rotc|veteran)\b')
INTERNSHIP_TITLE = r'\b(?:intern|internship|co-?op)\b'
RELATED_TITLE = r'\b(?:engineer\w*|software|developer|programmer|machine learning|ml|ai|data|research\w*|computer|computing)\b'


def _label(field):
    return ' '.join(field['label'].split()).strip(' *✱')


def _one(options, pattern):
    matches = [option for option in options if re.fullmatch(pattern, option.strip().rstrip('.'), re.I)]
    return matches[0] if len(matches) == 1 else None


def _history_digest(entries):
    return digest(sorted((entry['id'], entry['revision'], entry['confirmed']) for entry in entries))


def _complete_employment(store):
    """All employment is on the résumé and in history, or None."""
    facts = store.facts()
    worked = facts.get('worked_outside_resume')
    if not worked or worked['value'] != 'No':
        return None
    return worked, store.history_entries('employment', confirmed_only=False)


def military_service(store, field):
    """Not a veteran and no military employment anywhere in the record."""
    label = _label(field)
    transitioning = re.fullmatch(r'Are you (?:currently )?(?:a )?transitioning (?:service ?member|military member)\??', label, re.I)
    status = re.fullmatch(r'(?:What is your )?military (?:service )?status\??', label, re.I)
    if not (transitioning or status):
        return None
    veteran = store.facts().get('veteran')
    complete = _complete_employment(store)
    if (not veteran or not complete
            or not re.fullmatch(r'I am not a (?:protected |military )?veteran|I have never served in the military', veteran['value'].strip(' .'), re.I)):
        return None
    worked, entries = complete
    from .answers import _resume_evidence
    _, resume_text = _resume_evidence(store)
    record = ' '.join([resume_text, *(' '.join(str(v) for v in entry['values'].values()) for entry in entries)])
    if re.search(MILITARY, record, re.I):
        return None
    options = field.get('options', [])
    value = (_one(options, r'no') if transitioning else
             _one(options, r'I have never served in the military|(?:I have )?never served|no military service'))
    if not value:
        return None
    return {'value': value, 'provenance': {'derived_from': {
        'veteran': veteran['revision'], 'worked_outside_resume': worked['revision'],
        'employment_history': _history_digest(entries), 'resume': digest(resume_text)}}}


def internship_count(store, field):
    """How many internships: the confirmed internship titles in history."""
    label = _label(field)
    question = re.fullmatch(
        r'How many (?:prior |previous )?internship(?:s|\(s\))?(?:\s*(?:and/or|or|and)\s*co-?op(?:s|\(s\))?)?'
        r' have you (?:had|completed)(?P<field> in [^?]{1,160})?\??', label, re.I)
    if not question:
        return None
    complete = _complete_employment(store)
    if not complete:
        return None
    worked, entries = complete
    internships = [entry for entry in entries if re.search(INTERNSHIP_TITLE, entry['values'].get('title', ''), re.I)]
    # An unconfirmed or ongoing internship makes the count uncertain.
    if any(not entry['confirmed'] or entry['values'].get('current') is not False or not entry['values'].get('end')
           for entry in internships):
        return None
    if any(entry['values']['end'] >= date.today().isoformat()[:len(entry['values']['end'])] for entry in internships):
        return None
    if question['field'] and not all(re.search(RELATED_TITLE, entry['values'].get('title', ''), re.I) for entry in internships):
        return None
    count = len(internships)
    options = field.get('options', [])
    if options:
        exact = [o for o in options if o.strip() == str(count) or count == 0 and re.fullmatch(r'none|0|zero', o.strip(), re.I)]
        plus = [o for o in options if re.fullmatch(r'(\d+)\s*\+', o.strip()) and count >= int(re.match(r'\d+', o.strip())[0])]
        value = exact[0] if len(exact) == 1 else plus[0] if not exact and len(plus) == 1 else None
    else:
        value = str(count) if field.get('type') in {'text', 'number'} else None
    if not value:
        return None
    return {'value': value, 'provenance': {'derived_from': {
        'worked_outside_resume': worked['revision'], 'employment_history': _history_digest(entries)}}}


def fixed_length_availability(store, field, job):
    """A full-time internship of N weeks fits the confirmed Summer 2027 window."""
    label = _label(field)
    question = re.fullmatch(
        r'Are you available for an? (\d{1,2})[- ]week,? full[- ]time(?: \(40 hours (?:per|a) week\))? internship'
        r'(?: during (?:your|the) select(?:ed)? term(?:\(s\)|s)?| during (?:the )?summer(?: of)? 2027)?\??', label, re.I)
    if not question or not job.get('id'):
        return None
    from .policy import _summer_2027, employment_kind
    if employment_kind(job) != 'internship' or not _summer_2027(job):
        return None
    facts = store.facts()
    keys = ('summer_2027_available', 'advertised_work_schedule')
    if not all(facts.get(key, {}).get('value') == 'Yes' for key in keys):
        return None
    try:
        first = date.fromisoformat(facts['internship_start']['value'])
        last = date.fromisoformat(facts['internship_end']['value'])
    except (KeyError, ValueError):
        return None
    if (last - first).days < int(question[1]) * 7:
        return None
    value = _one(field.get('options', []), r'yes')
    if not value:
        return None
    revisions = {key: facts[key]['revision'] for key in (*keys, 'internship_start', 'internship_end')}
    return {'value': value, 'provenance': {'derived_from': revisions,
                                           'posting': digest([job.get('url'), job.get('title'), job.get('description')])}}


def resume_format_acknowledgment(store, field):
    """The résumé requirement is met: every uploaded résumé is a PDF."""
    label = _label(field)
    if not re.fullmatch(r'I (?:acknowledge|understand) that my (?:resume|résumé|cv)(?: must| needs to| should) be '
                        r'(?:submitted|uploaded|provided) (?:in|as an?) PDF(?: format| file)?(?: (?:in order )?to be considered)?\.?',
                        label, re.I):
        return None
    acknowledgment = store.facts().get('standard_application_acknowledgment')
    if not acknowledgment or acknowledgment['value'] != 'Yes':
        return None
    resumes = [tuple(row) for row in store.db.execute(
        "SELECT kind,hash,filename FROM documents WHERE kind IN ('resume','research_resume') ORDER BY kind")]
    if not resumes or not all(row[2].casefold().endswith('.pdf') for row in resumes):
        return None
    value = _one(field.get('options', []), r'yes|I (?:acknowledge|understand)')
    if not value:
        return None
    return {'value': value, 'provenance': {'derived_from': {
        'standard_application_acknowledgment': acknowledgment['revision'], 'resumes': digest(resumes)}}}


def derived_answer(store, field, job):
    return (military_service(store, field) or internship_count(store, field)
            or fixed_length_availability(store, field, job) or resume_format_acknowledgment(store, field))
