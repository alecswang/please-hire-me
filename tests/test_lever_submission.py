import copy
import hashlib
import json
from types import SimpleNamespace

import pytest

from hireme.answers import resolve
from hireme.lever_submission import CAPTCHA, LeverSubmission
from hireme.util import Blocked,digest


@pytest.mark.parametrize('newline',['\r\n','\r','\n'])
def test_textarea_native_pairs_normalize_only_browser_newlines(newline):
    value='First line'+newline+'Second line'
    field={'label':'Describe your project','type':'textarea','ref':{'id':'answer','name':'answer'}}
    answer={'field':field,'value':value,'provenance':{}}
    form={'controls':[{'name':'answer','id':'answer','hidden':False,'value':'First line\nSecond line'}],
          'entries':[{'name':'answer','value':'First line\r\nSecond line'}]}
    assert LeverSubmission._approved_pairs({'answers':[answer]},form)==({'answer'},None)
    form['entries'][0]['value']='First line\r\nChanged line'
    with pytest.raises(Blocked,match='field_verification_failed'):LeverSubmission._approved_pairs({'answers':[answer]},form)


def test_single_line_native_pairs_keep_carriage_returns_strict():
    field={'label':'Project','type':'text','ref':{'id':'answer','name':'answer'}}
    answer={'field':field,'value':'First\rSecond','provenance':{}}
    form={'controls':[{'name':'answer','id':'answer','hidden':False,'value':'First\nSecond'}],
          'entries':[{'name':'answer','value':'First\r\nSecond'}]}
    with pytest.raises(Blocked,match='field_verification_failed'):LeverSubmission._approved_pairs({'answers':[answer]},form)


@pytest.fixture
def lever(store,job,package):
    job={**job,'url':'https://jobs.lever.co/acme/11111111-1111-4111-8111-111111111111','host':'jobs.lever.co'}
    job['id']=digest(job['url']);store.upsert_job(job)
    fields=[{'index':i,'indices':[i],'label':label,'type':kind,'required':True,'options':[],
        'maxlength':-1,'ref':{'name':name,'id':name},'refs':[{'name':name,'id':name}]}
        for i,(name,label,kind) in enumerate([('name','Full name','text'),('email','Email','email')])]
    doc=copy.deepcopy(package['documents'][0]);doc['field']={**doc['field'],'ref':{'name':'resume','id':'resume-upload-input'}}
    blob=(store.root/'documents'/doc['filename']).read_bytes()
    approved={'job_id':job['id'],'url':job['url'],'answers':[resolve(store,job['host'],field) for field in fields],
        'documents':[doc],'facts_hash':digest(store.facts()),'steps':[{'fields':[*fields,doc['field']]}]}
    aid=store.prepare(job,approved)
    account='22222222-2222-4222-8222-222222222222';storage='synthetic-storage'
    pairs=[('name','Test Person'),('email','test@candidate.invalid'),('accountId',account),('resumeStorageId',storage),('timezone','America/Los_Angeles')]
    form={'method':'post','action':job['url']+'/apply','enctype':'multipart/form-data',
        'controls':[{'name':name,'id':name,'type':'text' if name in {'name','email'} else 'hidden','hidden':name not in {'name','email'},'value':value} for name,value in pairs]
            +[{'name':CAPTCHA,'type':'hidden','hidden':True,'value':''}],
        'entries':[{'name':name,'value':value} for name,value in pairs]
            +[{'name':CAPTCHA,'value':''},{'name':'resume','filename':doc['filename'],'size':len(blob),'type':'application/pdf'}]}
    browser=SimpleNamespace(store=store,page=SimpleNamespace(url=job['url']+'/apply',evaluate=lambda script:copy.deepcopy(form)),
        upload_payloads={doc['hash']:blob},lever_resume=SimpleNamespace(account=account,storage_id=storage,verify=lambda:None),receipt_baseline='Software engineering internship')
    return SimpleNamespace(browser=browser,job=job,package=approved,aid=aid,form=form,pairs=pairs,document=doc,blob=blob)


