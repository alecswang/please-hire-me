"""Small ATS boundary for posting reads and navigation; writes remain guarded."""
import html,re
from html.parser import HTMLParser
from .util import Blocked

class _PostingHTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.parts=[];self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in {'script','style','head'}:self.skip+=1
        elif tag in {'p','div','li','ul','ol','br','h1','h2','h3','h4','h5','h6'}:self.parts.append('\n')
    def handle_endtag(self,tag):
        if tag in {'script','style','head'}:self.skip=max(0,self.skip-1)
        elif tag in {'p','div','li','ul','ol','h1','h2','h3','h4','h5','h6'}:self.parts.append('\n')
    def handle_data(self,value):
        if not self.skip:self.parts.append(value)


def posting_html_text(value):
    parser=_PostingHTMLText()
    parser.feed(value)
    parser.close()
    return ''.join(parser.parts).strip()


def greenhouse_posting_text(value):
    if not isinstance(value, str):
        return ''
    if re.match(r'^\s*&lt;', value, re.I):
        value = html.unescape(value)
    return posting_html_text(value)


def greenhouse_posting_location(posting, description):
    metadata = posting.get('location')
    location = metadata.get('name') if isinstance(metadata, dict) else None
    if not isinstance(location, str):
        return ''
    location = location.strip()
    modality = location.casefold()
    if modality == 'remote' and not posting.get('offices'):
        nationwide = re.search(
            r'(?im)\bthis (?:position|role|internship) is (?:fully )?remote and '
            r'(?:can|may) be based anywhere in (?:the )?'
            r'(?:United States(?: of America)?|U\.S(?:\.A)?\.?)[.!]?[ \t]*$', description,
        )
        if nationwide:
            return 'Remote, United States'
    flexible_site = re.fullmatch(r'flexible\s*[-–—]\s*any [^,;\n]{1,80} sites?', modality)
    offices = posting.get('offices')
    if not isinstance(offices, list) or not offices:
        return location
    locations = [office.get('location') if isinstance(office, dict) else None for office in offices]
    if modality not in {'in-office', 'in office', 'on-site', 'onsite'} and not flexible_site:
        if modality != 'remote' and re.fullmatch(r"[\w .’'-]+", location):
            # A city-only display label can be expanded by its own office
            # record. Other associated offices cannot change that label.
            matches = {place.strip() for place in locations
                       if isinstance(place, str) and ',' in place
                       and place.split(',', 1)[0].strip().casefold() == modality}
            if len(matches) == 1:
                return next(iter(matches))
        return location
    if any(not isinstance(place, str) or not place.strip() for place in locations):
        return location
    return '; '.join(dict.fromkeys(place.strip() for place in locations))


def ashby_remote_location(entry, location):
    # Ashby can mark hybrid roles isRemote=True, so use workplaceType first.
    workplace = entry.get('workplaceType')
    remote = workplace == 'Remote' or workplace is None and entry.get('isRemote') is True
    if remote and location and not re.search(r'\bremote\b', location, re.I):
        return 'Remote, ' + location
    return location



def lever_posting_text(data,*,required=False):
    """Use the hosted page's HTML fields before potentially stale plain copies."""
    def section(key,plain):
        value=data.get(key)
        if value is None:
            value=data.get(plain)
            return value if isinstance(value,str) else ''
        if not isinstance(value,str):raise Blocked('posting_inspection_review','Lever posting text is not recognized')
        return posting_html_text(value)
    body=section('description','descriptionPlain');lists=data.get('lists',[])
    if (required and not body.strip()) or not isinstance(lists,list):
        raise Blocked('posting_inspection_review','The official Lever posting body is missing')
    parts=[body]
    for item in lists:
        if not isinstance(item,dict) or not isinstance(item.get('text'),str) or not isinstance(item.get('content'),str):
            raise Blocked('posting_inspection_review','Lever posting requirements are not recognized')
        parts.extend([item['text'],posting_html_text(item['content'])])
    parts.extend(section(key,plain) for key,plain in (
        ('additional','additionalPlain'),('salaryDescription','salaryDescriptionPlain')))
    return '\n'.join(part for part in parts if part.strip())


