from __future__ import annotations

import re

from .util import Blocked, digest
from .field_context import binding as contextual_binding, save_binding, present, field_context,validate_numeric
from .field_context import (APPLICANT_VIDEO_LINK, DESIRED_TOTAL_COMPENSATION, EMPLOYEE_REFERRAL_FOLLOWUP, FLEXIBLE_START_CHOICES, OFFICE_COMMUTE, SENSITIVE_IDENTITY,
                            availability_conflict, protected_from_model, requires_application_approval,
                            model_derivable)
from .answer_context import GENERIC_WORK_COUNTRY, employment_country_question, work_country_location, us_city_location

# Bump when deterministic resolution changes so unattempted holds can recheck.
AUTOMATIC_ANSWER_VERSION=47
PRIMARY_WORK_LOCATION = re.compile(r'where will you primarily be working from if hired[? *]*', re.I)
INDUSTRY_YEARS_QUESTION = re.compile(r'how many years of industry experience do you have[? *]*', re.I)
WRITING_SOURCE_VERSION = 4
STUDENT_QUESTION=re.compile(r'(?:still student|are you (?:currently |still )?a student)[? *]*',re.I)

# These mappings authorize exact values only. Unknown wording is queued, never guessed.
RULES = [
    (r"^first and last legal name\*?$", "full_name"),
    (r"^(?:what is|please (?:enter|provide|state)) your full legal name(?: as it appears on your government[- ]issued id)?[?:]?\*?$", "full_name"),
    (r"^(full |legal |full legal )?name\*?$", "full_name"),
    (r"^(legal )?first name\*?$", "first_name"), (r"^(legal )?last name\*?$", "last_name"),
    (r"^preferred (first )?name\*?$", "preferred_name"),
    (r"^e-?mail( address)?\*?$", "email"), (r"^(?:phone|mobile(?: phone)?)(?: number)?\*?$", "phone"),
    (r"^(current |your )?location( \(city\))?\*?$", "location"), (r"^city\*?$", "city"),
    (r"^(?:full )?(?:legal )?name in (?:your )?native language( \(if applicable\))?\*?$", "native_name"),
    (r"^state\*?$", "state"), (r"^(zip|zip code|postal code)\*?$", "postal_code"),
    (r"^(street address|address line 1)\*?$", "street"), (r"^country( of residence)?\*?$", "country"),
    (r"^linkedin( profile)?( url| link)?\*?$", "linkedin"), (r"^github( profile)?( url| link)?\*?$", "github"),
    (r"^(?:what is )?your github (?:username|user name|handle)\??\*?$", "github"),
    (r"^(website|personal website|portfolio)( url| link)?\*?$", "website"),
    (r"^(school|university|college|school name|university name|school (?:or|/) university|college\s*/\s*university|university\s*/\s*college)\*?$", "school"),
    (r"^(major|field of study|discipline|discipline\s*/\s*field of study)\*?$", "major"), (r"^(cumulative )?gpa\*?$", "gpa"),
    (r"^(expected |anticipated )?graduation( date| semester| term| season| month| year| month\s*/\s*year| month and year)?\*?$", "graduation"),
    (r"^are you (legally )?authorized to work in (the )?(united states|us|u\.s\.)\??\*?$", "work_authorized_us"),
    (r"^do you currently have legal (?:united states|us|u\.s\.?) work authorization$", "work_authorized_us"),
    (r"^will you( now or in the future)? require( visa)? sponsorship( now or in the future)?\??\*?$", "needs_sponsorship"),
    (r"^do you( now or in the future)? require( visa)? sponsorship\??\*?$", "needs_sponsorship"),
    (r"^do you have unrestricted work authorization\??\*?$", "unrestricted_authorization"),
    (r"^country of citizenship\*?$", "citizenship"),
    (r"^are you a us person\??\*?$", "us_person"),
    (r"^(gender|gender identity)\*?$", "gender"),
    (r"^race(?:\s*/\s*ethnicity)?(?: \(select all that apply\))?\*?$", "race"),
    (r"^veteran status\*?$", "veteran"),
    (r"^(?:disability status|i have a disability \(physical or non-physical\))\*?$", "disability"),
    (r"^(desired salary|salary expectations|desired compensation)\*?$", "salary"),
    (r"^notice period\*?$", "notice_period"),
]
RESTRICTED_WORK = (r"do not use (?:ai|artificial intelligence)|don.t use ai|without (?:ai|artificial intelligence)|graded (?:test|work|assessment)|solve this|coding challenge"
                   r"|\bnot\s+(?:been\s+)?(?:filled\s+out|completed|written|prepared)\b[^.!?\n]{0,180}\b(?:artificial\s+intelligence|ai)\b"
                   r"|\bapplication requirement:\s*(?:write|implement|solve)\s+(?:a|an|the)\s+(?:program|function|algorithm)\b"
                   r"|\bapplication\s+is\s+submitted\s+directly\s+by\s+(?:the\s+)?applicant\b")
AI_WRITING = (r"(?:ai|artificial\s+intelligence)(?:[-\s\u2010-\u2015]+(?:generated|assisted))?\s+"
              r"(?:applications?|answers?|responses?|submissions?)\b")
APPLICANT_AI_AVOIDANCE = (r"\b(?:rather\s+than|instead\s+of)\s+(?:(?:using|submitting|providing)\s+)?"+AI_WRITING
                          +r"|\b(?:avoid|refrain\s+from)\s+(?:(?:using|submitting|providing)\s+)?"+AI_WRITING)
APPLICANT_AI_MATERIALS = (r"\b(?:avoid|refrain\s+from)\s+using\s+(?:ai|artificial\s+intelligence)"
                          r"(?:[-\s]+powered)?\b[^.!?\n]{0,125}\bto\s+(?:generate|write|draft|prepare)\s+"
                          r"(?:(?:your|a|the)\s+)?(?:cv|r[eé]sum[eé]|cover\s+letter|writing\s+sample)\b")
AI_AUTHORING_ACTION = r"(?:generate|write|draft|prepare|(?:assist|help)\s+with)"
APPLICANT_AI_PASSIVE_RESTRICTION = (
    r"\b(?:ai|artificial\s+intelligence)(?:\s+tools?)?"
    r"(?:\s+(?:may|can)\s+be\s+used\s+[^.!?;]{1,160}?\bbut)?"
    r"\s+(?:must\s+not|should\s+not|may\s+not|cannot|can['’]t)\s+be\s+used\s+to\s+"
    + AI_AUTHORING_ACTION + r"(?:\s+or\s+" + AI_AUTHORING_ACTION + r")?"
    r"\s+(?:(?:your|a|the)\s+)?(?:submitted\s+(?:content|materials?|answers?|responses?)"
    r"|application\s+(?:materials?|answers?|responses?)|cv|r[eé]sum[eé]|cover\s+letter|writing\s+sample)\b"
)
# Question labels remain deliberately strict. Posting prose can describe
# proving that software works without asking the applicant for a proof.
REFUSE = re.compile(RESTRICTED_WORK+'|'+APPLICANT_AI_AVOIDANCE+r"|prove that",re.I)
PROOF_INSTRUCTION = (r"(?:^|[\n.!?:;]\s*)(?:[-*•]\s*)?(?:(?:please|can you|could you)\s+)?"
                     r"(?:using [^.!?\n]{1,100},\s*)?prove that\b"
                     r"|\b(?:please|your task is to|you (?:must|are asked to|are required to))\s+prove that\b")
PAGE_REFUSE = re.compile(RESTRICTED_WORK
                        +'|'+APPLICANT_AI_AVOIDANCE
                        +'|'+APPLICANT_AI_MATERIALS
                        +'|'+APPLICANT_AI_PASSIVE_RESTRICTION
                        +r"|\b(?:must not|should not|may not|cannot|can.t|not to) use (?:ai|artificial intelligence)\b"
                        +r"|\b(?:do not|don.t) (?:allow|permit) (?:the use of )?(?:ai|artificial intelligence)(?:[- ](?:generated|assisted))?\b"
                        +r"|\b(?:ai|artificial intelligence)[- ](?:generated|assisted) (?:applications?|answers?|responses?|submissions?) (?:are|is) (?:not allowed|prohibited|forbidden)\b"
                        +'|'+PROOF_INSTRUCTION,re.I)
MANUAL_WORK_GUARD_VERSION = 4


def page_requires_manual_work(text):
    for match in PAGE_REFUSE.finditer(text):
        # This standard employer disclosure describes the employer's own AI
        # processing. It grants no exception to applicant-facing restrictions
        # elsewhere on the page, or to the strict question-label check.
        employer_notice=(re.fullmatch(r'(?:do not|don.t) use (?:ai|artificial intelligence)',match.group(),re.I)
                         and re.search(r'(?:^|[\n.!?;:])\s*(?:we|our (?:company|organization))\s*$',text[max(0,match.start()-80):match.start()],re.I)
                         and re.match(r"\s+to infer (?:(?:your|candidates['’]?|applicants['’]?)\s+)?(?:emotions|sensitive traits)\b",text[match.end():match.end()+140],re.I))
        # A third-person description of problem review is not an instruction
        # to solve a problem in this application. Actual prompts stay strict.
        review_description=(match.group().casefold()=='solve this'
                            and re.search(r'\b(?:can|could|would) (?:a|an|another) (?:skilled |experienced )?'
                                          r'(?:engineer|developer|reviewer)\s*$',text[max(0,match.start()-80):match.start()],re.I)
                            and re.match(r'\s+with only the (?:given|provided) context\?',
                                         text[match.end():match.end()+60],re.I))
        if not employer_notice and not review_description:return True
    return False


AI_RESTRICTION_QUOTE=re.compile(r"[^.?!\n]{0,160}(?:"+RESTRICTED_WORK.split('|graded',1)[0]+'|'+APPLICANT_AI_AVOIDANCE+'|'+APPLICANT_AI_MATERIALS
                               +'|'+APPLICANT_AI_PASSIVE_RESTRICTION+r"|\b(?:must not|should not|may not|cannot|can.t|not to) use (?:ai|artificial intelligence)\b"
                               +r"|\bwithout (?:using |the use of )?(?:ai|artificial intelligence)\b)[^.?!\n]{0,80}[.?!)]?",re.I)


def manual_work_detail(text):
    """Explain a manual-work stop in the employer's own words (bounded)."""
    quote=AI_RESTRICTION_QUOTE.search(text or '')
    if quote:
        excerpt=' '.join(quote.group().split())[:240]
        return 'The employer asks applicants to write their answers without AI ("'+excerpt+'"). Write and submit this one yourself.'
    return 'The employer asks for a test, assessment or proof that only you can provide. Complete it yourself.'


def field_key(label):
    # A request to list the technical stack is not a self-assessed proficiency
    # rating merely because its explanatory sentence contains "proficient".
    if re.match(r'^what are your strongest programming languages and technical areas\?',label.strip(),re.I):return 'skills'
    if re.search(r'\b(?:hispanic|latino)\b',label,re.I):return 'hispanic_latino'
    if re.search(r'currently.*(?:hold|have).*temporary.*(?:work|employment).*authoriz',label,re.I):return 'temporary_work_authorization'
    if re.search(r'(?:programming|program analysis).*proficien|proficien.*(?:programming|program analysis)',label,re.I):return 'programming_proficiency'
    if re.search(r'currently own,? operate,? or provide services.*business or organization',label,re.I):return 'outside_business_activity'
    if re.search(r'describe the nature of the activity.*your role.*overlap',label,re.I):return 'business_activity_details'
    if (re.search(r'(?:store|process).*data.*(?:considering|consideration|eligibility).*application.*employment',label,re.I)
            and not re.search(r'marketing|advertis|sell|sale|third.part',label,re.I)):return 'recruitment_data_consent'
    if (re.search(r'consent.{0,80}(?:collect|stor|process).{0,120}(?:demographic|self.identif|voluntary.{0,20}survey)',label,re.I)
            and not re.search(r'marketing|advertis|sell|sale|third.part',label,re.I)):return 'demographic_data_consent'
    if re.search(r'(?:personal|familial) relationships?.{0,300}outside business activit',label,re.I|re.S):return 'conflict_disclosures'
    if re.search(r'government official.{0,400}(?:hold|held|referred|recommended|related)',label,re.I|re.S):return 'government_official'
    # Politically exposed person (PEP) declarations ask the same thing.
    if re.search(r'entrusted with (?:a )?(?:prominent )?(?:public )?(?:position|function)|politically exposed|family member of (?:someone|a person) holding such a position',label,re.I):return 'government_official'
    label=" ".join(label.strip().casefold().split()).rstrip(" *✱?:")
    if DESIRED_TOTAL_COMPENSATION.fullmatch(label):return 'salary'
    if re.fullmatch(r'do you have experience (?:working directly with (?:customers|clients) or (?:in )?business development|in business development or working directly with (?:customers|clients))',label):
        return 'customer_or_business_development_experience'
    if re.fullmatch(r'are you subject to (?:any |an? )?(?:restrictive covenants?(?: or non[- ]?compete agreements?)?|non[- ]?compete agreements?)'
                    r'(?: that (?:might|could|would) (?:prevent|prohibit|restrict) you from (?:working for|joining) [\w .’&-]+)?',label):
        return 'employment_restrictions'
    if (re.fullmatch(r'are you prohibited or limited in (?:the |your )?performance of any job duties for (?:a|any) company by any restrictive covenants'
                     r' not to compete,? confidentiality agreements,? or any other contractual obligations',label)
            or re.fullmatch(r'are you subject to any agreements with any current or former employers or third parties \(such as non.competition,?'
                            r' non.solicitation,? (?:or )?confidentiality agreements\) that (?:might|could|would) restrict your ability to work for [\w .’&-]+',label)
            or re.fullmatch(r'are you subject to any non.compete or non.solicitation agreements with your current or most recent employer'
                            r' (?:which|that) would restrict your ability to perform the job for which you are applying',label)):
        # Patent/IP-assignment obligations are a different question (below).
        return 'employment_restrictions'
    if re.fullmatch(r'are you bound by any confidentiality,? non.disclosure,? non.compete,? or patent agreements or any other employment agreements'
                    r' or obligations limiting your work or requiring you to obtain approvals from or assign intellectual property to a current or former employer',label):
        return 'ip_assignment_obligations'
    if (re.fullmatch(r'do you (?:currently )?have any (?:outstanding )?offers(?: from other (?:firms|companies))? or (?:offer )?deadlines(?: (?:that )?we should be aware of)?',label)
            or re.fullmatch(r'do you have any offer deadlines(?: that)? we should be aware of',label)
            or re.fullmatch(r'do you currently have an offer\? if so,? what is your deadline to make a decision(?: by)?',label)
            or re.fullmatch(r'do you have an active offer deadline or another recruiting.process deadline we should be aware of\?'
                            r' if yes,? please share the deadline date and any relevant context\.?',label)):
        return 'outstanding_offers'
    if re.fullmatch(r"are you interested in (?:our |the )?women[’']?s [\w .-]{0,40}program",label):return 'women_program_interest'
    if re.fullmatch(r'are you (?:eligible|able) to obtain(?: and maintain)? an? (?:u\.?s\.? |united states )?(?:government |security |federal )*clearance'
                    r'(?: \(requires u\.?s\.? citizenship\))?',label):return 'clearance_eligible'
    if re.fullmatch(r'(?:do you (?:currently )?(?:hold|possess)|have you got) an? active (?:u\.?s\.? |united states )?top secret security clearance',label):return 'active_top_secret'
    if re.fullmatch(r'(?:ideal start date(?: in office)?|(?:available )?internship start date)',label):return 'internship_start'
    if (re.fullmatch(r'(?:what is your |your )?(?:earliest preferred|ideal|preferred) start[- ]date(?: if (?:hired|offered (?:a|the) (?:position|role)))?',label)
            or re.fullmatch(r'if offered (?:a|the) (?:position|role),? what is your (?:ideal|earliest|preferred) start[- ]date',label)):
        return 'internship_start'
    if re.fullmatch(r'(?:ideal end date|(?:available )?internship end date)',label):return 'internship_end'
    if re.fullmatch(r'(?:sat (?:total )?score|provide your best result on sat|what (?:is|was) your sat (?:total )?score)',label):return 'sat_score'
    if re.fullmatch(r'(?:sat superscore|what (?:is|was) your sat superscore)',label):return 'sat_superscore'
    if label=='linkedin profile (www.linkedin.com/in/yourinfo)':return 'linkedin'
    if label=='desired hourly rate':return 'salary'
    if re.fullmatch(r"please select your gpa range based on a 4\.0 scale\. if you['’]re on a 5\.0 scale, please adjust to a 4\.0 scale\.?",label):return 'gpa'
    if label=='if you are currently enrolled in or have graduated from a university within the past 24 months, what is your current or final gpa':return 'gpa'
    date_format=r'\? please answer in mm/yyyy format(?: \(e\.g\. \d{2}/\d{4}\))?'
    if re.fullmatch(r'when did you begin your current degree program'+date_format,label):return 'college_start'
    if re.fullmatch(r'when do you expect to complete your current degree program'+date_format,label):return 'graduation'
    if re.fullmatch(r'are you (?:currently )?registered with finra',label):return 'finra_registered'
    if re.fullmatch(r'(?:are you actively maintaining|do you (?:actively )?(?:hold|maintain)) (?:any )?securities licenses',label):return 'securities_licenses'
    if re.fullmatch(r'(?:alternate|alternative|secondary|additional|other|backup) e-?mail(?: address)?',label):return 'alternate_email'
    if re.fullmatch(r'(?:at the time of application,? )?are you (?:18\+ years of age|18 or older|at least 18 years (?:old|of age))',label):return 'over_18'
    if re.fullmatch(r'are you 18 years or older(?:\? if you are under 18, hire is subject to verification that you are of minimum and legal age\.?)?',label):return 'over_18'
    if re.fullmatch(r'are you willing and able to work nights and weekends',label):return 'nights_weekends'
    if re.fullmatch(r'do you have experience working with robots',label):return 'robots_experience'
    if re.fullmatch(r'have you worked with humanoids',label):return 'humanoids_experience'
    if re.match(r'when will you be available to work as a full.time,? permanent employee\?',label):return 'fulltime_start'
    if re.fullmatch(r'if offered a full.time position upon graduation,? what is your earliest available start date',label):return 'fulltime_start'
    if re.fullmatch(r'if given a return offer(?: \(not guaranteed\))?,? what year would you be able to start',label):return 'fulltime_start'
    if re.fullmatch(r'(?:earliest (?:available )?start(?: date)?|available start date|start date availability)',label):return 'earliest_start'
    if re.fullmatch(r'what is the earliest date you are available to start (?:this|the) (?:position|role|job)',label):return 'earliest_start'
    if re.search(r'\bhigh school\b',label):
        # "Month and year" asks for the confirmed month, not only its year.
        if re.search(r'graduat',label) and re.search(r'\bmonth\b',label) and re.search(r'\byear\b',label):return 'high_school_graduation'
        if re.search(r'graduat',label) and re.search(r'\byear\b',label):return 'high_school_graduation_year'
        if re.fullmatch(r'when did you graduate from high school|high school graduation(?: date)?',label):return 'high_school_graduation'
        return 'high_school' if not re.search(r'gpa|grade|year|date|graduat|degree|diploma',label) else None
    for pattern,key in RULES:
        if re.fullmatch(pattern,label): return key
    if re.fullmatch(r'(?:phone )?(?:country|dial|calling) code|country phone code|country\s*/\s*territory phone code',label):return 'phone'
    if re.fullmatch(r'(?:phone|telephone)(?: number| device)? type',label):return 'phone_type'
    if label=='consent to receiving text messages':return 'sms'
    if (re.fullmatch(r'where are you (?:currently )?(?:located|based|living)',label)
            or re.fullmatch(r'what city are you currently located in(?:\?\s*\(mandatory\))?',label)
            or PRIMARY_WORK_LOCATION.fullmatch(label)):
        return 'location'
    if re.fullmatch(r'(?:please )?(?:select|indicate|enter) the country where you (?:currently )?(?:reside|live)\.?',label):return 'country'
    if re.fullmatch(r'(?:what are your |your )?(?:personal |preferred )?pronouns?|what pronouns do you (?:use|prefer|go by)',label):return 'pronouns'
    if re.fullmatch(r'we care about addressing everyone correctly\. add your personal pronouns below to share with the hiring team\.',label):return 'pronouns'
    # Applicants often misspell it "pronounciation"; it is never the pronouns question.
    if re.fullmatch(r'(?:(?:your |legal |preferred )?name )?prono?unciation(?: of your name)?|(?:how (?:do|should) (?:we|you|i) (?:pronounce|say) your name)',label):return 'name_pronunciation'
    if re.fullmatch(r"we care about addressing everyone correctly\. to help us get it right, please write out how your name is pronounced phonetically to share with the hiring team\.",label):return 'name_pronunciation'
    # Only the generic question; a named destination stays a separate decision.
    if re.fullmatch(r'(?:are you )?(?:willing|open)(?: and able)? to relocat(?:e|ion)(?: for (?:this|the) (?:role|position|job|internship))?',label):return 'relocate'
    if re.fullmatch(r'what is your gender(?: identity)?',label):return 'gender'
    if re.fullmatch(r'how would you describe your gender identity',label):return 'gender'
    if re.fullmatch(r'what is your (?:cumulative )?gpa|(?:cumulative )?gpa \(undergraduate\)|undergraduate (?:cumulative )?gpa',label):return 'gpa'
    if re.fullmatch(r'what is your (?:race or ethnicity|race|ethnicity)',label):return 'race'
    if re.fullmatch(r'what is your disability status',label):return 'disability'
    if re.fullmatch(r"(?:what is your )?(?:military|(?:protected )?veteran(?:['’]s)?) status",label):return 'veteran'
    if re.fullmatch(r'(?:please indicate |what is )?your (?:(?:desired|expected) )?hourly (?:rate|pay)(?: requirement| expectation| range)?(?: for this internship)?',label):return 'salary'
    # A combined residence field needs the confirmed location, not only its
    # state component. Keep office preferences separate from current residence.
    if (re.search(r'\bcity\s*(?:and|/|,)\s*(?:state|province)\b',label)
            and (re.fullmatch(r'(?:current |home )?city\s*(?:and|/|,)\s*(?:state|province)',label)
                 or re.search(r'\b(?:reside|live|living|residence)\b',label))):return 'location'
    if re.search(r'(?:which|what|indicate|select|enter).*(?:\bstate\b|province).*(?:resid|live)',label):return 'state'
    if re.search(r'(?:zip|postal) code.*(?:primary residence|home|address)',label):return 'postal_code'
    if re.search(r'confirm.*availability.*summer\s*2027',label):return 'summer_2027_available'
    if re.search(r"(?:which|what).*(?:college|university|school).*(?:attend|enroll)|name of (?:your |the )?(?:college|university|school)",label):return 'school'
    if re.fullmatch(r'(?:please )?select (?:a |your )?(?:university or college|college or university)',label):return 'school'
    if re.fullmatch(r'current (?:school or university|university or school)',label):return 'school'
    if re.fullmatch(r"(?:current |pursuing |academic )?degree(?: type)?",label):return 'degree'
    if re.search(r'\bdegree\b.*\b(?:currently pursuing|pursuing|working (?:toward|towards|on))\b',label) and not re.search(r'completed|earned|obtained',label):return 'degree'
    if re.search(r'when.*(?:expect|plan).*graduat|(?:expected|anticipated).*graduation|what year.*graduat|^when (?:do|will) you graduate$',label):return 'graduation'
    if 'highest' in label and re.search(r'education|degree',label):return 'highest_completed_degree'
    if re.search(r'(?:will|do).*(?:require|need).*sponsor|(?:require|need).*employment visa',label):return 'needs_sponsorship'
    if re.search(r'(?:authorized|eligible|authorization).*(?:work|employment).*(?:united states|u\.s\.|\bus\b)',label):return 'work_authorized_us'
    if re.search(r'currently located.*(?:office|on.site|in.person)',label):return None
    if (re.search(r'\b(?:office|on.?site|in.person|hybrid|headquarters|hq)\b',label)
            and re.search(r'\b(?:are you|is that|is this) (?:ok|okay|fine|comfortable) with (?:this|that|the) (?:requirement|arrangement|schedule|expectation)',label)):
        return 'onsite'
    if re.search(r'(?:open|willing|comfortable).*(?:in.person|on.?site|in office)|^i understand that this position requires me to work on.site|(?:can|able to).*work (?:from|at|in).*(?:office|headquarters|\bhq\b)',label):return 'onsite'
    if 'office' in label and re.search(r'willing and able to accommodate this work environment',label):return 'onsite'
    return None


