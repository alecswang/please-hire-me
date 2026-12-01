from __future__ import annotations

import re
from datetime import date

from .util import Blocked, company_normalizer

# Bump when eligibility semantics change, independently of form/answer mapping.
ELIGIBILITY_VERSION = 27
CITIZENSHIP_VERSION = 3
SUMMER_SCOPE_VERSION = 14
LOCATION_POLICY_VERSION = 6
ROLE_SCOPE_VERSION = 14
EMPLOYMENT_KIND_VERSION = 1

LOCATIONS = {
 "San Francisco Bay Area": r"san francisco|\bsf\b|bay area|palo alto|mountain view|menlo park|redwood city|san mateo|san carlos|sunnyvale|santa clara|san jose|oakland|berkeley|cupertino|foster city|emeryville|burlingame",
 "United States":r"united states|\busa?\b|,\s*(?:CA|WA|NY|IL|TX|MA|VA|AZ|CO|NC|GA|PA|OR|FL|MI|OH|MD|NJ|CT|UT|MN|WI)\b|\bwashington,?\s+d\.?\s*c\b|\bdistrict of columbia\b|san francisco|new york|seattle|boston|chicago|austin|palo alto|mountain view|berkeley|san jose|redwood city|sunnyvale|santa clara|bellevue|redmond|kirkland|menlo park|san mateo|oakland",
 "New York":r"new york|\bnyc\b|brooklyn|manhattan",
 "Seattle":r"seattle|bellevue|redmond|kirkland",
 "Remote (US)":r"remote.{0,25}(?:united states|\bus\b|\busa\b)|(?:united states|\bus\b|\busa\b).{0,25}remote",
}
_CURRENT_LOCALITY = re.compile(
    r"\b(?:you|candidates?|applicants?) must (?:already |currently )?"
    r"(?:be (?P<based>[a-z][a-z .,/'’-]{1,55}?)\s*[- ]based|"
    r"(?:be based|live|reside) in (?P<in_place>[a-z][a-z .,/'’-]{1,55}?))\s+to be considered\b",re.I)
_REMOTE_US_HYBRID = re.compile(
    r"\b(?:qualifying )?(?:applicants|candidates)\b[^.!?\n]{0,180}\bmust be based in "
    r"(?:the )?(?:U\.S\.|United States|US)\s+(?:for|throughout) (?:the )?(?:entire|full) duration\b",
    re.I)
SENIOR=re.compile(r"\bsenior\b|\bsr\.?\b|\bprincipal\b|\blead\b|\bmanager\b|\bdirector\b|\bhead of\b|\barchitect\b|\bstaff\b|\b(?:engineer|developer|scientist)\s+(?:II|III|IV|V|[2-5])\b",re.I)
YEARS=re.compile(r"(?:at least|minimum(?: of)?|requires?|must have|\b)(\d+)(?:\s*[-–]\s*\d+)?\+?\s+years?(?: of)?\s+(?:professional|relevant|industry|work|software|engineering|experience)",re.I)
WRITTEN_YEARS=re.compile(r"(?:two|three|four|five|six|seven|eight|nine|ten)\s+(?:or more\s+)?years?",re.I)
TEAM_AVERAGE_EXPERIENCE=re.compile(
    r"\bour (?:engineers|developers|staff|team(?: members)?)\s+"
    r"(?:averages?|(?:has|have) an average of)\s+(?:(?:more than|about|over)\s+)?"
    r"(?:\d+|two|three|four|five|six|seven|eight|nine|ten)\s+years? of "
    r"(?:(?:professional|industry|software|engineering)\s+)?experience\b",re.I)
# Recognize the written numbers omitted by the legacy broad review check only
# when the posting identifies an applicant experience requirement. A company
# describing its age or its own experience is not such a requirement.
_EXPLICIT_EXPERIENCE=(r"\b(?:one|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)"
    r"(?:\s*\+\s*|\s+)(?:or more\s+)?years?(?:\s*\+)?(?:\s+of)?\s+"
    r"(?:[a-z][\w+/#.,&-]*\s+){0,8}?experience\b")
ADDITIONAL_APPLICANT_EXPERIENCE=re.compile(
    r"(?:\b(?:must have|must possess|requires?|required to have|"
    r"you (?:have|need|should have)|(?:candidates?|applicants?) (?:needs?|requires?|must have|should have|must possess))\b[^.!?;\n<>]{0,50}?"
    +_EXPLICIT_EXPERIENCE+r"|(?:^|\n|<li\b[^>]*>)\s*(?:[-*•]\s*)?"
    r"(?:at least|minimum(?: of)?)\s+"+_EXPLICIT_EXPERIENCE+r"|"
    r"(?:<li\b[^>]*>\s*|(?:^|\n)\s*[-*•]\s*)"+_EXPLICIT_EXPERIENCE+r"|"
    +_EXPLICIT_EXPERIENCE+r"\s+(?:is\s+)?(?:required|mandatory)\b)",re.I)


def _additional_applicant_experience(description):
    """Find explicit requirements while allowing common direct negations."""
    for match in ADDITIONAL_APPLICANT_EXPERIENCE.finditer(description):
        before=description[max(0,match.start()-40):match.start()]
        after=description[match.end():match.end()+60]
        if (re.search(r"\b(?:no|not|never|without|don't|doesn't)\s*$",before,re.I)
                or re.match(r"\s+(?:(?:is|are)\s+)?(?:not|never)\s+(?:required|necessary|mandatory)\b",after,re.I)):
            continue
        return True
    return False
# Competitive leads and certification history describe the company.
# Other written-out years continue to require review.
EMPLOYER_TIMELINE=re.compile(
    r"\b(?:we are|our company is)\s+(?:two|three|four|five|six|seven|eight|nine|ten)\s+"
    r"(?:to|[-–])\s+(?:two|three|four|five|six|seven|eight|nine|ten)\s+years?\s+ahead\s+of\s+"
    r"(?:everyone else|(?:our )?competitors|the competition)\b"
    r"|\bSOC\s*2(?:\s+Type\s+[12])?\s+certified\s*\(\s*(?:for\s+)?"
    r"(?:two|three|four|five|six|seven|eight|nine|ten|\d+)\s+years?\s+(?:running|in a row)\s*\)",re.I)
_WRITTEN=r"(two|three|four|five|six|seven|eight|nine|ten)"
WRITTEN_NUMBERS={word:n for n,word in enumerate(('two','three','four','five','six','seven','eight','nine','ten'),2)}
# Company history and outlook ("founded ten years ago", "proud of in ten years
# from now", "built planes in eight years") are not applicant requirements.
NON_REQUIREMENT_YEARS=re.compile(r"\b"+_WRITTEN+r"\s+years?\s+(?:ago|from now)\b|\bin\s+"+_WRITTEN+r"\s+years?\b(?!\s+of\b)",re.I)
UPPER_BOUND_YEARS=re.compile(r"\b(?:less|fewer) than\s+"+_WRITTEN+r"\s+years?\b",re.I)