def request(fixture,changes=None,file_bytes=None):
    pairs=copy.deepcopy(fixture.pairs)+[(CAPTCHA,'synthetic-passive-captcha')]
    if changes:pairs=changes(pairs)
    boundary='FixtureBoundary'
    body=b''
    for name,value in pairs:
        body+=f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    body+=(f'--{boundary}\r\nContent-Disposition: form-data; name="resume"; filename="{fixture.document["filename"]}"\r\nContent-Type: application/pdf\r\n\r\n'.encode()
        +(fixture.blob if file_bytes is None else file_bytes)+f'\r\n--{boundary}--\r\n'.encode())
    return SimpleNamespace(url=fixture.browser.page.url,method='POST',post_data_buffer=body,
        headers={'content-type':'multipart/form-data; boundary='+boundary})


def key(req):return req.url,req.method,hashlib.sha256(req.post_data_buffer).hexdigest()


def response(req,content='<html><body><h2>Thank you for applying.</h2><p>Your application has been received.</p></body></html>',status=200,ctype='text/html'):
    return SimpleNamespace(request=req,status=status,headers={'content-type':ctype},text=lambda:content)


def test_one_native_post_rebuilds_approved_pdf_and_requires_correlated_native_html_receipt(store,lever):
    grant=LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)
    store.begin_submit(lever.aid)
    req=request(lever,file_bytes=b'')
    result=grant.grant(req,key(req))
    assert lever.blob in result['post_data'] and grant.used
    assert not grant.grant(req,key(req))
    grant.observe(response(req),(req.url,req.method,'wrong-request'))
    assert not grant.response_seen and not grant.acknowledged
    # Pausing after transmission must not discard a native accepted result.
    store.update_settings({'live_enabled':False})
    grant.observe(response(req),key(req))
    assert grant.acknowledged and grant.receipt_matches(req.url)
    assert not grant.receipt_matches(req.url+'?another=posting')
    assert store.db.execute("SELECT count(*) FROM events WHERE kind='native_submission_write'").fetchone()[0]==1
    store.finish(lever.aid,'confirmed','Synthetic employer receipt')
    from hireme.application_evidence import snapshot
    assert snapshot(store,lever.aid)['verification_method']=='native_ats_acknowledgement'


def test_verification_rejection_retains_response_fingerprint_without_claiming_success(store,lever):
    grant=LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)
    store.begin_submit(lever.aid);req=request(lever);assert grant.grant(req,key(req))
    body='<html><p>There was an error verifying your application. Please try again.</p><form><input name="email"></form></html>'
    grant.observe(response(req,body,status=400),key(req))
    saved=json.loads(store.db.execute("SELECT detail FROM events WHERE kind='native_submission_response' ORDER BY seq DESC LIMIT 1").fetchone()[0])
    assert saved['rejection_code']=='verification_rejected'
    assert saved['response_sha256']==hashlib.sha256(body.encode()).hexdigest()
    assert saved['acknowledged'] is False and not grant.receipt_matches(req.url)


@pytest.mark.parametrize('change',['none','required','answered','extra_value','account','identity','choices','duplicate','wire_duplicate','wire_changed'])
def test_unanswered_optional_survey_metadata_can_travel_without_inventing_demographics(store,lever,change):
    identity='33333333-3333-4333-8333-333333333333'
    field={'type':'multiple-choice','text':'Age range','description':'','required':False,
        'id':'44444444-4444-4444-8444-444444444444','options':[{'text':'First range'},{'text':'Second range'}]}
    template={'type':'survey','id':identity,'accountId':dict(lever.pairs)['accountId'],'fields':[field]}
    if change=='required':field['required']=True
    if change=='extra_value':field['value']='unapproved personal answer'
    if change=='account':template['accountId']='another-account'
    if change=='identity':template['id']='another-survey'
    metadata=[(f'surveysResponses[{identity}][baseTemplate]',json.dumps(template)),
        (f'surveysResponses[{identity}][surveyId]','55555555-5555-4555-8555-555555555555')]
    lever.pairs.extend(metadata)
    for name,value in metadata:
        lever.form['controls'].append({'name':name,'type':'hidden','hidden':True,'value':value})
        lever.form['entries'].append({'name':name,'value':value})
    name=f'surveysResponses[{identity}][responses][field0]'
    for index,value in enumerate(['First range','Second range']):
        lever.form['controls'].append({'name':name,'type':'radio','hidden':False,
            'value':'changed' if change=='choices' and index==0 else value,'checked':change=='answered' and index==0})
    if change=='answered':lever.form['entries'].append({'name':name,'value':'First range'})
    if change=='duplicate':lever.form['controls'].append(copy.deepcopy(lever.form['controls'][-4]))
    if change=='wire_duplicate':lever.form['entries'].append({'name':metadata[0][0],'value':metadata[0][1]})
    if change=='wire_changed':lever.form['entries'][-2]['value']='unreviewed metadata'
    if change!='none':
        with pytest.raises(Blocked,match='unsupported_form'):LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)
        assert not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()
        return
    grant=LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)
    store.begin_submit(lever.aid);req=request(lever)
    outgoing=grant.grant(req,key(req))
    assert outgoing and name.encode() not in outgoing['post_data']
    assert metadata[0][0].encode() in outgoing['post_data']
    grant.observe(response(req),key(req));assert grant.acknowledged