class SingleStepAdapter:
    version=1
    def navigation(self,job,*,checkpoint=None,deadline=None):return job['url'],None
    def posting_text(self,text,verified=None,*,page=None):
        if verified is not None:return verified
        if page is not None:
            from .browser_observation import retry_dom_read
            return retry_dom_read(page,lambda:page.evaluate(r'''() => {
              let stopped=false,seen=0;
              const skipped=new Set(['FORM','LABEL','FIELDSET','INPUT','SELECT','TEXTAREA','BUTTON','SCRIPT','STYLE','NAV','FOOTER']);
              const blocks=new Set(['P','DIV','SECTION','ARTICLE','LI','UL','OL','BR','TABLE','TR','H1','H2','H3','H4','H5','H6']);
              const apply=/^apply(?:\s+for\s+this\s+(?:job|position)|\s+now)?(?:\s*[→›»])?$/i;
              function read(node) {
                if(stopped||++seen>15000)return '';
                if(node.nodeType===Node.TEXT_NODE)return node.textContent||'';
                if(node.nodeType!==Node.ELEMENT_NODE)return '';
                if(skipped.has(node.tagName)||/\bform\b/i.test(node.getAttribute('role')||'')||node.hidden||node.getAttribute('aria-hidden')==='true')return '';
                if(node!==document.body&&(!node.getClientRects().length||getComputedStyle(node).visibility==='hidden'))return '';
                const label=(node.textContent||'').replace(/\s+/g,' ').trim();
                if(node.tagName==='A'&&apply.test(label))return '';
                if(/^H[1-6]$/.test(node.tagName)&&apply.test(label)){stopped=true;return '';}
                const content=Array.from(node.childNodes).map(read).join('');
                return blocks.has(node.tagName)?'\n'+content+'\n':content;
              }
              return read(document.body).trim().slice(0,100000);
            }'''))
        return re.split(r'\bApply for this job\b',text,maxsplit=1,flags=re.I)[0]

class AshbyPostingAdapter(SingleStepAdapter):
    # 'listed', 'absent' (the official board loaded without this posting) or
    # 'unavailable' (the board could not be read). Set by public_posting.
    listing=None
    listing_version=2

    def public_posting(self,job,*,checkpoint=None,deadline=None):
        from .compensation import ashby_base_pay
        from time import monotonic
        from urllib.error import URLError
        from .net import Network
        from .util import application_identity,now
        identity=application_identity(job['url'])
        if identity[0]!='ashby':return None
        _,tenant,posting_id=identity
        try:
            data=Network(deadline=min(deadline or float('inf'),monotonic()+15),checkpoint=checkpoint).json(
                f'https://api.ashbyhq.com/posting-api/job-board/{tenant}?includeCompensation=true')
        except (URLError,TimeoutError,ValueError):
            self.listing='unavailable';return None
        except Blocked as error:
            if error.reason!='network_error':raise
            self.listing='unavailable';return None
        if not isinstance(data,dict) or not isinstance(data.get('jobs'),list):
            self.listing='unavailable';return None
        matches=[entry for entry in data['jobs'] if isinstance(entry,dict) and
                 str(entry.get('id','')).casefold()==posting_id]
        self.listing='listed' if matches else 'absent'
        if not matches:return None
        if len(matches)!=1:raise Blocked('posting_changed_review','Conflicting official Ashby posting records')
        entry=matches[0]
        for key,suffix in (('jobUrl',''),('applyUrl','/application')):
            from urllib.parse import urlsplit
            url=entry.get(key,'')
            if (not isinstance(url,str) or application_identity(url)!=identity
                    or urlsplit(url).path.rstrip('/').casefold()!=f'/{tenant}/{posting_id}{suffix}'):
                raise Blocked('posting_changed_review','The official Ashby record points to a different posting')
        title=entry.get('title')
        raw=entry.get('descriptionHtml')
        body=posting_html_text(raw) if isinstance(raw,str) else entry.get('descriptionPlain')
        if not isinstance(title,str) or not title.strip() or not isinstance(body,str) or not body.strip():return None
        secondary=entry.get('secondaryLocations')
        localities=[entry,*[row for row in secondary if isinstance(row,dict)]] if isinstance(secondary,list) else [entry]
        locations=[row['location'].strip() for row in localities if isinstance(row.get('location'),str) and row['location'].strip()]
        countries=[]
        for row in localities:
            address=row.get('address')
            postal=address.get('postalAddress') if isinstance(address,dict) else None
            country=postal.get('addressCountry') if isinstance(postal,dict) else None
            countries.append({'US':'United States','CA':'Canada','GB':'United Kingdom'}.get(country,country) if isinstance(country,str) else None)
        return {**job,'title':title.strip()[:500],'description':body[:100000],'_employer_posting_read':now(),
                'compensation':ashby_base_pay(entry.get('compensation')),
                'location':ashby_remote_location(entry,'; '.join(dict.fromkeys(locations)))[:1000] or job.get('location',''),
                **({'employment_countries':list(dict.fromkeys(countries))} if all(isinstance(x,str) and x for x in countries) else {}),
                **({'employment_type':entry['employmentType']} if isinstance(entry.get('employmentType'),str) else {})}

    def navigation(self,job,*,checkpoint=None,deadline=None):
        from urllib.parse import urlsplit
        from .util import ASHBY_TENANT
        parsed=urlsplit(job['url'])
        posting=r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
        match=re.fullmatch(r'/('+ASHBY_TENANT+r')/('+posting+r')(?:/application)?/?',parsed.path,re.I)
        if (parsed.scheme!='https' or parsed.hostname!='jobs.ashbyhq.com' or parsed.port not in (None,443)
                or parsed.username or parsed.password or not match):
            return super().navigation(job,checkpoint=checkpoint,deadline=deadline)
        # Verify the official posting before opening its separate form. Saved
        # links often point at an embedded application instead of the listing.
        return f'https://jobs.ashbyhq.com/{match[1]}/{match[2]}',None


