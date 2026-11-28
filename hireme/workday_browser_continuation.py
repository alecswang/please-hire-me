"""Readback authority for continuing one exact, acknowledged Workday draft."""
from __future__ import annotations

import json
import re
from copy import deepcopy

from .util import Blocked,digest
from .workday_site import site_for_url

REVIEWABLE_ANSWERS={'unsupported_or_stale_answer','history_changed','stale_answer','missing_fact',
                    'application_agreement_review','posting_question_conflict','required_answer_missing',
                    'history_confirmation_required','stale_writing_context','unsupported_or_stale_sample'}

def review_page_signature(fields):
    # Workday regenerates HTML IDs for some controls when reopening a draft.
    # Preserve the visible question and its role in the page.
    keys=('label','type','required','section','section_entry','history_date_part','help_text','help_links')
    return 'v2:'+digest(sorted(digest([field.get(key) for key in keys]) for field in fields))


def restore_review_pages(store,job,metadata):
    """Recover semantic review keys for the earlier locator-based format."""
    pages=metadata.get('workday_review_steps',[])
    pending={page for page in pages if not page.startswith('v2:')}
    if not pending:return list(pages)
    from .browser_observation import identity
    mapped={}
    for row in store.db.execute("SELECT detail FROM events WHERE subject=? AND kind='browser_agent_checkpoint' ORDER BY seq DESC LIMIT 60",
                                (job['id'],)):
        details=json.loads(row['detail']);package=details.get('package')
        if not isinstance(package,dict) or digest(package)!=details.get('package_hash'):continue
        previous=package.get('browser_agent',{})
        if any(previous.get(key)!=metadata.get(key) for key in ('profile_binding','remote_application_hash')):continue
        for step in previous.get('completed_steps',[]):
            signature=digest(sorted(identity(field) for field in step['fields']))
            if signature in pending:mapped[signature]=review_page_signature(step['fields'])
        if pending<=mapped.keys():break
    return [mapped.get(page,page) for page in pages]


def revalidate_saved_steps(store,job,package):
    """Refresh current proof for the same values in acknowledged Workday steps."""
    from .answers import resolve,validate_package
    from .browser_agent_protocol import validate_browser_package
    from .field_context import requires_application_approval
    from .workday_history import resolve_field
    validate_browser_package(store,job,package)
    package=deepcopy(package)
    steps=package['browser_agent']['completed_steps']
    # The last preview can contain answers to a page that Workday never saved.
    # Re-read that page through the native flow when the draft is opened.
    package['steps']=package['steps'][:len(steps)]
    answers=[]
    scope=job.get('answer_scope',job['host'])
    for step in steps:
        for index,answer in enumerate(step['answers']):
            field=answer['field'];old=answer.get('provenance',{})
            if not requires_application_approval(field) and (
                    'fact_key' in old and set(old)<={'fact_key','revision','option_mapping'}
                    or set(old)=={'phone_country'} or 'history_entry_id' in old):
                try:
                    current=(resolve_field(store,field) if 'history_entry_id' in old
                             else resolve(store,scope,field,context={**job,'previous_answers':answers}))
                except Blocked as error:
                    if error.reason in {'paused','cycle_timeout'}:raise
                    current=None
                if current and current['value']==answer['value']:
                    new=current.get('provenance',{})
                    if ('fact_key' in old and set(old)==set(new)
                            and all(old[key]==new[key] for key in old if key!='revision')
                            or set(old)==set(new)=={'phone_country'} and isinstance(old['phone_country'],dict)
                            and old['phone_country'].keys()==new['phone_country'].keys()
                            or 'history_entry_id' in old and set(old)==set(new)
                            and old['history_entry_id']==new['history_entry_id']
                            and old['history_key']==new['history_key']):
                        step['answers'][index]=answer=current
            answers.append(answer)
    package['answers']=answers
    package['facts_hash']=digest(store.facts())
    validate_package(store,job,package)
    return package


def _saved_package(store,job):
    row=store.db.execute("SELECT package,hash FROM applications WHERE job_id=? AND state='prepared'",(job['id'],)).fetchone()
    if row:package=json.loads(row['package']);checksum=row['hash']
    else:
        event=store.db.execute("SELECT detail FROM events WHERE kind='browser_agent_checkpoint' AND subject=? ORDER BY seq DESC LIMIT 1",(job['id'],)).fetchone()
        if not event:return None
        event=json.loads(event['detail']);package=event.get('package');checksum=event.get('package_hash')
    if not isinstance(package,dict) or digest(package)!=checksum:raise Blocked('package_tampered')
    return package


