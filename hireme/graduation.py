"""Conservative month/year graduation comparisons; never invent date precision."""
import re
from .util import Blocked

GRADUATION_POLICY_VERSION=5
MONTHS={name.lower():i for i,name in enumerate(('January','February','March','April','May','June','July','August','September','October','November','December'),1)}
MONTHS.update({k[:3]:v for k,v in list(MONTHS.items())})
MONTHS['sept']=MONTHS['september']
MONTH_PERIOD=re.compile(r'\b('+'|'.join(MONTHS)+r')\.(?=\s+20\d{2}\b)',re.I)
INITIALISM=re.compile(r'(?<!\w)(?:[A-Z]\.)+[A-Z]\b\.?')
SEASONS={'spring':(3,5),'summer':(6,8),'fall':(9,12),'autumn':(9,12)}
DATE=r'(?:[A-Za-z]+\.?\s+)?(?:20\d{2})'
LOWER_UPPER_DATE=r'(?:(?:'+'|'.join((*MONTHS,*SEASONS))+r')\.?\s+)?20\d{2}'
# A graduate program identifies a level of study. It supplies no graduation
# date and must not turn an enrollment requirement into an unparsed cutoff.
GRADUATION=r'\bgraduat\w*\b(?!(?:\s+degree)?\s+programs?\b)'
RANGE=re.compile(GRADUATION+r'.{0,60}?(?:between|from)\s+('+DATE+r')\s*(?:and|to|&|[-–—])\s*('+DATE+r')',re.I)
ACADEMIC_YEAR_ALTERNATIVES = re.compile(
    r'^\s*(?:[-*•]\s*)?(?:an?\s+)?rising\s+(?:junior|senior)\s*\(graduating\s+(20\d{2})\)\s+or\s+'
    r'(?:rising\s+)?(?:junior|senior)\s*\(graduating\s+(20\d{2})\)(?=\s*(?:in\b|at\b|$))', re.I)

def endpoint(text):
    match=re.fullmatch(r'(?:(\w+)\.?\s+)?(20\d{2})',text.strip())
    if not match:return None
    term=(match[1] or '').lower()
    if term in SEASONS:
        lo,hi=SEASONS[term];year=int(match[2])*12
        return year+lo-1,year+hi-1
    month=MONTHS.get(term)
    if match[1] and not month:return None
    year=int(match[2])*12
    return (year+(month or 1)-1,year+(month or 12)-1)

def window(text):
    """Return inclusive month bounds or None for unsupported/ambiguous wording."""
    if not re.search(GRADUATION,text,re.I):return None
    text=re.sub(r'\s+',' ',text)
    match=RANGE.search(text)
    if match:
        first,last=endpoint(match[1]),endpoint(match[2])
        return (first[0],last[1]) if first and last and first[0]<=last[1] else None
    match=re.search(GRADUATION+r'.{0,60}?\b('+LOWER_UPPER_DATE+r')\s+or\s+(later|earlier)\b',text,re.I)
    if match:
        point=endpoint(match[1])
        return (point[0],None) if match[2].lower()=='later' else (None,point[1])
    match=re.search(GRADUATION+r'.{0,40}?\b(before|after|by|on or before|on or after)\s+('+DATE+r')',text,re.I)
    if not match:return None
    point=endpoint(match[2])
    if not point:return None
    direction=match[1].lower()
    return (None,point[0]-1) if direction=='before' else (point[1]+1,None) if direction=='after' else (point[0],None) if direction=='on or after' else (None,point[1])

def matches(value,bounds):
    if not re.fullmatch(r'20\d{2}(?:-(?:0[1-9]|1[0-2]))?',value):raise Blocked('graduation_window_review','Confirm a graduation date with sufficient precision')
    point=endpoint(value[:4]) if len(value)==4 else (int(value[:4])*12+int(value[5:])-1,)*2
    lo,hi=bounds
    if (lo is not None and point[1]<lo) or (hi is not None and point[0]>hi):return False
    if (lo is None or point[0]>=lo) and (hi is None or point[1]<=hi):return True
    raise Blocked('graduation_window_review','A month is required to compare this graduation cutoff')

def qualifies(value, text):
    """Compare discrete named graduation seasons without filling their gaps."""
    academic_years = ACADEMIC_YEAR_ALTERNATIVES.match(text)
    if academic_years:
        return any(matches(value, endpoint(year)) for year in academic_years.groups())
    seasonal=re.search(GRADUATION+r'.{0,80}?\b(?:either\s+)?(Spring|Summer|Fall|Autumn)\s+(20\d{2})\s+or\s+(Spring|Summer|Fall|Autumn)\s+(20\d{2})\b',text,re.I)
    if seasonal:
        outcomes=[]
        for season,year in ((seasonal[1],seasonal[2]),(seasonal[3],seasonal[4])):
            lo,hi=SEASONS[season.casefold()]
            outcomes.append(matches(value,(int(year)*12+lo-1,int(year)*12+hi-1)))
        return any(outcomes)
    span=RANGE.search(re.sub(r'\s+',' ',text))
    if span and any(re.fullmatch(r'winter 20\d{2}', part, re.I) for part in span.groups()):
        def possible_endpoint(part):
            if re.fullmatch(r'winter 20\d{2}', part, re.I):
                # Winter may refer to different ends of the stated calendar year.
                return endpoint(part[-4:])
            return endpoint(part)
        first,last=map(possible_endpoint,span.groups())
        if first and last and first[0] <= last[1]:
            if not matches(value,(first[0],last[1])):
                return False
            strict_lo=first[1] if span[1].casefold().startswith('winter ') else first[0]
            strict_hi=last[0] if span[2].casefold().startswith('winter ') else last[1]
            if strict_lo<=strict_hi and matches(value,(strict_lo,strict_hi)):
                return True
            raise Blocked('graduation_window_review','The employer has not defined the winter graduation cutoff')
    bounds=window(text)
    return matches(value,bounds) if bounds is not None else None

def required(text,value):
    if '<' in text:
        from .ats_adapters import posting_html_text
        text=posting_html_text(text)
    # Keep periods in month abbreviations from splitting a date range.
    text=MONTH_PERIOD.sub(r'\1',text)
    text=INITIALISM.sub(lambda match:match[0].replace('.',''),text)
    for sentence in re.split(r'[\n.!?]+',text):
        sentence=re.sub(r'\bmay be considered for (?:full[- ]time|permanent) (?:roles|positions) after graduation\b',
                        '',sentence,flags=re.I)
        if re.search(r'graduation date.{0,60}(?:indicated|included|listed|stated).{0,30}(?:resume|cv)',sentence,re.I):
            continue # Document-content requirement, not a graduation cutoff.
        # Post-internship opportunities described relative to graduation do
        # not specify which dates qualify for the internship.
        sentence = re.sub(r'\b(?:after|upon) graduation\s*$', '', sentence, flags=re.I)
        bounded_date=re.search(GRADUATION+r'\s+(?:date|month|year)\s+(?:of\s+)?'+LOWER_UPPER_DATE+r'\s+or\s+(?:later|earlier)\b',sentence,re.I)
        if not (bounded_date or ACADEMIC_YEAR_ALTERNATIVES.match(sentence) or re.search(r'\b(?:must|required|eligible|between|before|after|by)\b.{0,60}'+GRADUATION+'|'+GRADUATION+r'.{0,60}\b(?:must|between|before|after|by|either)\b',sentence,re.I)):
            continue
        result=qualifies(value,sentence)
        if result is None:raise Blocked('graduation_window_review','An unparsed graduation requirement needs review')
        if not result:raise Blocked('graduation_mismatch')