class GreenhouseAdapter(SingleStepAdapter):
    version=5
    discovered_posting_version=3

    def read_discovered_posting(self,job,*,checkpoint=None,deadline=None,form_pay=False):
        from time import monotonic
        from urllib.error import HTTPError,URLError
        from urllib.parse import urlsplit
        from .net import Network
        from .util import application_identity

        identity=application_identity(job['url'])
        if identity[0] not in {'job-boards.greenhouse.io','job-boards.eu.greenhouse.io'}:return None
        host,board,posting_id=identity
        if urlsplit(job['url']).path.rstrip('/')!=f'/{board}/jobs/{posting_id}':return None
        api='boards-api.eu.greenhouse.io' if host.endswith('.eu.greenhouse.io') else 'boards-api.greenhouse.io'
        query='questions=true' if form_pay else 'content=true'
        try:
            data=Network(deadline=min(deadline or float('inf'),monotonic()+15),checkpoint=checkpoint).json(
                f'https://{api}/v1/boards/{board}/jobs/{posting_id}?{query}')
        except HTTPError as error:
            if error.code in {404,410}:
                raise Blocked('expired_posting','The official Greenhouse posting is no longer published') from None
            return None
        except Blocked as error:
            if error.reason!='network_error':raise
            return None
        except (URLError,TimeoutError,ValueError):return None
        if not isinstance(data,dict):return None
        if str(data.get('id'))!=posting_id:
            raise Blocked('posting_changed_review','The official Greenhouse response refers to a different requisition')
        target=data.get('absolute_url')
        if not isinstance(target,str):return None
        published=urlsplit(target)
        if not (published.hostname or '').endswith('.greenhouse.io'):return None
        if application_identity(target)!=identity or published.path.rstrip('/')!=f'/{board}/jobs/{posting_id}':
            raise Blocked('posting_changed_review','The official Greenhouse link refers to a different requisition')
        title,content=data.get('title'),data.get('content')
        if not isinstance(title,str) or not title.strip() or not isinstance(content,str):return None
        body=greenhouse_posting_text(content)
        if not body:return None
        location=greenhouse_posting_location(data,body)
        verified={**job,'title':title.strip()[:500],'description':body[:100000],
                  'location':location[:1000] or job.get('location',''),
                  '_greenhouse_internal_job_id':data.get('internal_job_id')}
        if form_pay:
            from .compensation import greenhouse_form_hourly_rate
            from .util import now
            verified['_greenhouse_form_pay_checked']=now()
            verified['_greenhouse_form_hourly_rate']=greenhouse_form_hourly_rate(
                {**verified,'location':location},data.get('questions'))
        return verified

    def check_public_questions(self,job,*,checkpoint=None,deadline=None,facts=None,settings=None):
        from urllib.error import URLError
        from .field_context import availability_conflict
        from .net import Network
        from .util import application_identity
        identity=application_identity(job['url'])
        if identity[0] not in {'job-boards.greenhouse.io','job-boards.eu.greenhouse.io'}:return
        host,board,posting_id=identity
        api='boards-api.eu.greenhouse.io' if host.endswith('.eu.greenhouse.io') else 'boards-api.greenhouse.io'
        # The stored rate only selects a candidate. The same public form must
        # still disclose the rate before the browser can proceed.
        recheck_pay=job.get('_greenhouse_form_hourly_rate') is not None
        without_form_pay={**job,'_greenhouse_form_hourly_rate':None} if recheck_pay else None
        try:data=Network(checkpoint=checkpoint,deadline=deadline).json(f'https://{api}/v1/boards/{board}/jobs/{posting_id}?questions=true')
        except Blocked as error:
            if error.reason!='network_error':raise
            return without_form_pay # The rendered form still gets the availability check.
        except (URLError,TimeoutError,ValueError):return without_form_pay
        if not isinstance(data,dict) or str(data.get('id'))!=posting_id:return without_form_pay
        if isinstance(data.get('title'),str) and data['title'].strip():
            job={**job,'title':data['title'].strip()}
        verified=None
        for item in (data.get('questions') or []):
            if not isinstance(item,dict) or item.get('required') is not True or not isinstance(item.get('label'),str):continue
            description=item.get('description')
            field={'label':item['label'],'help_text':posting_html_text(description) if isinstance(description,str) else ''}
            if availability_conflict(field,job):
                if facts and facts.get('advertised_internship_dates',{}).get('value')=='Yes':
                    from .application_preferences import stale_internship_cohort
                    from .util import now
                    if verified is None:
                        verified=self.read_discovered_posting(job,checkpoint=checkpoint,deadline=deadline)
                    controls=item.get('fields')
                    if verified and isinstance(controls,list) and len(controls)==1 and isinstance(controls[0],dict):
                        choices=controls[0].get('values')
                        verified={**verified,'_employer_posting_read':now()}
                        if isinstance(choices,list) and all(isinstance(choice,dict) and isinstance(choice.get('label'),str) for choice in choices):
                            field['options']=[choice['label'] for choice in choices]
                            if stale_internship_cohort(field,verified,facts,settings or {}):continue
                raise Blocked('posting_question_conflict',f"{job['title']} — {item['label'].strip()}")
        if recheck_pay:
            from .compensation import greenhouse_form_hourly_rate
            from .util import now
            target=data.get('absolute_url'); body=data.get('content')
            if (not isinstance(target,str) or application_identity(target)!=identity
                    or not isinstance(body,str) or not (body:=greenhouse_posting_text(body))):
                return without_form_pay
            verified=verified or {**job,'description':body[:100000]}
            location=greenhouse_posting_location(data,body)
            rate=greenhouse_form_hourly_rate({**verified,'location':location},data.get('questions'))
            return {**verified,'location':location,'_greenhouse_form_pay_checked':now(),
                    '_greenhouse_form_hourly_rate':rate}
        return verified
    def navigation(self,job,*,checkpoint=None,deadline=None):
        # Roblox always redirects its board URL to a custom careers site.
        from urllib.parse import urlsplit
        if re.fullmatch(r'/roblox/jobs/\d+',urlsplit(job['url']).path):return self.embedded(job,checkpoint=checkpoint,deadline=deadline)
        # A native form can fall back to the UI executor after initial form
        # inspection. Both executors must start at the verified ATS embed when
        # the official posting advertises a custom careers site; restarting at
        # its forwarding URL loses the safe entry point.
        parts=urlsplit(job['url']);match=re.fullmatch(r'/([A-Za-z0-9_-]+)/jobs/(\d+)',parts.path)
        if parts.hostname in {'boards.greenhouse.io','job-boards.greenhouse.io'} and match:
            from .net import Network
            from urllib.error import HTTPError,URLError
            try:
                data=Network(checkpoint=checkpoint,deadline=deadline).json(
                    'https://boards-api.greenhouse.io/v1/boards/'+match[1]+'/jobs/'+match[2]+'?content=true')
                target=urlsplit(data.get('absolute_url','')) if isinstance(data,dict) else None
                external=bool(target and target.scheme=='https' and target.hostname and target.port in (None,443)
                    and not target.username and not target.password and target.hostname not in {
                        'boards.greenhouse.io','job-boards.greenhouse.io','boards.eu.greenhouse.io','job-boards.eu.greenhouse.io'})
            except HTTPError as error:
                if error.code in {404,410}:
                    raise Blocked('expired_posting','The official Greenhouse posting is no longer published') from None
                external=False
            except (URLError,TimeoutError,ValueError,TypeError):
                external=False
            if external:
                return self.embedded(job,checkpoint=checkpoint,deadline=deadline,_posting=data)
        return super().navigation(job,checkpoint=checkpoint,deadline=deadline)

    def embedded(self,job,*,checkpoint=None,deadline=None,_posting=None,_expected_public_url=None):
        """Greenhouse's own embedded application, for boards that forward to a custom careers site.

        The custom site is outside the browser allowlist; the embedded form is
        the same Greenhouse application on a Greenhouse host, after verifying
        the public job and its title.
        """
        from urllib.parse import urlsplit
        parts=urlsplit(job['url'])
        match=re.fullmatch(r'/([A-Za-z0-9_-]+)/jobs/(\d+)',parts.path)
        if not match or parts.hostname not in {'boards.greenhouse.io','job-boards.greenhouse.io'}:
            raise Blocked('unexpected_redirect','The employer moved this application to its own careers site')
        board,job_id=match.groups()
        from .net import Network
        from urllib.error import HTTPError,URLError
        try:data=_posting if _posting is not None else Network(checkpoint=checkpoint,deadline=deadline).json('https://boards-api.greenhouse.io/v1/boards/'+board+'/jobs/'+job_id+'?content=true')
        except HTTPError as error:
            if error.code==404:raise Blocked('expired_posting','The official Greenhouse posting is no longer published') from None
            if error.code in {429,500,502,503,504}:raise Blocked('posting_fetch_failed','Greenhouse posting read temporarily failed; no fields were filled') from None
            raise Blocked('posting_inspection_review','Greenhouse posting read requires review; no fields were filled') from None
        except (URLError,TimeoutError):raise Blocked('posting_fetch_failed','Greenhouse posting read did not complete; no fields were filled') from None
        except (ValueError,TypeError):raise Blocked('posting_inspection_review','Greenhouse posting response is not recognized') from None
        if not isinstance(data,dict) or str(data.get('id'))!=job_id or not data.get('content') or not data.get('title'):
            raise Blocked('posting_fetch_failed','Cannot verify the Greenhouse posting for the embedded application')
        normalize=lambda value:re.sub(r'[^a-z0-9]+','',value.lower())
        if normalize(data['title'])!=normalize(job['title']):raise Blocked('posting_changed_review','The employer posting title changed')
        if _expected_public_url is not None and data.get('absolute_url')!=_expected_public_url:
            raise Blocked('posting_changed_review','The official posting did not verify this public careers URL')
        content=html.unescape(re.sub(r'<[^>]+>',' ',data['content']))
        return 'https://job-boards.greenhouse.io/embed/job_app?for='+board+'&token='+job_id,content