@pytest.mark.parametrize('change',['answer','account','storage','extra','captcha','duplicate','file','url','method'])
def test_native_body_identity_and_approved_content_cannot_change(store,lever,change):
    grant=LeverSubmission(lever.browser,lever.job,lever.package,lever.aid);store.begin_submit(lever.aid)
    def modify(pairs):
        target={'answer':'email','account':'accountId','storage':'resumeStorageId','captcha':CAPTCHA}.get(change)
        if target:return [(name,'unapproved' if name==target else value) for name,value in pairs if change!='captcha' or name!=CAPTCHA]
        if change=='extra':return pairs+[('unapproved_claim','fabricated')]
        if change=='duplicate':return pairs+[('email','unapproved@candidate.invalid')]
        return pairs
    req=request(lever,modify,file_bytes=b'not-approved' if change=='file' else None)
    if change=='url':req.url=req.url.replace('/acme/','/another/')
    if change=='method':req.method='PUT'
    assert not grant.grant(req,key(req)) and not grant.used


@pytest.mark.parametrize('content,status,ctype',[
    ('<p>Thank you for applying.</p>',503,'text/html'),
    ('{"ok":true,"applicationId":"not-the-hosted-form"}',200,'application/json'),
    ('<p>Your application has not been submitted.</p>',200,'text/html'),
    ('<p>Thank you for applying.</p><form><input type=email></form>',200,'text/html'),
    ('<p>Software engineering internship</p>',200,'text/html'),
])
def test_native_transport_success_without_native_completed_receipt_stays_unknown(store,lever,content,status,ctype):
    grant=LeverSubmission(lever.browser,lever.job,lever.package,lever.aid);store.begin_submit(lever.aid)
    req=request(lever);assert grant.grant(req,key(req))
    grant.observe(response(req,content,status,ctype),key(req))
    assert grant.response_seen and grant.failed and not grant.acknowledged


@pytest.mark.parametrize('change',['pause','facts','package','form_destination','unapproved_prefill','hidden_duplicate'])
def test_live_authority_and_verified_form_are_required_before_send(store,lever,change):
    if change=='form_destination':lever.form['action']=lever.form['action'].replace('/acme/','/other/')
    if change=='unapproved_prefill':
        lever.form['controls'].append({'name':'linkedInData','type':'hidden','hidden':True,'value':'unapproved personal profile'})
        lever.form['entries'].append({'name':'linkedInData','value':'unapproved personal profile'})
    if change=='hidden_duplicate':
        lever.form['controls'].append({'name':'email','type':'hidden','hidden':True,'value':'unapproved@candidate.invalid'})
        lever.form['entries'].append({'name':'email','value':'unapproved@candidate.invalid'})
    if change in {'form_destination','unapproved_prefill','hidden_duplicate'}:
        with pytest.raises(Blocked):LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)
        return
    grant=LeverSubmission(lever.browser,lever.job,lever.package,lever.aid);store.begin_submit(lever.aid)
    if change=='pause':store.update_settings({'live_enabled':False})
    elif change=='facts':store.put_facts({'skills':'Python, Rust'})
    else:grant.package['url']='https://jobs.lever.co/other'
    req=request(lever)
    with pytest.raises(Blocked):grant.grant(req,key(req))
    assert not grant.used