def explained_written_years(text,facts):
    """Spans of written-out years that state no unmet applicant requirement."""
    spans=[m.span() for m in EMPLOYER_TIMELINE.finditer(text)]+[m.span() for m in NON_REQUIREMENT_YEARS.finditer(text)]
    try:years=float(facts.get('professional_years',{}).get('value',''))
    except (TypeError,ValueError):years=None
    if years is not None:
        # "Less than two years of experience" is met by a confirmed lower count.
        spans+=[m.span() for m in UPPER_BOUND_YEARS.finditer(text) if years<WRITTEN_NUMBERS[m[1].casefold()]]
    return spans


ACTIVE_CLEARANCE=re.compile(
    r"\b(?:active|current|existing|interim|hold(?:s|ing)?|possess(?:es|ing)?|have|has)\s+(?:an?\s+)?(?:active\s+)?"
    r"(?:(?:u\.?s\.?|government|security|secret|top secret|ts(?:/sci)?|sci|dod|doe|q|l)\s*[/-]?\s*)*clearances?\b(?!\s+eligib)",re.I)


GRAD=re.compile(r"(?:graduat\w*.{0,35}(?:between|from)\s+)(\d{4})(?:.{0,20}(?:and|to|[-–])\s*)(\d{4})",re.I)
NO_SPONSOR=re.compile(r"(?:do(?:es)? not|cannot|can.t|will not|unable to|not (?:available|offered)).{0,35}sponsor|sponsorship.{0,30}(?:not (?:available|offered)|unavailable)|without.{0,15}sponsorship",re.I)
CITIZEN=re.compile(r"(?:must be|requires?|only|limited to).{0,25}(?:us citizen|u\.s\. citizen|us person|u\.s\. person)|(?:us citizen|u\.s\. citizen|us person).{0,25}(?:required|only)|\bitar\b|(?:active|must have|requires?).{0,20}security clearance",re.I)
US_CITIZEN_GATE=re.compile(r"(?:must be|requires?|only|limited to).{0,25}(?:u\.?s\.?|united states) citizen(?:ship|s)?|(?:u\.?s\.?|united states) citizen(?:ship|s)?.{0,25}(?:required|only)",re.I)
DOCTORAL = r'(?:\bph\.?\s*d(?:s|[’\']s)?\b\.?|\bdoctor(?:al|ate)\b(?:\s+degree)?|\bdoctor of philosophy\b)'
LOWER_DEGREE = r"(?:\b(?:bachelor(?:['’]s)?|master(?:['’]s)?|undergraduate|b\.?s|b\.?a|b\.?sc|m\.?s|m\.?sc)\b\.?)"
MASTER_WORD = r"\bmaster(?:['’]?s)?\b"
MASTER_ABBREVIATION = r'\b(?:m\.?\s*s(?:c)?|m\.?\s*eng|mba)\b\.?'
UNDERGRADUATE = r"(?:\b(?:bachelor(?:['’]s)?|undergraduate|associate(?:['’]s)?|b\.?s|b\.?a|b\.?sc)\b\.?)"
DOCTORAL_FACTS = {'phd','doctorate','doctoral','doctoraldegree','doctoratedegree','doctorofphilosophy'}
MASTER_FACTS = {'ms','ma','msc','meng','mba','master','masters','mastersdegree','masterofscience','masterofarts',
                'masterofengineering','masterofbusinessadministration'}
LOWER_DEGREE_FACTS = {'bs','ba','bsc','bachelor','bachelors','bachelorsdegree','bachelorofscience','bachelorofarts',
                      'undergraduate','associate','associates','associatesdegree','highschool','highschooldiploma'}
STUDY_YEAR = r'(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|final|\d+(?:st|nd|rd|th)?)\s*[-‐‑‒–—]?\s*year'


def _student_requirement(degree):
    qualifier=r'(?:(?:current(?:ly)?|at\s+least|an?)\s+)*'
    year=rf'(?:{STUDY_YEAR}\s+)?'
    student=rf'{degree}(?:\s*(?:or|/)\s*{degree})*\s+(?:students?|candidates?)\b'
    direct=(rf'(?:^|[\n;])\s*(?:[-*•·]\s*)?'
            rf'(?:(?:requirements|qualifications|what we need to see)\s*:\s*)?'
            rf'{qualifier}{year}{student}(?=\s*(?:[(),.;:]|$)|\s+(?:in\b|working\s+(?:in|on)\b|and\s+above\b|or\s+(?:higher\b|(?:a\s+)?recent\s+graduates?\b)))')
    mandatory=rf'\bmust\s+(?:currently\s+)?be\s+{qualifier}{year}{student}'
    return rf'(?:{direct}|{mandatory})'


def _study_year_requirement(degree, text):
    return bool(re.search(rf'{STUDY_YEAR}\s+{degree}(?:\s*(?:or|/)\s*{degree})*\s+(?:students?|candidates?)\b',text,re.I))


def _doctoral_requirement(title, description):
    """Recognize an exclusive doctoral level, not preferences or team prose."""
    description=re.sub(r'<[^>]+>','\n',description)
    def exclusive(fragment):
        if (re.search(rf'\b(?:no|without requiring)\s+{DOCTORAL}',fragment,re.I)
                or re.search(rf'{DOCTORAL}\s*(?:(?:degree|students?|candidates?)\s*)?(?:is\s+)?\(?\s*(?:not\s+(?:required|necessary)|preferred|optional|is a plus)',fragment,re.I)
                or re.search(rf'{DOCTORAL}\s+students?\s+(?:working\s+)?(?:in|on)\s+(?:our|the)\s+(?:team|group|lab)\b',fragment,re.I)):
            return False
        alternatives=rf'(?:{LOWER_DEGREE}.{{0,25}}(?:\bor\b|/).{{0,25}}{DOCTORAL}|{DOCTORAL}.{{0,25}}(?:\bor\b|/).{{0,25}}{LOWER_DEGREE})'
        return not re.search(alternatives,fragment,re.I)
    if re.search(r'\bintern(?:ships?)?\b',title,re.I) and re.search(DOCTORAL,title,re.I) and exclusive(title):
        return True
    study=r'(?:enrolled|pursuing|working\s+(?:toward|towards|on)|studying|hold|have|possess)'
    prerequisite=rf'(?:(?:\bmust\s+|\brequired to\s+)(?:(?:be|currently)\s+){{0,2}}{study}\b|\blimited to\b|\bopen only to\b|\bonly\s+(?:accepting|considering)\b)'
    mandatory=rf'{prerequisite}[^\n;.!?]{{0,100}}{DOCTORAL}|\bonly\s+(?:current\s+)?{DOCTORAL}|{DOCTORAL}\s*(?:degree\s*)?(?:is\s+)?(?:required|mandatory)\b|{_student_requirement(DOCTORAL)}'
    return any(exclusive(description[max(0,match.start()-30):match.end()+100])
               for match in re.finditer(mandatory,description,re.I))