class LeverPostingAdapter(SingleStepAdapter):
    """The /apply page omits the posting body; verify the public read before writing."""
    version=3

    def navigation(self,job,*,checkpoint=None,deadline=None):
        from urllib.parse import urlsplit
        from urllib.error import HTTPError,URLError
        from .net import Network
        parsed=urlsplit(job['url'])
        match=re.fullmatch(r'/([A-Za-z0-9_-]+)/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?:/apply)?/?',parsed.path,re.I)
        if (not match or parsed.scheme!='https' or parsed.hostname!=job['host']
                or parsed.hostname not in {'jobs.lever.co','jobs.eu.lever.co'} or parsed.port not in (None,443)
                or parsed.username or parsed.password or parsed.fragment):
            raise Blocked('posting_inspection_review','Inspect the Lever posting link')
        site,req=match.groups();api='api.eu.lever.co' if parsed.hostname=='jobs.eu.lever.co' else 'api.lever.co'
        try:data=Network(checkpoint=checkpoint,deadline=deadline).json(f'https://{api}/v0/postings/{site}/{req}?mode=json')
        except HTTPError as error:
            if error.code==404:raise Blocked('expired_posting','The official Lever posting is no longer published') from None
            if error.code in {429,500,502,503,504}:raise Blocked('posting_fetch_failed','Lever posting read temporarily failed') from None
            raise Blocked('posting_inspection_review','Lever posting read requires review') from None
        except (URLError,TimeoutError):raise Blocked('posting_fetch_failed','Lever posting read did not complete') from None
        except (ValueError,TypeError):raise Blocked('posting_inspection_review','Lever posting response is not recognized') from None
        if not isinstance(data,dict) or data.get('id')!=req or not isinstance(data.get('text'),str):
            raise Blocked('posting_inspection_review','Lever requisition identity could not be verified')
        normalize=lambda value:re.sub(r'\s+',' ',html.unescape(value)).strip().casefold()
        if normalize(data['text'])!=normalize(job['title']):raise Blocked('posting_changed_review','The employer posting title changed')
        for key,suffix in [('hostedUrl',''),('applyUrl','/apply')]:
            target=urlsplit(data.get(key,'') if isinstance(data.get(key),str) else '')
            if (target.scheme!='https' or target.hostname!=parsed.hostname or target.port not in (None,443)
                    or target.username or target.password or target.path.rstrip('/')!=f'/{site}/{req}'+suffix):
                raise Blocked('posting_changed_review','Lever response refers to a different posting')
        text=lever_posting_text(data,required=True)
        if checkpoint:checkpoint()
        # The official read binds this route to the exact requisition. Lever
        # sometimes renders Apply links without text when localization fails;
        # opening the verified route avoids depending on those link labels.
        return f'https://{parsed.hostname}/{site}/{req}/apply',text