def test_changed_dom_value_before_grant_construction_cannot_replace_the_approved_answer(store,lever):
    original=copy.deepcopy(lever.package)
    for control in lever.form['controls']:
        if control['name']=='email':control['value']='unapproved@candidate.invalid'
    for entry in lever.form['entries']:
        if entry['name']=='email':entry['value']='unapproved@candidate.invalid'
    with pytest.raises(Blocked,match='field_verification_failed'):
        LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)
    assert lever.package==original and store.application_record(lever.aid)['state']=='prepared'
    assert not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


@pytest.mark.parametrize('name',['accountId','resumeStorageId','timezone'])
def test_duplicate_native_metadata_is_ambiguous_even_when_last_value_matches(store,lever,name):
    lever.form['controls'].insert(0,{'name':name,'type':'hidden','hidden':True,'value':'unapproved-metadata'})
    lever.form['entries'].insert(0,{'name':name,'value':'unapproved-metadata'})
    with pytest.raises(Blocked,match='unsupported_form'):
        LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)


@pytest.mark.parametrize('approved,checked',[('Yes',True),('No',False)])
def test_native_marketing_consent_preserves_default_zero_and_only_approved_checked_one(approved,checked):
    field={'label':'Marketing consent','type':'checkbox','ref':{'name':'consent[marketing]','id':'marketing'},'option_values':['1']}
    answer={'field':field,'value':approved}
    form={'controls':[{'name':'consent[marketing]','id':'marketing','type':'checkbox','hidden':False,'value':'1','checked':checked},
                      {'name':'consent[marketing]','type':'hidden','hidden':True,'value':'0'}],
          'entries':[{'name':'consent[marketing]','value':'0'}]+([{'name':'consent[marketing]','value':'1'}] if checked else [])}
    assert LeverSubmission._approved_pairs({'answers':[answer]},form)[0]=={'consent[marketing]'}
    form['controls'][0]['checked']=not checked
    with pytest.raises(Blocked,match='field_verification_failed'):LeverSubmission._approved_pairs({'answers':[answer]},form)


@pytest.mark.parametrize('change',['none','checked','no_default','duplicate_default','unapproved_wire_value'])
def test_unanswered_marketing_consent_only_transmits_the_native_zero(store,lever,change):
    name='consent[marketing]'
    hidden={'name':name,'type':'hidden','hidden':True,'value':'0'}
    unchecked={'name':name,'type':'checkbox','hidden':False,'value':'1','checked':change=='checked'}
    lever.form['controls'].extend([hidden,unchecked] if change!='no_default' else [unchecked])
    if change=='duplicate_default':lever.form['controls'].append(dict(hidden))
    lever.form['entries'].append({'name':name,'value':'1' if change=='unapproved_wire_value' else '0'})
    if change=='none':
        grant=LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)
        assert [pair for pair in grant.pairs if pair[0]==name]==[(name,'0')]
    else:
        with pytest.raises(Blocked,match='unsupported_form'):
            LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)


@pytest.mark.parametrize('kind',['radio','checkbox-group','select'])
def test_native_choice_values_are_bound_to_the_package_option_mapping(kind):
    names=['native-choice'] if kind=='select' else ['native-choice','native-choice']
    field={'label':'Approved choice','type':kind,'options':['First choice','Second choice'],
           'option_values':['native-first','native-second'],
           'refs':[{'name':name,'id':'choice-'+str(i)} for i,name in enumerate(names)]}
    field['ref']=field['refs'][0]
    controls=([{'name':'native-choice','id':'choice-0','type':'select-one','hidden':False,'value':'native-second'}] if kind=='select' else
        [{'name':'native-choice','id':'choice-'+str(i),'type':'radio' if kind=='radio' else 'checkbox','hidden':False,
          'value':value,'checked':i==1} for i,value in enumerate(field['option_values'])])
    form={'controls':controls,'entries':[{'name':'native-choice','value':'native-second'}]}
    package={'answers':[{'field':field,'value':'Second choice'}]}
    LeverSubmission._approved_pairs(package,form)
    controls[-1]['value']='unapproved-option'
    with pytest.raises(Blocked):LeverSubmission._approved_pairs(package,form)