def saved_resume_is_current(store,job):
    """Release a stale résumé hold only after checking the saved document."""
    from .browser_agent_protocol import guard_pending
    from .tailored_resumes import validate
    try:
        guard_pending(store,job)
        package=_saved_package(store,job)
        if not package or not package.get('browser_agent',{}).get('remote_application_hash'):
            return False
        resume=next((document for document in package['documents'] if document.get('kind')=='resume'),None)
        return bool(resume and validate(store,job,resume))
    except (Blocked,ValueError,KeyError,TypeError):
        return False


def checkpoint(agent,job):
    from .browser_agent_protocol import guard_pending
    guard_pending(agent.store,job)
    package=_saved_package(agent.store,job)
    if not package:return None
    metadata=package.get('browser_agent',{})
    remote=metadata.get('remote_application_hash')
    if (metadata.get('profile_binding')!=agent.binding
            or not isinstance(remote,str) or not re.fullmatch('[a-f0-9]{64}',remote)):return None
    try:revalidate_saved_steps(agent.store,job,package)
    except Blocked as error:
        # This path only verifies the exact owner's employer record. The
        # executor must re-review stale answers before it can finalize.
        if error.reason not in REVIEWABLE_ANSWERS:raise
    def bound(operation_id,kinds):
        operation=agent.store.db.execute("SELECT * FROM draft_operations WHERE id=? AND job_id=? AND state='acknowledged'",(operation_id,job['id'])).fetchone()
        if not operation or operation['operation'] not in kinds:return False
        target=json.loads(operation['target'])
        return target.get('profile_binding')==agent.binding and target.get('remote_application_hash')==remote
    if not metadata['completed_steps']:
        # Native creation itself can be acknowledged before the first page is
        # saved. Its exact remote-ID binding is sufficient for this empty draft.
        entries=agent.store.db.execute("SELECT id FROM draft_operations WHERE job_id=? AND operation='ui:entry' AND state='acknowledged'",(job['id'],))
        if not any(bound(row['id'],{'ui:entry'}) for row in entries):return None
    for step in metadata['completed_steps']:
        operation_id=step.get('operation_id')
        if not operation_id or not bound(operation_id,{'ui:next'}):return None
    if any(not bound(upload.get('operation_id'),{'ui:upload','ui:next'}) for upload in metadata.get('uploaded_documents',[])):return None
    return remote


def verify(agent,job,info):
    """A posting flag alone never authorizes adopting another employer record."""
    saved=info.get('jobApplication')
    if (not isinstance(saved,dict) or saved.get('draft') is not True
            or saved.get('dateCompleted') is not None):return None
    remote=saved.get('id')
    if not isinstance(remote,str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._~-]{0,299}',remote):return None
    expected=checkpoint(agent,job)
    if not expected or expected!=digest(remote):return None
    from .browser_identity import verify_workday_account
    if not verify_workday_account(agent):return None
    site=site_for_url(job['url'])
    url=f'https://{site.host}/wday/calypso/cxs/candidatehome/{site.tenant}/{site.site}/application/{remote}/config'
    try:result=agent.page.evaluate('''async url=>{
      const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),10000);
      try{const response=await fetch(url,{method:'GET',credentials:'same-origin',cache:'no-store',redirect:'error',
        headers:{accept:'application/json','X-CALYPSO-CSRF-TOKEN':window.workday.token},signal:controller.signal});
        const text=await response.text();if(text.length>2000000)throw new Error('Oversized saved application');
        return {status:response.status,body:JSON.parse(text)};
      }finally{clearTimeout(timer);}
    }''',url,isolated_context=False)
    except Blocked:raise
    except Exception:return None
    if not isinstance(result,dict) or result.get('status')!=200:return None
    data=result.get('body')
    if not isinstance(data,dict) or data.get('error') or data.get('errors'):return None
    record=data.get('application');identity=job.get('_workday_public_identity',{})
    clean=lambda value:' '.join(value.casefold().split()) if isinstance(value,str) else None
    if (not isinstance(record,dict) or record.get('applicationId')!=remote
            or record.get('jobPostingAnchorId')!=site.path.rsplit('/',1)[-1]
            or record.get('jobRequisitionId')!=identity.get('requisition_id')
            or record.get('draft') is not True or record.get('active') is not True
            or record.get('applicationType')!='EXTERNAL' or record.get('status')=='Application Received'
            or clean(record.get('postingTitle'))!=clean(job.get('title'))):return None
    agent.workday_application_hash=expected;agent.owner_verified=True
    proof={'remote_application_hash':expected,'owner_verified':True,'evidence_hash':digest(result)}
    agent.store.event('workday_saved_application_verified',job['id'],proof)
    return proof