def _check_doctoral_degree(title, description, facts):
    if not _doctoral_requirement(title,description):return
    # A school, graduation date or completed degree does not establish current
    # doctoral study. Only the explicitly confirmed degree in progress can.
    value=re.sub(r'[^a-z]','',facts.get('degree',{}).get('value','').casefold())
    if value in DOCTORAL_FACTS:
        if _study_year_requirement(DOCTORAL,title+'\n'+description):
            raise Blocked('degree_requirement_review','The posting specifies a year of doctoral study; current degree alone does not establish that standing')
        return
    if value in LOWER_DEGREE_FACTS|MASTER_FACTS:
        raise Blocked('degree_mismatch','This internship requires doctoral study; your confirmed degree in progress does not match')
    raise Blocked('degree_requirement_review','This internship requires doctoral study; confirm your current degree before applying')


def _graduate_requirement(title, description):
    """Recognize required graduate study, including a PhD-or-MS alternative."""
    # MS can also name a software vendor. Require degree wording in prose,
    # and a degree position in titles, rather than interpreting "MS SQL".
    master_context=rf'{MASTER_ABBREVIATION}(?=\s*(?:degree\b|program\b|students?\b|candidates?\b|in\b|or\b|is\b|required\b|mandatory\b|[/,.!?]|$))'
    graduate_program=r'\b(?:graduate|postgraduate)\s+(?:degree\s+)?program\b'
    graduate=rf'(?:{DOCTORAL}|{MASTER_WORD}|{master_context}|{graduate_program})'
    def exclusive(fragment):
        if (re.search(rf'\b(?:no|without requiring)\s+{graduate}',fragment,re.I)
                or re.search(rf'{graduate}\s*(?:(?:degree|program|students?|candidates?)\s*)?(?:in\s+[^\n;.!?]{{0,80}}?)?(?:is\s+)?\(?\s*(?:not\s+(?:required|necessary)|preferred|optional|(?:is\s+)?a plus)',fragment,re.I)
                or re.search(rf'{graduate}\s+students?\s+(?:working\s+)?(?:in|on)\s+(?:our|the)\s+(?:team|group|lab)\b',fragment,re.I)):
            return False
        alternatives=rf'(?:{UNDERGRADUATE}[^\n;!?]{{0,80}}(?:\bor\b|/)[^\n;!?]{{0,40}}{graduate}|{graduate}[^\n;!?]{{0,80}}(?:\bor\b|/)[^\n;!?]{{0,40}}{UNDERGRADUATE})'
        return not re.search(alternatives,fragment,re.I)
    title_degree=(re.search(rf'{DOCTORAL}|{MASTER_WORD}',title,re.I)
        or re.search(rf'{MASTER_ABBREVIATION}\s+(?:(?:research|software|engineering|engineer|data|science|hardware|systems|design)\s+){{0,4}}intern(?:ships?)?\b',title,re.I)
        or re.search(rf'\bintern(?:ships?)?\b.{{0,60}}[-–(,]\s*{MASTER_ABBREVIATION}\s*[) ]*(?:$|[-–—,]\s*(?:summer|winter|fall|spring)\b)',title,re.I))
    if re.search(r'\bintern(?:ships?)?\b',title,re.I) and title_degree and exclusive(title):
        return True
    # A direct requirement bullet may omit "must" (NVIDIA: "Pursuing PhD
    # or MS ..."). Only a clause that addresses the applicant gets that rule;
    # collaborating with, or being mentored by, graduate researchers does not.
    description=re.sub(r'<[^>]+>','\n',description)
    # Employer lists often omit the verb after an explicit heading. Preserve
    # the requirement boundary so an undergraduate alternative or a preference
    # on a different line cannot cancel a mandatory qualification.
    mandatory_line=(rf'(?im)^\s*(?:minimum|basic|required)\s+(?:qualifications|requirements)\s*:?\s*\n\s*(?:[-*•·]\s*)?(?:an?\s+)?{graduate}'
                    r'(?:\s+of\s+(?:engineering|science|arts|business administration))?\s+(?:degree|program|student|candidate)\b[^\n]*')
    if any(exclusive(match[0]) for match in re.finditer(mandatory_line,description)):
        return True
    program_enrollment=rf'(?:^|[\n;:])\s*(?:[-*•·]\s*)?(?:currently\s+)?enrolled\s+(?:in\s+)?(?:an?\s+)?{graduate_program}'
    if any(exclusive(description[max(0,m.start()-30):m.end()+120])
           for m in re.finditer(program_enrollment,description,re.I)):
        return True
    study=r'(?:enrolled(?:\s+in)?|enrollment\s+in|pursuing|working\s+(?:toward|towards|on)|studying|hold|have|possess)'
    prerequisite=rf'(?:(?:\bmust\s+|\brequired to\s+)(?:(?:be|currently)\s+){{0,2}}{study}\b|\blimited to\b|\bopen only to\b|\bonly\s+(?:accepting|considering)\b)'
    direct=r'(?:^|[\n;:])\s*(?:[-*•·]\s*)?(?:currently\s+)?(?:pursuing|enrolled\s+in|working\s+(?:toward|towards|on)|studying)\b'
    mandatory=rf'(?:{prerequisite}|{direct})[^\n;.!?]{{0,100}}?{graduate}|\bonly\s+(?:current\s+)?{graduate}|{graduate}\s*(?:(?:degree|program)\s*)?(?:is\s+)?(?:required|mandatory)\b|{_student_requirement(graduate)}'
    return any(exclusive(description[max(0,match.start()-30):match.end()+120])
               for match in re.finditer(mandatory,description,re.I))


def check_degree(job, facts, *, title_only=False):
    title=job.get('title','')
    description='' if title_only else job.get('description','')
    # A bare student category following an explicit preference heading is not
    # a hard requirement. Keep explicit "required" or "must" clauses intact.
    description=re.sub(
        r'(?im)^([ \t]*(?:ideal|preferred) candidates:[ \t]*\n(?:[ \t]*\n)*)'
        rf'([ \t]*(?:[-*•·][ \t]*)?(?:{DOCTORAL}|{MASTER_WORD}|{MASTER_ABBREVIATION})[ \t]+students?\b)',
        r'\1Preferred candidate: \2',description)
    _check_doctoral_degree(title,description,facts)
    _check_graduate_degree(title,description,facts)


def _check_graduate_degree(title, description, facts):
    if not _graduate_requirement(title,description):return
    value=re.sub(r'[^a-z]','',facts.get('degree',{}).get('value','').casefold())
    if value in DOCTORAL_FACTS|MASTER_FACTS:
        if _study_year_requirement(rf'(?:{DOCTORAL}|{MASTER_WORD}|{MASTER_ABBREVIATION})',title+'\n'+description):
            raise Blocked('degree_requirement_review','The posting specifies a year of graduate study; current degree alone does not establish that standing')
        return
    if value in LOWER_DEGREE_FACTS:
        raise Blocked('degree_mismatch','This internship requires master’s or doctoral study; your confirmed degree in progress does not match')
    raise Blocked('degree_requirement_review','This internship requires master’s or doctoral study; confirm your current degree before applying')



def _it_automation_internship(title, description):
    return bool(re.search(r'\bIT(?: and security)? intern\w*\b',title,re.I)
                and re.search(r'\b(?:using|write|build|develop) scripts?\b[^.!?\n]{0,85}\bautomat\w*\b',description,re.I)
                and re.search(r'\b(?:write|build|develop) (?:working )?code\b',description,re.I))