class WorkdayPostingAdapter(SingleStepAdapter):
    """Inspect a configured public posting; this grants no account/draft writes."""
    version=1

    def navigation(self,job,*,checkpoint=None,deadline=None):
        from urllib.parse import urlsplit
        from urllib.error import HTTPError,URLError
        import socket
        from .portals import WORKDAY
        from .net import Network
        configured=next((row for row in WORKDAY if row[4]==job['host']),None)
        from .workday_site import site_for_url
        try:
            observed=site_for_url(job['url'])
            if observed.host!=job['host']:raise ValueError()
        except ValueError:raise Blocked('posting_inspection_review','Inspect the exact Workday career-site posting') from None
        if not configured or observed.site!=configured[3]:
            # Another public career site of a configured employer, such as its
            # internship site, is read at its own address.
            configured=(job.get('company',''),observed.tenant,observed.shard,observed.site,observed.host)
        _,tenant,_,site,host=configured
        def posting_path(url):
            parsed=urlsplit(url)
            if (parsed.scheme!='https' or parsed.hostname!=host or parsed.port not in (None,443)
                    or parsed.username or parsed.password or parsed.query or parsed.fragment):
                raise ValueError('Posting URL does not match its configured career site')
            # Known public path shape. Unknown locale/path/escaped segments require
            # inspection instead of constructing a speculative employer endpoint.
            match=re.fullmatch(r'/(?:[a-z]{2}-[A-Za-z]{2}/)?(?i:'+re.escape(site)+r')(/job/[A-Za-z0-9._~-]+/[A-Za-z0-9._~-]+)',parsed.path)
            if not match or any(part in {'.','..'} for part in parsed.path.split('/')):
                raise ValueError('Posting path is unrecognized')
            return match[1]
        try:path=posting_path(job['url'])
        except ValueError:raise Blocked('posting_inspection_review','Inspect the configured Workday posting link') from None
        endpoint=f'https://{host}/wday/cxs/{tenant}/{site}'+path
        try:data=Network(checkpoint=checkpoint,deadline=deadline).json(endpoint)
        except Blocked:raise
        except HTTPError as error:
            if error.code in {500,502,503,504}:raise Blocked('posting_fetch_failed','Employer posting read temporarily failed') from None
            raise Blocked('posting_inspection_review','Employer posting read requires review (HTTP '+str(error.code)+')') from None
        except (URLError,TimeoutError) as error:
            reason=error.reason if isinstance(error,URLError) else error
            if isinstance(reason,(TimeoutError,socket.gaierror,ConnectionResetError,ConnectionAbortedError)):
                raise Blocked('posting_fetch_failed','Employer posting read did not complete') from None
            raise Blocked('posting_inspection_review','Employer posting connection requires inspection') from None
        except (ValueError,TypeError):
            raise Blocked('posting_inspection_review','Employer posting response is not recognized') from None
        posting=data.get('jobPostingInfo') if isinstance(data,dict) else None
        if not isinstance(posting,dict):raise Blocked('posting_inspection_review','Employer posting response is not recognized')
        title=posting.get('title');description=posting.get('jobDescription');req=posting.get('jobReqId')
        if (not isinstance(title,str) or not title.strip() or not isinstance(description,str) or not description.strip()
                or not isinstance(req,str) or not re.fullmatch(r'[A-Za-z0-9-]+',req)
                or not path.rsplit('/',1)[1].endswith('_'+req)
                or posting.get('jobPostingId')!=path.rsplit('/',1)[1] or posting.get('jobPostingSiteId')!=site):
            raise Blocked('posting_inspection_review','Employer requisition and career-site identity could not be verified')
        try:external_path=posting_path(posting.get('externalUrl',''))
        except (ValueError,TypeError,AttributeError):raise Blocked('posting_inspection_review','Employer posting destination could not be verified') from None
        if external_path!=path:raise Blocked('posting_changed_review','Employer response refers to a different posting')
        normalize=lambda value:re.sub(r'\s+',' ',html.unescape(value)).strip().casefold()
        if normalize(title)!=normalize(job['title']):raise Blocked('posting_changed_review','Employer posting title changed; review before preparing')
        if posting.get('canApply') is False:raise Blocked('expired_posting','Employer reports that this posting no longer accepts applications')
        if posting.get('canApply') is not True:raise Blocked('posting_inspection_review','Employer posting availability could not be verified')
        content=html.unescape(re.sub(r'<[^>]+>',' ',description))
        if not content.strip():raise Blocked('posting_inspection_review','Employer posting text is empty')
        if checkpoint:checkpoint()
        return job['url'],content