def category(label):
    if re.search(r'\b(?:description|overview|summary)\b.{0,60}\b(?:projects?|work (?:you|that you))\b',label,re.I):return 'project'
    if re.search(r"^what is your (?:prior |previous |relevant )?experience (?:with|in|related to)\b",label.strip(),re.I):return 'experience'
    if re.search(r'what qualities.{0,150}(?:great|successful).{0,180}(?:how|skills|experiences)|(?:how|why).{0,100}(?:skills|experiences|background).{0,100}(?:best|good|strong|ideal) candidate',label,re.I):return 'experience'
    if re.search(r'what (?:are you )?(?:most )?excited (?:to|about)',label,re.I):return 'motivation'
    if re.search(r"why (?:do you want|are you interested|this (?:role|company))|what interests you|what (?:excites|motivates) you|what excites you|why are you excited|what makes you (?:excited|interested)|why.{0,50}(?:work|join)|why.{0,30}(?:choose|chose)|(?:professional|career|short.term) (?:goals|plans|aspirations)",label,re.I):return "motivation"
    if re.search(r"(?:tell|describe|share).{0,25}(?:project|something you (?:built|created))",label,re.I):return "project"
    if re.search(r"(?:tell us about yourself|summarize your (?:background|experience)|describe your (?:background|experience)|describe your prior experience)",label,re.I):return "experience"
    return None


def _option_value(key, value, options, context=None):
    if key=='fulltime_start' and re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
        return _option_value('graduation',value[:7],options,context)
    if key is None and value in options:
        if options.count(value)!=1:raise Blocked('option_mismatch')
        return value
    normalize=lambda v:re.sub(r"[^a-z0-9]", "", re.sub(r"\bdon['’]t\b",'do not',v.casefold()))
    if key=='programming_proficiency' and value in {'Beginner','Intermediate','Advanced','Expert'}:
        matches=[x for x in options if re.match(re.escape(value)+r'(?:\b|/)',x,re.I)]
        if len(matches)!=1:raise Blocked('option_mismatch')
        return matches[0]
    if key=='earliest_start' and re.fullmatch(r'\d{4}-\d{2}',value):
        import calendar
        year,month=value.split('-');number=int(month)
        if not 1<=number<=12:raise Blocked('option_mismatch')
        # Preserve the confirmed month, without inventing a day or a wider window.
        names=(calendar.month_name[number],calendar.month_abbr[number])
        exact={normalize(value),*(normalize(name+year) for name in names),
               *(normalize(year+name) for name in names)}
        matches=[option for option in options if normalize(option) in exact]
        if len(matches)!=1:raise Blocked('option_mismatch')
        return matches[0]
    if key=='gpa' and re.fullmatch(r'\d+(?:\.\d+)?(?:\s*/\s*4(?:\.0+)?)?',value):
        from decimal import Decimal
        score=Decimal(value.split('/')[0].strip());matches=[]
        if not 0<=score<=4:raise Blocked('option_mismatch')
        for option in options:
            text=option.strip().casefold()
            if re.fullmatch(r'\d+(?:\.\d+)?',text) and Decimal(text)==score:matches.append(option)
            interval=re.fullmatch(r'(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)',text)
            cutoff=re.fullmatch(r'(\d+(?:\.\d+)?)\s+or\s+(higher|below|lower)',text)
            if interval:
                lo,hi=sorted(Decimal(x) for x in interval.groups())
                if lo<=score<=hi:matches.append(option)
            elif cutoff:
                point=Decimal(cutoff[1])
                if (score>=point if cutoff[2]=='higher' else score<=point):matches.append(option)
        if matches:
            if len(matches)!=1:raise Blocked('option_mismatch')
            return matches[0]
        # A list of evenly spaced point values (4.00, 3.95, ...) that skips the
        # exact GPA: choose the nearest value below it, which never overstates.
        points=sorted({Decimal(o.strip()) for o in options if re.fullmatch(r'\d\.\d{1,2}',o.strip())})
        steps={b-a for a,b in zip(points,points[1:])}
        if len(points)>=5 and len(steps)==1 and next(iter(steps))<=Decimal('0.1') and points[0]<score<points[-1]:
            below=max(point for point in points if point<=score)
            chosen=[o for o in options if re.fullmatch(r'\d\.\d{1,2}',o.strip()) and Decimal(o.strip())==below]
            if len(chosen)==1:return chosen[0]
    if key in {'sat_score','sat_superscore'} and re.fullmatch(r'\d{3,4}',value):
        score=int(value);matches=[]
        for option in options:
            text=' '.join(option.split()).casefold()
            exact=re.fullmatch(r'(\d{3,4})(?:\s*(?:/|out of)\s*1600)?',text)
            interval=re.fullmatch(r'(\d{3,4})\s*[-–]\s*(\d{3,4})',text)
            if exact and int(exact[1])==score or interval and int(interval[1])<=score<=int(interval[2]):matches.append(option)
        if len(matches)==1:return matches[0]
        if matches:raise Blocked('option_mismatch')
    if key in {'college_start','graduation'}:
        import calendar
        months={normalize(name):i for i,name in enumerate(calendar.month_name) if i}
        month=months.get(normalize(value))
        if month:
            choices={normalize(value),normalize(calendar.month_abbr[month]),str(month),f'{month:02d}'}
            matches=[x for x in options if normalize(x) in choices]
            if not matches:
                abbr=calendar.month_abbr[month].casefold()
                grouped=[x for x in options if re.fullmatch(r'[a-z]+\.?(?:\s*(?:/|,|or|&)\s*[a-z]+\.?)+',x.strip().casefold())
                         and abbr in {part.strip(' .')[:3] for part in re.split(r'/|,|\bor\b|&',x.casefold())}]
                matches=grouped
            if len(matches)!=1:raise Blocked('option_mismatch')
            return matches[0]
    aliases={
        'degree':{'bs':{"bachelor", "bachelors", "bachelorsdegree", "bachelorofscience", "bachelorofsciencebs", "bachelorsdegreebaorbs", "undergraduate"},
                  'ms':{"master", "masters", "mastersdegree", "masterofscience"}},
        'country':{'unitedstates':{"us", "usa", "unitedstatesofamerica","unitedstates1"}},
        'state':{'ca':{'california','californiaunitedstates','californiausa'},
                 'california':{'ca','californiaunitedstates','californiausa'}},
        'major':{'electricalengineeringandcomputersciences':{'electricalengineeringandcomputerscience'}},
        'phone_type':{'mobile':{'cell','cellular','mobilephone','homecellular','cellpersonal'},'landline':{'home','homephone','homelandline'}},
        'pronouns':{'hehim':{'hehimhis'},'sheher':{'sheherhers'},'theythem':{'theythemtheirs'}},
        'location':{'berkeleyca':{'berkeleycaliforniaunitedstates','berkeleycaunitedstates','berkeleycalifornia','berkeleycausa'}},
        'citizenship':{'unitedstates':{"us", "usa", "unitedstatesofamerica"}},
        'school':{'universityofcaliforniaberkeley':{"ucberkeley","universitycaliforniaberkeley"},'universitycaliforniaberkeley':{"ucberkeley","universityofcaliforniaberkeley"}},
        'disability':{'noidonothaveadisabilityandhavenothadoneinthepast':{'noidonothaveadisability'},
                      'noidonothaveadisabilityorhavehadoneinthepast':{'noidonothaveadisability'}},
        'veteran':{'iamnotaveteran':{'iamnotaprotectedveteran'},'notaveteran':{'iamnotaprotectedveteran'}},
        'sms':{'yes':{'yesiconsenttoreceivingtextmessages'},'no':{'noidonotconsenttoreceivingtextmessages'}},
        'onsite':{'yes':{'yesiamableandwillingtoworkintheofficelocationlistedinthejobdescription'},
                  'no':{'noiamunableandorunwillingtoworkintheofficelocationlistedinthejobdescription'}},
    }
    if key=='graduation' and re.fullmatch(r'\d{4}-\d{2}',value):
        import calendar
        year,month=value.split('-');season='Spring' if 3<=int(month)<=5 else 'Summer' if 6<=int(month)<=8 else 'Fall' if 9<=int(month)<=11 else 'Winter'
        names=(calendar.month_name[int(month)],calendar.month_abbr[int(month)])
        supported={normalize(season+year),normalize(year+season),year,year+month,month+year,
                   *(normalize(name+year) for name in names),*(normalize(year+name) for name in names)}
        seasonal=[x for x in options if normalize(x) in supported]
        if len(seasonal)==1:return seasonal[0]
        # Month-range buckets: "May - Aug 2028", "January 2028 - July 2028".
        months={name:i for i,name in enumerate(('jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'),1)}
        month_name=r'(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?'
        ranges=[]
        for option in options:
            bucket=re.fullmatch(month_name+r'(?:\s+(\d{4}))?\s*(?:[-–—]|to|through)\s*'+month_name+r'\s+(\d{4})',option.strip(),re.I)
            if not bucket:continue
            first,first_year,last,last_year=bucket.groups()
            start=f'{first_year or last_year}-{months[first.casefold()]:02d}';end=f'{last_year}-{months[last.casefold()]:02d}'
            if start<=end and start<=value<=end:ranges.append(option)
        if len(ranges)==1:return ranges[0]
    if key in {'high_school_graduation','graduation'} and re.fullmatch(r'\d{4}-\d{2}',value):
        # Season buckets ("Spring/Summer 2025") and bare years ("2025").
        year,month=int(value[:4]),int(value[5:])
        seasons={'spring':{3,4,5},'summer':{6,7,8},'fall':{9,10,11},'autumn':{9,10,11},'winter':{12,1,2}}
        bucketed=[]
        for option in options:
            bucket=re.fullmatch(r'((?:spring|summer|fall|autumn|winter)(?:\s*/\s*(?:spring|summer|fall|autumn|winter))*)\s+(\d{4})',option.strip(),re.I)
            if bucket and int(bucket[2])==year and any(month in seasons[s.strip().casefold()] for s in bucket[1].split('/')):
                bucketed.append(option)
        if len(bucketed)==1:return bucketed[0]
        if key=='high_school_graduation':
            years=[o for o in options if o.strip()==str(year)]
            if len(years)==1:return years[0]
    allowed={normalize(value)}|aliases.get(key,{}).get(normalize(value),set())
    if value in ('Yes','No'):
        matches=[x for x in options if normalize(x) in allowed]
        if not matches and key=='worked_outside_resume' and value=='No':
            from .util import company_normalizer
            normal=company_normalizer({})
            company=normal((context or {}).get('company',''))
            mentioned=lambda name:employer_mentioned(name,(context or {}).get('company',''))
            prior=(context or {}).get('_prior_employers')
            def names_employer(text):
                # "SpaceXSI, SpaceX, xAI, X, or Twitter": the employer must be
                # listed and no listed organization may be a prior employer.
                names=[n.strip(' .') for n in re.split(r',|\bor\b|\band\b|/',text) if n.strip(' .')]
                # Every part must be an organization name, not a further claim.
                if not all(re.fullmatch(r"[a-z]{0,2}[A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,3}",n) for n in names):return False
                if not any(normal(n)==company or mentioned(n) for n in names):return False
                if len(names)>1 and prior is None:return False
                compact=lambda v:re.sub(r'[^a-z0-9]','',v.casefold())
                return not any(compact(n) and any(compact(n)==compact(p) or len(compact(n))>=4 and compact(p).startswith(compact(n))
                                                  for p in prior or ()) for n in names)
            matches=[]
            for option in options:
                statement=re.fullmatch(r'(?:No[,.]?\s*)?I have (?:not previously been employed|never (?:worked|been employed))(?: (?:at|for|with|by) (.+?))?\.?',option.strip(),re.I)
                never=re.fullmatch(r'(?:No[,.]?\s*)?(?:I have )?never been (?:a contractor or an employee|an employee or (?:a )?contractor|'
                                   r'(?:an? )?(?:employee|contractor|intern)(?:,? (?:or|nor) (?:an? )?(?:employee|contractor|intern))*)'
                                   r'(?: (?:at|for|with|of) (.+?))?\.?',option.strip(),re.I)
                statement=statement or never
                if statement and (not statement[1] or statement[1].casefold() in {'here','this company','us'}
                                  or company and normal(statement[1])==company or names_employer(statement[1])):matches.append(option)
    else:matches=[x for x in options if normalize(x) in allowed]
    if not matches and key in {'school','major','degree'}:matches=[x for x in options if normalize(x)=='other']
    if len(matches)>1 and key in {'school','degree'} and len(set(matches))==len(matches):
        # The allowlist above establishes the same fact for every candidate.
        # Prefer the literal value, then a stable rendering; don't send known
        # synonyms to a model merely because the ATS lists several of them.
        exact=[x for x in matches if x.strip().casefold()==value.strip().casefold()]
        return exact[0] if len(exact)==1 else min(matches,key=lambda x:(len(x),x.casefold(),x))
    if len(matches)!=1:raise Blocked('option_mismatch')
    return matches[0]


