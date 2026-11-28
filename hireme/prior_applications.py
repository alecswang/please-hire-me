"""Mailbox evidence of earlier applications, including those outside this worker.

This evidence can only hold work. It never creates a confirmed submission,
resolves an uncertain attempt, follows an email link or enters model context.
"""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
import json
import re
import random
import time
import unicodedata
from urllib.parse import urlsplit

from .gmail import GmailClient, _body, owner_email
from .recruiting_feedback import AUTHENTICATION_MAIL, _headers, classify
from .util import Blocked, application_identity, company_key, company_normalizer, digest, now

MAX_MESSAGES = 25
FRESH_SECONDS = 15 * 60
START_FRESH_SECONDS = 60
MAX_QUERY_BYTES = 1200
AUTO_SCAN_SECONDS = 30
AUTO_SCAN_PAGES = 25
MAINTENANCE_SCAN_SECONDS = 90
SEARCH_VERSION = 2
CLASSIFIER_VERSION = 3
QUERY = 'in:anywhere'
RECEIPT = (r'(?:received|reviewing) your (?:job )?(?:application|candidacy)'
           r'|your (?:job )?(?:application|candidacy)(?: for [^.!?;\n]{1,200})? (?:has been|was) (?:received|submitted)'
           r'|hemos recibido tu solicitud|nous avons (?:bien )?reçu votre candidature'
           r'|wir haben ihre bewerbung erhalten')
PRIOR = re.compile(r'\b(?:your (?:job )?(?:application|candidacy)|you(?: have)? applied|thank you for applying|thanks for applying|'+RECEIPT+r')\b', re.I)
APPLIED = re.compile(r'\b(?:you(?: have)? applied|thank you for applying|thanks for applying|'+RECEIPT+r')\b',re.I)
APPLICATION_INVITATION = re.compile(r'\b(?:start|begin|submit|complete|finish|create)\s+(?:your|an?)\s+application\b',re.I)
_TIMED_APPLY = r'(?:thank you for|we appreciate you) taking the time to apply'
ROLE = re.compile(r'\b(?:(?:application|candidacy)\s+(?:for|to)|appl(?:ied|ying)\s+(?:for|to)|'
                  r'(?:position|role)\s+(?:of|as)|'+_TIMED_APPLY+r'\s+(?:for|to))\b', re.I)


def _prior_evidence(text):
    if not PRIOR.search(text):return False
    if re.search(r'\bnot reviewing your (?:job )?application (?:any )?further\b',text,re.I):return True
    applied=list(APPLIED.finditer(text))
    for match in applied:
        before=re.split(r'[.!?;\n]',text[:match.start()])[-1]
        after=text[match.end():]
        if (not re.search(r'\b(?:if|unless|whether|should|not|never|once|when)\b',before,re.I)
                and not re.search(r'\b(?:no|pas|nicht)\s*$',before,re.I)
                and not re.match(r'\s+(?:has|have|was|is|will)(?: been| be)? not\b',after,re.I)):return True
    if applied:
        # Independent positive context elsewhere in the message still supplies
        # conservative duplicate evidence when a conditional clause is quoted.
        positive=re.search(r'\byour (?:job )?(?:application|candidacy)(?: for [^.!?;\n]+?)? (?:is under review|is being reviewed|remains under consideration)\b',text,re.I)
        if positive and not re.search(r'\b(?:if|not|never)\b',text[max(0,positive.start()-20):positive.start()],re.I):return True
        return False
    if APPLICATION_INVITATION.search(text):return False
    if re.search(r'\b(?:if|when|once|after)\s+you(?:\s+have)?\s+(?:apply|applied|submit|submitted)\b'
                 r'|\b(?:not|never)\s+(?:\w+\s+){0,3}(?:received|applied|submitted)\b',text,re.I):return False
    return True


def _protocol(store):
    return digest([SEARCH_VERSION,CLASSIFIER_VERSION,sorted(a.casefold() for a in store.settings()['gmail_confirmed_aliases'])])


