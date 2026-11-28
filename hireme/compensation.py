"""Normalize employer-posted base pay without inferring an hourly equivalent."""

import math
import re


PAY_POLICY_VERSION = 7


def ashby_base_pay(value):
    entries = value.get('summaryComponents') if isinstance(value, dict) else None
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        return None
    salary = [entry for entry in entries if entry.get('compensationType') == 'Salary']
    if not salary:
        return None
    currency = salary[0].get('currencyCode')
    interval = salary[0].get('interval')
    period = {'1 HOUR': 'hour', '1 YEAR': 'year'}.get(interval)
    if currency != 'USD' or period is None:
        return None
    bounds = []
    for entry in salary:
        low, high = entry.get('minValue'), entry.get('maxValue')
        if entry.get('currencyCode') != currency or entry.get('interval') != interval:
            return None
        if not all(type(number) in (int, float) and 0 < number <= 10_000_000
                   and math.isfinite(number) for number in (low, high)) or low > high:
            return None
        bounds.append((low, high))
    return {'min': min(low for low, _ in bounds), 'max': max(high for _, high in bounds),
            'currency': currency, 'period': period}


_AMOUNT = r'\d{1,4}(?:\.\d{1,2})?'
_RANGE = rf'\$(?P<low>{_AMOUNT})(?:\s*(?:[-–—]|to)\s*\$?(?P<high>{_AMOUNT}))?(?![\d,]|\.\d)'
_HOURLY = re.compile(_RANGE + r'(?:\s+USD)?\s*(?:/\s*(?:h|hr|hour)|per\s+hour|an?\s+hour|hourly)(?!\w)', re.I)
_RATE = re.compile(
    r'^(?:a |the )?(?:reasonable )?(?:base )?hourly (?:pay|rate|wage)(?: estimate)?'
    r'(?: for [^.:\n$]{1,70})?'
    r'\s*(?:is|will be|:)\s*\$', re.I)
_PAY_RANGE = re.compile(r'(?im)^\s*hourly (?:(?:base )?pay range|rate in USD)[ \t]*:?\s*'
                        + _RANGE + r'(?:[ \t]+USD)?[ \t]*$')
_GREENHOUSE_HOURLY_NOTE = re.compile(
    r'(?im)^[ \t]*The displayed range represents the expected hourly rate for this position\.[ \t]*$')
_GREENHOUSE_POSITION_RANGE = re.compile(
    r'(?im)^[ \t]*Position Pay Range[ \t]*\n\s*' + _RANGE + r'[ \t]+USD[ \t]*$')
_GREENHOUSE_HOURLY_QUESTION = re.compile(
    rf'This is a paid (?:internship|position|role) with an hourly rate of \$(?P<amount>{_AMOUNT})'
    r'(?: USD)?\. Would you be comfortable moving forward at this rate\?', re.I)
_NON_BASE = re.compile(r'\b(?:up to|at most|maximum|bonus|reimbursement|stipend|commission|CAD|AUD|NZD|SGD)\b', re.I)
_US_LOCATION = re.compile(
    r'\bunited states\b|\busa?\b|^\s*(?:new york|san francisco)\s*$|'
    r',\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|DC|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|'
    r'MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|'
    r'California)\b', re.I)
_NON_US_LOCATION = re.compile(r'\b(?:canada|australia|new zealand|singapore)\b|,\s*(?:BC|ON|QC|AB|MB|SK|NS|NB|NL|PE|NT|NU|YT)\b', re.I)


def _us_hourly_location(job):
    location = job.get('location', '')
    countries = job.get('employment_countries')
    return (countries in (None, ['United States']) and not _NON_US_LOCATION.search(location)
            and bool(countries or _US_LOCATION.search(location)))


def disclosed_hourly_rate(label):
    match = _GREENHOUSE_HOURLY_QUESTION.fullmatch(' '.join(label.split()).rstrip(' *✱')) if isinstance(label, str) else None
    if not match:
        return None
    amount = float(match['amount'])
    return amount if 0 < amount < 1000 else None