# Identity, contact and free-text facts are entered verbatim, never translated into a choice.
UNMAPPED_FACTS={'full_name','first_name','last_name','preferred_name','native_name','name_pronunciation','email','alternate_email','phone','street','postal_code',
                'linkedin','github','website','skills','business_activity_details'}


def _option_mapping_id(key, fact, field):
    label=' '.join(field['label'].casefold().split()).rstrip(' *?:')
    return digest(['option_mapping',key,fact['value'],label,field.get('type',''),sorted(field.get('options',[])),field.get('help_text',''),field.get('help_links',[])])


def _mapped_option(store, key, field, provider=None):
    """Reuse or request a reviewed translation of a confirmed fact into one listed choice.

    The fact itself is unchanged; only its wording is mapped. Mappings are keyed
    by the exact fact value, question wording and choices, so a fact edit or a
    reworded question requires a new review, and package validation replays them
    without a model.
    """
    fact=store.facts().get(key);options=field.get('options',[])
    if not fact or key in UNMAPPED_FACTS or field.get('type')=='checkbox' or not field.get('required'):return None
    if (key=='earliest_start' and re.fullmatch(r'\d{4}-\d{2}',fact['value'])
            and re.search(r'\bmonths?\b',field['label'],re.I)
            and re.search(r'\bstart\b',field['label'],re.I)):
        # A model-selected alternative cannot expand confirmed month availability.
        # Explicit applicant-approved literal answers remain available separately.
        return None
    mapping=_option_mapping_id(key,fact,field)
    row=store.db.execute('SELECT value FROM option_mappings WHERE id=?',(mapping,)).fetchone()
    if row:return row['value'] if options.count(row['value'])==1 else None
    if not provider or not hasattr(provider,'map_option'):return None
    from .config import FACTS
    choice=provider.map_option(field,{'key':key,'label':FACTS[key],'value':fact['value']})
    if not isinstance(choice,str) or options.count(choice)!=1:return None
    from .util import now
    store.db.execute('INSERT OR REPLACE INTO option_mappings VALUES(?,?,?,?,?)',(mapping,key,fact['revision'],choice,now()))
    return choice


def _resume_internship(store, label):
    if not re.search(r'(?:prior|previous|past).*(?:internship|co.op).*(?:experience)|(?:have|completed).*(?:internship|co.op)',label,re.I):return None
    doc=store.db.execute("SELECT * FROM documents WHERE kind='resume'").fetchone()
    if not doc:return None
    from .onboarding import selected_resume_text
    try:source=selected_resume_text(store)
    except ValueError as error:raise Blocked('document_tampered',str(error)) from None
    except Exception:return None
    text=source['text']
    section=re.split(r'\b(?:WORK )?EXPERIENCE\b',text,flags=re.I)
    if len(section)<2:return None
    work=re.split(r'(?m)^(?:PROJECTS|EDUCATION|SKILLS|PUBLICATIONS)\s*$',section[1],maxsplit=1)[0]
    lines=work.splitlines()
    from datetime import datetime,timezone
    month=datetime.now(timezone.utc).strftime('%Y-%m')
    for i,line in enumerate(lines):
        if re.search(r'\b(?:intern|internship)\b',line,re.I):
            dates=re.findall(r'\b(0[1-9]|1[0-2])/(20\d{2})\b',' '.join(lines[max(0,i-1):i+3]))
            if dates and min(y+'-'+m for m,y in dates)<=month:
                return {'value':'Yes','provenance':{'resume_hash':source['hash'],'resume_quote':line.strip()}}
    return None


def _discovery_answer(label, options, context):
    if EMPLOYEE_REFERRAL_FOLLOWUP.match(label):
        return None
    # Bounded gaps: an essay such as "how did you debug it ... what did you
    # learn" is not a referral-source question.
    listed_source = re.match(r'tell us how you heard about [^?!\n]{1,100} and this (?:job|role|internship)\b',label.strip(),re.I)
    source_prompt = re.search(
        r'how (?:did|have) you (?:first )?(?:hear(?:d)?|find out|learn(?:ed)?|come across|discover(?:ed)?)\s+(?:about|of)\b|'
        r'how did you (?:first )?(?:find|discover|come across)\s+(?:us|(?:this|the|our)\s+'
        r'(?:job|role|position|posting|opening|opportunity|internship|program|company|team))\b|'
        r'where did you (?:first )?(?:find|hear|learn|see|discover)\b|how did you connect with|'
        r'what led you to apply for (?:this|the) opportunity',label,re.I)
    choice_prompt = (len(options)>=3 and all(x.casefold() in label.casefold() for x in options)
                     and sum(bool(re.search(r'linkedin|indeed|search engine|social media|news article',x,re.I))
                             for x in options)>=3)
    if not (listed_source or source_prompt or choice_prompt):return None
    source=context.get('source','')
    if not source or source=='user':return None
    employer_board=source.startswith(('gh:','ash:','lv:','portal:')) or source=='official_board'
    if (re.search(r'\bfirst\s+(?:hear|heard|learn|learned|discover)',label,re.I)
            and not re.search(r'\b(?:job|role|position|posting|opening|opportunity|internship)\b',label,re.I)):
        raise Blocked('missing_fact','Confirm how you first learned about this company')
    if not options:
        names={'gh':'Your Greenhouse careers page.','ash':'Your Ashby careers page.',
               'lv':'Your Lever careers page.','portal':'Your careers website.',
               'simplify':'The SimplifyJobs internship listings.',
               'tech-internships':'A public tech internship listing that linked to your careers board.'}
        answer=names.get(source.split(':',1)[0]) if ':' in source else 'Your careers page.' if employer_board else None
        return {'value':answer,'provenance':{'job_source':source}} if answer else None
    normal=lambda x:re.sub(r'[^a-z0-9]','',x.casefold())
    preferred=['companywebsite','corporatewebsite','companycareerssite','companycareerspage','careerpage','careerspage','careerswebsite','website'] if employer_board else ['jobboard','onlinejobboard','jobboardsocialmedia']
    if source.startswith('simplify:'):
        preferred=['simplify','simplifyjobs',*preferred,'jobboardnotlisted','otherjobboard','careernetworkingwebsite','othercareersite']
    elif source.startswith('tech-internships:'):
        # A public internship list is a job board the employer's form does not name.
        preferred=[*preferred,'jobboardnotlisted','otherjobboard','othercareersite']
    company=normal(context.get('company',''))
    if company and employer_board:
        # ATS boards sometimes abbreviate their employer in the source choice:
        # "grow-therapy" offers "Grow website/careers page". Match only an
        # exact website/careers label using the full employer or its first
        # named word, never an incidental employer mention or a referral.
        first=normal(re.split(r'[\s_-]+',context.get('company','').strip())[0])
        brands=[company]+([first] if len(first)>=4 and first!=company else [])
        preferred=[brand+kind for brand in brands for kind in
                   ('careerswebsite','careerssite','careerspage','websitecareerspage','website','com')]+preferred
    unions=[x for x in options if re.search(r'(?:/|\bor\b)\s*(?:online )?job board\s*$',x,re.I)]
    if listed_source and source.startswith(('gh:','ash:','lv:')):
        preferred.extend(('jobboard','onlinejobboard','otherjobboard'))
    for candidate in preferred+['other','othernoneoftheabove']:
        matches=[x for x in options if normal(x)==candidate]
        if len(matches)==1:return {'value':matches[0],'provenance':{'job_source':source}}
    if len(unions)==1:return {'value':unions[0],'provenance':{'job_source':source}}
    if source.startswith(('gh:','ash:','lv:')):
        # No website or "other" choice: an ATS-hosted employer board is a job board.
        for candidate in ('otherjobboard','jobboard','onlinejobboard','searchingajobboardother','jobboardother'):
            matches=[x for x in options if normal(x)==candidate]
            if len(matches)==1:return {'value':matches[0],'provenance':{'job_source':source,'ats_job_board':True}}
    return None


def _adult_or_permit_answer(store,field):
    label=' '.join(field['label'].split()).rstrip(' *✱')
    if not re.fullmatch(r'Are you at least 18 years of age\? Or, if you are under age 18, can you provide necessary work permits\?',label,re.I):return None
    fact=store.facts().get('over_18')
    if not fact or fact['value']!='Yes':return None
    if field.get('options') and field['options'].count('Yes')!=1:return None
    return {'value':'Yes','provenance':{'adult_disjunction_revision':fact['revision']}}


def _combined_messaging_decline(store,field):
    label=' '.join(field['label'].split())
    if not re.match(r'^Would you like to receive communications via SMS and/or WhatsApp to the number provided on your application\?',label,re.I):return None
    options=field.get('options',[])
    if len(options)!=2 or {option.casefold() for option in options}!={'yes','no'}:return None
    preference=store.facts().get('sms')
    if not preference or preference['value']!='No':return None
    value=next(option for option in options if option.casefold()=='no')
    return {'value':value,'provenance':{'fact_key':'sms','revision':preference['revision']}}


def _phone_country_answer(store,field):
    if not re.fullmatch(r'(?:phone )?(?:country|dial|calling) code|country phone code|country\s*/\s*territory phone code',field['label'].strip().rstrip(' *✱?:'),re.I):return None
    facts=store.facts();phone=facts.get('phone');country=facts.get('country');location=facts.get('location')
    if not phone:return None
    from .field_context import present
    code=present('phone',phone['value'],field)
    if code!='+1':return None
    if country and country['value'].strip().casefold() in {'us','usa','united states','united states of america'}:
        evidence={'country_revision':country['revision']}
    elif not country and location and re.fullmatch(r'Berkeley,?\s+(?:CA|California)(?:,?\s+United States)?',location['value'],re.I):
        evidence={'location_revision':location['revision']}
    else:return None
    choices=[value for value in field.get('options',[]) if re.fullmatch(r'United States(?: of America)?\s*\(\+1\)',value,re.I)]
    if len(choices)!=1:return None
    return {'value':choices[0],'provenance':{'phone_country':{'phone_revision':phone['revision'],**evidence}}}


def _employer_authorization_support(store,field,context):
    label=' '.join(field['label'].strip().split()).rstrip(' *✱:')
    support_prompt=re.fullmatch(r'Will you require employer support to obtain or maintain authorization to work in that country\? e\.g\. \(work permit\)',label,re.I)
    status_prompt=re.fullmatch(r'Please provide details on your current work authorization status in the United States',label,re.I)
    if not (support_prompt or status_prompt):return None
    if not _us_location(work_country_location(context)):return None
    facts=store.facts();premises={'work_authorized_us':'Yes','unrestricted_authorization':'Yes','needs_sponsorship':'No'}
    if any(facts.get(key,{}).get('value')!=value for key,value in premises.items()):return None
    options=field.get('options',[])
    value='I am legally authorized to work for any employer in the United States.' if status_prompt else 'No'
    if (status_prompt or options) and options.count(value)!=1:return None
    return {'value':value,'provenance':{'employer_authorization_support':{
        key+'_revision':facts[key]['revision'] for key in premises}}}


def _student_visa_answer(store,field,context):
    label=' '.join(field['label'].split()).rstrip(' *✱')
    if not re.fullmatch(r'Are you a student in F-1 status who plans to work pursuant to curricular practical training \(CPT\), or optional practical training \(OPT\)\?',label,re.I):return None
    if not _us_location(work_country_location(context)) or set(field.get('options',[]))!={'Yes','No'}:return None
    facts=store.facts()
    citizenship=facts.get('citizenship')
    if not citizenship or re.sub(r'[^a-z]','',citizenship['value'].casefold()) not in {'us','usa','unitedstates','unitedstatesofamerica'}:return None
    if facts.get('temporary_work_authorization',{}).get('value')=='Yes':
        raise Blocked('mapping_review','Conflicting US citizenship and temporary work-status facts')
    return {'value':'No','provenance':{'citizenship_revision':citizenship['revision']}}


def _us_eeo_ethnicity(store,field,context):
    if not _us_location(work_country_location(context)):return None
    options=field.get('options',[])
    facts=store.facts();hispanic=facts.get('hispanic_latino');race=facts.get('race')
    if not hispanic or hispanic['value'] not in {'Yes','No'}:return None
    ref=field.get('ref',{})
    # Some Workday US forms label their Hispanic/Latino checkbox "Ethnicity".
    # Its native field identity distinguishes the binary answer from race.
    from .workday_site import HOST
    native_field='personalInfoUS--hispanicOrLatino'
    if (HOST.fullmatch(context.get('host','')) and field.get('type')=='checkbox'
            and set(options)=={'Yes','No'} and len(options)==2
            and re.fullmatch(r'ethnicity[ *✱]*',field['label'].strip(),re.I)
            and (ref.get('id')==native_field or field.get('workday_field')==native_field)
            and ref.get('name') in {None,'','hispanicOrLatino'}):
        return {'value':hispanic['value'],'provenance':{'us_eeo_ethnicity':{
            'hispanic_latino_revision':hispanic['revision']}}}
    workday_group=(HOST.fullmatch(context.get('host','')) and field.get('type')=='checkbox-group'
                   and field.get('workday_field')=='personalInfoUS--ethnicityMulti'
                   and re.fullmatch(r'ethnicity[ *✱]*',field['label'].strip(),re.I))
    if field_key(field['label'])!='race' and not workday_group:return None
    annotated=[re.fullmatch(r'(.+)\s+\(United States of America\)',option,re.I) for option in options]
    if not options or not workday_group and not all(annotated):return None
    normalize=lambda text:re.sub(r'[^a-z0-9]','',text.casefold())
    race_category=normalize(race['value']) if race else ''
    # Translate an explicitly confirmed regional identity into the employer's
    # broader EEO category; never derive identity from name or citizenship.
    # https://www.eeoc.gov/federal-sector/management-directive/frequently-asked-questions-about-management-directive-715
    if race_category in {'southeastasian','southasian','eastasian'}:race_category='asian'
    matches=[]
    for option,match in zip(options,annotated):
        category=(match[1] if match else option).strip()
        if hispanic['value']=='Yes' and normalize(category)=='hispanicorlatino':matches.append(option)
        if hispanic['value']=='No' and race:
            group=re.fullmatch(r'(.+)\s+\(Not Hispanic or Latino\)',category,re.I)
            if (group and normalize(group[1])==race_category
                    or workday_group and normalize(category)==race_category):matches.append(option)
    if len(matches)!=1:return None
    evidence={'hispanic_latino_revision':hispanic['revision']}
    if hispanic['value']=='No':evidence['race_revision']=race['revision']
    return {'value':matches[0],'provenance':{'us_eeo_ethnicity':evidence}}


def _local_campus_answer(store,label):
    # UC Berkeley's official admissions brochure locates Berkeley 12 miles
    # from San Francisco. This generous, named radius is a geographic fact,
    # not a commute-time or relocation promise.
    if not re.fullmatch(r'Do you currently attend a college or university within an 80[- ]mile radius of San Francisco(?:, CA)?[? *]*',label.strip(),re.I):return None
    facts=store.facts();school=facts.get('school');start=facts.get('college_start');graduation=facts.get('graduation')
    name=re.sub(r'[^a-z0-9]','',school['value'].casefold()) if school else ''
    from .util import now
    month=now()[:7]
    if name not in {'universityofcaliforniaberkeley','universitycaliforniaberkeley','ucberkeley'} or not start or not graduation or not start['value']<=month<=graduation['value']:return None
    return {'value':'Yes','provenance':{'campus_radius':{'school_revision':school['revision'],'college_start_revision':start['revision'],
        'graduation_revision':graduation['revision'],'rule':'uc-berkeley-san-francisco-80-mile',
        'source':'https://admissions.berkeley.edu/wp-content/uploads/OUA_Outreach2022_GeneralBrochure_web.pdf'}}}


def _current_enrollment(store,label,options):
    """Enrollment follows from a confirmed university and today's date within its confirmed dates."""
    if STUDENT_QUESTION.fullmatch(label.strip()):
        if options and options.count('Yes')!=1:raise Blocked('option_mismatch',label)
        from .util import now
        month=now()[:7]
        for entry in store.history_entries('education'):
            values=entry['values']
            if (entry['confirmed'] and values.get('current') is True and values.get('start') and values.get('expected_end')
                    and values['start']<=month<=values['expected_end']):
                return {'value':'Yes','provenance':{'current_student_history':{
                    'id':entry['id'],'revision':entry['revision']}}}
        raise Blocked('missing_fact','Confirm a current education history entry')
    if not re.fullmatch(r'(?:are you )?currently enrolled in (?:a |an )?(?:degree program|undergraduate (?:degree )?program|bachelor.s (?:degree )?program)(?: at (?:a |an )?(?:registered |accredited )?(?:college or university|university or college|university|college))?[? *]*',label.strip(),re.I):return None
    if options and options.count('Yes')!=1:return None
    facts=store.facts();school=facts.get('school');start=facts.get('college_start');graduation=facts.get('graduation')
    from .util import now
    if not school or not start or not graduation or not start['value']<=now()[:7]<=graduation['value']:return None
    return {'value':'Yes','provenance':{'current_enrollment':{'school_revision':school['revision'],
        'college_start_revision':start['revision'],'graduation_revision':graduation['revision']}}}


def _us_citizen_or_resident(store,label,options):
    """A confirmed US citizen satisfies "citizen, green card holder, or permanent resident". Never infers No."""
    simple=re.fullmatch(r'(?:are you )?(?:a )?(?:u\.?s\.?|united states) citizen,? (?:(?:a )?green card holder,? )?or (?:a )?(?:lawful )?permanent resident[? *]*',label.strip(),re.I)
    export=re.fullmatch(r'I am one of the following: \(a\) a citizen of the United States; \(b\) a lawful permanent resident of the United States; or \(c\) a person admitted into the United States as an asylee or refugee[:? *]*',label.strip(),re.I)
    if not simple and not export:return None
    if options and options.count('Yes')!=1:return None
    citizenship=store.facts().get('citizenship')
    if not citizenship or re.sub(r'[^a-z]','',citizenship['value'].casefold()) not in {'unitedstates','us','usa','unitedstatesofamerica'}:return None
    return {'value':'Yes','provenance':{'citizenship_revision':citizenship['revision']}}