def _normalized(value):
    return ' '.join(re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', value).casefold()))


def _owner(store):
    return digest(owner_email(store))


def _posting_key(url):
    return digest(application_identity(url))


def _role_key(store, job):
    return digest([company_key(job['company']), _normalized(job['title'])])


def _role_matches(title,text):
    if not title:return False
    text=unicodedata.normalize('NFKC',text).casefold()
    pattern=r'(?<![^\W_])'+r'[\W_]+'.join(re.escape(word) for word in title.split())+r'(?![^\W_])'
    for match in re.finditer(pattern,text):
        before=_normalized(text[:match.start()]);after=_normalized(text[match.end():])
        # A complete role phrase is required. "Software Engineer" cannot
        # consume "Senior Software Engineer" or "Software Engineer Intern".
        prefix=(not before or re.search(r'\b(?:(?:application|candidacy|appl(?:ied|ying))\s+(?:for|to)(?:\s+(?:the|our|a|an))?|(?:position|role)\s+(?:of|as)|your application)$',before)
                or re.fullmatch(_TIMED_APPLY+r' (?:for|to)(?: (?:the|our|a|an))?',
                                _normalized(re.split(r'[.!?;]',text[:match.start()])[-1])))
        boundary=bool(re.match(r'''^[\s)\]}"']*(?:[.!?;]|[,:]\s+(?:and|but|we|our|you|your|please|thank|thanks)\b)''',text[match.end():]))
        suffix=not after or boundary or bool(re.match(r'(?:position|role|at|application)\b',after))
        if prefix and suffix:return True
    return False


def _company_keys(store, company):
    aliases=store.settings()['company_aliases'];normalize=company_normalizer(aliases)
    canonical = normalize(company)
    keys = {canonical, company_key(company)}
    for key, value in aliases.items():
        if normalize(key) == canonical: keys.update((company_key(key), company_key(value)))
    bindings=list(store.db.execute('SELECT company_key,email_company_key FROM prior_application_company_names'))
    while True:
        before=set(keys)
        for row in bindings:
            if keys & set(row):keys.update(row)
        if keys==before:break
    return {key for key in keys if key}


def public_company_name(job,checkpoint=None,deadline=None):
    from .gmail import greenhouse_employer_name
    return greenhouse_employer_name(job,checkpoint=checkpoint,deadline=deadline)


def resolve_company(store,job):
    """Bind a feed's opaque board slug using official public employer metadata."""
    if 'greenhouse.io' not in job.get('host',''):return
    ck=company_key(job['company'])
    if store.company(job['company'])!=ck:return  # Explicit applicant-supplied alias.
    if store.db.execute('SELECT 1 FROM prior_application_company_names WHERE company_key=?',(ck,)).fetchone():return
    try:name=public_company_name(job,checkpoint=store.checkpoint,deadline=getattr(store,'run_deadline',None))
    except Exception:
        store.checkpoint()
        raise Blocked('prior_application_company_review','The official employer name could not be verified for the email search. Retry or add a confirmed company alias.') from None
    if not isinstance(name,str) or not 1<=len(name.strip())<=200 or not company_key(name):
        raise Blocked('prior_application_company_review','Confirm the employer name through a company alias before its email history can be checked.')
    source='https://boards-api.greenhouse.io/v1/boards/'+urlsplit(job['url']).path.strip('/').split('/')[0]
    store.db.execute('INSERT OR IGNORE INTO prior_application_company_names VALUES(?,?,?,?,?)',(ck,company_key(name),name,source,now()))


def _resolve_company_search(store,company):
    if not company or not company_key(company):return
    # Prefixes only choose public boards to inspect. They never establish a
    # company match; the returned official employer name supplies that binding.
    rows=store.db.execute("""SELECT payload FROM jobs WHERE company_key LIKE ?
        AND host IN ('boards.greenhouse.io','job-boards.greenhouse.io','boards.eu.greenhouse.io','job-boards.eu.greenhouse.io')
        GROUP BY company_key LIMIT 6""",(company_key(company)+'%',))
    for row in rows:
        try:resolve_company(store,json.loads(row['payload']))
        except Blocked as error:
            if error.reason!='prior_application_company_review':raise


class _Links(HTMLParser):
    def __init__(self): super().__init__(); self.urls = []
    def handle_starttag(self, tag, attrs):
        if tag == 'a' and len(self.urls) < 100:
            self.urls.extend(value for name, value in attrs if name == 'href' and isinstance(value, str))


def _urls(part, depth=0):
    if depth > 12 or not isinstance(part, dict): return []
    links = _Links()
    # _body strips markup; decode just this HTML part to retain inert hrefs.
    if part.get('mimeType') == 'text/html':
        import base64
        encoded = part.get('body', {}).get('data', '')
        if isinstance(encoded, str) and len(encoded) <= 200000:
            try: links.feed(base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)).decode('utf-8', errors='replace'))
            except (ValueError, TypeError): pass
    result = links.urls
    for child in part.get('parts', [])[:100]: result.extend(_urls(child, depth+1))
    return result[:100]