@pytest.mark.parametrize('option_id,accepted',[(True,True),('not-a-uuid',False),(123,False)])
def test_optional_survey_option_id_is_metadata_only(option_id,accepted):
    survey='44444444-1111-2222-3333-555555555555'
    option='44444444-1111-2222-3333-666666666666'
    account='11111111-2222-3333-4444-555555555555'
    descriptor={'type':'survey','id':survey,'accountId':account,'fields':[
        {'type':'multiple-choice','required':False,'options':[{'text':'First choice','optionId':option if option_id is True else option_id}]}]}
    names=[f'surveysResponses[{survey}][baseTemplate]',f'surveysResponses[{survey}][surveyId]']
    metadata=[{'name':name,'value':value,'hidden':True} for name,value in zip(names,(json.dumps(descriptor),survey))]
    control={'name':f'surveysResponses[{survey}][responses][field0]','value':'First choice','hidden':False,'type':'radio','checked':False}
    form={'controls':[{'name':'accountId','value':account,'hidden':True},*metadata,control],'entries':list(metadata)}
    if not accepted:
        with pytest.raises(Blocked,match='unsupported_form'):LeverSubmission._empty_survey_metadata(form)
        return
    assert LeverSubmission._empty_survey_metadata(form)==set(names)
    control['checked']=True
    with pytest.raises(Blocked,match='unsupported_form'):LeverSubmission._empty_survey_metadata(form)


@pytest.mark.parametrize('change',['none','checked','visible','prefilled','different_control','wire_value','wire_duplicate'])
def test_standard_pronouns_allow_only_the_dormant_empty_custom_control(change):
    options=['They/them','Use name only']
    refs=[{'name':'pronouns','id':''},{'name':'pronouns','id':'useNameOnlyPronounsOption'}]
    field={'label':'Pronouns','type':'checkbox-group','options':options,'option_values':options,'refs':refs}
    custom={'name':'pronouns','id':'customPronounsTextField','type':'text','hidden':False,'visible':False,'value':''}
    standard=[{**ref,'type':'checkbox','hidden':False,'value':option,'checked':i==0} for i,(ref,option) in enumerate(zip(refs,options))]
    form={'customPronounsSelected':change=='checked','controls':[*standard,custom],
          'entries':[{'name':'pronouns','value':options[0]},{'name':'pronouns','value':''}]}
    if change=='visible':custom['visible']=True
    if change=='prefilled':custom['value']='Unapproved custom value'
    if change=='different_control':custom['id']='someOtherField'
    if change=='wire_value':form['entries'][1]['value']='Unexpected value'
    if change=='wire_duplicate':form['entries'].append({'name':'pronouns','value':''})
    package={'answers':[{'field':field,'value':options[0]}]}
    if change=='none':
        assert LeverSubmission._approved_pairs(package,form)==({'pronouns'},None)
    else:
        with pytest.raises(Blocked,match='field_verification_failed'):
            LeverSubmission._approved_pairs(package,form)


def test_location_requires_same_approved_selected_name_and_holds_unreviewed_residential_fields(store,lever):
    field={'index':3,'indices':[3],'label':'Current location','type':'combobox','lever_location':True,'required':True,
           'options':['Berkeley, CA'],'maxlength':-1,'ref':{'name':'location','id':'location'},'refs':[{'name':'location','id':'location'}]}
    lever.package['answers'].append(resolve(store,lever.job['host'],field,context=lever.job))
    lever.package['steps'][0]['fields'].append(field)
    lever.aid=store.prepare(lever.job,lever.package)
    for name,value,hidden in [('location','Berkeley, CA',False),('selectedLocation',json.dumps({'id':'native-city','name':'Berkeley, CA'}),True)]:
        lever.form['controls'].append({'name':name,'id':name,'type':'hidden' if hidden else 'text','hidden':hidden,'value':value})
        lever.form['entries'].append({'name':name,'value':value})
    LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)
    lever.form['controls'].append({'name':'residentialLocation[street]','type':'hidden','hidden':True,'value':'unapproved street'})
    lever.form['entries'].append({'name':'residentialLocation[street]','value':'unapproved street'})
    with pytest.raises(Blocked,match='unsupported_form'):LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)
    lever.form['controls'].pop();lever.form['entries'].pop()
    lever.form['controls'][-1]['value']=json.dumps({'id':'native-city','name':'Berkeley, CA','street':'unapproved street'})
    lever.form['entries'][-1]['value']=lever.form['controls'][-1]['value']
    with pytest.raises(Blocked,match='field_verification_failed'):LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)
    lever.form['controls'][-1]['value']=json.dumps({'id':'another-city','name':'Unapproved city'})
    lever.form['entries'][-1]['value']=lever.form['controls'][-1]['value']
    with pytest.raises(Blocked,match='field_verification_failed'):LeverSubmission(lever.browser,lever.job,lever.package,lever.aid)