def _export_citizenship_answer(store,label,options):
    """US citizenship establishes the exact citizen/national export category."""
    status=re.fullmatch(r'(?:what is your )?citizenship status[? *]*',label.strip(),re.I)
    export=(re.search(r'\bITAR\b|International Traffic in Arms|export control',label,re.I)
            and re.search(r'identify|select|which|statement|are you any of the following\?',label,re.I))
    if not status and not export:return None
    citizenship=store.facts().get('citizenship')
    if not citizenship or re.sub(r'[^a-z]','',citizenship['value'].casefold()) not in {'us','usa','unitedstates','unitedstatesofamerica'}:return None
    matches=[o for o in options if re.fullmatch(
        r'(?:A |I am a )?(?:United States|U\.?S\.?) citizen(?: or national(?: of the United States)?)?\.?',o.strip(),re.I)]
    if len(matches)!=1:return None
    return {'value':matches[0],'provenance':{'citizenship_revision':citizenship['revision']}}


def _chronological_academic_year(store,label):
    match=re.fullmatch(r'Please indicate your level of education during the Fall (\d{4}) Semester[ :?*]*',label.strip(),re.I)
    if not match:return None
    facts=store.facts();start=facts.get('college_start');graduation=facts.get('graduation');degree=facts.get('degree')
    if not start or not graduation or not degree:return None
    normalized=re.sub(r'[^a-z]','',degree['value'].casefold())
    if normalized not in {'bs','bachelor','bachelors','bachelorsdegree','bachelorofscience'}:return None
    # Fall matriculation establishes chronological year of study. It does not
    # establish standing by credits, transfer credits, or an official class rank.
    if not re.fullmatch(r'\d{4}-(?:07|08|09)',start['value']):return None
    fall=f'{match[1]}-09';year=int(match[1])-int(start['value'][:4])+1
    if not start['value']<=fall<=graduation['value'] or not 1<=year<=4:return None
    return {'value':['Freshman','Sophomore','Junior','Senior'][year-1],
            'provenance':{'chronological_academic_year':{'college_start_revision':start['revision'],
                'graduation_revision':graduation['revision'],'degree_revision':degree['revision'],'fall':match[1]}}}


def selection_limit(label):
    """(fewest, most) choices a multi-select question asks for; None when it asks for one."""
    words={'two':2,'three':3,'four':4,'five':5}
    count=lambda text:int(words.get(text.casefold(),text))
    exact=re.search(r'\b(?:select|choose|pick)\s+(?:exactly\s+)?([2-9]|two|three|four|five)\b',label,re.I)
    if exact:return count(exact[1]),count(exact[1])
    most=re.search(r'\b(?:select|choose|pick)\s+up to\s+([1-9]|two|three|four|five)\b',label,re.I)
    if most:return 1,count(most[1])
    if re.search(r'all that apply|\b(?:indicate|select|check|choose) all\b',label,re.I):return 1,None
    return None


def choice_limit(field):
    """Checkbox groups permit several choices even when their label omits 'select all'."""
    if field.get('type')!='checkbox-group':return None
    explicit=selection_limit(field['label'])
    if explicit:return explicit
    if re.search(r'\b(?:select|choose|pick)\s+(?:only\s+)?(?:one|1)\b|\bsingle choice\b',field['label'],re.I):return 1,1
    return 1,None


def selections(value, options):
    """The exact listed choices of an answer, in the form's order; None if any is not listed once."""
    if options.count(value)==1:return [value]
    parts=value.split('; ')
    if len(parts)<2 or len(set(parts))!=len(parts) or any(options.count(part)!=1 for part in parts):return None
    return [option for option in options if option in parts]


def _multiple(field, chosen):
    """Join several choices when the question asks for that many, in the form's order."""
    limit=choice_limit(field)
    if not limit or not chosen or len(set(chosen))!=len(chosen) or any(field['options'].count(x)!=1 for x in chosen):return None
    if len(chosen)<limit[0] or limit[1] is not None and len(chosen)>limit[1]:return None
    return '; '.join(option for option in field['options'] if option in chosen)


def _listed_answer(field, value):
    """Exact listed choices, as many as a multi-select question asks for."""
    options=field.get('options',[])
    if choice_limit(field):
        chosen=selections(value,options)
        return bool(chosen) and value==_multiple(field,chosen)
    return options.count(value)==1


def _cohort_answer(store, field, context):
    """Cohorts that begin within the confirmed start window. Every choice must be a readable date range."""
    label=field['label']
    if not field.get('options') or not re.search(r'\bcohorts?\b|\bsessions?\b|\bstart dates?\b',label,re.I) or selection_limit(label)!=(1,None):return None
    facts=store.facts();early=facts.get('earliest_start');late=facts.get('latest_start')
    if not early or not late:return None
    months=('jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec')
    title_years=set(re.findall(r'\b(20\d{2})\b',context.get('title','')))
    chosen=[]
    for option in field['options']:
        start=re.search(r'\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+20\d{2})?\s*(?:[-–—]|to\b|through\b)',option,re.I)
        years=re.findall(r'\b(20\d{2})\b',option) or sorted(title_years)
        if not start or len(set(years))!=1:return None
        month=f'{years[0]}-{months.index(start[1].casefold())+1:02d}'
        if early['value']<=month<=late['value']:chosen.append(option)
    value=_multiple(field,chosen)
    return {'value':value,'provenance':{'start_window':{'earliest_start_revision':early['revision'],'latest_start_revision':late['revision']}}} if value else None


def _confirmed_summer_start_answer(store, field, context):
    """Select the sole start date that fits even at the longest advertised duration."""
    from datetime import date,timedelta
    from .policy import _PROGRAM_MONTHS,_summer_2027

    options=field.get('options',[])
    if (len(options)!=2 or field.get('type') not in {'checkbox-group','radio','select','combobox'}
            or not FLEXIBLE_START_CHOICES.fullmatch(field['label'].strip()) or not _summer_2027(context)):
        return None
    durations=re.findall(r'(?im)^\s*(?:[-•]\s*)?length of program:\s*(\d{1,2})(?:\s*[-–—]\s*(\d{1,2}))?\s+weeks?\b',
                         context.get('description',''))
    if len(durations)!=1:return None
    low,high=durations[0]
    weeks=int(high or low)
    if not 1<=int(low)<=weeks<=52:return None
    facts=store.facts()
    try:
        early,late=(facts[key] for key in ('internship_start','internship_end'))
        first,last=(date.fromisoformat(fact['value']) for fact in (early,late))
        weekdays=('monday','tuesday','wednesday','thursday','friday','saturday','sunday')
        choices=[]
        for option in options:
            match=re.fullmatch(r'(?:(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+)?'
                r'([a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(2027)',option,re.I)
            if not match:return None
            weekday,month,day,year=match.groups()
            start=date(int(year),_PROGRAM_MONTHS[month.casefold()],int(day))
            if weekday and weekdays[start.weekday()]!=weekday.casefold():return None
            if first<=start and start+timedelta(weeks=weeks)<=last:choices.append(option)
    except (KeyError,ValueError):
        return None
    if len(choices)!=1:return None
    return {'value':choices[0],'provenance':{'summer_start_dates':{
        'start_revision':early['revision'],'end_revision':late['revision'],'maximum_weeks':weeks}}}


def _context_preference(store, label, options, context, field=None):
    if not store.settings()['contextual_preferences'] or not options:return None
    low=label.casefold();facts=store.facts()
    value=None;evidence={}
    seasons=[x for x in options if re.fullmatch(r'(?:Spring|Summer|Fall|Winter) 20\d{2}',x)]
    if (field and choice_limit(field) and re.fullmatch(r'(?:what|which) (?:development|programming|coding) languages are you (?:most )?experienced with[? *]*',low)):
        skills=facts.get('skills')
        if skills:
            terms={x.strip().casefold() for x in re.split(r'[,;\n]',skills['value'])}
            chosen=[x for x in options if x.strip().casefold() in terms]
            value=_multiple(field,chosen)
            if value:evidence={'skills_revision':skills['revision']}
    elif employment_country_question(label):
        country=facts.get('country')
        if country:
            try:value=_option_value('country',country['value'],options)
            except Blocked:return None
            evidence={'country_revision':country['revision']}
        else:
            location=facts.get('location',{})
            if re.fullmatch(r'Berkeley,?\s+(?:CA|California)(?:,?\s+United States)?',location.get('value',''),re.I):
                try:value=_option_value('country','United States',options)
                except Blocked:return None
                evidence={'residence_location_revision':location['revision']}
    elif (re.fullmatch(r'are you looking for a summer internship[? *]*',low)
          and 'summer-internship' in store.settings()['seniority']
          and re.search(r'\bsummer\b',context.get('title',''),re.I)):
        value='Yes';evidence={'seniority':sorted(store.settings()['seniority']),'job_title':context['title']}
    elif re.search(r'preferred (?:programming|coding) language',low) and re.search(r'interviews?',low):
        # The opt-in permits routine preferences supported by confirmed skills.
        # Choose the first listed skill available as an exact language option.
        skills=facts.get('skills')
        if skills:
            normalize=lambda x:re.sub(r'[^a-z0-9+#]','',x.casefold())
            languages={'python','java','javascript','typescript','c','c++','c#','go','golang','rust','ruby','swift','kotlin','scala'}
            for skill in re.split(r'[,;\n]',skills['value']):
                term=normalize(skill.strip())
                matches=[x for x in options if normalize(x)==term]
                if term in languages and len(matches)==1:
                    value=matches[0];evidence={'skills_revision':skills['revision']};break
    elif re.fullmatch(r'which term(?:\(s\)|s)? are you available to intern[? *✱]*',low):
        from .policy import _SUMMER_COHORT_MONTHS, _summer_2027, employment_kind
        availability=facts.get('summer_2027_available')
        start=facts.get('earliest_start')
        if (availability and availability['value']=='Yes' and start and start['value'] in {'2027-05','2027-06'}
                and employment_kind(context)=='internship' and _summer_2027(context)):
            choices=[option for option in options if (match:=_SUMMER_COHORT_MONTHS.fullmatch(option.strip())) and match[1]=='2027']
            if len(choices)==1:
                value=choices[0]
                evidence={'summer_2027_available_revision':availability['revision'],'earliest_start_revision':start['revision']}
    elif (re.search(r'\bcohorts?\b',low) and re.search(r'\binternships?\b',low)
          and re.search(r'choose which cohort works best for you',low)
          and facts.get('summer_2027_available',{}).get('value')=='Yes'
          and facts.get('earliest_start',{}).get('value')=='2027-05'):
        # This chooses an approximate summer intake; it does not promise a
        # particular duration or availability for a second cohort.
        summer=[x for x in options if re.fullmatch(r'Summer \(May\s*[-–—]\s*September\)',x)]
        if len(summer)==1:
            value=summer[0];evidence={'summer_2027_available_revision':facts['summer_2027_available']['revision'],
                                    'earliest_start_revision':facts['earliest_start']['revision']}
    elif seasons and re.search(r'internship.*(?:available|position|season|term)|(?:season|term).*intern',low):
        start=facts.get('earliest_start',{}).get('value','')
        # Choose the explicitly targeted summer intake, not unrelated academic terms.
        summer=[x for x in seasons if start and x=='Summer '+start[:4] and 5<=int(start[5:])<=8]
        if len(summer)==1 and facts.get('summer_2027_relocate',{}).get('value')=='Yes':
            value=summer[0];evidence={'earliest_start':start,'summer_2027_relocate':'Yes'}
    elif re.search(r'(?:engineering work|engineering area|engineering team|internship (?:role|track)).*(?:choice|interested|excited)|(?:first|second) choice.*engineering',low):
        skills=facts.get('skills',{}).get('value','').casefold()
        areas={'product':('react','typescript','next','javascript'),'backend':('python','sql','fastapi','postgresql','node'),'infrastructure':('docker','aws','gcp','ci/','raspberry'),'security':('security','cryptography')}
        scores=[]
        for option in options:
            terms=set(t for area,ts in areas.items() if area in option.casefold() for t in ts)
            score=sum(t in skills for t in terms)
            if score:scores.append((score,option))
        scores.sort(key=lambda pair:(-pair[0],pair[1]))
        index=1 if 'second choice' in low else 0
        if len(scores)>index:
            value=scores[index][1];evidence={'skills_revision':facts['skills']['revision'],'rank':index+1}
    elif re.search(r'currently located.*(?:bay area|san francisco).*(?:office|in.person)',low):
        location=facts.get('location',{})
        if facts.get('onsite',{}).get('value')=='Yes' and re.search(r'\b(?:Berkeley|San Francisco|Bay Area)\b',location.get('value',''),re.I):
            yes=[x for x in options if re.match(r'^yes\b',x,re.I)]
            if len(yes)==1:value=yes[0];evidence={'location_revision':location['revision'],'onsite_revision':facts['onsite']['revision']}
    elif re.search(r'(?:require|need).*relocation.*(?:sf|san francisco|bay area)',low):
        location=facts.get('location',{})
        if re.search(r'\b(?:Berkeley|San Francisco|Bay Area)\b',location.get('value',''),re.I):
            no=[x for x in options if x.casefold()=='no']
            if len(no)==1:value=no[0];evidence={'location_revision':location['revision'],'already_in_bay_area':True}
    elif (field and facts.get('onsite',{}).get('value')=='Yes'
          and re.fullmatch(r'preferred work location|which of our office\(s\) would you be willing to work from/relocate to\? select all that apply',low.strip(' *✱?:'))):
        posting=context.get('location','')
        city_state=r'([A-Za-z][A-Za-z .’\'-]+),\s*([A-Z]{2})(?:,\s*(?:US|USA|United States))?'
        locations=[match for part in posting.split(';') if (match:=re.fullmatch(city_state,part.strip())) and _us_location(part)]
        relocation=facts.get('summer_2027_relocate') if re.search(r'summer\s*2027',context.get('title',''),re.I) else facts.get('relocate')
        if len(locations)==1 and relocation and relocation['value']=='Yes':
            city,state=locations[0].groups()
            region=r'(?:CA|California)' if state=='CA' else re.escape(state)
            matches=[option for option in options if re.match(re.escape(city)+r',\s*'+region+r'(?=\s*(?:$|,|\())',option.strip(),re.I) and _us_location(option)]
            if len(matches)==1 and _listed_answer(field,matches[0]):
                value=matches[0];evidence={'posting_location':posting,'relocation_revision':relocation['revision'],
                                           'onsite_revision':facts['onsite']['revision']}
    elif re.search(r'relocat',low) and re.search(r'\blocations?\b|\boffices?\b|\bcities\b',low) and selection_limit(label):
        # Destinations the applicant already chose to search, when they confirmed relocating.
        from .policy import LOCATIONS
        summer=re.search(r'summer\s*2027',context.get('title',''),re.I) and facts.get('summer_2027_relocate')
        relocate=facts.get('summer_2027_relocate') if summer else facts.get('relocate')
        settings=store.settings()
        preferred=[x for x in settings['locations']+(settings['summer_2027_locations'] if summer else []) if not x.casefold().startswith('remote')]
        if relocate and relocate['value']=='Yes':
            chosen=[x for x in options if any(re.search(LOCATIONS.get(p,re.escape(p)),x,re.I) for p in preferred)]
            value=_multiple(field or {'label':label,'options':options},chosen)
            if value:evidence={'relocation_revision':relocate['revision'],'locations':preferred}
    elif re.search(r'(?:select|choose).*(?:location).*(?:work)|location.*(?:select|choose).*(?:work)|(?:office|location).*(?:prefer|work|based)|(?:prefer|work).*(?:office|location)|which office.*applying|^san francisco hq',low):
        if facts.get('onsite',{}).get('value')=='Yes' and re.search(r'Berkeley|San Francisco|Bay Area',facts.get('location',{}).get('value',''),re.I):
            local=[x for x in options if re.search(r'San Francisco|Bay Area|Berkeley',x,re.I)]
            if len(local)==1:value=local[0];evidence={'location_revision':facts['location']['revision'],'onsite':'Yes'}
    return {'value':value,'provenance':{'contextual_preference':evidence}} if value else None


def _routine_logistics(store, field, context):
    """Observed compound questions, with every premise bound to current facts."""
    label=' '.join(field['label'].casefold().split()).rstrip(' *✱?:')
    facts=store.facts()
    ats=context.get('field_context',{}).get('ats')
    referral_followup = EMPLOYEE_REFERRAL_FOLLOWUP.match(field['label'])
    if (ats == 'Greenhouse' and referral_followup
            and field.get('type') in {'text', 'textarea'} and not field.get('options')):
        source_label = referral_followup['source'].casefold()
        parents = [answer for answer in context.get('previous_answers', [])
                   if answer['field']['label'].casefold().rstrip(' *✱') == source_label
                   and 'Employee Referral' in answer['field'].get('options', [])]
        if len(parents) == 1:
            parent = parents[0]
            if parent['value'] in parent['field']['options'] and parent['value'] != 'Employee Referral':
                return {'value': 'N/A', 'provenance': {'conditional_referral_source': digest(parent)}}
    if label=='are you currently enrolled in a university or program and will return to the program upon completion of internship':
        from .policy import employment_kind
        end=facts.get('internship_end');graduation=facts.get('graduation')
        if (employment_kind(context)=='internship' and end and graduation
                and end['value'][:7]<graduation['value'] and set(field.get('options',[]))=={'Yes','No'}):
            answer=_current_enrollment(store,'Are you currently enrolled in a degree program?',field['options'])
            if answer:
                answer['provenance']['internship_end_revision']=end['revision']
                return answer
    if (ats in {'Ashby','Lever'} and label=='if you selected other, please specify below' and field.get('required')
            and field.get('type') in {'text','textarea'} and not field.get('options')):
        previous=context.get('previous_answers',[])
        parent=previous[-1] if previous else None
        if parent and field_key(parent['field']['label'])=='degree':
            before=parent['field'];provenance=parent.get('provenance',{});degree=facts.get('degree')
            pattern=r'cards\[([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\]\[field([0-9]+)\]'
            earlier=re.fullmatch(pattern,before.get('ref',{}).get('name',''),re.I)
            current=re.fullmatch(pattern,field.get('ref',{}).get('name',''),re.I)
            others=[v for v in before.get('options',[]) if re.match(r'^other\b',v.strip(),re.I)]
            lever_adjacent=(ats=='Lever' and earlier and current and earlier[1]==current[1] and int(current[2])==int(earlier[2])+1
                            and field.get('section','').startswith('Lever: ') and field['section']==before.get('section'))
            ashby_adjacent=(ats=='Ashby' and before.get('type')=='radio'
                            and re.fullmatch(r'What degree are you currently pursuing\?[ *]*',before['label'],re.I)
                            and type(before.get('index')) is int and type(field.get('index')) is int
                            and field['index']==before['index']+len(before.get('options',[])))
            if ((lever_adjacent or ashby_adjacent) and len(others)==1 and parent['value'] in before['options'] and parent['value']!=others[0]
                    and degree and provenance.get('fact_key')=='degree' and provenance.get('revision')==degree['revision']):
                return {'value':'Not applicable','provenance':{'conditional_degree_other':{
                    'parent_field':digest(before),'parent_value':parent['value'],'degree_revision':degree['revision']}}}
    if (label=='earliest start date. if applying for an internship, include your available dates.'
            and not field.get('options') and field.get('type') in {'text','textarea'}):
        from .policy import employment_kind
        fact=facts.get('earliest_start')
        if fact and employment_kind(context)=='internship':
            # No end date or exact start day has been supplied.
            return {'value':present('earliest_start',fact['value'],field),
                    'provenance':{'routine_logistics':{'earliest_start_revision':fact['revision']}}}
    local_questions={
        'are you able and willing to work from our san francisco hq 5 days a week (or relocate if needed)',
        'are you okay spending this internship in san francisco',
        'relocation to san francisco is mandatory for this role. are you able to relocate and work in person in san francisco',
    }
    if label not in local_questions or set(field.get('options',[]))!={'Yes','No'}:return None
    location=facts.get('location');onsite=facts.get('onsite')
    if (not location or not onsite or onsite['value']!='Yes'
            or not re.fullmatch(r'(?:Berkeley|San Francisco),?\s+(?:CA|California)(?:,?\s+United States)?',location['value'],re.I)):
        return None
    return {'value':'Yes','provenance':{'routine_logistics':{
        'location_revision':location['revision'],'onsite_revision':onsite['revision']}}}