def greenhouse_form_hourly_rate(job, questions):
    """Recognize a fixed rate the employer discloses on a required Yes/No field."""
    if not _us_hourly_location(job) or not isinstance(questions, list):
        return None
    rates = []
    for question in questions:
        if not isinstance(question, dict) or question.get('required') is not True:
            continue
        amount = disclosed_hourly_rate(question.get('label'))
        if amount is None:
            continue
        controls = question.get('fields')
        if not isinstance(controls, list) or len(controls) != 1 or not isinstance(controls[0], dict):
            return None
        choices = controls[0].get('values')
        if (controls[0].get('type') != 'multi_value_single_select' or not isinstance(choices, list)
                or len(choices) != 2 or not all(isinstance(choice, dict) for choice in choices)
                or sorted(str(choice.get('label', '')).strip().casefold() for choice in choices) != ['no', 'yes']):
            return None
        rates.append(amount)
    return rates[0] if len(rates) == 1 else None


def posted_hourly_pay(job):
    source = job.get('source', '')
    verified = bool(job.get('_employer_posting_read'))
    if not verified and not source.startswith(('ash:', 'gh:', 'lv:')):
        return None
    if not _us_hourly_location(job):
        return None
    greenhouse = source.startswith('gh:') or verified and job.get('host') in {
        'boards.greenhouse.io', 'boards.eu.greenhouse.io',
        'job-boards.greenhouse.io', 'job-boards.eu.greenhouse.io',
    }
    bounds = []
    description = job.get('description', '')
    if greenhouse and re.match(r'^\s*(?:<|&lt;)[a-z]', description, re.I):
        from .ats_adapters import greenhouse_posting_text
        description = greenhouse_posting_text(description)
    published_ranges = list(_PAY_RANGE.finditer(description))
    if greenhouse:
        note = _GREENHOUSE_HOURLY_NOTE.search(description)
        displayed = list(_GREENHOUSE_POSITION_RANGE.finditer(description))
        # Some boards separate the posting's explicit hourly note from the USD pay widget.
        if note and len(displayed) == 1 and 0 <= displayed[0].start() - note.end() <= 1600:
            published_ranges.extend(displayed)
    for line in re.split(r'\n+|(?<=[.!?])\s+(?=[A-Z])', description):
        line = line.strip(' \t-*•')
        base, separator, supplement = line.partition(' + ')
        if (separator and re.match(r'^(?:base pay|pay rate|hourly pay|hourly rate)\s*:', base, re.I)
                and re.match(r'^(?:relocation|housing|travel|transportation) stipend\b', supplement, re.I)):
            line = base
        if _NON_BASE.search(line):
            continue
        published_ranges.extend(re.finditer(_RANGE, line) if _RATE.match(line) else _HOURLY.finditer(line))
    for match in published_ranges:
        low = float(match['low'])
        high = float(match['high'] or match['low'])
        if not 0 < low <= high < 1000:
            return None
        bounds.append((low, high))
    if not bounds:
        return None
    return {'min': min(low for low, _ in bounds), 'max': max(high for _, high in bounds),
            'currency': 'USD', 'period': 'hour'}


def verified_pay_minimum(job, period):
    board = job.get('compensation') or {}
    if isinstance(board, dict) and all(board.get(key) is None for key in ('min', 'max', 'currency', 'period')):
        board = {}
    text = posted_hourly_pay(job) if period == 'hour' else None
    if board and (not isinstance(board, dict) or board.get('currency') != 'USD'
                  or board.get('period') != period):
        return None
    minima = [entry.get('min') for entry in (board, text) if entry]
    form_rate = job.get('_greenhouse_form_hourly_rate')
    if (period == 'hour' and form_rate is not None and job.get('_greenhouse_form_pay_checked')
            and job.get('host') in {'job-boards.greenhouse.io', 'job-boards.eu.greenhouse.io'}
            and _us_hourly_location(job)):
        minima.append(form_rate)
    if not minima or not all(type(value) in (int, float) and 0 < value <= 10_000_000
                             and math.isfinite(value) for value in minima):
        return None
    # A role may publish a structured target rate alongside a wider range.
    # The lower published rate governs a candidate's hard minimum.
    return min(minima)
