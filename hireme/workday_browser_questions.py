"""Resolve native questionnaire types that Workday renders as text inputs."""
from __future__ import annotations

from html import unescape
import re

from .util import Blocked
from .workday_native import QUESTION_TYPES
from .workday_site import site_for_url


QUESTION_CONTROL=re.compile(r'(primary|secondary)Questionnaire--([A-Za-z0-9._~-]{1,300})')


def bind_numbers(agent, fields):
    questionnaire_ids=agent.job.get('_workday_questionnaires',{})
    if not questionnaire_ids or not agent.owner_verified:
        return
    for field in fields:
        ref=QUESTION_CONTROL.fullmatch(field.get('ref',{}).get('id',''))
        if field.get('type') not in {'text','textarea'} or not ref or ref[1] not in questionnaire_ids:
            continue
        questionnaire_id=questionnaire_ids[ref[1]]
        if questionnaire_id not in agent.workday_number_questions:
            agent.workday_number_questions[questionnaire_id]=read_numbers(agent,questionnaire_id)
        definitions=agent.workday_number_questions[questionnaire_id]
        if definitions.get(ref[2])==normalize_label(field['label']):
            field['workday_numeric']=True


def normalize_label(label):
    text=unescape(re.sub(r'<[^>]*>',' ',label))
    return ' '.join(text.casefold().strip(' *✱').split())


def read_numbers(agent, questionnaire_id):
    if not re.fullmatch(r'[A-Za-z0-9._~-]{1,300}',questionnaire_id):
        return {}
    site=site_for_url(agent.job['url'])
    url=f'https://{site.host}/wday/calypso/cxs/common/{site.tenant}/questionnaire/{questionnaire_id}'
    try:
        result=agent.page.evaluate('''async url=>{
          const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),10000);
          try{
            const response=await fetch(url,{method:'GET',credentials:'same-origin',cache:'no-store',redirect:'error',
              headers:{accept:'application/json','X-CALYPSO-CSRF-TOKEN':window.workday.token},signal:controller.signal});
            if(!response.ok)return null;
            const text=await response.text();
            return text.length<=2000000?JSON.parse(text):null;
          }finally{clearTimeout(timer);}
        }''',url,isolated_context=False)
    except Blocked:
        raise
    except Exception:
        return {}
    if not isinstance(result,dict) or result.get('id')!=questionnaire_id or result.get('errors') or result.get('error'):
        return {}
    questions=result.get('questions')
    if not isinstance(questions,list) or len(questions)>300:
        return {}
    numbers={}
    seen=set()
    for question in questions:
        if not isinstance(question,dict) or not isinstance(question.get('id'),str) or question['id'] in seen:
            return {}
        seen.add(question['id'])
        subtype=question.get('type')
        if (isinstance(subtype,dict) and isinstance(subtype.get('id'),str) and QUESTION_TYPES.get(subtype['id'])=='number'
                and isinstance(question.get('body'),str)):
            numbers[question['id']]=normalize_label(question['body'])
    return numbers