def _context_pronunciation(store, field):
    """Read an explicitly approved spelling; never invent pronunciation from a name."""
    if (field_key(field['label'])!='name_pronunciation' or field.get('type') not in {'text','textarea'}
            or field.get('options') or not store.settings()['tailored_writing']):return None
    matches=[]
    for template in store.templates():
        for line in template['body'].splitlines():
            match=re.fullmatch(r'\s*Name prono?unciation:\s*(.+?)\s*',line,re.I)
            if not match:continue
            value=match[1]
            if len(value)>1 and (value[0],value[-1]) in {('“','”'),('"','"'),("'","'")}:
                value=value[1:-1]
            if value.strip():matches.append((value,template))
    if not matches:return None
    if len({value for value,_ in matches})!=1:raise Blocked('mapping_review',field['label'])
    value,template=matches[0]
    return {'value':value,'provenance':{'context_fact':{'key':'name_pronunciation','template_id':template['id'],'revision':template['revision']}}}


def _graduation_confirmation(store, field):
    if not field.get('options') or not re.search(r'will you.*graduat|(?:do you|are you).*graduat|is your (?:expected |anticipated )?graduation date|i confirm.*graduation date',field['label'],re.I):return None
    from .graduation import qualifies
    graduation=store.facts().get('graduation')
    result=qualifies(graduation['value'],field['label']) if graduation else None
    if result is None:return None
    return {'value':'Yes' if result else 'No','provenance':{'graduation_window_revision':graduation['revision']}}


def _closest_graduation_month(store,field):
    label=' '.join(field['label'].casefold().split()).rstrip(' *✱')
    if not re.search(r'\b(?:expect to graduate|expected graduation(?: date)?)\b.*\bselect the closest date\b',label):return None
    graduation=store.facts().get('graduation')
    if not graduation or not re.fullmatch(r'20\d{2}-\d{2}',graduation['value']):return None
    from .graduation import endpoint
    year,month=map(int,graduation['value'].split('-'))
    actual=year*12+month-1
    choices=[(bounds[0],option) for option in field.get('options',[])
             if (bounds:=endpoint(option)) and bounds[0]==bounds[1]]
    if not choices or not min(point for point,_ in choices)<=actual<=max(point for point,_ in choices):return None
    distance=min(abs(point-actual) for point,_ in choices)
    nearest=[option for point,option in choices if abs(point-actual)==distance]
    if len(nearest)!=1:raise Blocked('option_mismatch',field['label'])
    return {'value':nearest[0],'provenance':{'closest_graduation_revision':graduation['revision']}}


def _role_answer(label, options, context, store):
    if not re.search(r'(?:which|what).{0,40}(?:position|role|internship).{0,40}(?:apply|applying|interested)|(?:position|role|internship).{0,30}applying',label,re.I):return None
    title=context.get('title','')
    if not title:return None
    normalize=lambda x:re.sub(r'[^a-z0-9]','',x.casefold())
    matches=[x for x in options if normalize(x)==normalize(title)]
    if options and not matches:
        tokens=lambda x:set(re.findall(r'[a-z][a-z0-9+#]+',x.casefold()))-{'intern','internship','summer','position','role','engineering','engineer'}
        title_tokens=tokens(title)
        skills=tokens(store.facts().get('skills',{}).get('value',''))
        ranked=sorted(((len(tokens(x)&title_tokens)*3+len(tokens(x)&skills),x) for x in options),reverse=True)
        if ranked and ranked[0][0]>0 and (len(ranked)==1 or ranked[0][0]>ranked[1][0]):matches=[ranked[0][1]]
    if options and len(matches)!=1:return None
    return {'value':matches[0] if options else title,'provenance':{'job_title':title}}


def _sentence_cap(field, context=None):
    pattern=r'(\d+)(?:\s*[-–]\s*(\d+))?\s+sentences?'
    limit=re.search(pattern,field['label'],re.I)
    if not limit and re.search(r'^(?:first|second|third|fourth|\d+(?:st|nd|rd|th)?) example',field['label'],re.I):
        for label in (context or {}).get('form_questions',[]):
            shared=re.search(r'each (?:bullet|example|answer).{0,180}?'+pattern,label,re.I)
            if shared:limit=shared;break
    return int(limit[2] or limit[1]) if limit else None


def _fits_writing_limits(value, field, context=None):
    if field.get('maxlength',-1)>0 and len(value)>field['maxlength']:return False
    sentence_limit=_sentence_cap(field,context)
    if sentence_limit is not None and len(re.split(r'(?<=[.!?])\s+(?=[A-Z])',value))>sentence_limit:return False
    word_limit=re.search(r'(?:at most|up to|no more than|maximum|max\.?|under|limit(?: of)?)\s*(\d+)\s+words?',field['label'],re.I)
    return not word_limit or len(value.split())<=int(word_limit[1])


def _compatible_binding(key, label):
    if key in {'customer_or_business_development_experience','employment_restrictions','outstanding_offers','women_program_interest','ip_assignment_obligations'}:
        return field_key(label)==key
    if key in {'active_top_secret','clearance_eligible','internship_start','internship_end','sat_score','sat_superscore','high_school_graduation','over_18'}:
        return field_key(label)==key
    if key in {'college_start','graduation'} and field_key(label)==key:return True
    terms={
        'hispanic_latino':r'hispanic|latino',
        'temporary_work_authorization':r'currently.*(?:hold|have).*temporary.*(?:work|employment).*authoriz',
        'programming_proficiency':r'(?:programming|program analysis).*proficien|proficien.*(?:programming|program analysis)',
        'full_name':r'\bname\b', 'first_name':r'\bfirst.*name\b', 'last_name':r'\blast.*name\b',
        'preferred_name':r'preferred.*name|nickname|(?:should|may|can) we call you', 'native_name':r'native.*name|name.*native',
        'email':r'\be.?mail\b', 'alternate_email':r'\b(?:alternate|alternative|secondary|additional|other|backup) e.?mail\b', 'phone':r'phone|mobile|dial|calling code',
        'phone_type':r'(?:phone|telephone)(?: number| device)? type',
        'location':r'location|located|based|resid|\bcity\b', 'street':r'street|address',
        'city':r'\bcity\b', 'state':r'\bstate\b|province', 'postal_code':r'postal|\bzip\b',
        'country':r'country|residen', 'linkedin':r'linkedin', 'github':r'github', 'website':r'website|portfolio',
        'high_school':r'high school', 'high_school_graduation_year':r'high school.*graduat|graduat.*high school', 'school':r'school|university|college|studying|institution',
        'degree':r'degree|education|qualification', 'highest_completed_degree':r'(?:highest|completed|earned).*(?:degree|education|qualification)',
        'major':r'major|field of study|discipline', 'gpa':r'\bgpa\b|grade point',
        'college_start':r'(?:college|university|education|school).*start|start.*(?:college|university|education|school)',
        'graduation':r'graduat', 'earliest_start':r'(?:earliest|available|availability).*start|start.*(?:earliest|available|availability)',
        'latest_start':r'latest.*start|start.*latest', 'skills':r'skills|technolog|languages',
        'race':r'race|ethnic', 'gender':r'gender', 'pronouns':r'\bpronouns?\b', 'name_pronunciation':r'prono?unciation|pronounce',
        'veteran':r'veteran|military', 'disability':r'disabil', 'salary':r'salary|compensation|pay expect|hourly (?:rate|pay)',
        'notice_period':r'notice', 'relocate':r'relocat',
        'summer_2027_relocate':r'relocat', 'summer_2027_available':r'availab|commit',
        'worked_outside_resume':r'work|employ|perform services|provide services', 'contacts_outside_resume':r'contact|know anyone|family|relative|related to|referred|spouse|partner',
        'needs_sponsorship':r'sponsor|visa|immigration|h.?1b',
        'work_authorized_us':r'authoriz|eligible to work|work permit|legally.*work|right.*work',
        'unrestricted_authorization':r'authoriz|work permit|legally.*work|right.*work',
        'us_person':r'(?:u\.?s\.?|united states) person|itar|export.*person',
        'citizenship':r'citizen|nationality',
        'professional_years':r'years?.*(?:experience|professional|work)|experience.*years?',
        'onsite':r'on.?site|in.person|office|hybrid|headquarters|\bhq\b',
        'background_check':r'background.*check|screening',
        'recording':r'record|video',
        'sms':r'sms|text message',
        'outside_business_activity':r'currently own,? operate,? or provide services.*business or organization',
        'business_activity_details':r'describe the nature of the activity.*your role.*overlap',
        'recruitment_data_consent':r'(?:store|process).*data.*(?:considering|consideration|eligibility).*application.*employment',
        'demographic_data_consent':r'consent.{0,80}(?:collect|stor|process).{0,120}(?:demographic|self.identif|voluntary.{0,20}survey)',
        'conflict_disclosures':r'(?:personal|familial) relationships?(?:.|\n){0,300}outside business activit',
        'government_official':r'government official|public (?:position|function)|politically exposed|holding such a position',
        'finra_registered':r'^are you (?:currently )?registered with finra[? *]*$',
        'securities_licenses':r'^(?:are you actively maintaining|do you (?:actively )?(?:hold|maintain)) (?:any )?securities licenses[? *]*$',
        'fulltime_start':r'^when will you be available to work as a full.time,? permanent employee\?|^if offered a full.time position upon graduation,? what is your earliest available start date[? *]*$|^if given a return offer(?: \(not guaranteed\))?,? what year would you be able to start[? *]*$',
        'nights_weekends':r'^are you willing and able to work nights and weekends[? *]*$',
        'robots_experience':r'^do you have experience working with robots[? *]*$',
        'humanoids_experience':r'^have you worked with humanoids[? *]*$',
    }
    if key=='degree' and (re.search(r'completed|earned|obtained',label,re.I) or re.search(r'highest',label,re.I) and field_key(label)!='degree'):return False
    if key=='highest_completed_degree' and field_key(label)=='degree':return False
    if key=='email' and field_key(label)=='alternate_email':return False
    return key in terms and bool(re.search(terms[key],label,re.I))


def _finra_license_followup(label,context):
    if not re.fullmatch(r"if ['\"’]?yes['\"’]? to above,? are you actively maintaining any securit(?:y|ies) licenses[? *]*",label.strip(),re.I):return False
    normalize=lambda value:' '.join(value.casefold().split()).rstrip(' *?:')
    questions=context.get('form_questions',[])
    matches=[i for i,q in enumerate(questions) if normalize(q)==normalize(label)]
    if len(matches)==1:
        i=matches[0]
        return i>0 and field_key(questions[i-1])=='finra_registered'
    previous=context.get('previous_answers',[])
    return bool(previous and field_key(previous[-1]['field']['label'])=='finra_registered')


def _field_fact_key(store,label,context):
    key=field_key(label)
    if key in {'internship_start','internship_end'}:
        from .policy import employment_kind
        if not context.get('title') or employment_kind(context)!='internship':return None
    if not key and _finra_license_followup(label,context):key='securities_licenses'
    if key=='earliest_start' and store.facts().get('fulltime_start') and context.get('title') and not re.search(r'internship|co.op|part.time',label,re.I):
        from .policy import employment_kind
        if employment_kind(context)=='new-grad':return 'fulltime_start'
    return key


def _compatible_field(key, field, context=None):
    label=field['label']
    if key=='location' and PRIMARY_WORK_LOCATION.fullmatch(label.strip()):
        location=(context or {}).get('location','')
        return bool(re.fullmatch(r'remote\s*[,;·-]?\s*(?:united states|usa?)',location.strip(),re.I))
    if key=='onsite' and re.search(r'full[ -]time|\b\d+\s*hours?\b',label,re.I):return False
    if key in {'internship_start','internship_end'}:
        from .policy import employment_kind
        return bool((context or {}).get('title') and employment_kind(context)=='internship' and _compatible_binding(key,label))
    if key=='securities_licenses' and _finra_license_followup(label,context or {}):return True
    if key=='fulltime_start' and field_key(label)!='fulltime_start' and _compatible_binding('earliest_start',label):
        from .policy import employment_kind
        return bool((context or {}).get('title') and employment_kind(context)=='new-grad' and not re.search(r'internship|co.op|part.time',label,re.I))
    if key=='degree' and any(re.fullmatch(r'Freshman|Sophomore|Junior|Senior',o,re.I) for o in field.get('options',[])):return False
    if key=='race' and re.search(r'hispanic|latino',label,re.I):return False
    if key in {'work_authorized_us','needs_sponsorship','unrestricted_authorization'} and re.search(r'temporary.*authoriz',label,re.I):return False
    if key in {'recruitment_data_consent','demographic_data_consent'} and re.search(r'marketing|advertis|sell|sale|third.part',label,re.I):return False
    if key in {'summer_2027_available','summer_2027_relocate'} and not re.search(r'summer\s*2027',label+' '+(context or {}).get('title',''),re.I):return False
    if key in {'work_authorized_us','needs_sponsorship','unrestricted_authorization'}:
        if key!='needs_sponsorship' and re.search(r'\b(?:not|never)\b.{0,20}\b(?:authorized|eligible)|\b(?:unauthorized|ineligible)\b',label,re.I):return False
        foreign=r'\b(?:canada|united kingdom|australia|germany|france|india|singapore|japan|china|brazil|mexico|ireland|netherlands)\b'
        if re.search(foreign,label,re.I):return False
        explicit_us=bool(re.search(r'United States|\bU\.?S\.?\b|\bUSA\b',label,re.I))
        generic_country=bool(GENERIC_WORK_COUNTRY.search(label))
        if re.search(r'work(?:ing)?\s+in\b',label,re.I) and not explicit_us and not generic_country:return False
        if generic_country and not _us_location(work_country_location(context or {})):return False
    if key in {'college_start','graduation'} and re.fullmatch(r'(?:start|end) date (?:month|year)\s*\*?',label,re.I):
        return field.get('section')=='education'
    return _compatible_binding(key,label)


def _us_location(location):
    if us_city_location(location):return True
    if re.search(r'\b(?:Canada|Costa Rica|Spain|United Kingdom|UK|U\.K\.|Australia|Germany|France|India|Singapore|Japan|China|Brazil|Mexico|Ireland|Netherlands)\b',location,re.I):return False
    return bool(re.search(r'\bUnited States\b|\bUSA?\b|,\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|DC|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b|,\s*(?:California|Washington|New York)\b',location,re.I))


def _work_status_answer(store, field, key, context):
    """Exact descriptive ATS choices with revision-bound supporting premises.

    General authorization alone does not establish authorization for every
    employer. Citizenship or an unrestricted declaration supplies that premise.
    """
    if key not in {'work_authorized_us','needs_sponsorship','unrestricted_authorization'}:return None
    if not _compatible_field(key,field,context):return None
    facts=store.facts();fact=facts.get(key);citizenship=facts.get('citizenship')
    citizen=bool(citizenship and re.sub(r'[^a-z]','',citizenship['value'].casefold()) in {'us','usa','unitedstates','unitedstatesofamerica'})
    value=fact['value'] if fact else ('No' if key=='needs_sponsorship' else 'Yes') if citizen else None
    if value not in {'Yes','No'}:return None
    if not fact and not re.search(r'United States|\bU\.?S\.?\b|\bUSA\b',field['label'],re.I) and not _us_location(work_country_location(context)):return None
    if citizen and value!=('No' if key=='needs_sponsorship' else 'Yes'):raise Blocked('mapping_review','Conflicting US citizenship and work-status facts')
    provenance={key+'_revision':fact['revision']} if fact else {'citizenship_revision':citizenship['revision']}
    options=field.get('options',[])
    if not fact and (not options or set(options)=={'Yes','No'}):return {'value':value,'provenance':provenance}
    # A choice referring to the role's location needs US posting evidence even
    # when the question itself mentions the United States.
    if not _us_location(work_country_location(context)):return None
    patterns={
        'work_authorized_us':{
            'Yes':r'Yes, I am currently (?:eligible to work in the location where this role is based|legally authorized to work in the country where the jobs? is located)\.?',
            'No':r'No, I am not currently (?:eligible to work in the location where this role is based|legally authorized to work in the country where the jobs? is located)\.?'},
        'needs_sponsorship':{
            'Yes':r'Yes, I will require visa sponsorship now or in the future to continue working in the country where this role is based\.?',
            'No':r'No, I do not require visa sponsorship now or in the future to continue working in the country where this role is based\.?'}}
    matches=[o for o in options if re.fullmatch(patterns.get(key,{}).get(value,r'(?!)'),o.strip(),re.I)]
    if key in {'work_authorized_us','unrestricted_authorization'}:
        unrestricted=facts.get('unrestricted_authorization')
        if value=='Yes' and (citizen or unrestricted and unrestricted['value']=='Yes'):
            if citizen and unrestricted and unrestricted['value']=='No':raise Blocked('mapping_review','Conflicting unrestricted work-status facts')
            any_employer=[o for o in options if re.fullmatch(r'(?:Yes, I am authorized to work in this country|I am authorized to work in the United States) for any employer\.?',o.strip(),re.I)]
            if any_employer:
                matches+=any_employer
                provenance.update({'citizenship_revision':citizenship['revision']} if citizen else {'unrestricted_authorization_revision':unrestricted['revision']})
        elif value=='No':
            matches += [o for o in options if re.fullmatch(r'No, I am not authorized to work in this country for any employer\.?',o.strip(),re.I)]
    if len(matches)!=1:return None
    return {'value':matches[0],'provenance':provenance}