class ICIMSPostingAdapter(SingleStepAdapter):
    """Open the requisition's own content document instead of its frame wrapper."""
    def navigation(self,job,*,checkpoint=None,deadline=None):
        from urllib.parse import urlsplit
        from .icims import frame_url,identity,posting_url
        hosts={urlsplit(job['url']).hostname,urlsplit(posting_url(job['url'])).hostname}
        if not identity(job['url']) or job['host'] not in hosts:
            raise Blocked('icims_posting_unrecognized','This iCIMS link is not a recognized job posting address. Open it and apply manually.')
        return frame_url(job['url']),None


def adapter_for(job):
    if job['host'].casefold().endswith('.icims.com'):return ICIMSPostingAdapter()
    if job['host']=='careers.amd.com':
        from .icims import posting_url
        if posting_url(job['url'])!=job['url']:return ICIMSPostingAdapter()
    if 'greenhouse.io' in job['host']:return GreenhouseAdapter()
    if job['host']=='jobs.ashbyhq.com':return AshbyPostingAdapter()
    if job['host'] in {'jobs.lever.co','jobs.eu.lever.co'}:return LeverPostingAdapter()
    if job['host'].endswith('.myworkdayjobs.com'):return WorkdayPostingAdapter()
    return SingleStepAdapter()