def ingest(store, message, *, company=None):
    """Retain a bounded receipt passage, never an entire message or attachment."""
    owner = owner_email(store); headers = _headers(message)
    sender = parseaddr(headers.get('from', ''))[1].casefold()
    recipients = {address.casefold() for _, address in getaddresses([headers[k] for k in ('to', 'cc', 'delivered-to') if headers.get(k)])}
    owners={owner,*(a.casefold() for a in store.settings()['gmail_confirmed_aliases'])}
    forwarded=bool(re.match(r'\s*(?:fw|fwd):',headers.get('subject',''),re.I))
    if not owners.intersection(recipients) or sender in owners and not forwarded: return False
    identity = message.get('id')
    if not isinstance(identity, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', identity): return False
    try: received = int(message.get('internalDate', '0')) / 1000
    except (ValueError, TypeError, OverflowError): return False
    if not 0 < received <= time.time()+300: return False
    subject = ' '.join(headers.get('subject', '').split())[:300]
    body = _body(message.get('payload', {}))[:100000]
    if AUTHENTICATION_MAIL.search(subject+'\n'+body) or re.match(r'\s*re:', subject, re.I): return False
    if forwarded:
        # Forwarded text is review evidence only. Require a confirmed owner to
        # forward it and preserve the original recipient, never trust a sender
        # or authentication claim copied into the body.
        original=re.search(r'(?:Begin forwarded message:|[- ]+Forwarded message[- ]+)\s*([\s\S]+)',body,re.I)
        original_to=re.search(r'^To:\s*(.+)$',original[1],re.M|re.I) if original else None
        if sender not in owners or not original_to or not owners.intersection(a.casefold() for _,a in getaddresses([original_to[1]])):return False
        body=original[1]
    body = re.split(r'\n(?:On .{0,300}wrote:|[- ]*Original Message[- ]*)', body, maxsplit=1, flags=re.I)[0]
    body = '\n'.join(line for line in body.splitlines() if not line.lstrip().startswith('>'))
    text=re.sub(r"n['’]t\b",' not',subject+'\n'+body,flags=re.I)
    category = classify('',text)
    # Recruiting-stage classification is deliberately strict. A receipt need
    # not establish a later stage to provide evidence of an earlier application.
    if not _prior_evidence(text) and not (PRIOR.search(text) and category in {'rejection','assessment','interview','offer'}):return False
    passages = [line.strip()[:2000] for line in body.splitlines() if ROLE.search(line)][:6]
    text = _normalized(re.sub(r'https?://[^\s<>]+',' ',text))
    aliases=store.settings()['company_aliases'];normalize=company_normalizer(aliases)
    candidates = {row[0] for row in store.db.execute('SELECT DISTINCT company FROM jobs')}
    if company:candidates.add(company)
    names=set();bindings=list(store.db.execute('SELECT company_key,email_company_key,name FROM prior_application_company_names'))
    for name in candidates:
        labels={name}
        for key,value in aliases.items():
            if normalize(key)==normalize(name):labels.update((key,value))
        labels.update(row['name'] for row in bindings if row['company_key'] in {company_key(name),normalize(name)})
        names.update(company_key(label) for label in labels if len(company_key(label))>=2
                     and ' '+_normalized(label)+' ' in ' '+text+' ')
    # Keep a name actually present in the email, rather than a mutable alias
    # target. Later alias edits can supplement this original identity.
    ck = max(names,key=lambda key:(len(key),key)) if names and len({min(_company_keys(store,name)) for name in names})==1 else ''
    urls = re.findall(r'https://[^\s<>"\']+', body) + _urls(message.get('payload', {}))
    keys = sorted({_posting_key(url.rstrip('.,;:!?)')) for url in urls[:100] if url.startswith('https://')})
    domain = sender.rsplit('@', 1)[-1]
    authentication = headers.get('authentication-results', '')
    verified = bool(not forwarded and '@' in sender and authentication.lstrip().startswith('mx.google.com;') and re.search(
        r'dkim=pass\b[^;]*(?:header\.d=|header\.i=@)(?:[a-z0-9-]+\.)*'+re.escape(domain)+r'(?:\s|;|$)', authentication, re.I))
    excerpt = (passages[0] if passages else next((line.strip() for line in body.splitlines() if PRIOR.search(line)), subject))
    excerpt = re.sub(r'https://\S+', '[link]', excerpt)[:600]
    # URLs and account-like strings are unnecessary in the searchable passage.
    # Keep punctuation so a sentence boundary after a complete role is not
    # mistaken for a qualifier. URLs and addresses remain unnecessary here.
    role_text = '\n'.join(re.sub(r'https://\S+|[\w.+-]+@[\w.-]+', ' ',part) for part in [subject,*passages])[:12000]
    with store.transaction():
        if owner_email(store) != owner: return False
        # An explicit company search can repair inferred attribution. Never
        # change an applicant's confirmed or dismissed review during a scan.
        if ck:
            store.db.execute("""UPDATE prior_application_mail SET company_key=?,revision=revision+1,updated=?
                WHERE owner_hash=? AND message_id=? AND state='pending' AND company_key!=?
                  AND (? OR company_key='')""",(ck,now(),digest(owner),identity,ck,company is not None))
        mid=digest([digest(owner),identity])
        added=bool(store.db.execute('''INSERT OR IGNORE INTO prior_application_mail
            (id,owner_hash,message_id,received,sender,subject,excerpt,role_text,posting_keys,company_key,
             category,sender_verified,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (mid,digest(owner),identity,
             datetime.fromtimestamp(received,timezone.utc).isoformat(timespec='seconds'),sender[:320],subject,
             excerpt,role_text,json.dumps(keys),ck,category,int(verified),now(),now())).rowcount)
        if store.db.execute('SELECT state FROM prior_application_mail WHERE id=?',(mid,)).fetchone()[0]=='pending':
            store.db.execute('UPDATE prior_application_mail SET role_text=?,revision=revision+1,updated=? WHERE id=? AND role_text!=?',(role_text,now(),mid,role_text))
            candidates_added=sum(store.db.execute('INSERT OR IGNORE INTO prior_application_mail_companies VALUES(?,?)',(mid,name)).rowcount for name in sorted(names))
            if candidates_added and not added:
                store.db.execute('UPDATE prior_application_mail SET revision=revision+1,updated=? WHERE id=?',(now(),mid))
        return added


def matches(store, job):
    try: owner = _owner(store)
    except Blocked: return []
    keys = _company_keys(store, job['company']); posting = _posting_key(job['url']); title = _normalized(job['title'])
    marks = ','.join('?' for _ in keys) or 'NULL'
    rows = store.db.execute(f'''SELECT * FROM prior_application_mail WHERE (owner_hash=? OR state='confirmed') AND state!='dismissed'
        AND (company_key IN ({marks}) OR instr(posting_keys,?)>0 OR job_id=? OR selected_posting_key=?
             OR EXISTS(SELECT 1 FROM prior_application_mail_companies c WHERE c.mail_id=prior_application_mail.id AND c.company_key IN ({marks})))''',
        (owner,*sorted(keys),posting,job['id'],posting,*sorted(keys)))
    result=[]
    for row in rows:
        if row['state']=='confirmed':
            reason = 'Reviewed email link' if (row['job_id']==job['id'] or row['selected_posting_key']==posting
                                               or row['selected_role_key'] in {digest([key,title]) for key in keys}) else None
        elif posting in json.loads(row['posting_keys']): reason = 'Exact posting link in application email'
        elif any(_role_matches(title,line) for line in row['role_text'].splitlines()):
            reason = 'Company and exact role in application email' if row['company_key'] in keys else 'Possible employer and exact role in application email'
        else: reason = None
        if reason: result.append({**dict(row),'match_reason':reason})
    return result


def check_saved(store, job):
    if not store.db.execute('SELECT 1 FROM prior_application_mail LIMIT 1').fetchone():return
    if matches(store,job):
        raise Blocked('prior_application_email', 'Email indicates an earlier application for this role. Review Past applications in Connections before applying again.')


def _scope(store, company):
    return store.company(company) if company else '*'


def _query(store, company):
    if not company: return QUERY
    aliases=set();preferred=[]
    for key,value in store.settings()['company_aliases'].items():
        if store.company(key)==store.company(company):
            aliases.update((key,value))
            if company_key(key)==company_key(company):preferred.append(value)
    keys=_company_keys(store,company)
    official={row['name'] for row in store.db.execute('SELECT company_key,email_company_key,name FROM prior_application_company_names')
              if row['company_key'] in keys or row['email_company_key'] in keys}
    labels=dict.fromkeys([company,*sorted(official),*sorted(preferred),*sorted(aliases)])
    terms = ['"'+' '.join(re.findall(r'[^\W_]+',label))+'"' for label in labels if company_key(label)]
    query=QUERY+' {'+' '.join(terms)+'}'
    # A successful search must cover every confirmed name. Silently omitting
    # aliases can incorrectly certify a company as checked. Keep oversized
    # searches scoped and fail closed rather than dropping names or searching
    # the whole mailbox.
    if len(query.encode('utf-8'))>MAX_QUERY_BYTES:
        raise Blocked('prior_application_company_review','Too many or too-long company names for a complete email search. Consolidate the confirmed company aliases and retry.')
    return query


def _same_search(saved, current):
    """Compare only our generated query grammar, with Gmail's OR semantics."""
    def terms(query):
        query=re.sub(r'^after:[0-9]+ ', '', query)
        if query==QUERY:return frozenset()
        match=re.fullmatch(re.escape(QUERY)+r' \{("[^"\r\n]+"(?: "[^"\r\n]+")*)\}',query)
        if not match:return None
        return frozenset(' '.join(value.casefold().split()) for value in re.findall(r'"([^"]+)"',match[1]))
    expected=terms(current)
    return expected is not None and terms(saved)==expected


MAIL_SERVICE_FAILURES = {'prior_application_mail_access_denied', 'prior_application_mail_rate_limited'}


def _scan_failure(error):
    """Classify only bounded, allowlisted API codes, never provider messages."""
    status=getattr(getattr(error,'resp',None),'status',None)
    diagnostic={'category':'http' if type(status) is int and 100<=status<=599 else 'other'}
    if diagnostic['category']=='http':diagnostic['status']=status
    codes=set()
    content=getattr(error,'content',None)
    if isinstance(content,(str,bytes)) and len(content)<=65536:
        try:
            payload=json.loads(content)
            errors=payload.get('error',{}).get('errors',[])
            if isinstance(errors,list):
                allowed={'rateLimitExceeded','userRateLimitExceeded','dailyLimitExceeded',
                         'insufficientPermissions','accessNotConfigured','forbidden','authError'}
                codes={item.get('reason') for item in errors if isinstance(item,dict)
                       and isinstance(item.get('reason'),str) and item['reason'] in allowed}
        except (ValueError,TypeError,AttributeError):pass
    if codes:diagnostic['reasons']=sorted(codes)
    if status==429 or status==403 and codes & {'rateLimitExceeded','userRateLimitExceeded','dailyLimitExceeded'}:
        failure=Blocked('prior_application_mail_rate_limited',
            'Gmail temporarily limited email-history checks. Saved progress and duplicate holds are preserved; try again after the provider limit clears.')
        failure.rate_retry_allowed='dailyLimitExceeded' not in codes
        failure.retry_after_seconds=None
        response=getattr(error,'resp',None)
        try:
            value=response.get('retry-after') if hasattr(response,'get') else None
            if isinstance(value,str) and len(value)<=256:
                failure.retry_after_seconds=(int(value) if re.fullmatch(r'[0-9]{1,12}',value)
                    else max(0,parsedate_to_datetime(value).timestamp()-time.time()))
        except (ValueError,TypeError,OverflowError):pass
        return diagnostic,failure
    if status in {401,403}:
        return diagnostic,Blocked('prior_application_mail_access_denied',
            'Gmail denied email-history access. Check Gmail permissions and API access in Connections before retrying; reconnecting may be required. No application was attempted.')
    return diagnostic,Blocked('prior_application_mail_unavailable',
        'Gmail history could not be checked. Reconnect or retry the scan; existing email holds are preserved.')


def scan(store, *, company=None, restart=False, client_factory=None, work_deadline=None):
    """One resumable page, including archived, spam and trash mail without an initial date cutoff."""
    from .store import worker_lock
    if company is not None and (not isinstance(company,str) or not 1<=len(company.strip())<=200 or not company_key(company)): raise ValueError('Choose a company name with letters or digits, up to 200 characters')
    if type(restart) is not bool: raise ValueError('Choose whether to restart the scan')
    if not store.settings()['gmail_prior_applications']: raise Blocked('gmail_prior_applications_disabled','Enable checking Gmail for past applications in Email automation first.')
    with worker_lock(store.root,'prior-mail'):
        owner = _owner(store); scope = _scope(store,company)
        try:
            store.checkpoint()
            _resolve_company_search(store,company)
            query = _query(store,company)
            state=store.db.execute('SELECT * FROM prior_application_scans WHERE owner_hash=? AND company_key=?',(owner,scope)).fetchone()
            protocol=_protocol(store)
            prior_protocol=store.db.execute('SELECT protocol FROM prior_scan_protocols WHERE owner_hash=? AND company_key=?',(owner,scope)).fetchone()
            # Feeds can alternate the capitalization of one employer while
            # sharing its canonical scan scope. Gmail searches ignore case;
            # preserve the cursor and proof for the same search terms.
            if state and (restart or not _same_search(state['query'],query) or not prior_protocol or prior_protocol[0] not in {protocol,protocol+':backfill'}): state=None
            pending=json.loads(state['pending']) if state and state['completed'] is None else []
            next_page=state['next_page'] if state and state['completed'] is None else ''
            started=state['started'] if state and state['completed'] is None else time.time()
            if state and state['completed'] is not None: query=f'after:{int(state["started"])-86400} '+query
            elif state: query=state['query']
            def valid_owner():
                store.checkpoint()
                if _owner(store)!=owner or _protocol(store)!=protocol or not store.settings()['gmail_prior_applications']: raise Blocked('prior_application_scan_changed','Email identity or preferences changed; scan stopped.')
            def save(completed=None):
                with store.transaction():
                    valid_owner()
                    store.db.execute('INSERT OR REPLACE INTO prior_application_scans VALUES(?,?,?,?,?,?,?,?)',
                        (owner,scope,query,json.dumps(pending),next_page,started,completed,now()))
                    phase_protocol=protocol if query.startswith('after:') else protocol+':backfill'
                    store.db.execute('INSERT OR REPLACE INTO prior_scan_protocols VALUES(?,?,?)',(owner,scope,phase_protocol))
            # Invalidate any previous freshness proof before a new remote read.
            save()
            client=(client_factory or GmailClient)(store)
            valid_owner()
            if digest(client.email.casefold())!=owner: raise Blocked('gmail_account_mismatch')
            messages=client.service.users().messages()
            if not pending:
                options={'userId':'me','q':query,'maxResults':MAX_MESSAGES,'includeSpamTrash':True}
                if next_page: options['pageToken']=next_page
                page=messages.list(**options).execute();valid_owner()
                items=page.get('messages',[])
                if (not isinstance(items,list) or len(items)>MAX_MESSAGES or any(not isinstance(item,dict)
                        or not isinstance(item.get('id'),str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',item['id']) for item in items)):
                    raise ValueError('Incomplete message page')
                pending=[item['id'] for item in items]
                next_page=page.get('nextPageToken','')
                if not isinstance(next_page,str) or len(next_page)>4096: raise ValueError('Invalid cursor')
                if next_page and state and next_page==state['next_page']:raise ValueError('Repeated cursor')
                save()
            processed=added=0;deadline=time.monotonic()+30
            if work_deadline is not None:deadline=min(deadline,work_deadline)
            for identity in list(pending):
                if time.monotonic()>=deadline: break
                valid_owner()
                existing=store.db.execute('SELECT company_key,state FROM prior_application_mail WHERE owner_hash=? AND message_id=?',(owner,identity)).fetchone()
                if not existing or existing['state']=='pending':
                    from googleapiclient.errors import HttpError
                    try: message=messages.get(userId='me',id=identity,format='full').execute()
                    except HttpError as error:
                        if error.resp.status!=404: raise
                        pending.remove(identity);processed+=1;save();continue
                    valid_owner()
                    if message.get('id')!=identity: raise ValueError('Message identity mismatch')
                    added+=int(ingest(store,message,company=company))
                pending.remove(identity);processed+=1;save()
            more=bool(pending or next_page)
            # A paginated search may miss messages arriving after its first
            # page. Freshness therefore starts when the search began, not when
            # its last page finally completed. A slow scan must catch up via
            # the overlapping incremental search before it can authorize work.
            if not more: save(started)
            return {'processed':processed,'added':added,'more_available':more,'scope':company or 'All companies'}
        except Blocked: raise
        except Exception as error:
            diagnostic,failure=_scan_failure(error)
            try:store.event('prior_mail_scan_error',scope,diagnostic)
            except Exception:pass
            raise failure from None


def require_recent_check(store,job):
    if not store.settings()['gmail_prior_applications']: return
    from .gmail import status
    if not status(store)['connected']:
        raise Blocked('prior_application_check_required','Reconnect the confirmed Gmail account before checking past applications.')
    try: owner=_owner(store)
    except Blocked: raise Blocked('prior_application_check_required','Connect the confirmed Gmail account and check past applications before applying.') from None
    row=store.db.execute('SELECT completed,query FROM prior_application_scans WHERE owner_hash=? AND company_key=?',
                         (owner,_scope(store,job['company']))).fetchone()
    query=_query(store,job['company'])
    protocol=store.db.execute('SELECT protocol FROM prior_scan_protocols WHERE owner_hash=? AND company_key=?',(owner,_scope(store,job['company']))).fetchone()
    if (not row or row['completed'] is None or not 0<=time.time()-row['completed']<=FRESH_SECONDS
            or not protocol or protocol[0]!=_protocol(store)
            or not _same_search(row['query'],query)):
        raise Blocked('prior_application_check_required','A current company email-history check is required before this application.')


def preflight(store,job, *, scan_seconds=None):
    try:return _preflight(store,job,scan_seconds=scan_seconds)
    except Blocked as error:
        if error.reason in {'paused','cycle_timeout'}:raise
        if not error.reason.startswith('prior_application_'):
            error=Blocked('prior_application_mail_unavailable','Gmail history could not be checked. Reconnect or retry the scan; existing email holds are preserved.')
        if error.reason in MAIL_SERVICE_FAILURES and getattr(store,'prior_mail_checked',None) is not None:
            store.prior_mail_service_failure=(error.reason,error.detail)
        failures=getattr(store,'prior_mail_failures',None);checked=getattr(store,'prior_mail_checked',None)
        if failures is not None and checked is not None and _scope(store,job['company']) in checked and error.reason!='prior_application_email':
            failures[_scope(store,job['company'])]=(error.reason,error.detail)
        raise error from None


def _require_start_check(store,job):
    require_recent_check(store,job)
    if not store.settings()['gmail_prior_applications']:return
    row=store.db.execute('SELECT completed FROM prior_application_scans WHERE owner_hash=? AND company_key=?',
        (_owner(store),_scope(store,job['company']))).fetchone()
    if not row or row['completed'] is None or not 0<=time.time()-row['completed']<=START_FRESH_SECONDS:
        raise Blocked('prior_application_check_required','Refresh company email history before starting the application form')


def _preflight(store,job, *, scan_seconds=None):
    check_saved(store,job)
    if not store.settings()['gmail_prior_applications']: return
    service_failure=getattr(store,'prior_mail_service_failure',None)
    if service_failure and getattr(store,'prior_mail_checked',None) is not None:raise Blocked(*service_failure)
    checked=getattr(store,'prior_mail_checked',None);scope=_scope(store,job['company'])
    if checked is not None and scope in checked:
        failure=(getattr(store,'prior_mail_failures',None) or {}).get(scope)
        if failure:raise Blocked(*failure)
        try:_require_start_check(store,job);return
        except Blocked as error:
            if error.reason!='prior_application_check_required':raise
    maintenance=getattr(store,'prior_mail_maintenance_scope',None)
    if (checked is not None and scope not in checked and scope!=maintenance
            and len(checked-{maintenance})>=getattr(store,'prior_mail_check_limit',store.settings()['max_attempts_per_cycle'])):
        raise Blocked('prior_application_check_budget','This batch reached its company email-check limit. Saved scan progress will continue next cycle.')
    if checked is not None:checked.add(scope)
    resolve_company(store,job)
    check_saved(store,job)
    try: _require_start_check(store,job);return
    except Blocked: pass
    deadline=time.monotonic()+(AUTO_SCAN_SECONDS if scan_seconds is None else scan_seconds)
    failures=rate_failures=0
    for _ in range(AUTO_SCAN_PAGES):
        store.checkpoint()
        if time.monotonic()>=deadline:break
        try:
            result=scan(store,company=job['company'],work_deadline=deadline)
        except Blocked as error:
            if (error.reason=='prior_application_mail_rate_limited' and getattr(error,'rate_retry_allowed',False)
                    and rate_failures<3):
                delay=max(2**rate_failures+random.uniform(0,.25),getattr(error,'retry_after_seconds',None) or 0)
                if time.monotonic()+delay<deadline:
                    store.checkpoint()
                    store.event('prior_mail_rate_limit_wait',scope,{'seconds':round(delay,3),'retry':rate_failures+1})
                    time.sleep(delay);store.checkpoint()
                    rate_failures+=1
                    continue
            # These are read-only, resumable mailbox operations. A transient
            # transport failure must not waste the whole six-hour cycle, but
            # the freshness proof remains mandatory after bounded retries.
            if error.reason!='prior_application_mail_unavailable' or failures>=2 or time.monotonic()>=deadline:raise
            failures+=1
            continue
        check_saved(store,job)
        if not result['more_available']:
            try:_require_start_check(store,job);return
            except Blocked as error:
                # Only a successfully completed but stale scan can start an
                # overlapping catch-up here. Other failures must remain held.
                row=store.db.execute('SELECT completed FROM prior_application_scans WHERE owner_hash=? AND company_key=?',(_owner(store),scope)).fetchone()
                phase=store.db.execute('SELECT protocol FROM prior_scan_protocols WHERE owner_hash=? AND company_key=?',(_owner(store),scope)).fetchone()
                catching_up=phase and phase[0]==_protocol(store)+':backfill'
                if (error.reason!='prior_application_check_required' or not row or row['completed'] is None
                        or time.time()-row['completed']<=START_FRESH_SECONDS and not catching_up):raise
    raise Blocked('prior_application_scan_incomplete','More application mail remains to scan for this company. Continue the scan before applying.')


def advance_waiting_scan(store, jobs):
    """Advance one existing incomplete scope outside the browser/attempt budget.

    Take the oldest scan checkpoint among eligible held scopes. Preflight keeps
    its normal owner, duplicate and freshness checks; a failed scope stays
    cached for this cycle. No new search scope is enrolled here.
    """
    if not store.settings()['gmail_prior_applications']:return
    try:owner=_owner(store)
    except Blocked:return
    held={row['job_id'] for row in store.db.execute(
        "SELECT job_id FROM job_holds WHERE reason='prior_application_scan_incomplete'")}
    pending={row['company_key']:row['updated'] for row in store.db.execute(
        "SELECT company_key,updated FROM prior_application_scans WHERE owner_hash=? AND completed IS NULL",(owner,))}
    choices={}
    for job in jobs:
        if job['id'] not in held:continue
        scope=_scope(store,job['company'])
        if scope in pending:choices.setdefault(scope,job)
    if not choices:return
    scope=min(choices,key=lambda key:(pending[key],key))
    job=choices[scope]
    store.prior_mail_maintenance_scope=scope
    try:
        preflight(store,job,scan_seconds=MAINTENANCE_SCAN_SECONDS)
    except Blocked as error:
        if error.reason in {'paused','cycle_timeout'}:raise
        # This scope remains held; the ordinary eligibility/attempt loop
        # can continue to the next company without consuming an attempt here.
        store.event('prior_mail_maintenance',job['id'],{'reason':error.reason,'run_id':store.active_run_id})
    else:
        store.event('prior_mail_maintenance',job['id'],{'reason':'ready','run_id':store.active_run_id})


def _evidence_companies(store,row):
    names={candidate[0] for candidate in store.db.execute('SELECT company_key FROM prior_application_mail_companies WHERE mail_id=?',(row['id'],))}
    if row['company_key']:names.add(row['company_key'])
    keys=set()
    for name in names:keys.update(_company_keys(store,name))
    return keys


def listing(store, *, offset=0):
    if type(offset) is not int or not 0<=offset<=1000000: raise ValueError('Choose a valid mail page')
    owner=_owner(store)
    store.db.create_function('prior_role_matches',2,lambda title,text:int(any(_role_matches(_normalized(title),line) for line in text.splitlines())),deterministic=True)
    total=store.db.execute('SELECT COUNT(*) FROM prior_application_mail WHERE owner_hash=?',(owner,)).fetchone()[0]
    records=[]
    for row in store.db.execute('SELECT * FROM prior_application_mail WHERE owner_hash=? ORDER BY received DESC,id LIMIT 25 OFFSET ?',(owner,offset)):
        candidates=[]
        keys=_evidence_companies(store,row)
        if keys:
            marks=','.join('?' for _ in keys)
            candidates=[dict(job) for job in store.db.execute(f'''SELECT id,company,title,url FROM jobs WHERE company_key IN ({marks})
                ORDER BY (id=?) DESC,prior_role_matches(title,?) DESC,updated DESC LIMIT 50''',
                (*sorted(keys),row['job_id'] or '', row['role_text']))]
        item={key:row[key] for key in ('id','message_id','received','sender','subject','excerpt','category','sender_verified','state','job_id','revision')}
        item['candidates']=candidates;records.append(item)
    return {'messages':records,'total':total,'offset':offset,'limit':25}


def review(store,data):
    if (not isinstance(data,dict) or set(data)-{'id','revision','state','job_id'} or type(data.get('revision')) is not int
            or data.get('state') not in {'confirmed','dismissed'}): raise ValueError('Choose a message and review result')
    from .store import worker_lock
    with worker_lock(store.root),store.transaction():
        row=store.db.execute('SELECT * FROM prior_application_mail WHERE id=? AND owner_hash=?',(data.get('id'),_owner(store))).fetchone()
        if not row or row['revision']!=data['revision']: raise ValueError('This email record changed. Refresh before reviewing.')
        job=None
        if data['state']=='confirmed':
            job=store.db.execute('SELECT * FROM jobs WHERE id=?',(data.get('job_id'),)).fetchone()
            if not job or not _evidence_companies(store,row)&_company_keys(store,job['company']): raise ValueError('Choose a saved role at the matching company')
        store.db.execute('UPDATE prior_application_mail SET state=?,job_id=?,selected_posting_key=?,selected_role_key=?,revision=revision+1,updated=? WHERE id=?',
            (data['state'],job['id'] if job else None,_posting_key(job['url']) if job else None,_role_key(store,job) if job else None,now(),row['id']))
        store.event('prior_application_mail_reviewed',row['id'],{'state':data['state'],'job_id':job['id'] if job else None})
    return {'saved':True}