def _employer_visa_fact_answer(store, field, context):
    label=field['label'].strip().rstrip(' ?*').casefold()
    instruction=r'Please list either (?:U\.?S\.? Citizen|United States Citizen) or (?:a )?specific visa\.?'
    help_text=' '.join((field.get('help_text') or '').split())
    status=label=='what is your current visa status' and bool(re.fullmatch(
        instruction+r'(?: '+instruction+r')?',help_text,re.I))
    sponsorship=bool(re.fullmatch(r'would you require a new h[- ]?1b sponsorship to work with us',label))
    based_on_visa=bool(re.fullmatch(r'is your (?:employment |work )?eligibility (?:is )?based on a work visa',label))
    fallback=r'please enter n/a if you do not require work authorization\.?'
    work_permit_question=(r'(?:if you have a current work authorization/status, when does it expire|'
                          r'if applicable, please list any extension options for your current work authorization status)')
    expiry_or_extension=bool(re.fullmatch(work_permit_question+r'[?.]?\s*\('+fallback+r'\)',label)
                             or (re.fullmatch(work_permit_question+r'[?.]?',label)
                                 and re.fullmatch(fallback,help_text,re.I)))
    if not (status or sponsorship or based_on_visa or expiry_or_extension) or not _us_location(work_country_location(context)):return None
    facts=store.facts()
    citizenship=facts.get('citizenship')
    if not citizenship or re.sub(r'[^a-z]','',citizenship['value'].casefold()) not in {
            'us','usa','unitedstates','unitedstatesofamerica','uscitizen','unitedstatescitizen'}:return None
    provenance={'citizenship_revision':citizenship['revision']}
    if expiry_or_extension and field['type'] in {'text','textarea'} and not field.get('options'):
        if (facts.get('temporary_work_authorization',{}).get('value')=='Yes'
                or facts.get('work_authorized_us',{}).get('value')=='No'
                or facts.get('needs_sponsorship',{}).get('value')=='Yes'):
            raise Blocked('mapping_review','Conflicting US citizenship and work-status facts')
        return {'value':'N/A','provenance':provenance}
    if status and field['type'] in {'text','textarea'} and not field.get('options'):
        return {'value':'U.S. Citizen','provenance':provenance}
    if based_on_visa and set(field.get('options',[]))=={'Yes','No'}:
        if facts.get('temporary_work_authorization',{}).get('value')=='Yes':raise Blocked('mapping_review',label)
        return {'value':'No','provenance':provenance}
    needs=facts.get('needs_sponsorship')
    if sponsorship and needs and needs['value']=='No' and set(field.get('options',[]))=={'Yes','No'}:
        return {'value':'No','provenance':{**provenance,'needs_sponsorship_revision':needs['revision']}}
    return None


def _workday_former_employee(label):
    return bool(re.fullmatch(r'Are you a former Employee\s*/\s*Contractor\?',label.strip().rstrip(' *✱'),re.I))


# Board slugs append corporate words to the brand an employer uses in its own
# questions: "lucidmotors" asks about "Lucid", "akunacapital" about "Akuna".
SLUG_SUFFIXES=sorted(('inc','corp','corporation','co','company','llc','ltd','motors','capital','management','technologies',
    'technology','tech','labs','lab','ai','hq','careers','jobs','group','systems','robotics','health','software',
    'industries','campus','university','recruiting','external','students','global','holdings','partners','automation',
    'operations','therapeutics','energy','aerospace','future','us'),key=len,reverse=True)


def employer_aliases(company):
    """Proper nouns in a question that can only name this employer's brand."""
    compact=re.sub(r'[^a-z0-9]','',(company or '').casefold())
    def suffixes_only(rest):
        while rest:
            step=next((s for s in SLUG_SUFFIXES if rest.startswith(s)),None)
            if not step:return False
            rest=rest[len(step):]
        return True
    def aliases(label):
        found=set()
        for word in re.findall(r'\b[A-Za-z][A-Za-z0-9]{3,}\b',label):
            folded=word.casefold()
            if word[0].isupper() and compact.startswith(folded) and folded!=compact and suffixes_only(compact[len(folded):]):
                found.add(folded)
        return found
    return aliases


def employer_mentioned(label,company):
    """True when the question names this employer, its brand, or addresses "us"."""
    compact=re.sub(r'[^a-z0-9]','',(company or '').casefold())
    if not compact:return False
    if re.search(r'(?<![a-z0-9])'+r'[^a-z0-9]*'.join(map(re.escape,compact))+r'(?![a-z0-9])',label.casefold()):return True
    return bool(employer_aliases(company)(label))


def _prior_employer_names(store):
    """Every organization the applicant's settings, history or résumé names."""
    from .history_import import candidates
    names=set(store.settings()['prior_employers'])
    names.update(entry['values']['organization'] for entry in store.history_entries('employment',confirmed_only=False))
    _,resume_text=_resume_evidence(store)
    names.update(row['values']['organization'] for row in candidates(resume_text.splitlines())
                 if row['kind']=='employment' and row['values'].get('organization'))
    return sorted(n for n in names if n)


def _employer_scope(store,host,label,context,key):
    employer=host.split('|',1)[1] if '|' in host else store.company(context['company']) if context.get('company') else None
    prior={store.company(x) for x in store.settings()['prior_employers']}
    prior.update(store.company(entry['values']['organization']) for entry in store.history_entries('employment'))
    pattern=r'[^a-z0-9]*'.join(re.escape(char) for char in employer or '')
    brands=employer_aliases(context.get('company','') or employer or '')(label)
    us=bool(employer and re.search(r'\b(?:with|for|at|by) us\b',label,re.I))
    verified_workday=(key=='worked_outside_resume' and employer and _workday_former_employee(label)
                      and context.get('host','').endswith('.myworkdayjobs.com')
                      and context.get('_workday_public_identity',{}).get('requisition_id'))
    named=bool(verified_workday or employer and (re.search(r'\b(?:this|your|the) (?:company|organization)\b|\b(?:work(?:ed|ing)?|employed) here\b',label,re.I)
                             or re.search(r'(?<![a-z0-9])'+pattern+r'(?![a-z0-9])',label.casefold()) or brands or us))
    words=re.findall(r'[a-z0-9]+',context.get('company','').casefold())
    short=words[0] if words and len(words[0])>=4 and words[0] not in {'software','university','research','group','technologies','capital'} else None
    # A capitalized acronym that leads the employer's name ("TTM Technologies",
    # "IMC Trading") names it only when the question prints it the same way.
    acronym=re.match(r'\s*([A-Z]{2,3})\b',context.get('company',''))
    if not short and acronym and len(words)>1 and re.search(r'(?<![A-Za-z0-9])'+acronym.group(1)+r'(?![A-Za-z0-9])',label):
        short=acronym.group(1).casefold()
    if short and re.search(r'(?<![a-z0-9])'+re.escape(short)+r'(?![a-z0-9])',label.casefold()):named=True
    if named and key=='worked_outside_resume' and not verified_workday:
        targets='|'.join((pattern,re.escape(short) if short else pattern,r'(?:this|your|the) (?:company|organization)',
                          *map(re.escape,brands),*(['us'] if us else [])))
        direct=(r'\b(?:work(?:ed|ing)?\s+(?:at|for|with)|employ(?:ed|ment)\s+(?:at|by|with)|'
                r'(?:perform(?:ed|ing)?|provid(?:e|ed|ing))\s+services\s+(?:for|to))\s+(?:'+targets+r')(?![a-z0-9])')
        named=bool(re.search(direct,label,re.I) or re.search(r'\b(?:work(?:ed|ing)?|employed) here\b',label,re.I))
    if named and employer not in prior:
        from .history_import import candidates
        # An employer printed on the selected résumé vetoes a negative.
        # A parser suggestion alone never creates a positive work claim.
        _,resume_text=_resume_evidence(store)
        prior.update(store.company(row['values']['organization']) for row in candidates(resume_text.splitlines())
                     if row['kind']=='employment' and row['values'].get('organization'))
    return named,(employer in prior or bool(short and any(p.startswith(short) for p in prior))
                  or any(p.startswith(brand) for brand in brands for p in prior))


def _employer_history_key(label):
    if re.search(r'\b(?:competitors?|vendors?|customers?|clients?|suppliers?|affiliates?|subsidiaries?|'
                 r'professional relationships?|health\s*care|investments?|reference|debar\w*|OIG|'
                 r'government|military|procurement|publicly[- ]funded|state[- ]owned|auditor)\b',label,re.I):
        return None
    if _workday_former_employee(label):return 'worked_outside_resume'
    if re.search(r'\b(?:previously|ever|before).{0,25}(?:work|employ)|(?:work|employ).{0,65}(?:previously|before|in the past|contractor)|'
                 r'\b(?:previously|ever|before).{0,40}\b(?:engaged|contracted|hired) to (?:perform|provide) services\b', label,re.I):
        if not re.search(r'\b(?:you or|family|relative|friend|for other|another|outside)\b',label,re.I):
            return 'worked_outside_resume'
    if re.search(r'(?:know anyone|family|friends?|spouse|partner|relative|related to|referred (?:to this role |for this role )?by).{0,70}(?:company|work|employ)|(?:know anyone|personal contacts)',label,re.I):
        return 'contacts_outside_resume'
    return None


def _foreign_targets(store, template, context):
    targets=re.findall(r"(?:^|[.!?]\s+)([A-Z][\w -]{1,50}?) (?:feels|especially caught|is interesting)",template['body']) if template['category']=='motivation' else []
    return [name for name in targets if store.company(name) not in store.company(context.get('company',''))]


def _resume_evidence(store):
    """Read the applicant's uploaded resume, binding excerpts to its exact bytes."""
    doc=store.db.execute("SELECT * FROM documents WHERE kind='resume'").fetchone()
    if not doc:return None,''
    from .util import safe_document
    data=safe_document(store.root/'documents'/doc['filename'],store.root/'documents').read_bytes()
    import hashlib
    if hashlib.sha256(data).hexdigest()!=doc['hash']:raise Blocked('document_tampered')
    if b'%%EOF' not in data:return doc['hash'],''
    from pypdf import PdfReader
    import io
    try:
        pages=PdfReader(io.BytesIO(data)).pages
        text='\n'.join(page.extract_text() or '' for page in pages)
        # Project URLs often live only in PDF link annotations. They are part
        # of the approved resume bytes, just like its visible project text.
        links=[]
        for page in pages:
            for annotation in page.get('/Annots',[]):
                action=annotation.get_object().get('/A',{})
                if hasattr(action,'get_object'):action=action.get_object()
                uri=action.get('/URI') if hasattr(action,'get') else None
                if isinstance(uri,str) and re.fullmatch(r'https?://[^\s<>]+',uri) and uri not in links:links.append(uri)
        text+=''.join('\nResume link: '+uri for uri in links)
    except Exception:return doc['hash'],''
    return doc['hash'],text


def _approved_sentences(store, context):
    choices=[]
    for t in store.templates():
        # Identify an explicitly targeted employer in motivation samples, then omit
        # those sentences when adapting the sample for another employer.
        foreign=_foreign_targets(store,t,context)
        for i,sentence in enumerate(re.split(r'(?<=[.!?])\s+(?=[A-Z])',t['body'])):
            if any(re.search(r'\b'+re.escape(name)+r'\b',sentence,re.I) for name in foreign):continue
            choices.append({'id':t['id']+':'+str(i),'text':sentence,'template_id':t['id'],'revision':t['revision']})
    if store.settings()['tailored_writing']:
        resume_hash,text=_resume_evidence(store)
        for i,excerpt in enumerate(text.splitlines()):
            excerpt=excerpt.strip()
            if excerpt:
                choices.append({'id':'resume:'+str(i),'text':excerpt,'resume_hash':resume_hash})
    # Current ordinary facts are citable evidence, ahead of older resume values.
    # Keep these available even when a large source library needs trimming.
    fact_choices=[];fact_budget=8000
    if choices and store.settings()['tailored_writing']:
        facts=store.facts()
        for key in ('gpa','graduation','school','degree','major','skills','professional_years','full_name','preferred_name'):
            fact=facts.get(key)
            if fact and len(fact['value'])<=fact_budget:
                fact_choices.append({'id':'fact:'+key,'text':fact['value'],'fact_key':key,'revision':fact['revision']})
                fact_budget-=len(fact['value'])
    # Keep inference cost bounded as an applicant adds a larger source library.
    source_budget=24000-sum(len(x['text']) for x in fact_choices)
    if sum(len(x['text']) for x in choices)>source_budget:
        from .materials import basic_context
        basic_id='material:'+str(basic_context(store).get('id',''))
        terms=set(re.findall(r'[a-z]{4,}',(context.get('title','')+' '+context.get('description','')).casefold()))
        question_terms=set(re.findall(r'[a-z]{4,}',context.get('field_context',{}).get('label','').casefold()))
        # A keyword-heavy context note must not crowd the current approved
        # resume's dates, role headings and results out of its own evidence.
        ranked=sorted(enumerate(choices),key=lambda item:(0 if item[1].get('template_id')==basic_id else 1 if 'resume_hash' in item[1] else 2,
            -len(question_terms&set(re.findall(r'[a-z]{4,}',item[1]['text'].casefold()))),
            -len(terms&set(re.findall(r'[a-z]{4,}',item[1]['text'].casefold()))),item[0]))
        selected=[];budget=source_budget
        for index,choice in ranked:
            if len(choice['text'])<=budget:
                selected.append((index,choice));budget-=len(choice['text'])
        choices=[choice for _,choice in sorted(selected)]
    return choices+fact_choices


def _abstention_key(store, method, context):
    """Every input a structured model call sees. Retrying identical inputs only spends requests."""
    from .materials import writing_context_hash
    settings=store.settings()
    return digest(['model_abstention',WRITING_SOURCE_VERSION,method,context['field_context'],writing_context_hash(store,context),
                   {k:v['revision'] for k,v in store.facts().items()},sorted((t['id'],t['revision']) for t in store.templates()),
                   [r[0] for r in store.db.execute("SELECT hash FROM documents WHERE kind='resume'")],
                   [settings[k] for k in ('provider','provider_model','model_effort','model_escalation','tailored_writing')]])


def _abstained(store, key):
    return bool(key and store.db.execute('SELECT 1 FROM model_abstentions WHERE id=?',(key,)).fetchone())


def _abstain(store, key, method, label):
    from .util import now
    if key:store.db.execute('INSERT OR REPLACE INTO model_abstentions VALUES(?,?,?,?)',(key,method,label,now()))


def _grounded_page_answer(store, host, field, context):
    """A page-planned answer to a protected question, cited only to current facts/history."""
    from .page_answers import cached as page_cached
    answer=page_cached(store,host,field,context)
    if not answer or not answer['provenance'].get('grounded_protected'):return None
    try:
        _validate_writing(store,answer)
        if answer['provenance'].get('field_hash')!=digest(context['field_context']):return None
        if field.get('options') and not _listed_answer(field,answer['value']):return None
        validate_numeric(answer['value'],field)
    except Blocked:
        return None
    return answer


def _validate_writing(store, answer):
    templates={t['id']:t for t in store.templates()}
    parts=answer['provenance'].get('sample_parts',[])
    if answer['provenance'].get('context_answer') and answer['provenance'].get('facts_hash')!=digest(store.facts()):raise Blocked('unsupported_or_stale_sample')
    if answer['provenance'].get('tailored'):
        if not store.settings()['tailored_writing'] or not parts or answer['provenance'].get('text_hash')!=digest(answer['value']):raise Blocked('unsupported_or_stale_sample')
    elif not parts or answer['value']!=' '.join(p['text'] for p in parts):raise Blocked('unsupported_or_stale_sample')
    resume=None
    for part in parts:
        if 'history_source_id' in part:
            import json
            entry=next((row for row in store.history_entries() if row['id']==part['history_source_id']),None)
            if not entry or entry['revision']!=part['revision']:
                raise Blocked('unsupported_or_stale_sample')
            summary={key:value for key,value in entry['values'].items() if key!='description'}
            if part['text']!=json.dumps(summary,ensure_ascii=False):raise Blocked('unsupported_or_stale_sample')
            continue
        if 'fact_key' in part:
            fact=store.facts().get(part['fact_key'])
            if not fact or fact['revision']!=part['revision'] or fact['value']!=part['text']:raise Blocked('unsupported_or_stale_sample')
            continue
        if 'resume_hash' in part:
            if not store.settings()['tailored_writing']:raise Blocked('unsupported_or_stale_sample')
            if resume is None:resume=_resume_evidence(store)
            if part['resume_hash']!=resume[0] or not part['text'] or part['text'] not in resume[1]:raise Blocked('unsupported_or_stale_sample')
            continue
        source=templates.get(part['template_id'])
        if not source or source['revision']!=part['revision'] or part['text'] not in source['body']:raise Blocked('unsupported_or_stale_sample')