def redirect(req,location):
    return SimpleNamespace(request=req,status=302,headers={'location':location},text=lambda:'')


def test_redirect_to_the_exact_thanks_page_needs_a_fresh_rendered_receipt(store,lever):
    from hireme.application_evidence import snapshot
    from hireme.browser import Browser
    grant=LeverSubmission(lever.browser,lever.job,lever.package,lever.aid);store.begin_submit(lever.aid)
    req=request(lever);assert grant.grant(req,key(req))
    grant.observe(redirect(req,'/acme/11111111-1111-4111-8111-111111111111/thanks'),key(req))
    thanks=lever.job['url']+'/thanks'
    assert grant.acknowledged and not grant.failed and grant.receipt_matches(thanks)
    assert not grant.receipt_matches(req.url) and not grant.receipt_matches(thanks+'?x=1')
    saved=json.loads(store.db.execute("SELECT detail FROM events WHERE kind='native_submission_response'").fetchone()[0])
    assert saved['redirect']=='thanks' and saved['http_status']==302
    # The redirect alone is not a receipt.
    store.finish(lever.aid,'confirmed','Application submitted!')
    assert snapshot(store,lever.aid)['verification_method']!='native_ats_acknowledgement'


def test_redirect_receipt_rendered_on_the_thanks_page_confirms(store,lever):
    from hireme.application_evidence import snapshot
    from hireme.browser import Browser
    grant=LeverSubmission(lever.browser,lever.job,lever.package,lever.aid);store.begin_submit(lever.aid)
    req=request(lever);assert grant.grant(req,key(req))
    grant.observe(redirect(req,'https://jobs.lever.co/acme/11111111-1111-4111-8111-111111111111/thanks'),key(req))
    page=SimpleNamespace(url=lever.job['url']+'/thanks')
    browser=SimpleNamespace(store=store,aid=lever.aid,ashby_submission=None,native_submission=grant,page=page)
    Browser._record_native_receipt(browser,lever.job,'Machine Learning Engineer Intern\nApplication submitted!')
    store.finish(lever.aid,'confirmed','Application submitted!')
    assert snapshot(store,lever.aid)['verification_method']=='native_ats_acknowledgement'


@pytest.mark.parametrize('location',[
    '/acme/99999999-9999-4999-8999-999999999999/thanks',
    '/other/11111111-1111-4111-8111-111111111111/thanks',
    '/acme/11111111-1111-4111-8111-111111111111/thanks?status=failed',
    '/acme/11111111-1111-4111-8111-111111111111/apply',
    'https://jobs.eu.lever.co/acme/11111111-1111-4111-8111-111111111111/thanks',
    'https://attacker.invalid/acme/11111111-1111-4111-8111-111111111111/thanks',
    '',
])
def test_redirect_anywhere_else_is_not_an_acknowledgement(store,lever,location):
    grant=LeverSubmission(lever.browser,lever.job,lever.package,lever.aid);store.begin_submit(lever.aid)
    req=request(lever);assert grant.grant(req,key(req))
    grant.observe(redirect(req,location),key(req))
    assert grant.response_seen and grant.failed and not grant.acknowledged
    assert not grant.receipt_matches(lever.job['url']+'/thanks')