def _test_automation_internship(title, description):
    return bool(re.search(r'\btest automation(?:\s*,)?\s+intern(?:ship)?\b',title,re.I)
                and re.search(r'\b(?:programming experience|software engineering|test code|instrument control code)\b',
                              description,re.I)
                and re.search(r'\b(?:automated testing|test suites?|test automation|automation suites?)\b',description,re.I))


def _maps_software_internship(title, description):
    return bool(re.search(r'\bmaps intern(?:ship)?\b',title,re.I)
                and re.search(r'\bpath planning (?:service|algorithms?)\b',description,re.I)
                and re.search(r'\b(?:coding|programming|software development)\b',description,re.I))


def _technical_product_internship(title, description):
    if re.search(r'\bproduct engineer(?:ing)? intern(?:ship)?\b',title,re.I):
        return bool(re.search(
            r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:(?:you (?:will|would)|you['’]ll|assist with|help(?: to)?)[ \t]+)?"
            r'\b(?:build(?:ing)?|ship(?:ping)?|develop(?:ing)?|implement(?:ing)?)\b'
            r'[^.!?\n]{0,75}\b(?:features?|interfaces?|services?|components?)\b'
            r'[^.!?\n]{0,80}\b(?:React|Next\.js|NestJS|TypeScript|JavaScript|APIs?|'
            r'front[- ]?end|back[- ]?end|web applications?)\b',
            description))
    return bool(re.search(r'\bproduct builder intern(?:ship)?\b',title,re.I)
                and re.search(r'\b(?:engineering|programming|software development) skills?\b',description,re.I)
                and re.search(r'\b(?:Python|JavaScript|TypeScript|APIs?)\b',description,re.I)
                and re.search(r'\b(?:build|ship|prototype)\b[^.!?\n]{0,75}\bfeatures?\b'
                              r'|\bfeatures?\b[^.!?\n]{0,75}\b(?:build|ship|prototype)\b',description,re.I))


def _software_team_internship(title, description):
    if not re.search(r'\bintern(?:ship)?\b', title, re.I):
        return False
    if re.search(r'\b(?:seeks?|is hiring|is looking for) an? (?:undergraduate |graduate )?'
                 r'(?:software|web) engineer(?:ing)? intern\b', description, re.I):
        return True
    if (re.search(r'\b(?:software|platform|data) engineering team\b', description, re.I)
            and re.search(r'(?im)^\s*(?:[-*•]\s*)?(?:experience|proficiency) in programming\b', description)
            and re.search(r'(?im)^\s*(?:[-*•]\s*)?(?:build|develop|implement|work on|contribute to)\b'
                          r'[^.!?\n]{0,85}\b(?:APIs?|service layers?|software components?)\b', description)):
        return True
    return bool(re.fullmatch(r'engineering intern(?:ship)?\s*[,–—:-]\s*(?:[\w-]+\s+){0,2}platforms?', title, re.I)
                and re.search(r'\b(?:write|ship) (?:maintainable|production) (?:code|software)\b', description, re.I)
                and re.search(r'\b(?:build|develop|create|implement)\b[^.!?\n]{0,85}'
                              r'\b(?:APIs?|back[- ]?end services?|software components?)\b', description, re.I))


def fit_score(job,facts):
    description=job.get('description','')
    text=(job.get("title","")+" "+description).lower()
    title=job.get("title","").lower()
    skills=[skill.strip().lower() for skill in re.split(r',\s*(?![^()]*\))',facts.get('skills',{}).get('value','')) if skill.strip()]
    aliases={'c':r'c(?!-)','postgresql':r'postgres(?:ql)?','javascript':r'javascript|ecmascript',
             'frontend development':r'front[- ]?end','backend development':r'back[- ]?end',
             'api development':r'apis?|api endpoints?',
             'code review':r'code review\w*|code quality review\w*|review code changes',
             'automated testing':r'automated test\w*|test suites?|test quality|automat(?:e|es|ing)\b[^.!?\n]{0,55}\btest(?:s|ing)',
             'github actions':r'github actions|ci/cd|continuous integration',
             'gcp':r'gcp|google cloud platform','llm apis':r'llm apis?|large language model apis?',
             'rag':r'rag|retrieval[- ]augmented generation'}
    matches=[]
    for skill in dict.fromkeys(skills):
        label=skill.split(' (',1)[0]
        alternatives='|'.join(re.escape(part) for part in label.split('/') if part)
        pattern=aliases.get(label,alternatives or re.escape(label))
        if re.search(r'(?<!\w)(?:'+pattern+r')(?![\w+#])',text):matches.append(skill)
    # Eligibility (including being an intern) is not evidence of relevance.
    # An internship with no supported technical overlap must not clear the
    # default 45-point threshold merely because of its advertised level.
    score=25+min(65,len(matches)*13)
    if (re.search(r"\b(?:software|swe|developer|backend|back.end|frontend|front.end|fullstack|full.stack|machine learning|applied ai|ai engineer|ai scientist)\b",title)
            or matches and (re.search(r'\b(?:platform engineer(?:ing)?|site reliability|analytics engineer(?:ing)?|'
                                      r'(?:product|application) security engineer(?:ing)?)\b',title)
                            or _it_automation_internship(title,description)
                            or _test_automation_internship(title,description)
                            or _maps_software_internship(title,description))):
        score+=10
    return min(100,score),matches


SOFTWARE_ROLE = (
    r'\bsoftware\s+(?:engineer\w*|develop\w*|intern\w*|research\w*|systems? validation\s+intern\w*)\b|\bswe\b|'
    r'\b(?:front[- ]?end|back[- ]?end|full[- ]?stack|platform)\s+(?:software\s+)?(?:engineer\w*|develop\w*|intern\w*)\b|'
    r'\bengineer(?:ing)?\s+intern(?:ship)?\s*[-–:]\s*software(?=\s*(?:[,(\[]|$))'
)
TECHNICAL_RESEARCH = r'\b(?:software|computer science|machine learning|artificial intelligence|applied ai|ai for|deep learning|distributed systems|natural language|computer vision|llm|robotics)\b'


def _role_matches(job,roles,*,metadata=False):
    title=job.get('title','');description=job.get('description','')
    patterns={'software':SOFTWARE_ROLE,'developer':r'\bdeveloper\b',
              'machine learning':r'\bmachine learning\b|\bml (?:engineer\w*|research\w*|intern\w*)\b|\b(?:ai|artificial intelligence) (?:engineer\w*|research\w*|scientists?|intern\w*)\b'}
    for role in roles:
        role=role.casefold()
        if role=='machine learning' and re.search(r'\bdata science intern\w*\b',title,re.I):
            if metadata:
                from .posting_inspection import needs_details
                if needs_details(job):return True
            if re.search(r'\b(?:build|develop|train|prototype)\b[^.!?\n]{0,60}\bmachine learning models?\b',
                         description,re.I):
                return True
            if (re.search(r'\bmachine learning (?:packages|libraries|frameworks)\b',description,re.I)
                    and re.search(r'\b(?:Python|R)\b',description,re.I)
                    and re.search(r'\b(?:generate|engineer) features or signals\b',description,re.I)
                    and re.search(r'\bvalidat(?:e|ing) hypothes(?:is|es) through backtesting\b',description,re.I)):
                return True
        if role=='software' and re.search(
                r'(?:^|\n)\s*(?:part[- ]time\s+)?(?:code quality reviewer|code review engineer)\b',
                title+'\n'+description,re.I) and re.search(r'\bsoftware engineering\b',description,re.I):
            return True
        if role=='software' and _test_automation_internship(title,description):
            return True
        if role=='software' and _maps_software_internship(title,description):
            return True
        if role=='software' and _it_automation_internship(title,description):
            return True
        if role=='software' and _technical_product_internship(title,description):
            return True
        if role=='software' and _software_team_internship(title,description):
            return True
        if role=='software' and re.search(
                r'\b(?:data(?: analytics| governance)?|analytics) engineer(?:ing)? intern(?:ship)?\b'
                r'|\bintern(?:ship)?\s*[,–—:-]\s*data engineering\b',title,re.I):
            if metadata:
                from .posting_inspection import needs_details
                if needs_details(job):return True
            # Data engineering belongs in the software search when the role
            # builds data infrastructure or automates its operation in code.
            if (re.search(r'\b(?:Python|SQL|Scala|Java|dbt)\b',description,re.I)
                    and re.search(r'\b(?:build(?:ing)?|develop(?:ing)?|implement(?:ing)?|automat(?:e|ing))\b'
                                  r'[^.!?\n]{0,80}\b(?:ETL|(?:data|ingestion) pipelines?|data (?:products?|models?)'
                                  r'|monitoring and alerting systems?)\b'
                                  r'|\bbuild(?:ing)? automated workflows\b[^.!?\n]{0,80}\b(?:metadata|data quality|data lineage)\b',
                                  description,re.I)):
                return True
        if role=='software' and re.search(r'\b(?:product|application) security engineer(?:ing)? intern(?:ship)?\b',title,re.I):
            if metadata:
                from .posting_inspection import needs_details
                if needs_details(job):return True
            if re.search(r'\b(?:build|develop|implement|improve)(?:ing)?\b[^.!?\n]{0,70}\b(?:automation|tools?|tooling)\b'
                         r'[^.!?\n]{0,90}\b(?:CI/CD|continuous integration|developer workflows?)\b',description,re.I):
                return True
        if role=='software' and re.fullmatch(r'(?:summer\s+20\d{2}\s+)?engineering intern(?:ship)?(?:\s*[-–—(]\s*summer\s+20\d{2}\)?)?',title,re.I):
            if metadata:
                from .posting_inspection import needs_details
                if needs_details(job):return True
            if re.search(r'\bsoftware engineering\b',description,re.I) and re.search(
                    r'\b(?:build|develop|test)\b.{0,100}\b(?:web|mobile|software|APIs?)\b|\b(?:write|ship)\b.{0,45}\b(?:code|software)\b',
                    description,re.I):
                return True
        if role in {'research','technical staff'}:
            if not re.search(r'\b(?:research\w*|R\s*&\s*D)\b' if role=='research' else r'\btechnical staff\b',title,re.I):continue
            # Generic "research" must not authorize trading, mechanical or
            # clinical work. Explicitly selected specialist roles still can.
            if re.search(r'\b(?:quantitative|trader|trading|mechanical|clinical|chemical|biolog\w*)\b',title,re.I):continue
            if metadata:
                from .posting_inspection import needs_details
                if needs_details(job):return True
            if re.search(TECHNICAL_RESEARCH,title+'\n'+description,re.I):return True
        elif re.search(patterns.get(role,re.escape(role)),title,re.I):return True
    return False


_SUMMER_INTERNSHIP_DATES = re.compile(
    r'\b(?:(?:the|this) internship(?: program)? (?:will run|runs|lasts \d{1,2} weeks?,?)'
    r'|(?:a|an)\s+\d{1,2}[- ]week\s+(?:[a-z-]+\s+){0,2}internship program'
    r'|as\s+a\s+summer\s+intern)\s+from\s+'
    r'(May|June)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?'
    r'(?:,?\s+(?:to|through)\s+|\s*[-–—]\s*)'
    r'(July|August)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?'
    r'(?=[ \t]*(?:[.\r\n]|$))', re.I,
)
_SUMMER_COHORT_MONTHS = re.compile(
    r'(?im)^[ \t]*(?:[-•]\s*)?Summer\s*\(\s*(?:May|June)\s*[-–—]\s*'
    r'(?:July|August|September)\s+(20\d{2})\s*\)[ \t]*[.!]?[ \t]*$'
)
_SUMMER_INTERN_RECRUITMENT = re.compile(
    r"\b(?:seek(?:s|ing)?|looking for|hir(?:es|ing)|recruit(?:s|ing)?)\s+"
    r"[^.!?;\n]{0,70}?\bsummer\s+interns?\s+to\s+join\s+(?:our|the)\s+"
    r"(?:[\w-]+\s+){0,4}team\s+in\s+(20\d{2})\b", re.I,
)
_SUMMER_PROGRAM_START = re.compile(
    r'\bthis is a (?:[8-9]|1[0-4])[- ]week internship(?: program)? (?:beginning|starting) '
    r'(?:on (?:May|June) \d{1,2}(?:st|nd|rd|th)?,? (20\d{2})'
    r'(?: or (?:May|June) \d{1,2}(?:st|nd|rd|th)?,? (20\d{2}))?'
    r'|in (?:May|June)(?: or (?:May|June))? (20\d{2}))(?=[ \t]*(?:[.\r\n]|$))',re.I)
_SUMMER_PROGRAM_WINDOW = re.compile(
    r'\bthis (?:full[- ]time )?(?:internship(?: program)?|opportunity|program)'
    r'(?: \(\d{1,2} hours per week\))? (?:runs|will run) from (?:May|June) '
    r'(?:through|to) (?:July|August) (20\d{2})(?=[ \t]*(?:[.,;\r\n]|$))', re.I)
_SUMMER_TIMETABLE = re.compile(
    r'(?im)^[ \t]*(?:[-•][ \t]*)?(?:time ?frame|internship dates):\s*(?:May|June)'
    r'\s*(?:through|to|[-–—])\s*(?:July|August)\s+(20\d{2})[. \t]*(?=\r?$)')
_PROGRAM_MONTHS = {name.casefold(): month for month, name in enumerate(
    ('January','February','March','April','May','June','July','August','September','October','November','December'),1)}
_PROGRAM_DATE = r'('+'|'.join(_PROGRAM_MONTHS)+r')\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})'
_SUMMER_DATED_PROGRAM = re.compile(
    r'(?im)^[ \t]*(?:[-•][ \t]*)?dates:[ \t]*(?:[8-9]|1[0-4])[- ]week (?:internship )?program,'
    r'[ \t]*starting[ \t]+'+_PROGRAM_DATE+r'\s*(?:through|to|[-–—])\s*'+_PROGRAM_DATE+
    r'(?:[ \t]+\(with flexibility if needed\))?[. \t]*(?=\r?$)')
_REQUIRED_PROGRAM_DATES = re.compile(
    r'\b(?:able to commit to the full \d{1,2}[- ]week program,?'
    r'|available to work full[- ]time from)\s+'+_PROGRAM_DATE+
    r'\s*(?:through|to|[-–—])\s*'+_PROGRAM_DATE+r'\b',re.I)
_REQUIRED_WORK_PERIOD = re.compile(
    r'(?im)^[ \t]*(?:[-*•][ \t]*)?work period:\s*('+'|'.join(_PROGRAM_MONTHS)+r')\s+(20\d{2})'
    r'\s*(?:to|through|[-–—])\s*('+'|'.join(_PROGRAM_MONTHS)+r')\s+(20\d{2})\b')


def _check_required_summer_dates(description, facts):
    try:
        start = date.fromisoformat(facts['internship_start']['value'])
        end = date.fromisoformat(facts['internship_end']['value'])
    except (KeyError, ValueError):
        return
    for match in _REQUIRED_PROGRAM_DATES.finditer(description):
        try:
            first, last = (date(int(year), _PROGRAM_MONTHS[month.casefold()], int(day))
                           for month, day, year in (match.groups()[:3], match.groups()[3:]))
        except ValueError:
            raise Blocked('start_window_mismatch', 'An advertised program date is invalid') from None
        if not start <= first < last <= end:
            raise Blocked('start_window_mismatch', 'The advertised program extends outside the confirmed internship dates')
    for match in _REQUIRED_WORK_PERIOD.finditer(description):
        first, last = (date(int(year), _PROGRAM_MONTHS[month.casefold()], 1)
                       for month, year in (match.groups()[:2], match.groups()[2:]))
        if first < start.replace(day=1) or last > end.replace(day=1) or first > last:
            raise Blocked('start_window_mismatch', 'The advertised work period extends outside the confirmed internship dates')


def _summer_cohort_years(description):
    from .ats_adapters import posting_html_text
    text=posting_html_text(description) if '<' in description else description
    expressions=(_SUMMER_COHORT_MONTHS,_SUMMER_INTERN_RECRUITMENT)
    return {match[1] for expression in expressions for match in expression.finditer(text)}


def _internship_calendar_title(job):
    title=job.get('title','')
    if re.search(r'\bsummer\s+2027\b|\b2027\s+summer\b',job.get('description',''),re.I):
        # Some boards abbreviate the cohort in the title and state the full
        # year in the posting. Keep an explicit conflicting title year decisive.
        if not set(re.findall(r'\b20\d{2}\b',title))-{'2027'}:
            title=re.sub(r"\b(summer)\s*['’]27\b",r'\1 2027',title,flags=re.I)
    return title


def _published_summer_timetable(title, description):
    if not re.search(r'\bintern(?:ship)?\b',title,re.I):return False
    years=set(_SUMMER_TIMETABLE.findall(description))
    for match in _SUMMER_DATED_PROGRAM.finditer(description):
        first,last=match.groups()[:3],match.groups()[3:]
        try:
            start,end=(date(int(year),_PROGRAM_MONTHS[month.casefold()],int(day))
                       for month,day,year in (first,last))
        except ValueError:
            return False
        if start.month not in {5,6} or end.month not in {7,8}:return False
        years.update((str(start.year),str(end.year)))
    return years=={'2027'}


def _summer_2027(job):
    title=_internship_calendar_title(job)
    description=job.get('description','')
    title_years=set(re.findall(r'\b20\d{2}\b',title))
    seasons=set(re.findall(r'\b(winter|spring|summer|fall|autumn)\b',title,re.I))
    if seasons:
        # A title offering Spring or Summer and restrictions written only for
        # spring interns establish a choice between placements.
        if ({season.casefold() for season in seasons}=={'spring','summer'} and title_years=={'2027'}
                and re.search(r'\bspring\s+or\s+summer\s+2027\b',title,re.I)
                and re.search(r'\bspring interns? (?:should|must|need to)\b',description,re.I)
                and not re.search(r'\b(?:both|consecutive)\b[^.!?\n]{0,55}\b(?:spring|summer)\b'
                                  r'|\bspring\s+(?:and|through)\s+summer\b',description,re.I)):
            return True
        # A slash title can advertise separate cohorts. Require the employer's
        # explicit, separate session lengths and dates before choosing summer;
        # incidental summer prose or a combined placement cannot qualify.
        if ({s.casefold() for s in seasons}=={'spring','summer'}
                and re.search(r'\bspring\s*/\s*summer\s+2027\b',title,re.I)
                and set(re.findall(r'\b20[0-9]{2}\b',title))=={'2027'}
                and re.search(r'(?im)^[ \t]*Spring:[ \t]*(?:Around[ \t]+)?16[ \t]+weeks?[ \t]*\(January[ \t]*[-–][ \t]*April\)[ \t]*$',description)
                and re.search(r'(?im)^[ \t]*Summer:[ \t]*(?:Around[ \t]+)?12[ \t]+weeks?[ \t]*\(May[ \t]*[-–][ \t]*August\)[ \t]*$',description)
                and not re.search(r'(?:must|required|commit).{0,80}\bboth\b.{0,40}\bspring\b.{0,25}\bsummer\b',description,re.I|re.S)):
            return True
        # Title intent wins over a different program mentioned in body prose:
        # "Software Intern (2027 Start) - Winter" is not a summer posting.
        if {s.casefold() for s in seasons}!={'summer'} or title_years-{'2027'}:return False
        return title_years=={'2027'} or (
            not re.search(r"['’]\d{2}\b",title) and
            (_summer_cohort_years(description)=={'2027'} or _published_summer_timetable(title,description))
        )
    if title_years-{'2027'}:return False
    if re.search(r'\bsummer\s*2027\b|\b2027\s*summer\b',description,re.I):return True
    if (title_years=={'2027'} and re.search(r'\bintern(?:ship)?\b',title,re.I)
            and re.search(r'(?im)^[^\S\r\n]*our internship[^\S\r\n]*\r?\n\s*'
                          r'(?:kick[- ]start your career[^.!?\n]{0,100}?\bwith|join us for) '
                          r'(?:our|the [\w &.\'-]{1,80}) summer internship\b',description)
            and not re.search(r'\bsummer\s*20(?!27\b)\d{2}\b|\b20(?!27\b)\d{2}\s*summer\b',description,re.I)):
        return True
    if _summer_cohort_years(description)=={'2027'}:return True
    starts=_SUMMER_PROGRAM_START.search(description)
    if starts and {year for year in starts.groups() if year}=={'2027'}:return True
    if set(_SUMMER_PROGRAM_WINDOW.findall(description)) == {'2027'}:return True
    if _published_summer_timetable(title,description):return True
    # Some employers give the placement dates without a season label. A
    # yearless range needs the year in the posting title, never a feed tag.
    match=_SUMMER_INTERNSHIP_DATES.search(description)
    if not match:return False
    first_month, first_day, first_year, last_month, last_day, last_year = match.groups()
    dated_years = {year for year in (first_year, last_year) if year}
    if (dated_years or title_years) != {'2027'}:return False
    months={'may':5,'june':6,'july':7,'august':8}
    try:
        date(2027,months[first_month.lower()],int(first_day))
        date(2027,months[last_month.lower()],int(last_day))
    except ValueError:return False
    return True


def _check_required_technologies(description,facts):
    """Hold explicit prerequisites lacking evidence; silence never means no skill."""
    technologies={'Python':r'python','TypeScript':r'typescript','JavaScript':r'javascript',
                  'Rust':r'rust','Go':r'golang|(?-i:Go)(?=\s*(?:[.,/)]|and\b|or\b|programming\b|language\b|$))','Java':r'java',
                  'C':r'(?-i:C)(?![+#-])','C++':r'c\+\+','C#':r'c#',
                  'SQL':r'sql','Kubernetes':r'kubernetes','React':r'react','PyTorch':r'pytorch','TensorFlow':r'tensorflow'}
    skills=facts.get('skills',{}).get('value','')
    for clause in re.split(r'[;\n]|\.\s+',re.sub(r'<[^>]+>','\n',description)):
        if not re.search(r'\bmust (?:have|possess|know|be proficient|be experienced)|\brequires? (?:proficiency|experience|knowledge)|\b(?:proficiency|experience|knowledge)\b.{0,120}\b(?:is )?required\b',clause,re.I):continue
        if not re.search(r'\b(?:experience|proficiency|knowledge|fluency|skills?|expertise|know|proficient|experienced|familiarity)\b',clause,re.I):continue
        if re.search(r'\b(?:not required|no .{0,40}required|preferred|optional)\b',clause,re.I):continue
        present=lambda pattern,text:bool(re.search(r'(?<!\w)(?:'+pattern+r')(?!\w)',text,re.I))
        required=[name for name,pattern in technologies.items() if present(pattern,clause)]
        confirmed={s.strip().casefold() for s in skills.split(',')}
        supported=[name for name in required if name.casefold() in confirmed or present(technologies[name],skills)]
        slash_alternative = set(required)=={'C','C++'} and re.search(r'(?<!\w)(?:C\+\+\s*/\s*C|C\s*/\s*C\+\+)(?![\w+#])',clause,re.I)
        alternative=bool(slash_alternative or re.search(r'\bor\b|\bone of\b',clause,re.I)) and not re.search(r'\band\b',clause,re.I)
        missing=not supported if alternative else len(supported)<len(required)
        if required and missing:
            raise Blocked('technical_requirement_review','The posting explicitly requires '+', '.join(required)+'. Confirm supporting skills or review the prerequisite before applying.')


def employment_kind(job):
    """Classify the advertised job, never the applicant's past experience.

    Explicit title signals take precedence over board metadata and narrowly
    phrased descriptions. An incidental mention of interns is not a role type.
    """
    title=job.get('title','')
    intern=r'(?:intern(?:ships?)?|co[- ]?op)'
    part=r'\bpart[- ]?time\b'
    graduate=r'\bnew[- ]?grad(?:uate)?\b|\bearly[- ]career\b'
    metadata=str(job.get('employment_type') or '')
    desc=job.get('description','')
    if re.search(graduate,title,re.I):return 'new-grad'
    if re.search(part,title,re.I) or re.search(
            r'\b(?:[1-9]|[12]\d|3[0-4])\s*/?\s*(?:hours?|hrs?)'
            r'(?:\s*(?:/|per|a)\s*|\s+)(?:week|wk)\b', title, re.I):
        return 'part-time'
    if re.fullmatch(r'part[- ]?time',metadata,re.I):return 'part-time'
    if re.search(r'\b'+intern+r'\b',title,re.I) or re.fullmatch(intern,metadata,re.I):
        if re.search(r'(?im)^\s*(?:[-*•]\s*)?(?:hours|work schedule|time commitment):\s*'
                     r'(?:full[- ]?(?:time\s+)?or\s+)?part[- ]time\b'
                     r'|\bthis (?:internship (?:is|will be) part[- ]time|is a part[- ]time internship)\b'
                     r'|^\s*(?:[-*•]\s*)?duration:\s*\d{1,2}(?:\s*[-–]\s*\d{1,2})?'
                     r'\s*(?:weeks?|months?)\s*[,;]\s*part[- ]time(?=[ \t]*(?:$|[.(;]))',desc):
            return 'part-time'
        if re.search(r'\byear[- ]round internship\b[^.!?\n]{0,90}[,;]\s*part[- ]time'
                     r'(?:\s*\([^\n()]{1,40}\))?\s+(?:during|throughout) (?:the )?'
                     r'(?:academic year|school year|fall and spring semesters)\b',desc,re.I):
            return 'part-time'
        # A weekly availability floor is compatible with part-time work when
        # the employer also offers flexible scheduling and has no full-time requirement.
        if (not re.search(r'\bfull[- ]?time\b|\b(?:3[5-9]|4[0-9])\s+(?:hours?|hrs?)\s*(?:/|per|a)\s*week\b',
                          title+'\n'+desc,re.I)
                and re.sub(r'[-_ ]','',metadata.casefold())!='fulltime'
                and re.search(r'(?im)^\s*availability of at least (?:[1-9]|[12]\d|3[0-4]) hours per week\b',desc)
                and re.search(r'(?im)^\s*(?:paid )?internship with flexible scheduling[.!]?\s*$',desc)
                and not _summer_2027(job)):
            return 'part-time'
        return 'internship'
    if re.fullmatch(r'full[- ]?time',metadata,re.I):return 'new-grad'
    if job.get('source')=='simplify:internships':return 'internship'
    if re.search(r'\b(?:this|the) (?:role|position|opportunity) (?:is|will be) (?:an? )?'+intern+r'\b',desc,re.I):return 'internship'
    if re.search(r'\b(?:this|the) (?:role|position|opportunity) (?:is|will be) (?:a )?(?:'+part+r')',desc,re.I):return 'part-time'
    return 'new-grad'


SEASONLESS_SOURCES=('ash:','consider:','gh:','lv:','simplify:','portal:','tech-internships:')
SEASONLESS_IDENTITIES={'job-boards.greenhouse.io','jobs.lever.co'}


def listing_scope(job,s,*,metadata=False):
    title=job.get('title','')
    clean=re.sub(r"member of technical staff|technical staff", "",title,flags=re.I)
    if SENIOR.search(clean): raise Blocked("seniority_mismatch")
    kind=employment_kind(job);internship=kind=='internship'
    summer=_summer_2027(job)
    if metadata and not re.search(r'\b(winter|spring|summer|fall|autumn)\b',title,re.I):
        summer=summer or any(re.search(r'\bsummer\s*2027\b|\b2027\s*summer\b',str(term),re.I) for term in job.get('terms',[]))
    accepted=kind in s['seniority'] or internship and summer and 'summer-internship' in s['seniority']
    if (not accepted and metadata and internship and 'summer-internship' in s['seniority']
            and job.get('source','').startswith(SEASONLESS_SOURCES) and job.get('terms') in (None,[],['N/A'])
            and not re.search(r'\b(?:winter|spring|summer|fall|autumn|20(?!27\b)\d{2})\b|[’\']\d{2}\b',title,re.I)):
        # Lists and boards can omit the season from an exact requisition
        # (Simplify writes "N/A"). Admit it to the bounded public detail check.
        # The employer posting must still establish Summer 2027 before
        # eligibility can succeed.
        from .posting_inspection import needs_details
        from .util import application_identity
        from .workday_site import is_workday_url
        identity=application_identity(job.get('url',''))[0]
        exact=(identity=='ashby' and job.get('host')=='jobs.ashbyhq.com' or identity in SEASONLESS_IDENTITIES
               or is_workday_url(job.get('url','')))
        accepted=exact and needs_details(job)
    if not accepted:
        raise Blocked({'internship':'internship_out_of_scope','part-time':'parttime_out_of_scope','new-grad':'fulltime_out_of_scope'}[kind])
    if not _role_matches(job,s['roles'],metadata=metadata):raise Blocked('role_mismatch')
    return kind,summer


def eligible(job,s,facts):
    from .posting_inspection import needs_details
    kind,summer=listing_scope(job,s)
    if needs_details(job):raise Blocked('posting_details_required','Read the employer posting before evaluating eligibility and relevance')
    title=job.get("title",""); desc=job.get("description",""); location=job.get("location","")
    check_degree(job,facts)
    seasonal=facts.get("summer_2027_relocate",{}).get("value")=="Yes"
    locations=(s["summer_2027_locations"] if summer else s["school_locations"]) if seasonal else s["locations"]
    patterns=[LOCATIONS.get(l,re.escape(l)) for l in locations]
    # SF is a US location even when a posting uses only the city abbreviation.
    if 'United States' in locations:
        patterns.append(r'\bsf\b')
    # Some employer boards publish only the city in their display label and
    # identify the country separately. This can satisfy a nationwide search.
    countries=job.get('employment_countries')
    nationwide=('United States' in locations and isinstance(countries,(list,tuple)) and 'United States' in countries)
    remote_us=('Remote (US)' in locations and re.match(r'\s*remote\s*/\s*hybrid\b',location,re.I)
               and _REMOTE_US_HYBRID.search(desc))
    if not location or not (nationwide or remote_us or any(re.search(p,location,re.I) for p in patterns)):
        raise Blocked("location_mismatch")
    current=facts.get('location',{}).get('value','').strip()
    for requirement in _CURRENT_LOCALITY.finditer(desc):
        place=(requirement['based'] or requirement['in_place']).strip()
        if place.casefold().startswith('the '):place=place[4:]
        if re.search(r'\b(?:and|or|able|willing|relocate|by|before|during|when)\b',place,re.I):continue
        region=next((pattern for name,pattern in LOCATIONS.items() if name.casefold()==place.casefold()),None)
        if place.casefold()=='bay area':region=LOCATIONS['San Francisco Bay Area']
        matches_current=(re.search(region,current,re.I) if region
                         else re.match(re.escape(place)+r'(?=\s*(?:,|$))',current,re.I))
        if not matches_current:
            raise Blocked('current_location_review',f'This posting requires applicants to already be based in {place}')
    required=job.get("min_years")
    # An advertised team average describes the people mentoring the applicant.
    experience_text=TEAM_AVERAGE_EXPERIENCE.sub('',desc)
    matches=[int(m.group(1)) for m in YEARS.finditer(experience_text)]
    if matches: required=max([required or 0,*matches])
    allowed=min(s["max_years_required"],float(facts.get("professional_years",{}).get("value","0")))
    if required is not None and required>allowed: raise Blocked("experience_mismatch")
    milestones=explained_written_years(experience_text,facts)
    if (_additional_applicant_experience(experience_text)
            or any(not any(start<=m.start() and m.end()<=end for start,end in milestones)
                   for m in WRITTEN_YEARS.finditer(experience_text))):
        raise Blocked("ambiguous_experience","Written-out experience gate needs verification")
    if NO_SPONSOR.search(desc) and facts.get("needs_sponsorship",{}).get("value")!="No":
        raise Blocked("sponsorship_mismatch")
    if CITIZEN.search(desc) or US_CITIZEN_GATE.search(desc):
        if facts.get("us_person",{}).get("value")!="Yes": raise Blocked("citizenship_mismatch")
        citizenship=re.sub(r'[^a-z]','',facts.get('citizenship',{}).get('value','').casefold())
        confirmed_us=citizenship in {'us','usa','unitedstates','unitedstatesofamerica','uscitizen','unitedstatescitizen','citizenoftheunitedstates','americancitizen'}
        # A confirmed US citizen who confirmed clearance eligibility meets an
        # "obtain"/"eligibility" requirement, never one for a clearance held now.
        eligible_for_clearance=(confirmed_us and facts.get('clearance_eligible',{}).get('value')=='Yes'
                                and not ACTIVE_CLEARANCE.search(desc))
        if re.search(r'\bclearance\b',desc,re.I) and not eligible_for_clearance or US_CITIZEN_GATE.search(desc) and not confirmed_us:
            raise Blocked("citizenship_or_clearance_review")
    grad=facts.get("graduation",{}).get("value","")
    from .graduation import required
    required(desc,grad)
    if summer:
        _check_required_summer_dates(desc,facts)
    calendar_title=_internship_calendar_title(job)
    start=re.search(r"(winter|spring|summer|fall|autumn)\s*(\d{4})",calendar_title,re.I)
    reverse_start=re.search(r"(\d{4})\s*(winter|spring|summer|fall|autumn)",title,re.I) if not start else None
    if reverse_start:
        start=re.search(r"(winter|spring|summer|fall|autumn)\s*(\d{4})",reverse_start[2]+' '+reverse_start[1],re.I)
    if start:
        span={"winter":(1,3),"spring":(3,5),"summer":(5,8),"fall":(8,11),"autumn":(8,11)}[start.group(1).lower()]
        lo=f"{start[2]}-{span[0]:02d}"; hi=f"{start[2]}-{span[1]:02d}"
        earliest=facts.get("earliest_start",{}).get("value"); latest=facts.get("latest_start",{}).get("value")
        if kind=='new-grad' and facts.get('fulltime_start'):
            earliest=facts['fulltime_start']['value'][:7];latest=None
        if earliest and earliest>hi or latest and latest<lo: raise Blocked("start_window_mismatch")
    hourly=kind in {'internship','part-time'}
    floor=s["min_hourly_usd"] if hourly else s["min_annual_usd"]
    if floor:
        from .compensation import verified_pay_minimum
        minimum=verified_pay_minimum(job,"hour" if hourly else "year")
        if minimum is None: raise Blocked("compensation_unknown")
        if minimum<floor: raise Blocked("compensation_mismatch")
    # Every pipeline uses the same exact/alias company policy.
    norm=company_normalizer(s['company_aliases'])
    if norm(job["company"]) in {norm(x) for x in s["skip_companies"]+s["interview_companies"]}:
        raise Blocked("company_blocked")
    _check_required_technologies(desc,facts)
    score,evidence=fit_score(job,facts)
    if score<s["min_fit_score"]: raise Blocked("low_fit")
    return score,evidence