def _explicit_context_answer(store, host, field, key, provider, context):
    topics={
        'veteran':r'military|veteran|armed forces|national guard|reservist',
        'government_official':r'government|politically exposed|public function|PEP',
        'conflict_disclosures':r'conflict|outside business|personal relationship|familial|retained IP',
        'demographic_data_consent':r'demographic.{0,40}consent|consent.{0,40}demographic',
        'name_pronunciation':r'pronunciation|pronounciation|pronounce',
        'over_18':r'18\+|18 or older|18 years|date of birth|age:',
        'fulltime_start':r'permanent|full.time.{0,40}(?:start|availab)',
        'nights_weekends':r'nights|weekends',
        'robots_experience':r'robot', 'humanoids_experience':r'humanoid',
    }
    if key not in topics or not provider or not hasattr(provider,'explicit_context_answer') or not store.settings()['tailored_writing']:return None
    from .materials import writing_context_hash
    source_hash=writing_context_hash(store,context)
    # Only user-approved personal wording is eligible; resume/reference/style
    # sources do not silently establish sensitive declarations or commitments.
    choices=[c for c in _approved_sentences(store,{**context,'description':field['label']+' '+context.get('description','')}) if 'template_id' in c and re.search(topics[key],c['text'],re.I)]
    if not choices:return None
    abstention=_abstention_key(store,'explicit_context_answer',context)
    if _abstained(store,abstention):return None
    from .config import FACTS
    draft=provider.explicit_context_answer(field,choices,{k:{'label':FACTS[k],'value':v['value']} for k,v in store.facts().items()},context)
    if writing_context_hash(store,context)!=source_hash:raise Blocked('stale_writing_context','Confirmed facts or approved sources changed during generation')
    by_id={c['id']:c for c in choices};ids=draft.get('sentence_ids',[]);value=draft.get('answer')
    if (not isinstance(value,str) or not value or not ids or len(ids)!=len(set(ids)) or any(x not in by_id for x in ids)
            or field.get('options') and not _listed_answer(field,value)):
        _abstain(store,abstention,'explicit_context_answer',field['label']);return None
    parts=[{k:v for k,v in by_id[x].items() if k!='id'} for x in ids]
    writing={'value':value,'provenance':{'tailored':True,'context_answer':True,'explicit_context':True,'sample_parts':parts,
        'text_hash':digest(value),'context_hash':source_hash,'field_hash':digest(context['field_context']),'facts_hash':digest(store.facts())}}
    _validate_writing(store,writing);validate_numeric(value,field)
    if not _fits_writing_limits(value,field,context):raise Blocked('answer_too_long',field['label'])
    store.save_writing_answer(host,field['label'],field.get('options',[]),writing)
    store.resolve_known_question(host,field['label'],field.get('options',[]),field=field,context=context)
    return {'field':field,**writing}


def _unanswered_demographic_decline(store, field):
    """An explicit applicant preference may decline a survey without asserting a trait."""
    preference=store.facts().get('decline_unanswered_demographics')
    if not preference or preference['value']!='Yes' or not field.get('required'):return None
    survey_label=(r"(?:sexual orientation|gender(?: identity)?|pronouns?|"
                  r"race(?:\s*/\s*ethnicity)?(?: \(select all that apply\))?|ethnicity|"
                  r"(?:protected )?veteran(?:['’]s)? status|disability status|"
                  r"I have a disability \(physical or non-physical\))[? *✱]*")
    label=field['label'].strip()
    if not (SENSITIVE_IDENTITY.fullmatch(label) or re.fullmatch(survey_label,label,re.I)):return None
    decline=(r"(?:I (?:do not|don't) (?:wish|want) to answer(?: this question)?|"
             r"(?:I )?(?:prefer|choose) not to (?:answer|say|disclose|self.identify)|"
             r"(?:I )?decline to (?:specify|self.identify|identify my protected veteran status))")
    options=[o for o in field.get('options',[]) if re.fullmatch(decline,o.strip(),re.I)]
    if len(options)!=1 or not _listed_answer(field,options[0]):return None
    if not _fits_writing_limits(options[0],field,{}):return None
    return {'field':field,'value':options[0],'provenance':{'demographic_decline_revision':preference['revision']}}


def _recorded_imc_application(store, field, context):
    if (not re.match(r'^have you applied to this role or another role @imc within the last 12[-–]18 months\?',
                     field['label'].strip(),re.I)
            or store.company(context.get('company','')) != store.company('IMC')):
        return None
    yes = [option for option in field.get('options',[]) if option.casefold() == 'yes']
    if len(yes) != 1:return None
    import calendar
    from datetime import datetime
    from .util import now
    today = datetime.fromisoformat(now())
    year, month = divmod(today.year * 12 + today.month - 1 - 18, 12)
    cutoff = today.replace(year=year, month=month+1, day=min(today.day,calendar.monthrange(year,month+1)[1]))
    row = store.db.execute('''SELECT id FROM application_records WHERE company_key=? AND state='confirmed'
        AND job_id!=? AND attempted>=? AND attempted<=? ORDER BY attempted DESC,id LIMIT 1''',
        (store.company('IMC'),context.get('id',''),cutoff.isoformat(),today.isoformat())).fetchone()
    if row:return {'value':yes[0], 'provenance':{'recorded_company_application':row['id']}}
    return None


PRIOR_COMPANY_APPLICATION=re.compile(
    r'^(?:have|did) you (?:ever |previously |already )?(?:applied|submitted an application|completed an application)\b'
    r'(?P<scope>.{0,80}?)\b(?:at|with|to|@)\s*(?P<company>[^?*]{2,60}?)'
    r'(?:\s+(?:before|previously|in the past))?(?:,?\s+(?:within|in) the (?:last|past) (?P<n>\d+)(?:\s*[-–]\s*(?P<m>\d+))?\s*(?P<unit>months?|years?))?'
    r'\s*\??\s*[*✱]?\s*$', re.I)


def _prior_company_application(store, field, context):
    """Have you applied to this employer before? Grounded in the ledger and mail scan.

    Yes: a confirmed application to this company is recorded in the window.
    No: no attempt of any state is recorded for the company, and this
    company's prior-application email scan is current and found nothing.
    Unknown earlier outcomes abstain.
    """
    match=PRIOR_COMPANY_APPLICATION.match(' '.join(field['label'].split()))
    company=context.get('company','')
    if not match or not company or not context.get('id'):return None
    named=store.company(match['company'].strip(' .'))
    own=store.company(company)
    if (named!=own and not re.search(r'\b'+re.escape(company.split()[0])+r'\b',match['company'],re.I)
            and not employer_mentioned(match['company'],company)):return None
    options=field.get('options') or []
    yes=[o for o in options if o.strip().casefold()=='yes'];no=[o for o in options if o.strip().casefold()=='no']
    if len(yes)!=1 or len(no)!=1:return None
    from datetime import datetime,timedelta
    from .util import now
    current=datetime.fromisoformat(now())
    cutoff=None
    if match['n']:
        span=int(match['m'] or match['n'])
        cutoff=(current-timedelta(days=(30.5*span if match['unit'].lower().startswith('month') else 365.25*span))).isoformat()
    history=[row for row in store.application_history() if own in row['company_keys'] and row['job_id']!=context['id']
             and row['state']!='prepared']
    if any(row['state'] in {'unknown','submitting','awaiting_verification'} for row in history):return None
    confirmed=[row for row in history if row['state']=='confirmed' and (cutoff is None or (row['attempted'] or '')>=cutoff)]
    if confirmed:
        return {'value':yes[0],'provenance':{'recorded_company_application':confirmed[0]['id']}}
    if [row for row in history if row['state']=='confirmed']:
        return None if cutoff is None else {'value':no[0],'provenance':{'recorded_company_application_outside':cutoff}}
    if history or not store.settings()['gmail_prior_applications']:return None
    from .prior_applications import require_recent_check,check_saved
    try:
        require_recent_check(store,context);check_saved(store,context)
    except Blocked:
        return None
    return {'value':no[0],'provenance':{'no_recorded_company_application':own,'prior_mail_scan':'current'}}


def resolve(store, host, field, provider=None, context=None):
    if field.get('type')=='ashby_education':
        from .ashby_education import resolve as education
        return education(store,field)
    label=field['label'];options=field.get('options',[]);context=dict(context or {})
    context['max_sentences']=_sentence_cap(field,context)
    context['single_line']=field.get('type')=='text'
    context['field_context']=field_context(host,field,context)
    from .history_answers import derived_answer as history_derived_answer
    from .standing_answers import derived_answer as standing_derived_answer
    from .application_preferences import (advertised_date_answers, advertised_schedule, advised_technical_preference,
                                          employer_application_terms, employer_relationship_disclosure,
                                          fixed_summer_program_dates,
                                          stale_internship_cohort, standard_acknowledgment)
    if availability_conflict(field,context):
        preferred=stale_internship_cohort(field,context,store.facts(),store.settings())
        if preferred:return {'field':field,**preferred}
        raise Blocked('posting_question_conflict',label)
    if field.get('type')=='combobox' and not options:
        if field.get('required') or field.get('value'):raise Blocked('unsupported_widget',label+' — dropdown options were not available for validation')
        return None
    pending_binding=None
    from .materials import writing_context,writing_context_hash
    source_hash=writing_context_hash(store,context)
    context.update(writing_context(store))
    if REFUSE.search(label):raise Blocked('human_work_sample',label)
    protected=protected_from_model(field)
    option_translator=provider
    if protected:provider=None
    past_application = _recorded_imc_application(store,field,context)
    if past_application:
        store.resolve_known_question(host,label,options,field=field,context=context)
        return {'field':field,**past_application}
    student_confirmation=_current_enrollment(store,label,options) if STUDENT_QUESTION.fullmatch(label.strip()) else None
    if student_confirmation:
        if not _fits_writing_limits(student_confirmation['value'],field,context):raise Blocked('answer_too_long',label)
        validate_numeric(student_confirmation['value'],field)
        return {'field':field,**student_confirmation}
    # This historical date cannot be inferred from a college start date. It
    # must use the explicit fact, including when older model writing is cached.
    explicit_year=field_key(label)=='high_school_graduation_year'
    exact_name=field.get('type')=='text' and field_key(label)=='full_name' and 'full_name' in store.facts()
    graduation_confirmation=_graduation_confirmation(store,field) or _closest_graduation_month(store,field)
    saved=None if graduation_confirmation or student_confirmation else store.saved_answer(host,label,options,field=field,context=context)
    if protected and not saved and model_derivable(field):
        grounded=_grounded_page_answer(store,host,field,context)
        if grounded:
            store.resolve_known_question(host,label,options,field=field,context=context)
            return {'field':field,**grounded}
    if APPLICANT_VIDEO_LINK.search(label) and (not saved or saved['fact_key']):
        if field.get('required') or field.get('value'):
            raise Blocked('missing_fact',label)
        return None
    identity_survey=SENSITIVE_IDENTITY.fullmatch(label.strip())
    if (identity_survey or OFFICE_COMMUTE.search(label)) and (not saved or saved['fact_key']):
        declined=_unanswered_demographic_decline(store,field) if identity_survey else None
        if declined:
            store.resolve_known_question(host,label,options,field=field,context=context)
            return declined
        if field.get('required') or field.get('value'):raise Blocked('missing_fact',label)
        return None
    if INDUSTRY_YEARS_QUESTION.fullmatch(label.strip()) and not saved:
        if field.get('required') or field.get('value'):
            raise Blocked('missing_fact',label+' — confirm industry experience separately from general experience')
        return None
    if not saved and (requires_application_approval(field) or 'privacy' in label.casefold()):
        approved=(employer_application_terms(field,context,store.facts())
                  or standard_acknowledgment(field,context,store.facts()))
        if approved:
            store.resolve_known_question(host,label,options,field=field,context=context)
            return {'field':field,**approved}
    if requires_application_approval(field) and not saved:
        filled=bool(field.get('value')) and (field['type']!='checkbox' or field['value']!='No')
        if field.get('required') or filled:raise Blocked('application_agreement_review',label)
        return None
    if not saved:
        ordinary=(employer_relationship_disclosure(store,field,context)
                  or advertised_date_answers(field,context,store.facts(),store.settings())
                  or fixed_summer_program_dates(field,context,store.facts())
                  or advertised_schedule(field,context,store.facts(),store.settings())
                  or advised_technical_preference(field,context,store.facts(),store.settings())
                  or _adult_or_permit_answer(store,field) or _combined_messaging_decline(store,field)
                  or _student_visa_answer(store,field,context)
                  or _employer_visa_fact_answer(store,field,context)
                  or _phone_country_answer(store,field) or _employer_authorization_support(store,field,context)
                  or _us_eeo_ethnicity(store,field,context)
                  or _prior_company_application(store,field,context)
                  or history_derived_answer(store,field,context)
                  or standing_derived_answer(store,field,context))
        if ordinary:
            if ordinary['provenance'].get('application_preference'):
                if not _fits_writing_limits(ordinary['value'],field,context):raise Blocked('answer_too_long',label)
                validate_numeric(ordinary['value'],field)
            store.resolve_known_question(host,label,options,field=field,context=context)
            return {'field':field,**ordinary}
    # Exact saved approvals take precedence over generated answer caches.
    # Chronological confirmations still use the current confirmed dates.
    from .page_answers import cached as page_cached
    stale_writing=None
    writing=None if protected or exact_name or explicit_year or student_confirmation or graduation_confirmation or saved else (page_cached(store,host,field,context) or store.writing_answer(host,label,options))
    if writing:
        try:
            _validate_writing(store,writing)
            if context['single_line'] and re.search(r'[\r\n]',writing['value']):raise Blocked('writing_upgrade_needed')
            if store.settings()['tailored_writing'] and not writing['provenance'].get('tailored'):raise Blocked('writing_upgrade_needed')
            if writing['provenance'].get('tailored') and writing['provenance'].get('context_hash')!=writing_context_hash(store,context):raise Blocked('stale_writing_context')
            if writing['provenance'].get('context_answer') and writing['provenance'].get('field_hash')!=digest(context['field_context']):raise Blocked('stale_writing_context')
            if not _fits_writing_limits(writing['value'],field,context):raise Blocked('answer_too_long',label)
            validate_numeric(writing['value'],field)
        except Blocked as error:
            if provider:store.db.execute('DELETE FROM writing_answers WHERE id=?',(store.question_key(host,label,options),))
            else:stale_writing=error
        else:
            store.resolve_known_question(host,label,options,field=field,context=context)
            return {'field':field,**writing}
    if field.get('section_entry',0)>0 and field.get('section') in {'education','employment'} and not saved:
        if field.get('required') or field.get('value'):raise Blocked('repeated_entry_review','Confirm the answer for this specific '+field['section']+' entry')
        return None
    key=None;template=None;derived=student_confirmation;draft_rejection=None
    if saved:
        exact=_field_fact_key(store,label,context)
        if field.get('section')=='education' and re.fullmatch(r'(start|end) date (month|year)\s*\*?',label,re.I):
            exact='college_start' if label.lower().startswith('start') else 'graduation'
        legacy_literal=not saved['fact_key'] and not store.db.execute('SELECT 1 FROM question_contexts WHERE id=?',(saved['id'],)).fetchone()
        if legacy_literal and (field.get('section') or context.get('company')):
            fact=store.facts().get(exact)
            if not fact or not _compatible_field(exact,field,context):raise Blocked('stale_answer',label)
            expected=present(exact,fact['value'],field)
            if options:
                try:expected=_option_value(exact,expected,options,context)
                except Blocked:raise Blocked('stale_answer',label)
            if saved['value']!=expected:raise Blocked('stale_answer',label)
        if saved['fact_key'] and (not _compatible_field(saved['fact_key'],field,context) or exact and exact!=saved['fact_key']):
            raise Blocked('stale_answer',label)
        if saved['fact_key']:
            fact=store.facts().get(saved['fact_key'])
            if not fact:raise Blocked('stale_answer',label)
            if saved['fact_key'] in {'worked_outside_resume','contacts_outside_resume'}:
                named,prior_match=_employer_scope(store,host,label,context,saved['fact_key'])
                if (fact['value']!='No' or not named or prior_match
                        or _employer_history_key(label)!=saved['fact_key']):raise Blocked('stale_answer',label)
        key=saved['fact_key']
        value=present(key,fact['value'],field) if key else saved['value']
        provenance=({'fact_key':key,'revision':fact['revision']} if key and fact['value']!=saved['value']
                    else {'answer_id':saved['id'],'revision':saved['revision']})
    else:
        key=None if student_confirmation else _field_fact_key(store,label,context)
        if key and not _compatible_field(key,field,context):raise Blocked('mapping_review',label)
        if key=='name_pronunciation' and key not in store.facts():
            derived=_context_pronunciation(store,field)
            if derived:key=None
        if (key=='conflict_disclosures' and key not in store.facts()
                and re.search(r'do you have.{0,10}(?:a\)|any)',label,re.I)
                and not re.search(r'want to|intend to|plan to|continue',label,re.I)
                and store.facts().get('outside_business_activity',{}).get('value')=='Yes'):
            # A confirmed positive answers an any-of declaration. A negative
            # cannot establish the absence of the other listed conflicts.
            derived={'value':'Yes','provenance':{'outside_business_activity_revision':store.facts()['outside_business_activity']['revision']}}
            key=None
        if key and key not in store.facts():
            explicit=_explicit_context_answer(store,host,field,key,provider,context)
            if explicit:return explicit
        education_date=field.get('section')=='education' and bool(re.fullmatch(r'(start|end) date (month|year)\s*\*?',label,re.I))
        if education_date:key='college_start' if label.lower().startswith('start') else 'graduation'
        # A posting's distinctive first company word can establish a short-form
        # employer mention. Abstain if that same word appears in prior employers.
        employer_fact=_employer_history_key(label)
        if employer_fact and store.facts().get(employer_fact,{}).get('value')=='No':
            employer_named,prior_match=_employer_scope(store,host,label,context,employer_fact)
            if employer_named and not prior_match:key=employer_fact
        if (not key and re.search(r'(?:authorized|eligible) to work',label,re.I)
                and GENERIC_WORK_COUNTRY.search(label) and _us_location(work_country_location(context))
                and _compatible_field('work_authorized_us',field,context)):key='work_authorized_us'
        binding=None if protected else contextual_binding(store,host,field,context)
        if binding and not education_date:
            # Exact semantic rules supersede older model-selected bindings.
            key=key or (binding['fact_key'] if _compatible_field(binding['fact_key'],field,context) else None)
            if not key:template=next((t for t in store.templates() if t['id']==binding['template_id']),None)
        if key=='country' and not store.facts().get('country'):
            location=store.facts().get('location',{})
            # Current residence is geography, not citizenship. A North American +1 alone is insufficient.
            if re.fullmatch(r'Berkeley,?\s+(?:CA|California)(?:,?\s+United States)?',location.get('value',''),re.I):
                derived={'value':'United States','provenance':{'residence_location_revision':location['revision']}}
        status_answer=_work_status_answer(store,field,key,context)
        if status_answer:derived=status_answer;key=None
        cat=category(label) if field.get('type') in ('text','textarea') and not options else None
        is_writing=not options and field.get('type') in ('text','textarea') and (cat or re.search(r'example|describe|tell us|why|what.*(?:interests|excites)|share.*(?:work|project)',label,re.I))
        if is_writing and not key and provider and store.settings()['tailored_writing']:
            writing_abstention=_abstention_key(store,'draft_answer_rejected',context)
            if _abstained(store,writing_abstention):
                raise Blocked('writing_unsupported','The same approved sources already failed review for this question; add supporting context or approve an exact answer')
            if writing_context_hash(store,context)!=source_hash:raise Blocked('stale_writing_context','Confirmed facts or approved sources changed before generation')
            from .config import FACTS
            context['confirmed_facts']={k:{'label':FACTS[k],'value':v['value']} for k,v in store.facts().items()}
            choices=_approved_sentences(store,context)
            from .voice import guidance
            # A description of how the applicant writes. It carries no claims.
            context['style_profile']=guidance(store)
            try:draft=provider.draft_answer(label,choices,context,field.get('maxlength',-1)) if choices else {}
            finally:context.pop('style_profile',None)
            if writing_context_hash(store,context)!=source_hash:raise Blocked('stale_writing_context','Confirmed facts or approved sources changed during generation')
            draft_rejection=draft.get('rejected')
            ids=draft.get('sentence_ids',[]);by_id={x['id']:x for x in choices}
            if draft.get('answer') and ids and all(x in by_id for x in ids):
                parts=[{k:v for k,v in by_id[x].items() if k!='id'} for x in ids]
                draft['answer']=re.sub(r'[\r\n]+', ' ', draft['answer']).strip() if context['single_line'] else draft['answer']
                writing={'value':draft['answer'],'provenance':{'tailored':True,'sample_parts':parts,'text_hash':digest(draft['answer']),'context_hash':source_hash}}
                _validate_writing(store,writing)
                if not _fits_writing_limits(writing['value'],field,context):raise Blocked('answer_too_long',label)
                store.save_writing_answer(host,label,options,writing);store.resolve_known_question(host,label,options,field=field,context=context)
                return {'field':field,**writing}
            if draft_rejection:
                # A rejected review must not be bypassed by the older generic
                # template/quotation fallback, which was not reviewed for this question.
                _abstain(store,writing_abstention,'draft_answer_rejected',label)
                raise Blocked('writing_unsupported',draft_rejection)
        if not template and cat:
            choices=[t for t in store.templates() if t['category']==cat]
            selected=choices[0]['id'] if len(choices)==1 else provider.choose_answer(label,choices) if choices and provider else None
            template=next((t for t in choices if t['id']==selected),None)
        if graduation_confirmation:
            key=None;template=None;derived=graduation_confirmation
        if not key and not derived:
            derived=(_confirmed_summer_start_answer(store,field,context) or _routine_logistics(store,field,context)
                     or _context_preference(store,label,options,context,field))
        if not key and not template:derived=derived or _role_answer(label,options,context,store) or _resume_internship(store,label) or _discovery_answer(label,options,context) or _local_campus_answer(store,label) or _chronological_academic_year(store,label) or _current_enrollment(store,label,options) or _us_citizen_or_resident(store,label,options) or _export_citizenship_answer(store,label,options) or _cohort_answer(store,field,context)
        if key and key not in store.facts() and provider and store.settings()['tailored_writing'] and key in {'school','degree','major','skills','location','city','state','alternate_email'}:
            key=None  # Approved context may state an ordinary fact not separately entered.
        if not template and not derived and (not key or key not in store.facts()):
            declined=_unanswered_demographic_decline(store,field)
            # Keep supplied personal context ahead of the opt-out preference,
            # but do not spend inference allowance on an unanswered survey.
            personal_context=declined and (
                any(k in store.facts() and _compatible_field(k,field,context)
                    for k in ('race','gender','pronouns','veteran','disability'))
                or any('template_id' in c and re.search(
                    r'\b(?:sexual orientation|gender|pronouns?|race|ethnic\w*|veteran|military|disabil\w*)\b',c['text'],re.I)
                    for c in _approved_sentences(store,context)))
            if declined and not personal_context:
                store.resolve_known_question(host,label,options,field=field,context=context)
                return declined
        match_abstention=_abstention_key(store,'match_field',context) if not key and not template and not derived and provider and field.get('required') else None
        if match_abstention and not _abstained(store,match_abstention):
            from .config import FACTS
            facts={k:{'label':FACTS[k],'value':v['value']} for k,v in store.facts().items()
                   if k not in {'worked_outside_resume','contacts_outside_resume'} and _compatible_field(k,field,context)}
            if not re.search(r'summer\s*2027',context.get('title',''),re.I):facts.pop('summer_2027_relocate',None)
            templates=store.templates() if is_writing else []
            # The executor would reject every supplied source in this case.
            # Asking a model cannot create the missing fact or declaration.
            matched=provider.match_field(field,facts,templates,context) if facts or templates else {}
            candidate_keys=set(facts)
            proposed=matched.get('fact_key')
            rejected=not proposed or proposed not in candidate_keys or bool(matched.get('template_id'))
            if (rejected and candidate_keys and not is_writing and store.settings()['model_escalation']
                    and not re.search(r'consent|agree|acknowledge|certify|assessment|work sample',label,re.I)
                    and hasattr(provider,'reconsider_field')):
                matched=provider.reconsider_field(field,{k:v for k,v in facts.items() if k in candidate_keys},[],context)
            proposed_key=matched.get('fact_key');tid=matched.get('template_id')
            if bool(proposed_key) != bool(tid):
                if proposed_key in facts:
                    # These two concepts cannot be conflated even by semantic matching.
                    if _compatible_field(proposed_key,field,context):
                        key=proposed_key;pending_binding={'key':key}
                elif tid:
                    template=next((t for t in store.templates() if t['id']==tid),None)
                    if template and (not is_writing or category(label) not in (None, template['category'])):template=None
                    if template:pending_binding={'template_id':tid}
            if not pending_binding and (facts or templates):_abstain(store,match_abstention,'match_field',label)
        if template and (_foreign_targets(store,template,context) or not _fits_writing_limits(template['body'],field,context)):template=None
        if not template and not key and not derived and provider and is_writing:
            choices=_approved_sentences(store,context)
            ids=provider.choose_sentences(label,choices,context,field.get('maxlength',-1)) if choices else []
            by_id={x['id']:x for x in choices}
            if ids and len(ids)<=4 and len(ids)==len(set(ids)) and all(x in by_id for x in ids):
                parts=[{k:v for k,v in by_id[x].items() if k!='id'} for x in ids]
                writing={'value':' '.join(p['text'] for p in parts),'provenance':{'sample_parts':parts}}
                _validate_writing(store,writing)
                if not _fits_writing_limits(writing['value'],field,context):raise Blocked('answer_too_long',label)
                store.save_writing_answer(host,label,options,writing);store.resolve_known_question(host,label,options,field=field,context=context)
                return {'field':field,**writing}
        # Ordinary structured fields need the factual source library too. Legal,
        # consent, demographic and assessment questions remain explicit approvals.
        sensitive=r'consent|agree|acknowledge|certif|arbitrat|privacy|authoriz|citizen|sponsor|visa|hispanic|latino|ethnic|race|gender|pronoun|veteran|military|disabil|criminal|government|procurement|proficien|assessment|work sample|18 years|\bage\b|full.time.*availab|availab.*full.time'
        context_abstention=(_abstention_key(store,'context_answer',context)
            if (not key and not template and not derived and provider and field.get('required') and not is_writing
                and store.settings()['tailored_writing'] and hasattr(provider,'context_answer')
                and field.get('type') in {'text','textarea','number','select','radio','combobox','yesno','checkbox-group'}
                and not re.search(sensitive,label,re.I)) else None)
        if context_abstention and not _abstained(store,context_abstention):
            if writing_context_hash(store,context)!=source_hash:raise Blocked('stale_writing_context','Confirmed facts or approved sources changed before generation')
            from .config import FACTS
            choices=_approved_sentences(store,{**context,'description':label+' '+context.get('description','')})
            existing_ids={c['id'] for c in choices}
            choices += [{'id':'fact:'+k,'text':v['value'],'fact_key':k,'revision':v['revision']}
                        for k,v in store.facts().items() if k not in {'worked_outside_resume','contacts_outside_resume'} and 'fact:'+k not in existing_ids]
            draft=provider.context_answer(field,choices,{k:{'label':FACTS[k],'value':v['value']} for k,v in store.facts().items()},context) if choices else {}
            if writing_context_hash(store,context)!=source_hash:raise Blocked('stale_writing_context','Confirmed facts or approved sources changed during generation')
            draft_rejection=draft.get('rejected') or draft_rejection
            by_id={x['id']:x for x in choices};ids=draft.get('sentence_ids',[])
            if (isinstance(draft.get('answer'),str) and draft['answer'] and ids and len(ids)==len(set(ids))
                    and all(x in by_id for x in ids) and (not options or _listed_answer(field,draft['answer']))):
                parts=[{k:v for k,v in by_id[x].items() if k!='id'} for x in ids]
                writing={'value':draft['answer'],'provenance':{'tailored':True,'context_answer':True,'sample_parts':parts,
                         'text_hash':digest(draft['answer']),'context_hash':source_hash,'field_hash':digest(context['field_context']),'facts_hash':digest(store.facts())}}
                if field_key(label)=='alternate_email':
                    from .config import validate_fact
                    try:validate_fact('alternate_email',writing['value'])
                    except ValueError:raise Blocked('writing_unsupported','The alternate email is not a valid address') from None
                    if writing['value'].casefold()==store.facts().get('email',{}).get('value','').casefold():raise Blocked('missing_fact','Confirm an alternate email different from the primary address')
                _validate_writing(store,writing);validate_numeric(writing['value'],field)
                if not _fits_writing_limits(writing['value'],field,context):raise Blocked('answer_too_long',label)
                store.save_writing_answer(host,label,options,writing);store.resolve_known_question(host,label,options,field=field,context=context)
                return {'field':field,**writing}
            if not draft_rejection:_abstain(store,context_abstention,'context_answer',label)
        if template:
            value=re.sub(r'[\r\n]+',' ',template['body']).strip() if field.get('type')=='text' else template['body'];provenance={'template_id':template['id'],'revision':template['revision']}
        elif derived:
            value=derived['value'];provenance=derived['provenance']
        else:
            fact=store.facts().get(key)
            if not fact:
                declined=_unanswered_demographic_decline(store,field)
                if declined:
                    store.resolve_known_question(host,label,options,field=field,context=context)
                    return declined
                # Every grounded draft failed review: a model outcome, not a missing personal fact.
                if field.get('required') and draft_rejection:raise Blocked('writing_unsupported',draft_rejection)
                if stale_writing:raise stale_writing
                if field.get('required'):raise Blocked('missing_fact',label)
                store.resolve_known_question(host,label,options,field=field,context=context)
                return None
            value=fact['value'];source_key=key
            if key=='salary' and context.get('id'):
                from .policy import employment_kind
                part_time=store.facts().get('parttime_salary')
                if employment_kind(context)=='part-time' and part_time and part_time.get('confirmed'):
                    # School-year part-time roles use their own confirmed rate.
                    fact=part_time;value=fact['value'];source_key='parttime_salary'
            if key=='salary' and re.search(r'\bhourly (?:rate|pay)\b',label,re.I):
                hourly=re.fullmatch(r'\$?(\d+(?:\.\d+)?)\s*(?:/\s*(?:hr?|hours?)|per hour|hourly)',value,re.I)
                if not hourly:raise Blocked('missing_fact','Confirm an hourly pay requirement; an annual amount cannot be converted without a confirmed schedule')
                value=hourly[1]
            value=present(key,value,field)
            provenance={'fact_key':key,'revision':fact['revision']}
            if source_key!=key:provenance['source_fact']=source_key
    if field.get('type')=='checkbox-group' and options and selections(value,options):
        # Exact choices for a question that states how many it wants.
        if not _listed_answer(field,value):raise Blocked('option_mismatch',label)
    elif field.get('type') in ('radio','select','combobox','checkbox','checkbox-group','yesno') and options:
        option_context=({**context,'_prior_employers':_prior_employer_names(store)}
                        if key=='worked_outside_resume' and value=='No' else context)
        try:value=_option_value(key,value,options,option_context)
        except Blocked:
            # A reviewed wording translation can reuse a deterministically
            # matched fact. Protected questions never reach the fact planner.
            mapped=_mapped_option(store,key,field,option_translator) if key and provenance.get('fact_key')==key else None
            if mapped is None:
                explicit=_explicit_context_answer(store,host,field,key,provider,context)
                if explicit:return explicit
                # A profile fact can use a category the employer does not offer.
                # Use the applicant's opt-out only if no exact or approved answer applies.
                declined=None
                if not saved and not any(option.casefold().strip()==value.casefold().strip() for option in options):
                    declined=_unanswered_demographic_decline(store,field)
                if declined:
                    store.resolve_known_question(host,label,options,field=field,context=context)
                    return declined
                raise Blocked('option_mismatch',label)
            value=mapped;provenance={**provenance,'option_mapping':True}
    if field.get('date_format'):value=present(None,value,field)
    if field.get('maxlength',-1)>0 and len(value)>field['maxlength']:raise Blocked('answer_too_long',label)
    validate_numeric(value,field)
    if pending_binding:save_binding(store,host,field,context,**pending_binding)
    store.resolve_known_question(host,label,options,field=field,context=context)
    return {'field':field,'value':value,'provenance':provenance}


def validate_package(store, job, package):
    if package.get("job_id")!=job["id"] or package.get("url")!=job["url"]:
        raise Blocked("package_destination_mismatch")
    if not isinstance(package.get("answers"),list): raise Blocked("invalid_package")
    from .materials import writing_context_hash
    facts=store.facts()
    writing_context={"form_questions":[f["label"] for step in package.get("steps",[]) for f in step.get("fields",[])]}
    for index,answer in enumerate(package["answers"]):
        field=answer["field"]
        prov=answer.get("provenance",{})
        if availability_conflict(field,job):
            if resolve(store,job.get('answer_scope',job['host']),field,context=job)!=answer:
                raise Blocked('posting_question_conflict',field['label'])
            continue
        if requires_application_approval(field):
            if (not ({'answer_id','application_preference'} & prov.keys() or prov.get('grounded_protected'))
                    or resolve(store,job.get('answer_scope',job['host']),field,context=job)!=answer):
                raise Blocked('application_agreement_review',field['label'])
            continue
        if protected_from_model(field) and prov.get('grounded_protected'):
            if resolve(store,job.get('answer_scope',job['host']),field,context=job)!=answer:
                raise Blocked('unsupported_or_stale_answer',field['label'])
            continue
        if protected_from_model(field) and ('sample_parts' in prov or 'template_id' in prov):
            raise Blocked('unsupported_or_stale_answer',field['label'])
        if STUDENT_QUESTION.fullmatch(field['label'].strip()):
            if 'current_student_history' not in prov:raise Blocked('unsupported_or_stale_answer',field['label'])
            if resolve(store,job.get('answer_scope',job['host']),field,context=job)!=answer:
                raise Blocked('unsupported_or_stale_answer',field['label'])
            continue
        if not _fits_writing_limits(answer["value"],field,writing_context):raise Blocked("answer_too_long",field["label"])
        if 'history_entry_id' in prov:
            from .workday_history import validate_answer
            validate_answer(store,answer)
            continue
        if 'sample_parts' in prov:
            if field_key(field['label'])=='high_school_graduation_year' or STUDENT_QUESTION.fullmatch(field['label'].strip()):
                raise Blocked('unsupported_or_stale_answer',field['label'])
            _validate_writing(store,answer)
            if prov.get('tailored') and prov.get('context_hash')!=writing_context_hash(store,job):raise Blocked('stale_writing_context')
            if prov.get('context_answer') and prov.get('field_hash')!=digest(field_context(job.get('answer_scope',job['host']),field,{**job,'previous_answers':package['answers'][:index]})):raise Blocked('stale_writing_context')
            validate_numeric(answer['value'],field)
            from .page_answers import cached as page_cached
            scope=job.get('answer_scope',job['host'])
            if prov.get('page_plan'):
                cached=page_cached(store,scope,field,{**job,'previous_answers':package['answers'][:index]},
                                   version=prov['page_plan'])
            else:
                cached=store.writing_answer(scope,field['label'],field.get('options',[]))
            if cached!={'value':answer['value'],'provenance':prov}:raise Blocked('unsupported_or_stale_sample')
            continue
        if "template_id" in prov:
            template=next((x for x in store.templates() if x["id"]==prov["template_id"]),None)
            if not template or _foreign_targets(store,template,job) or (template["category"]!=category(field["label"]) and not ((contextual_binding(store,job.get("answer_scope",job["host"]),field,job) or {}).get("template_id")==template["id"])) or template["revision"]!=prov["revision"] or (re.sub(r"[\r\n]+"," ",template["body"]).strip() if field.get("type")=="text" else template["body"])!=answer["value"]:
                raise Blocked("unsupported_or_stale_template")
            continue
        expected=resolve(store,job.get("answer_scope",job["host"]),field,context={**job,'previous_answers':package['answers'][:index]})
        if expected != answer:
            raise Blocked("unsupported_or_stale_answer",field["label"])
    for doc in package.get("documents",[]):
        if doc.get('artifact_id'):
            from .application_artifacts import validate
            if doc.get('kind') not in {'supplemental_response','resume'} or not validate(store,job,doc).startswith(b'%PDF-'):
                raise Blocked('artifact_changed')
            continue
        if doc.get("generated"):
            from .letters import validate_generated_document
            validate_generated_document(store,job,doc)
            continue
        actual=store.db.execute("SELECT * FROM documents WHERE kind=?",(doc["kind"],)).fetchone()
        if not actual or doc["hash"]!=actual["hash"] or doc.get("filename")!=actual["filename"]:
            raise Blocked("document_changed")
    if not any(d["kind"]=="resume" for d in package.get("documents",[])):
        raise Blocked("resume_not_in_package")
    for step in package.get("steps",[]):
        for field in step.get("fields",[]):
            if not field.get("required"):continue
            entries=package["documents"] if field["type"]=="file" else package["answers"]
            if not any(x["field"]==field for x in entries):raise Blocked("required_answer_missing",field["label"])
    if package.get("facts_hash")!=digest(facts):
        raise Blocked("facts_changed")
    if package.get('connection'):
        from .platform_browser import validate_connection_package
        validate_connection_package(store,job,package)
    if package.get('browser_agent'):
        from .browser_agent_protocol import validate_browser_package
        validate_browser_package(store,job,package)
