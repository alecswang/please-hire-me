import json
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import pytest
from hireme.browser import Browser,submission_receipt
from hireme.util import Blocked,digest

@pytest.fixture
def ats(request):
    records=[];html=(Path(__file__).parent/'fixtures/application.html').read_bytes()
    if getattr(request,'param',None)=='local-file-replacement':
        html=html.replace(b'</body>',b'''<script>
          document.querySelector('input[type=file]').addEventListener('change', event => {
            document.documentElement.dataset.fileSelections=(Number(document.documentElement.dataset.fileSelections||0))+1;
            event.target.remove();
          });
        </script></body>''')
    if getattr(request,'param',False) is True:
        html=html.replace(b'<button type="submit">',b'<label for="cover_letter">Cover Letter*</label><input id="cover_letter" name="cover_letter" type="file" required><button type="submit">')
    if getattr(request,'param',None)=='otp':
        html=html.replace(b'e.preventDefault();let f=',b'e.preventDefault();if(!document.getElementById("security_code")){let p=document.createElement("p");p.textContent="A verification code was sent to test@candidate.invalid. To submit your application, enter the 8-character code.";let l=document.createElement("label");l.htmlFor="security_code";l.textContent="Security code";let c=document.createElement("input");c.id="security_code";c.required=true;e.target.append(p,l,c);return;}let f=')
    if getattr(request,'param',None) in ('otp-segmented','otp-custom-receipt'):
        html=html.replace(b'e.preventDefault();let f=',b'''e.preventDefault();if(!document.getElementById("security_code")){
          let original=e.target;original.hidden=true;
          let form=document.createElement('form');form.id='verification';
          let p=document.createElement('p');p.textContent='A verification code was sent to test@candidate.invalid. To submit your application, enter the 8-character code.';
          let label=document.createElement('label');label.htmlFor='security_code';label.textContent='Security code';form.append(p,label);
          let controls=[];let button=document.createElement('button');button.type='submit';button.textContent='Submit application';button.disabled=true;
          for(let i=0;i<8;i++){let c=document.createElement('input');c.id=i===0?'security_code':'slot-'+i;c.maxLength=1;c.required=true;controls.push(c);form.append(c);
            c.addEventListener('input',()=>{if(c.value.length===1&&i<7)controls[i+1].focus();button.disabled=!controls.every(x=>x.value.length===1);});}
          form.append(button);document.body.append(form);
          form.addEventListener('submit',async event=>{event.preventDefault();if(controls.map(x=>x.value).join('')!=='ABC12345')return;
            await fetch('/submit',{method:'POST',body:new FormData(original)});document.body.innerHTML='<h1>Thank you for applying. Your application has been received.</h1>';});return;}let f=''' )
    if getattr(request,'param',None)=='otp-custom-receipt':
        html=html.replace(b'Thank you for applying. Your application has been received.',
            b'Our Talent team will carefully review your qualifications and experience. Thanks again for applying!')
    if getattr(request,'param',None)=='spam':
        html=html.replace(b"h.textContent='Thank you for applying. Your application has been received.';",
            b'h.textContent="We couldn\'t submit your application. Your application submission was flagged as possible spam.";')
    if getattr(request,'param',None)=='processing-error':
        html=html.replace(b"h.textContent='Thank you for applying. Your application has been received.';",
            b"h.textContent='Posting details. '.repeat(400)+'There was an error processing your application. Please try again.';")
    class H(BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def do_GET(self):
            self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers();self.wfile.write(html)
        def do_POST(self):
            records.append(self.rfile.read(int(self.headers['Content-Length'])))
            self.send_response(200);self.end_headers();self.wfile.write(b'OK')
    server=ThreadingHTTPServer(('127.0.0.1',0),H)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    yield 'http://127.0.0.1:'+str(server.server_address[1]),records
    server.shutdown();server.server_close()


def local_job(store,ats):
    url=ats[0]+'/application';j={'id':digest(url),'url':url,'host':'127.0.0.1','company':'Synthetic ATS','title':'Software Engineer Intern Summer 2027','location':'San Francisco, United States','description':'Build Python and TypeScript software','source':'fixture'}
    store.upsert_job(j);return j


def _wait_fixture_submission(browser):
    # The fixture replaces the form after receiving its POST response.
    browser.page.locator('form#application').wait_for(state='detached',timeout=10000)
    return browser.page.locator('body').inner_text()


@pytest.mark.parametrize('text',[
    'Thanks again for applying!',
    'Our Talent team will carefully review your qualifications and experience.',
    'Thank you for taking the time to apply. Please complete the application.',
    'There was an error processing your application. Please try again.',
    'Thank you for your interest in Acme. Please complete the form.',
    'Thank you for submitting your feedback.',
    'Once your application has been submitted, we will email you.',
    'After we have received your application, we will review it.',
    'Your application has not been submitted. Thank you for applying.',
    'Thank you for applying. Your application was not successfully submitted.',
    'Thank you for applying. Your application has not been successfully submitted.',
    'Thank you for applying. Application submission failed.',
    'Thank you for applying. Submission was unsuccessful.',
    'Thank you for applying. Your application could not be submitted.',
    "Thank you for applying. Your application hasn't been submitted.",
    'Thank you for applying. Your application hasn’t been received.',
    'Thank you for applying. Your application cannot be processed.',
    'Thank you for applying. We were unable to process your application.',
    'Thank you for applying. Your submission was not successful.',
    'Thank you for applying. Please complete your application.',
    'Thank you for applying. To submit your application, verify your email.',
    "We couldn't submit your application. Thank you for applying.",
    'Thanks for applying! Your Gusto application has not been submitted.',
    'Your Gusto application will be submitted after you verify your email.',
])
def test_custom_receipt_requires_both_completed_acknowledgement_and_review(text):
    assert not submission_receipt(text)


@pytest.mark.parametrize('text',[
    'Thank you for applying to Acme!',
    'Thank you for submitting your application.',
    'Your application has been successfully submitted.',
    'Thanks for applying!\n\nYour Gusto application has been successfully submitted and will be reviewed soon.',
    'Your Acme, Inc. application was received.',
    'Application received!',
    'We have received your application.',
    'You have successfully applied to Acme.',
    'Our Talent team will carefully review your qualifications and experience. Thanks again for applying!',
])
def test_explicit_completed_application_receipts(text):
    assert submission_receipt(text)


def test_receipt_already_present_before_submission_is_not_new_evidence():
    before='Apply below.\nThank you for applying to Acme!'
    assert not submission_receipt('THANK YOU FOR APPLYING to Acme!',before)
    assert submission_receipt('Your application has been received.',before)


@pytest.mark.parametrize('receipt,preexisting',[
    ('Thank you for your interest in Acme.',False),
    ('Thank you for applying.',True),
    ('Thank you for applying. Your application was not successfully submitted.',False),
    ('Thank you for applying. Your application could not be submitted.',False),
    ("Thank you for applying. Your application hasn't been submitted.",False),
    ('Thank you for applying. We were unable to process your application.',False),
    ('Thank you for applying. Your submission was not successful.',False),
])
def test_generic_or_preexisting_receipt_keeps_submission_unknown_and_prevents_retry(store,ats,monkeypatch,receipt,preexisting):
    original=(Path(__file__).parent/'fixtures/application.html').read_text()
    anchor='e.preventDefault();let f='
    assert original.count(anchor)==1
    html=original.replace(anchor,
        'e.preventDefault();await new Promise(resolve=>setTimeout(resolve,750));let f=')
    html=html.replace("'Thank you for applying. Your application has been received.'",json.dumps(receipt))
    if preexisting:html=html.replace('<form', '<p>'+receipt+'</p><form',1)
    observed=[]
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda r:r.fulfill(status=200,content_type='text/html',body=html) if r.request.method=='GET' else r.fallback())
        # Exercise post-click classification without spending the 45-second
        # production receipt timeout on a deliberately ambiguous fixture.
        def outcome(*args,**kwargs):
            text=_wait_fixture_submission(b);observed.append(text);return text
        monkeypatch.setattr(b,'_wait_submission_outcome',outcome)
        job=local_job(store,ats)
        assert b.apply(job)=='unknown'
        with pytest.raises(Blocked):b.apply(job)
    assert len(ats[1])==1
    assert observed==[receipt]
    assert store.db.execute('SELECT state FROM applications').fetchone()[0]=='unknown'


def test_local_exact_answers_upload_confirm_and_no_retry(store,ats):
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as b:
        assert b.apply(job)=='confirmed'
        with pytest.raises(Blocked):b.apply(job)
    assert len(ats[1])==1
    body=ats[1][0].decode(errors='replace');assert 'Test Person' in body and 'test@candidate.invalid' in body and 'No' in body
    app=store.db.execute('SELECT * FROM applications').fetchone()
    assert app['state']=='confirmed'
    assert len(json.loads(app['package'])['answers'])==3
    assert (store.root/'screenshots'/app['screenshot']).is_file()


def test_prepare_only_never_submits(store,ats):
    with Browser(store,test_url=ats[0]) as b:assert b.apply(local_job(store,ats),live=False)=='prepared'
    assert not ats[1]


@pytest.mark.parametrize('ats',['local-file-replacement'],indirect=True)
def test_preparation_keeps_selected_pdf_local_without_mutating_the_upload_widget(store,ats):
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as browser:
        assert browser.apply(job,live=False)=='prepared'
        assert browser.page.evaluate('Number(document.documentElement.dataset.fileSelections||0)')==0
        assert browser.page.locator('input[type=file]').evaluate('(e)=>e.files.length')==0
    package=json.loads(store.db.execute('SELECT package FROM applications WHERE job_id=?',(job['id'],)).fetchone()[0])
    assert package['documents'][0]['hash']==store.db.execute("SELECT hash FROM documents WHERE kind='resume'").fetchone()[0]
    assert not ats[1]


@pytest.mark.parametrize('entry_count',[1,2])
def test_modern_greenhouse_employment_dates_keep_their_section_and_entry(store,ats,entry_count):
    from hireme.answers import resolve
    job=local_job(store,ats)
    html=''.join('<div class="employment-form"><label>End date year<input name="employment-end-'+str(i)+'" required></label></div>' for i in range(entry_count))
    html+='<div class="education--form"><label>End date year<input name="education-end"></label></div>'
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content(html)
        fields=b._snapshot()
    assert [f['section'] for f in fields]==['employment']*entry_count+['education']
    assert [f.get('section_entry') for f in fields[:-1]]==([None] if entry_count==1 else [0,1])
    assert resolve(store,job['host'],fields[-1],context=job)['value']=='2028'
    with pytest.raises(Blocked,match='missing_fact'):resolve(store,job['host'],fields[0],context=job)
    q=store.ask(job['id'],job['host'],fields[0]['label'],[],field=fields[0],context=job)
    store.answer_question(q,'2025')
    assert resolve(store,job['host'],fields[0],context=job)['value']=='2025'
    if entry_count==2:
        with pytest.raises(Blocked,match='repeated_entry_review'):resolve(store,job['host'],fields[1],context=job)
    assert not ats[1] and not store.db.execute('SELECT 1 FROM applications').fetchone()


def lever_location_html(*,required=False,choices=None):
    if choices is None:choices=['Berkeley, CA, USA','Berkeley, Chatsworth, ON, CAN']
    widget=(Path(__file__).parent/'fixtures/lever-location.html').read_text()
    widget=widget.replace('__REQUIRED__','required' if required else '').replace('__CHOICES__',json.dumps(choices))
    return (Path(__file__).parent/'fixtures/application.html').read_text().replace('<button type="submit">',widget+'<button type="submit">')


@pytest.mark.parametrize('live',[False,True])
def test_lever_location_commits_the_exact_choice_and_hidden_object(store,ats,live):
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(body=lever_location_html(),content_type='text/html') if route.request.method=='GET' else route.continue_())
        assert b.apply(job,live=live)==('confirmed' if live else 'prepared')
        if not live:
            # Reading the filled form again must retain a committed choice.
            location=next(f for f in b._snapshot() if f['label']=='Current location')
            assert location['value']=='Berkeley, CA, USA'
            assert json.loads(b.page.locator('#selected-location').input_value())['name']==location['value']
    app=store.db.execute('SELECT * FROM applications').fetchone()
    answer=next(a for a in json.loads(app['package'])['answers'] if a['field']['label']=='Current location')
    assert answer['field']['lever_location'] and answer['value']=='Berkeley, CA, USA'
    assert len(ats[1])==int(live)
    if live:
        assert b'Berkeley, CA, USA' in ats[1][0]
        assert b'Berkeley, Chatsworth, ON, CAN' not in ats[1][0]


@pytest.mark.parametrize('required',[False,True])
def test_lever_location_without_choices_can_only_omit_an_optional_field(store,ats,monkeypatch,required):
    monkeypatch.setattr('hireme.ats_widgets.LEVER_LOOKUP_TIMEOUT',200)
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(body=lever_location_html(required=required,choices=[]),content_type='text/html'))
        if required:
            with pytest.raises(Blocked,match='missing_answers'):b.apply(job,live=False)
        else:
            assert b.apply(job,live=False)=='prepared'
            app=store.db.execute('SELECT package FROM applications').fetchone()
            assert all(a['field']['label']!='Current location' for a in json.loads(app[0])['answers'])
            assert b.page.locator('#location-input').input_value()==''
    assert not ats[1] and not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


def test_lever_location_typed_label_without_matching_selected_object_never_submits(store,ats,monkeypatch):
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(body=lever_location_html(),content_type='text/html'))
        verify=b._verify
        def corrupt_then_verify(*args):
            b.page.locator('#selected-location').evaluate("e=>e.value=JSON.stringify({name:'A different location'})")
            return verify(*args)
        monkeypatch.setattr(b,'_verify',corrupt_then_verify)
        with pytest.raises(Blocked,match='field_verification_failed'):b.apply(job)
    assert not ats[1] and not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


@pytest.mark.parametrize('whitespace',[False,True])
def test_lever_location_retries_read_only_with_full_approved_label(store,ats,monkeypatch,whitespace):
    from hireme.ats_widgets import select_lever_location,lever_location_value
    monkeypatch.setattr('hireme.ats_widgets.LEVER_LOOKUP_TIMEOUT',200)
    html=lever_location_html(choices=['Berkeley, CA, USA'])
    html=html.replace('if(!control.value)return;', 'if(control.value!=="Berkeley, CA, USA")return;')
    if whitespace:html=html.replace('option.textContent=name;', 'option.textContent="  "+name+"  ";')
    with Browser(store,test_url=ats[0]) as browser:
        browser.page.route(ats[0]+'/**',lambda route:route.fulfill(body=html,content_type='text/html'))
        browser.page.goto(ats[0]);control=browser.page.locator('#location-input')
        field={'label':'Current location','options':['Berkeley, CA, USA'],'lever_location':True}
        select_lever_location(browser,control,field,'Berkeley, CA, USA')
        assert lever_location_value(control)=='Berkeley, CA, USA'
    assert not ats[1] and not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


@pytest.mark.parametrize('parsed_location',[
    {'name':'Berkeley, CA, USA','address':{'city':'Berkeley','country':{'code':'US'},'region':{'code':'CA'}}},
    {'name':'Berkeley, CA, USA'},
    {'name':'Berkeley, CA, USA','id':17},
    {'name':'Berkeley, CA, USA','id':'parsed-city','street':'unapproved address'},
])
def test_lever_resume_parser_city_is_reselected_from_native_choices_before_submission(store,ats,parsed_location):
    job=local_job(store,ats)
    # The official parser can fill the same visible city with a structured
    # address, before approved answers are filled. It is not a picker choice.
    html=lever_location_html()+'''<script>
      document.querySelector('input[type=file]').addEventListener('change',()=>{
        document.querySelector('#location-input').value='Berkeley, CA, USA';
        document.querySelector('#selected-location').value=JSON.stringify(__PARSED__);
      });
    </script>'''.replace('__PARSED__',json.dumps(parsed_location))
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(body=html,content_type='text/html') if route.request.method=='GET' else route.continue_())
        assert b.apply(job,live=True)=='confirmed'
    assert len(ats[1])==1
    assert b'{"id":"0","name":"Berkeley, CA, USA"}' in ats[1][0]
    assert b'unapproved address' not in ats[1][0] and b'"address"' not in ats[1][0]


@pytest.mark.parametrize('missing_fact',[False,True])
def test_required_field_timeouts_retry_only_without_genuinely_missing_answers(store,ats,monkeypatch,missing_fact):
    from hireme.answers import resolve as real_resolve
    def resolve_field(store,host,field,*args,**kwargs):
        if field['label']=='Describe your project':raise Blocked('provider_timeout')
        if field['label']=='Unconfirmed fact':raise Blocked('missing_fact')
        return real_resolve(store,host,field,*args,**kwargs)
    monkeypatch.setattr('hireme.browser.resolve',resolve_field)
    html=(Path(__file__).parent/'fixtures/application.html').read_text()
    extra='<label>Describe your project<textarea name="project" required></textarea></label>'
    if missing_fact:extra+='<label>Unconfirmed fact<input name="unknown" required></label>'
    html=html.replace('</form>',extra+'</form>')
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html))
        with pytest.raises(Blocked,match='missing_answers' if missing_fact else 'provider_timeout'):b.apply(job,live=False)
    assert not ats[1]
    assert not store.db.execute('SELECT 1 FROM applications WHERE attempted IS NOT NULL').fetchone()
    assert not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


@pytest.mark.parametrize('reason',['provider_error','provider_invalid_output'])
def test_failed_model_calls_are_retried_rather_than_held_for_information(store,ats,monkeypatch,reason):
    from hireme.answers import resolve as real_resolve
    def resolve_field(store,host,field,*args,**kwargs):
        if field['label']=='Describe your project':raise Blocked(reason)
        return real_resolve(store,host,field,*args,**kwargs)
    monkeypatch.setattr('hireme.browser.resolve',resolve_field)
    html=(Path(__file__).parent/'fixtures/application.html').read_text()
    html=html.replace('</form>','<label>Describe your project<textarea name="project" required></textarea></label></form>')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html))
        with pytest.raises(Blocked,match=reason):b.apply(local_job(store,ats),live=False)
    from hireme.job_holds import category
    assert category(reason)=='transient'


def test_removed_ashby_posting_is_expired_not_a_fetch_failure(store,ats):
    html='<html><body><h1>Job not found</h1><p>The job you requested was not found.</p><a href="/x">View all open positions</a></body></html>'
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html))
        with pytest.raises(Blocked,match='expired_posting'):b.apply(local_job(store,ats),live=False)


@pytest.mark.parametrize('checked',[False,True])
def test_unchecked_optional_checkbox_is_not_a_prefilled_answer(store,ats,checked):
    html=(Path(__file__).parent/'fixtures/application.html').read_text()
    html=html.replace('</form>','<label><input type="checkbox" name="language-go"'+(' checked' if checked else '')+'>Go</label></form>')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html))
        if checked:
            with pytest.raises(Blocked,match='missing_answers'):b.apply(local_job(store,ats),live=False)
        else:assert b.apply(local_job(store,ats),live=False)=='prepared'
    assert not ats[1]


def test_report_question_variants_fill_and_submit_from_confirmed_sources(store, ats):
    """Exercise snapshot -> resolution -> filling -> validation -> local receipt."""
    job=local_job(store,ats)
    store.put_facts({'phone':'+12025550123','school':'Confirmed University','country':'United States'})
    store.update_settings({'contextual_preferences':True})
    label='I understand that all employees for this position will be expected to be available during coordination hours (Mon-Fri, 9am-3pm Pacific Time).'
    additions=f'''<label>Phone<input name="phone" type="tel" maxlength="10" required></label>
    <label>School Name<input name="school" required></label>
    <label>In which of the following employment eligible countries are you seeking to work, if hired?<select name="country" required><option value="">Choose</option><option>United States</option><option>Canada</option></select></label>
    <label>Are you legally authorized to work in that country?<select name="auth" required><option value="">Choose</option><option>Yes</option><option>No</option></select></label>
    <label>Are you legally authorized to work in the country for which you are applying?*<select name="generic_auth" required><option value="">Choose</option><option>Yes</option><option>No</option></select></label>
    <label>What is your preferred programming language for your interviews (you can change this later)?<select name="language" required><option value="">Choose</option><option>Java</option><option>Python</option></select></label>
    <label>{label}*<input type="checkbox" name="coordination" required></label>'''
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</form>',additions+'</form>')
    with Browser(store,test_url=ats[0]) as b:
        b.context.route(ats[0]+'/**',lambda route:route.fulfill(body=html,content_type='text/html') if route.request.method=='GET' else route.continue_())
        b.page.goto(job['url'])
        reviewed=next(f for f in b._snapshot() if 'coordination hours' in f['label'])
        reviewed={**reviewed,'label':label}
        qid=store.ask(job['id'],job['host']+'|'+store.company(job['company']),label,reviewed['options'],field=reviewed,context=job)
        store.answer_question(qid,'Yes')
        assert b.apply(job)=='confirmed'
    assert len(ats[1])==1
    app=store.db.execute('SELECT * FROM applications WHERE job_id=?',(job['id'],)).fetchone()
    values={a['field']['label']:a['value'] for a in json.loads(app['package'])['answers']}
    assert values['Phone']=='2025550123' and values['School Name']=='Confirmed University'
    assert values['Are you legally authorized to work in that country?']=='Yes'
    assert values['What is your preferred programming language for your interviews (you can change this later)?']=='Python'
    assert store.db.execute('SELECT count(*) FROM model_requests').fetchone()[0]==0


def test_false_required_graduation_confirmation_stops_as_eligibility(store, ats):
    job=local_job(store,ats)
    additions='<label>I confirm that my graduation date will be either Fall 2026 or Spring 2027*<select name="graduation" required><option value="">Choose</option><option>Yes</option><option>No</option></select></label>'
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</form>',additions+'</form>')
    with Browser(store,test_url=ats[0]) as b:
        b.context.route(ats[0]+'/**',lambda route:route.fulfill(body=html,content_type='text/html'))
        with pytest.raises(Blocked,match='graduation_mismatch'):b.apply(job)
    assert not ats[1]
    assert store.db.execute('SELECT count(*) FROM questions').fetchone()[0]==0
    assert store.db.execute('SELECT count(*) FROM applications').fetchone()[0]==0


@pytest.mark.parametrize('ats',['processing-error'],indirect=True)
def test_post_submit_generic_error_is_uncertain_with_tail_evidence_and_no_replay(store,ats):
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as b:
        assert b.apply(job)=='unknown'
        with pytest.raises(Blocked):b.apply(job)
    app=store.db.execute('SELECT * FROM applications').fetchone()
    assert app['state']=='unknown' and 'There was an error processing your application' in app['confirmation']
    assert len(app['confirmation'])<4100 and len(ats[1])==1
    response=json.loads(store.db.execute("SELECT detail FROM events WHERE kind='submission_response' AND subject=?",(app['id'],)).fetchone()[0])
    assert response=={'stage':'after_submit','host':'127.0.0.1','path':'/submit','method':'POST','status':200}


def test_late_response_metadata_stays_bound_to_original_intent_and_excludes_query(store):
    class Request:
        method='POST';url='https://job-boards.greenhouse.io/submit?private=secret'
    class Response:
        request=Request();status=503
    b=Browser(store);b.aid='next-application';b.current_host='jobs.lever.co'
    b.submission_requests[b._request_key(Response.request)]='original-application'
    b._upload_response(Response())
    row=store.db.execute("SELECT subject,detail FROM events WHERE kind='submission_response'").fetchone()
    assert row['subject']=='original-application'
    assert json.loads(row['detail'])=={'stage':'after_submit','host':'job-boards.greenhouse.io','path':'/submit','method':'POST','status':503}
    assert not b.submission_requests


def test_unknown_field_blocks_before_click(store,ats):
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as b:
        original=b._snapshot
        def injected():
            fields=original();fields.append({'index':99,'indices':[99],'label':'Invent a SAT score','type':'text','required':True,'options':[],'maxlength':-1,'value':''});return fields
        b._snapshot=injected
        with pytest.raises(Blocked,match='SAT'):b.apply(job)
    assert not ats[1]
    assert store.db.execute('SELECT count(*) FROM questions').fetchone()[0]==1


def test_route_denies_private_or_unapproved_write(store,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda h:h!='127.0.0.1')
    b=Browser(store);b.current_host='jobs.lever.co'
    class Request:
        def __init__(self,url,method='GET',post_data=None):self.url=url;self.method=method;self.post_data=post_data
    class Route:
        def __init__(self,request):self.request=request;self.action=None
        def abort(self):self.action='abort'
        def continue_(self):self.action='continue'
    for url,method in [('https://127.0.0.1/secret','GET'),('https://attacker.invalid/pixel?personal=data','GET'),('https://jobs.lever.co/acme/submit','POST')]:
        r=Route(Request(url,method));b._route(r);assert r.action=='abort'
    b.attempted=True
    r=Route(Request('https://jobs.lever.co/acme/submit','POST'));b._route(r);assert r.action=='continue'


@pytest.mark.parametrize('origin,url,method,allowed',[
    ('jobs.lever.co','https://js.hcaptcha.com/1/secure-api.js','GET',True),
    ('jobs.eu.lever.co','https://newassets.hcaptcha.com/captcha/v1/client.html','GET',True),
    ('jobs.lever.co','https://api.hcaptcha.com/getcaptcha/fixture','POST',True),
    ('jobs.lever.co','https://hcaptcha.com/checksiteconfig','POST',True),
    ('jobs.lever.co','https://hcaptcha.com.attacker.invalid/pixel','GET',False),
    ('jobs.lever.co','https://attacker-hcaptcha.com/pixel','GET',False),
    ('jobs.ashbyhq.com','https://js.hcaptcha.com/1/secure-api.js','GET',False),
    ('jobs.lever.co','https://api.hcaptcha.com/anything','PUT',False),
    ('jobs.lever.co','https://private@js.hcaptcha.com/1/secure-api.js','GET',False),
])
def test_lever_verification_transport_is_vendor_bound_and_not_a_submission(store,monkeypatch,origin,url,method,allowed):
    from types import SimpleNamespace
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    b=Browser(store);b.current_host=origin
    route=SimpleNamespace(request=SimpleNamespace(url=url,method=method,post_data='{}'),action=None)
    route.abort=lambda:setattr(route,'action','abort')
    route.continue_=lambda:setattr(route,'action','continue')
    b._route(route)
    assert route.action==('continue' if allowed else 'abort')
    assert not b.submission_requests and not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


def test_unavailable_lever_verification_client_stops_before_submission_intent(store,ats,monkeypatch):
    monkeypatch.setattr('hireme.browser.LEVER_VERIFICATION_TIMEOUT',200)
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</form>','<input id="hcaptchaResponseInput" type="hidden" name="h-captcha-response"></form>')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(body=html,content_type='text/html'))
        with pytest.raises(Blocked,match='posting_fetch_failed'):b.apply(local_job(store,ats))
    assert not ats[1] and not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()
    assert store.db.execute('SELECT state FROM applications').fetchone()[0]=='prepared'


def test_login_captcha_and_personal_tab_isolation(store,ats):
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as b:
        b.page.goto(ats[0])
        b.page.set_content('<label>Password<input type=password></label>')
        with pytest.raises(Blocked,match='account'):b._guard(job)
        b.context.route('https://captcha.invalid/**',lambda route:route.abort())
        b.page.set_content('<iframe src="https://captcha.invalid/bframe"></iframe>',wait_until='domcontentloaded')
        with pytest.raises(Blocked,match='captcha'):b._guard(job)
        # Only a private persistent context is opened; no CDP attachment to everyday Chrome.
        assert len(b.context.pages)==1
    assert not ats[1]


@pytest.mark.parametrize('style',['display:none','visibility:hidden','width:0;height:0;border:0','opacity:0'])
def test_hidden_recaptcha_frame_does_not_prevent_submission(store,ats,style):
    html=(Path(__file__).parent/'fixtures/application.html').read_text()
    html=html.replace('</body>',f'<iframe src="about:blank#bframe" style="{style}"></iframe></body>')
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html) if route.request.method=='GET' else route.fallback())
        assert b.apply(job)=='confirmed'
        with pytest.raises(Blocked):b.apply(job)
    assert len(ats[1])==1


def test_receipt_rendering_cannot_leave_a_stale_captcha_visibility_read(store,ats,monkeypatch):
    from patchright.sync_api import Locator
    visible=Locator.is_visible
    # Force the CI interleaving: the form disappears after a visibility read,
    # before a later locator call could inspect the old frame's opacity.
    def replacing_form(locator,*args,**kwargs):
        result=visible(locator,*args,**kwargs)
        if result and locator.evaluate('(e)=>e.tagName==="IFRAME"'):
            locator.evaluate('''e=>{e.remove();document.querySelector('p').textContent='Your application has been received.';}''')
        return result
    monkeypatch.setattr(Locator,'is_visible',replacing_form)
    with Browser(store,test_url=ats[0]) as browser:
        browser.current_host='127.0.0.1';browser.page.goto(ats[0])
        browser.page.set_content('<p>Processing application</p><iframe src="about:blank#bframe" style="opacity:0"></iframe>')
        browser.page.set_default_timeout(250)
        assert browser._guard(local_job(store,ats)) in {'Processing application','Your application has been received.'}
        browser.page.set_default_timeout(15000)
        browser.page.set_content('<p>Your application has been received.</p>')
        assert browser._guard(local_job(store,ats))=='Your application has been received.'
    assert not ats[1] and not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


@pytest.mark.parametrize('revealed',[False,True])
def test_transparent_captcha_container_after_click_waits_for_real_outcome(store,ats,revealed):
    html=(Path(__file__).parent/'fixtures/application.html').read_text()
    # Verification clients can mount a transparent challenge container while
    # their passive check is pending. A later exposed challenge still holds.
    pending='''e.preventDefault();let pending=document.createElement('div');pending.style.opacity='0';
      pending.innerHTML='<iframe src="about:blank#hcaptcha"></iframe>';document.body.append(pending);
      await new Promise(resolve=>setTimeout(resolve,750));
      if(REVEALED){pending.style.opacity='1';return;}let f='''.replace('REVEALED',str(revealed).lower())
    html=html.replace('e.preventDefault();let f=',pending)
    job=local_job(store,ats)
    with Browser(store,test_url=ats[0]) as browser:
        browser.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html) if route.request.method=='GET' else route.fallback())
        if revealed:
            with pytest.raises(Blocked,match='submission_unknown'):browser.apply(job)
            assert browser.page.locator('iframe').evaluate('(frame)=>frame.parentElement.style.opacity')=='1'
        else:assert browser.apply(job)=='confirmed'
        with pytest.raises(Blocked,match='duplicate_or_uncertain'):browser.apply(job)
    row=store.db.execute('SELECT state,confirmation FROM applications WHERE job_id=?',(job['id'],)).fetchone()
    assert row['state']==('unknown' if revealed else 'confirmed')
    assert len(ats[1])==(0 if revealed else 1)
    assert store.db.execute("SELECT COUNT(*) FROM events WHERE kind='submit_intent'").fetchone()[0]==1


@pytest.mark.parametrize('src',['about:blank#bframe','about:blank#hcaptcha','about:blank#challenges.cloudflare.com'])
@pytest.mark.parametrize('opacity',['1','0.01'])
def test_visible_captcha_prevents_submit_intent(store,ats,src,opacity):
    html=(Path(__file__).parent/'fixtures/application.html').read_text()
    html=html.replace('</body>',f'<iframe src="{src}" style="opacity:{opacity}"></iframe></body>')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html))
        with pytest.raises(Blocked,match='captcha_blocked'):b.apply(local_job(store,ats))
    assert not ats[1]
    assert not store.db.execute('SELECT 1 FROM applications WHERE attempted IS NOT NULL').fetchone()
    assert not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


@pytest.mark.parametrize('group_label',[False,True])
@pytest.mark.parametrize('title',['Transcript','Transcripts','Undergraduate Transcript','Graduate Transcript (PDF)','Please upload your unofficial transcripts','Please upload a copy of your transcript'])
def test_required_transcript_blocks_until_imported_then_attaches(store,ats,tmp_path,group_label,title):
    import hashlib
    from pypdf import PdfWriter
    from hireme.onboarding import import_resume
    job=local_job(store,ats)
    upload=('<div class="file-upload" role="group" aria-labelledby="transcript-label" aria-required="true">'
            '<div id="transcript-label">'+title+'*</div><div><label for="question_123">Attach</label>'
            '<input id="question_123" type="file" name="question_123"></div></div>') if group_label else '<label>'+title+'<input type="file" name="question_123" required></label>'
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</form>',upload+'</form>')
    def serve_form(route):
        if route.request.method=='GET':route.fulfill(status=200,content_type='text/html',body=html)
        else:route.fallback()
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',serve_form)
        with pytest.raises(Blocked,match='(?i)transcript'):b.apply(job)
    assert not ats[1]
    transcript=tmp_path/'transcript.pdf';writer=PdfWriter();writer.add_blank_page(width=612,height=792)
    with transcript.open('wb') as f:writer.write(f)
    imported=import_resume(store,transcript,'transcript')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',serve_form)
        assert b.apply(job)=='confirmed'
    assert len(ats[1])==1
    package=json.loads(store.db.execute('SELECT package FROM applications').fetchone()[0])
    doc=next(d for d in package['documents'] if d['kind']=='transcript')
    assert doc['hash']==imported['hash']==hashlib.sha256(transcript.read_bytes()).hexdigest()


def test_cdn_assets_hydrate_form_before_answering_and_submit(store,ats,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    job=local_job(store,ats)
    original=(Path(__file__).parent/'fixtures/application.html').read_text()
    script='setTimeout(()=>{document.body.innerHTML='+json.dumps(original.split('<body>')[1].split('</body>')[0].split('<script>')[0])+';document.body.removeAttribute("aria-busy");document.querySelector("form").onsubmit=async e=>{e.preventDefault();await fetch("/submit",{method:"POST",body:new FormData(e.target)});document.body.textContent="Thank you for applying. Your application has been received."};},350);'
    shell='<html><head><link rel="stylesheet" href="https://job-boards.cdn.greenhouse.io/assets/test.css"><script src="https://cdn.ashbyprd.com/frontend_non_user/test.js"></script></head><body aria-busy="true">Loading application…</body></html>'
    with Browser(store,test_url=ats[0]) as b:
        def resources(route):
            if route.request.url==ats[0]+'/application':return route.fulfill(status=200,content_type='text/html',body=shell)
            if route.request.url.endswith('test.css'):body='h1 {color:rgb(12,34,56)}';ctype='text/css'
            elif route.request.url.endswith('test.js'):body=script;ctype='text/javascript'
            else:return route.fallback()
            class Gate:
                request=route.request
                def abort(self):route.abort()
                def continue_(self):route.fulfill(status=200,content_type=ctype,body=body)
            b._route(Gate())
        b.page.route('**/*',resources)
        original_fill=b._fill
        def check_style(answer):
            assert b.page.locator('h1').evaluate('(e)=>getComputedStyle(e).color')=='rgb(12, 34, 56)'
            original_fill(answer)
        b._fill=check_style
        assert b.apply(job)=='confirmed'
    assert len(ats[1])==1
    assert not store.db.execute('SELECT 1 FROM questions WHERE resolved=0').fetchone()


def test_required_cdn_and_upload_metadata_reads_allowed_but_writes_denied(store,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    b=Browser(store);b.current_host='job-boards.greenhouse.io'
    class Request:
        def __init__(self,url,method='GET'):self.url=url;self.method=method;self.post_data='{}'
    class Route:
        def __init__(self,url,method='GET'):self.request=Request(url,method);self.action=None
        def abort(self):self.action='abort'
        def continue_(self):self.action='continue'
    for url in ['https://job-boards.cdn.greenhouse.io/assets/entry.css','https://cdn.ashbyprd.com/frontend_non_user/.vite/manifest.json','https://cdn.lever.co/fonts/font.woff','https://s9-recruiting.cdn.greenhouse.io/logo.png','https://boards.greenhouse.io/uncacheable_attributes/presigned_fields']:
        r=Route(url);b._route(r);assert r.action=='continue'
    for url in ['https://job-boards.cdn.greenhouse.io.attacker.invalid/entry.css','https://attacker.invalid/pixel','https://cdn.ashbyprd.com/submit']:
        r=Route(url,'POST');b._route(r);assert r.action=='abort'


def test_realistic_profile_wording_and_writing_sample_reuse_submit_without_questions(store,ats,monkeypatch):
    store.put_facts({'school':'University of California, Berkeley','degree':'B.S.','graduation':'2028-05'})
    tid=store.put_template('project','I built a Python service and measured the effect of each change.')
    class Model:
        def __init__(self,*args):pass
        def match_field(self,field,*args):return {'fact_key':None,'template_id':tid}
    monkeypatch.setattr('hireme.provider.ManagedProvider',Model)
    job={**local_job(store,ats),'source':'gh:synthetic'}
    original=(Path(__file__).parent/'fixtures/application.html').read_text()
    additions='''<label>Which college or university do you currently attend?*<select name="school" required><option value="">Select…</option><option>Harvard University</option><option>Other</option></select></label>
    <label>Degree*<select name="degree" required><option value="">Select…</option><option>Bachelor’s degree</option></select></label>
    <label>When do you expect to graduate?*<select name="graduation" required><option value="">Select…</option><option>Spring 2028</option><option>Fall 2028</option></select></label>
    <label>How did you hear about this role?*<select name="source" required><option value="">Select…</option><option>Employee Referral</option><option>University Career Center / Job Board</option></select></label>
    <label>Please give a concrete example of a successful project<textarea name="sample" required></textarea></label>'''
    html=original.replace('</form>',additions+'</form>')
    with Browser(store,test_url=ats[0]) as b:
        def serve_form(route):
            if route.request.method=='GET':route.fulfill(status=200,content_type='text/html',body=html)
            else:route.fallback()
        b.page.route(ats[0]+'/**',serve_form)
        assert b.apply(job)=='confirmed'
    assert len(ats[1])==1
    body=ats[1][0].decode(errors='replace')
    for expected in ['Other','Bachelor’s degree','Spring 2028','University Career Center / Job Board','I built a Python service']:assert expected in body
    assert not store.db.execute('SELECT 1 FROM questions WHERE resolved=0').fetchone()


def test_upload_dom_changes_do_not_redirect_answers_to_stale_indices(store,ats):
    job=local_job(store,ats)
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</body>','''<script>document.querySelector('input[type=file]').addEventListener('change',()=>{
      const sentinel=document.createElement('input');sentinel.disabled=true;sentinel.value='Do not fill this';
      document.querySelector('form').prepend(sentinel);
      const hidden=document.createElement('input');hidden.required=true;hidden.value='internal-value';hidden.setAttribute('aria-hidden','true');hidden.tabIndex=-1;
      document.querySelector('form').prepend(hidden);
    });</script></body>''')
    with Browser(store,test_url=ats[0]) as b:
        def form(route):
            if route.request.method=='GET':route.fulfill(status=200,content_type='text/html',body=html)
            else:route.fallback()
        b.page.route(ats[0]+'/**',form)
        assert b.apply(job)=='confirmed'
    assert len(ats[1])==1 and b'Test Person' in ats[1][0]


def test_unbound_upload_bytes_cannot_authorize_a_greenhouse_upload_or_ack(store,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    b=Browser(store);b.current_host='job-boards.greenhouse.io';b.upload_payloads={'approved-hash':b'%PDF-approved-content'}
    class Request:
        url='https://grnhse-prod-jben-us-west-2.s3.us-west-2.amazonaws.com/'
        method='POST'
        headers={'content-type':'multipart/form-data; boundary=unbound'}
        post_data_buffer=b'multipart-prefix%PDF-approved-contentmultipart-suffix'
    class Route:
        request=Request();action=None
        def abort(self):self.action='abort'
        def continue_(self):self.action='continue'
    r=Route();b._route(r);assert r.action=='abort'
    class Response:
        request=r.request;status=204
    b._upload_response(Response());assert 'approved-hash' not in b.uploaded_files
    r.request.post_data_buffer=b'arbitrary-unapproved-file';b._route(r);assert r.action=='abort'
    r.request.url='https://attacker-bucket.s3.us-west-2.amazonaws.com/';r.request.post_data_buffer=b'%PDF-approved-content';b._route(r);assert r.action=='abort'


def test_custom_combobox_verifies_selected_option_not_empty_search_input(store,ats):
    store.put_facts({'country':'United States'})
    original=(Path(__file__).parent/'fixtures/application.html').read_text()
    html=original.replace('</form>','''<label for="country-picker">Country</label><div class="select__control">
    <span class="select__single-value">+1</span><input class="select__input" id="country-picker" role="combobox">
    <input type="hidden" name="country" value="Canada +1"></div>
    <div id="menu" role="listbox" hidden><div role="option" aria-selected="false">United States +1</div><div role="option" aria-selected="true">Canada +1</div></div></form>''').replace('</body>','''<script>
    const picker=document.querySelector('#country-picker'),menu=document.querySelector('#menu');
    picker.onclick=()=>{menu.hidden=false};picker.onkeydown=e=>{if(e.key==='Escape')menu.hidden=true};
    menu.querySelectorAll('[role=option]').forEach(option=>option.onclick=()=>{
      menu.querySelectorAll('[role=option]').forEach(x=>x.setAttribute('aria-selected',x===option?'true':'false'));
      document.querySelector('[name=country]').value=option.textContent;picker.value='';picker.style.opacity='0';menu.hidden=true;
    });</script></body>''')
    with Browser(store,test_url=ats[0]) as b:
        def form(route):
            if route.request.method=='GET':route.fulfill(status=200,content_type='text/html',body=html)
            else:route.fallback()
        b.page.route(ats[0]+'/**',form)
        assert b.apply(local_job(store,ats))=='confirmed'
    assert b'United States +1' in ats[1][0]


def test_transparent_selected_combobox_requires_visible_container(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('''<div class="select__control"><span class="select__single-value">United States</span>
            <input class="select__input" id="country" role="combobox" aria-label="Country" style="opacity:0"></div>''')
        assert [f['label'] for f in b._raw_snapshot()] == ['Country']
        b.page.locator('.select__control').evaluate("e => e.style.opacity = '0'")
        assert b._raw_snapshot() == []
        b.page.locator('.select__control').evaluate("e => e.style.opacity = '1'")
        b.page.locator('.select__single-value').evaluate("e => e.remove()")
        assert b._raw_snapshot() == []


def test_acknowledged_upload_can_remove_original_file_input(store,ats):
    job=local_job(store,ats)
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</body>','''<script>
    document.querySelector('input[type=file]').addEventListener('change',e=>{
      const name=e.target.files[0].name;const label=document.createElement('span');label.textContent=name;
      e.target.replaceWith(label);
    });</script></body>''')
    with Browser(store,test_url=ats[0]) as b:
        def form(route):
            if route.request.method=='GET':route.fulfill(status=200,content_type='text/html',body=html)
            else:route.fallback()
        b.page.route(ats[0]+'/**',form)
        original=b._verify
        def ack(answers,documents,fields):
            # Equivalent to the independently tested successful upload response callback.
            b.uploaded_files.update(d['hash'] for d in documents)
            b.ashby_attached_files.update(d['hash'] for d in documents)
            return original(answers,documents,fields)
        b._verify=ack
        assert b.apply(job)=='confirmed'
    assert len(ats[1])==1


@pytest.mark.parametrize('acknowledged',[True,False])
def test_conditional_question_after_removed_upload_preserves_verified_document(store,ats,acknowledged):
    store.put_facts({'city':'Berkeley'})
    job=local_job(store,ats)
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</body>','''<script>
        document.getElementById('resume').addEventListener('change',e=>{
          const filename=document.createElement('span');filename.textContent=e.target.files[0].name;
          e.target.replaceWith(filename);
          const label=document.createElement('label');label.htmlFor='city';label.textContent='City';
          const city=document.createElement('input');city.id='city';city.name='city';city.required=true;
          document.getElementById('application').append(label,city);
        });</script></body>''')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(body=html,content_type='text/html') if route.request.method=='GET' else route.fallback())
        original=b._verify
        def verify(answers,documents,fields):
            if acknowledged:b.uploaded_files.update(d['hash'] for d in documents)
            return original(answers,documents,fields)
        b._verify=verify
        if acknowledged:
            assert b.apply(job,live=True)=='confirmed'
            package=json.loads(store.db.execute('SELECT package FROM applications').fetchone()[0])
            assert len(package['documents'])==1 and package['documents'][0]['kind']=='resume'
            assert next(a['value'] for a in package['answers'] if a['field']['label']=='City')=='Berkeley'
            assert store.db.execute("SELECT count(*) FROM events WHERE kind='conditional_fields_revealed'").fetchone()[0]==1
        else:
            with pytest.raises(Blocked,match='form_changed'):b.apply(job,live=True)
            assert not store.db.execute('SELECT 1 FROM applications').fetchone()
    assert len(ats[1])==(1 if acknowledged else 0)


def test_phone_country_flag_verification_ignores_other_dropdown_options(store,ats):
    store.put_facts({'country':'United States'})
    original=(Path(__file__).parent/'fixtures/application.html').read_text()
    html=original.replace('</form>','''<label for="country-picker">Country</label><div class="select__control">
    <span class="select__single-value"><i class="iti__flag iti__ca"></i>+1</span>
    <input id="country-picker" role="combobox" aria-controls="country-menu"><input type="hidden" name="country" value="Canada +1"></div>
    <div id="country-menu" role="listbox" hidden><div role="option"><i class="iti__flag iti__us"></i>United States +1</div><div role="option"><i class="iti__flag iti__ca"></i>Canada +1</div></div>
    <div role="option" hidden><i class="iti__flag iti__us"></i>United States+1</div></form>''').replace('</body>','''<script>
    const picker=document.querySelector('#country-picker'),menu=document.querySelector('#country-menu');
    picker.onclick=()=>{menu.hidden=false};picker.onkeydown=e=>{if(e.key==='Escape')menu.hidden=true};
    menu.querySelectorAll('[role=option]').forEach(option=>option.onclick=()=>{
      const code=option.querySelector('i').className;document.querySelector('.select__single-value i').className=code;
      document.querySelector('[name=country]').value=option.textContent;picker.value='';menu.hidden=true;
    });</script></body>''')
    with Browser(store,test_url=ats[0]) as b:
        def form(route):
            if route.request.method=='GET':route.fulfill(status=200,content_type='text/html',body=html)
            else:route.fallback()
        b.page.route(ats[0]+'/**',form)
        assert b.apply(local_job(store,ats))=='confirmed'
    assert b'United States +1' in ats[1][0]


def test_header_apply_button_does_not_compete_with_form_submit(store,ats):
    job=local_job(store,ats)
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('<body>','<body><button type="button">Apply</button>')
    with Browser(store,test_url=ats[0]) as b:
        def form(route):
            if route.request.method=='GET':route.fulfill(status=200,content_type='text/html',body=html)
            else:route.fallback()
        b.page.route(ats[0]+'/**',form)
        assert b.apply(job)=='confirmed'
    assert len(ats[1])==1


def test_dynamic_dropdown_options_do_not_change_form_contract():
    original={'label':'School','type':'combobox','required':False,'options':['A College'],'multiple':False,'maxlength':-1}
    searched={**original,'options':['University of California, Berkeley']}
    assert Browser._shape([original])==Browser._shape([searched])
    assert Browser._shape([original])!=Browser._shape([{**searched,'required':True}])
    assert Browser._shape([{**original,'type':'select'}])!=Browser._shape([{**searched,'type':'select'}])


def test_custom_multiselect_reads_selected_chip(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.page.goto(ats[0])
        b.page.set_content('<label for="season">Internship season</label><div><div class="select__multi-value__label">Summer 2027</div><input id="season" role="combobox"></div>')
        assert b._snapshot()[0]['value']=='Summer 2027'


def test_geocoding_endpoint_is_read_only(store,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    b=Browser(store);b.current_host='job-boards.greenhouse.io'
    class Request:
        url='https://api-geocode-earth-proxy.greenhouse.io/v1/autocomplete?text=Berkeley'
        method='GET'
    class Route:
        request=Request();action=None
        def abort(self):self.action='abort'
        def continue_(self):self.action='continue'
    route=Route();b._route(route);assert route.action=='continue'
    route.request.method='POST';b._route(route);assert route.action=='abort'


def test_upload_label_normalization_preserves_required_marker(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.page.goto(ats[0])
        b.page.set_content('<label for="cover_letter">Cover Letter*</label><input id="cover_letter" type="file">')
        field=b._snapshot()[0]
        assert field['label']=='Cover letter' and field['required'] is True


def test_upload_wrapper_required_marker_is_not_hidden_attach_label(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.page.goto(ats[0])
        b.page.set_content('<div class="file-upload"><div>Cover Letter*</div><div><label for="cover_letter">Attach</label><input id="cover_letter" type="file"></div></div>')
        assert b._snapshot()[0]['required'] is True


def test_custom_upload_uses_its_own_group_heading_and_required_state(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('''<div class="file-upload" role="group" aria-labelledby="resume-label" aria-required="true">
          <div id="resume-label">Resume/CV</div><label for="resume">Attach</label><input id="resume" type="file"></div>
          <div class="file-upload" role="group" aria-labelledby="transcript-label" aria-required="true">
          <div id="transcript-label">Please upload a copy of your transcript</div><label for="question_42">Attach</label>
          <input id="question_42" type="file"></div>''')
        fields=b._snapshot()
    assert [(f['label'],f['required']) for f in fields]==[('Resume/CV',True),('Please upload a copy of your transcript',True)]
    assert fields[1]['ref']['id']=='question_42'


@pytest.mark.parametrize('request_title',['Resume and transcript','Resume and cover letter'])
def test_combined_document_request_does_not_upload_one_document_instead(store,ats,tmp_path,request_title):
    import hashlib
    from pypdf import PdfWriter
    from hireme.onboarding import import_resume
    path=tmp_path/'transcript.pdf';pdf=PdfWriter();pdf.add_blank_page(width=612,height=792)
    with path.open('wb') as output:pdf.write(output)
    import_resume(store,path,'transcript')
    letter=PdfWriter();letter.add_blank_page(width=612,height=792);letter.add_metadata({'/Title':'Synthetic cover letter'})
    letter_path=tmp_path/'letter.pdf'
    with letter_path.open('wb') as output:letter.write(output)
    data=letter_path.read_bytes();checksum=hashlib.sha256(data).hexdigest();filename=checksum+'.pdf'
    (store.root/'documents'/filename).write_bytes(data)
    store.db.execute('INSERT INTO documents(kind,hash,filename) VALUES(?,?,?)',('cover_letter',checksum,filename))
    assert {r[0] for r in store.db.execute('SELECT kind FROM documents')}>={'resume','transcript','cover_letter'}
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</form>',
        '<label>'+request_title+'<input type="file" name="question_42" required></label></form>')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html) if route.request.method=='GET' else route.fallback())
        with pytest.raises(Blocked,match='missing_answers'):b.apply(local_job(store,ats))
    assert not ats[1]
    assert not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


@pytest.mark.parametrize('mode',['missing','external','empty','multiple_inputs','enclosing'])
def test_upload_heading_must_belong_to_one_unambiguous_file_group(store,ats,mode):
    title='<div id="request">Transcript</div>'
    outside=title if mode=='external' else ''
    inside=title if mode not in {'missing','external','empty'} else '<div id="request"></div>' if mode=='empty' else ''
    extra='<label for="question_43">Attach</label><input id="question_43" type="file">' if mode=='multiple_inputs' else ''
    with Browser(store,test_url=ats[0]) as b:
        if mode=='enclosing':inside='';outside=''
        b.page.set_content(outside+'<div '+('id="request" ' if mode=='enclosing' else '')+'class="file-upload" role="group" aria-labelledby="request" aria-required="true">'+inside+
                           '<label for="question_42">Attach</label><input id="question_42" type="file">'+extra+'</div>')
        fields=b._snapshot()
    assert len(fields)==(2 if mode=='multiple_inputs' else 1)
    assert all(f['label']=='Attach' and f['required'] for f in fields)


@pytest.mark.parametrize('group_label',[False,True])
@pytest.mark.parametrize('title,kind',[('Transcripts','transcript'),('Resumes','resume'),('CVs','resume'),('Cover letters','cover_letter'),
    ('Please upload a copy of your unofficial transcript. *','transcript'),('Please upload your resume.','resume')])
def test_plural_document_requests_keep_their_kind(store,ats,group_label,title,kind):
    from hireme.browser import _document_kind
    with Browser(store,test_url=ats[0]) as b:
        html='<label for="question_42">'+('Attach' if group_label else title)+'</label><input id="question_42" type="file" required>'
        if group_label:html='<div class="file-upload" role="group" aria-labelledby="heading"><div id="heading">'+title+'</div>'+html+'</div>'
        b.page.set_content(html);fields=b._snapshot()
    assert len(fields)==1 and _document_kind(fields[0])==kind


def lever_university_html(change='none'):
    card='11111111-1111-4111-8111-111111111111'
    ident='university-picker-'+card+'-0'
    if change=='identity':ident='unverified-select'
    label='select2-'+ident+'-container'
    proxy_label='wrong-label' if change=='relationship' else label
    hidden=' aria-hidden="true"' if change=='hidden_parent' else ''
    return '''<style>.select2-hidden-accessible{position:absolute;width:1px;height:1px;clip:rect(0,0,0,0)}</style>
      <form><div class="application-form" data-qa="additional-cards"><h4 data-qa="card-name">Education</h4>
      <div class="application-question"'''+hidden+'''>
      <div class="application-label">Current school or university:✱</div><div class="application-university">
      <select data-qa="university-dropdown" class="select2-hidden-accessible" aria-hidden="true" required
      id="'''+ident+'''" name="cards['''+card+'''][field0]"><option value="">Select a university or college</option>
      <option value="fixture-school">Fixture University</option></select>
      <span class="select2-container"><span role="combobox" aria-labelledby="'''+proxy_label+'''">
      <span id="'''+label+'''">Select a university or college</span></span></span>
      </div></div></div></form>'''


def test_lever_university_uses_the_visible_widgets_named_native_select(store,ats):
    from hireme.answers import resolve
    store.put_facts({'school':'Fixture University'})
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content(lever_university_html());fields=b._snapshot()
        assert len(fields)==1
        f=fields[0]
        assert f['type']=='select' and f['required'] and f['section']=='Lever: Education'
        assert f['label']=='Current school or university:✱'
        assert f['options']==['Fixture University'] and f['option_values']==['fixture-school']
        answer=resolve(store,'jobs.lever.co',f)
        b._fill(answer)
        assert b._control(f).input_value()=='fixture-school'
        assert b.page.locator('form').evaluate('(e)=>new FormData(e).get("'+f['ref']['name']+'")')=='fixture-school'
        assert len(b._snapshot())==1


@pytest.mark.parametrize('change',['identity','relationship','hidden_parent'])
def test_unverified_select2_relationship_cannot_promote_a_hidden_university_control(store,ats,change):
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content(lever_university_html(change));fields=b._snapshot()
    assert not any(f.get('ref',{}).get('name','').startswith('cards[') for f in fields)


@pytest.mark.parametrize('hidden',['style="display:none"','style="visibility:hidden"','style="opacity:0"','hidden','aria-hidden="true"','inert'])
def test_hidden_upload_group_does_not_authorize_document_selection(store,ats,hidden):
    from hireme.browser import _document_kind
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('<section '+hidden+'><div class="file-upload" role="group" aria-labelledby="heading" aria-required="true">'
                           '<div id="heading">Transcript</div><label for="question_42">Attach</label><input id="question_42" type="file"></div></section>')
        fields=b._snapshot()
    # Hidden conditional upload groups are not current questions. In
    # particular, they cannot supply a transcript upload target or an
    # unanswered required document that blocks the visible application.
    assert fields==[]


@pytest.mark.parametrize('title,required',[
    ('Transcript',False),
    ('Writing sample (we will request your transcript later)',True),
    ('Proof of work authorization. Do not upload your resume.',True),
    ('Transcript not required',True),
])
def test_custom_upload_does_not_choose_optional_or_incidentally_mentioned_documents(store,ats,title,required):
    from hireme.browser import _document_kind
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('<div class="file-upload" role="group" aria-labelledby="heading" aria-required="'+str(required).lower()+'">'
                           '<div id="heading">'+title+'</div><label for="question_42">Attach</label><input id="question_42" type="file"></div>')
        fields=b._snapshot()
    assert len(fields)==1 and fields[0]['label']==title and fields[0]['upload_heading']
    assert _document_kind(fields[0]) is None


def test_optional_custom_transcript_does_not_disclose_an_available_document(store,ats,tmp_path):
    from pypdf import PdfWriter
    from hireme.onboarding import import_resume
    path=tmp_path/'transcript.pdf';pdf=PdfWriter();pdf.add_blank_page(width=612,height=792);pdf.add_metadata({'/Title':'Synthetic academic record'})
    with path.open('wb') as output:pdf.write(output)
    imported=import_resume(store,path,'transcript')
    assert b'Synthetic academic record' in path.read_bytes()
    assert imported['hash']!=store.db.execute("SELECT hash FROM documents WHERE kind='resume'").fetchone()[0]
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</form>',
        '<div class="file-upload" role="group" aria-labelledby="transcript-label"><div id="transcript-label">Transcript</div>'
        '<label for="question_42">Attach</label><input id="question_42" name="question_42" type="file"></div></form>')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html) if route.request.method=='GET' else route.fallback())
        assert b.apply(local_job(store,ats))=='confirmed'
    package=json.loads(store.db.execute('SELECT package FROM applications').fetchone()[0])
    assert not any(d['kind']=='transcript' for d in package['documents'])
    assert imported['hash'].encode() not in ats[1][0]
    assert b'Synthetic academic record' not in ats[1][0]


@pytest.mark.parametrize('ats',[True],indirect=True)
def test_required_cover_letter_is_generated_uploaded_and_confirmed(store,ats,monkeypatch):
    store.update_settings({'tailored_writing':True,'cover_letters':True})
    store.put_template('experience','I built Python services and tested their production behavior.')
    class Model:
        def __init__(self,*args,**kwargs):pass
        def draft_answer(self,label,choices,context,maxlength):
            return {'answer':'I built Python services and tested their behavior.\n\nI enjoy working on reliable tools.\n\nI would like to apply that experience in this role.','sentence_ids':[choices[0]['id']]}
    monkeypatch.setattr('hireme.provider.ManagedProvider',Model)
    with Browser(store,test_url=ats[0]) as b:assert b.apply(local_job(store,ats))=='confirmed'
    assert len(ats[1])==1
    app=store.db.execute('SELECT * FROM applications').fetchone()
    docs=json.loads(app['package'])['documents']
    letter=next(d for d in docs if d['kind']=='cover_letter')
    assert letter['generated'] and letter['hash'].encode() in ats[1][0]


@pytest.mark.parametrize('ats',['otp','otp-segmented','otp-custom-receipt'],indirect=True)
@pytest.mark.parametrize('screenshot_failure',[False,True])
def test_gmail_code_continues_the_same_application_without_model_access(store,ats,monkeypatch,screenshot_failure):
    store.update_settings({'gmail_verification':True})
    class Mailbox:
        def __init__(self,s):self.store=s
        def find_code(self,company,since,aid,length):
            assert company=='Synthetic ATS' and length==8
            return 'ABC12345'
    monkeypatch.setattr('hireme.gmail.GmailClient',Mailbox)
    with Browser(store,test_url=ats[0]) as b:
        original=b.page.screenshot
        def screenshot(**kwargs):
            if screenshot_failure and not str(kwargs['path']).endswith('-before.jpg'):raise TimeoutError('slow screenshot')
            return original(**kwargs)
        monkeypatch.setattr(b.page,'screenshot',screenshot)
        assert b.apply(local_job(store,ats))=='confirmed'
    assert len(ats[1])==1
    app=store.db.execute('SELECT * FROM applications').fetchone()
    assert app['state']=='confirmed'
    assert store.db.execute('SELECT attempts,state FROM verification_challenges').fetchone()[0]==1
    assert 'ABC12345' not in app['package'] and 'ABC12345' not in app['confirmation']
    assert 'ABC12345' not in str([tuple(r) for r in store.db.execute('SELECT * FROM events')])


@pytest.mark.parametrize('ats',['otp'],indirect=True)
def test_without_gmail_connection_verification_is_held_and_not_retried(store,ats):
    store.update_settings({'gmail_verification':True})
    with Browser(store,test_url=ats[0]) as b:
        assert b.apply(local_job(store,ats))=='awaiting_verification'
        with pytest.raises(Blocked):b.apply(local_job(store,ats))
    assert not ats[1]
    assert store.db.execute('SELECT state FROM applications').fetchone()[0]=='awaiting_verification'


@pytest.mark.parametrize('reason',['model_budget_exhausted','provider_rate_limited','cycle_timeout'])
def test_model_budget_and_rate_limit_stop_before_employer_write(store,ats,monkeypatch,reason):
    store.put_facts({'school':'Confirmed University'})
    class Model:
        calls=0
        def __init__(self,*args):pass
        def match_field(self,*args,**kwargs):Model.calls+=1;raise Blocked(reason)
    monkeypatch.setattr('hireme.provider.ManagedProvider',Model)
    with Browser(store,test_url=ats[0]) as browser:
        original=browser._snapshot
        def injected():
            fields=original();fields.append({'index':99,'indices':[99],'label':'Where are you studying right now?','type':'text','required':True,'options':[],'maxlength':-1,'value':''})
            if reason=='model_budget_exhausted':fields.append({**fields[-1],'label':'Another unanswered fact','index':100,'indices':[100]})
            return fields
        browser._snapshot=injected
        with pytest.raises(Blocked,match=reason):browser.apply(local_job(store,ats))
    assert not ats[1]
    if reason=='model_budget_exhausted':
        assert store.db.execute('SELECT count(*) FROM questions WHERE resolved=0').fetchone()[0]==2
        assert Model.calls==1
    else:assert not store.db.execute('SELECT 1 FROM questions').fetchone()


def test_ashby_autosave_is_suppressed_without_blocking_local_form(store,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    b=Browser(store);b.current_host='jobs.ashbyhq.com'
    class Request:
        url='https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiSetFormValue'
        method='POST'
        post_data=json.dumps({'operationName':'ApiSetFormValue','query':'mutation ApiSetFormValue { setFormValue { id } }'})
    class Route:
        request=Request()
        action=None
        def abort(self):self.action='abort'
        def continue_(self):self.action='continue'
    r=Route();b._route(r)
    assert r.action=='abort' and not b.denied_write
    r.request.post_data=json.dumps({'operationName':'SubmitApplication','query':'mutation SubmitApplication { submitApplication { id } }'})
    b._route(r)
    assert r.action=='abort' and b.denied_write
    assert b.denied_request=={'host':'jobs.ashbyhq.com','path':'/api/non-user-graphql','method':'POST','operation':'SubmitApplication'}


def test_ashby_hydration_autosave_does_not_prevent_preparing_form(store,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    url='https://jobs.ashbyhq.com/acme/11111111-1111-4111-8111-111111111111/application'
    job={'id':__import__('hireme.util',fromlist=['digest']).digest(url),'url':url,
         'host':'jobs.ashbyhq.com','company':'Acme','title':'Software Engineer Intern Summer 2027',
         'location':'San Francisco, United States','description':'Build Python software.','source':'ash:synthetic'}
    store.upsert_job(job)
    html=(Path(__file__).parent/'fixtures/application.html').read_text()
    html=html.replace('</body>', '''<script>
      fetch('/api/non-user-graphql', {method:'POST',body:JSON.stringify({operationName:'ApiJobPosting',
        query:'query ApiJobPosting { jobPosting { id } }',variables:{organizationHostedJobsPageName:'acme',
        jobPostingId:'11111111-1111-4111-8111-111111111111'}})});
      fetch('/api/non-user-graphql?op=ApiSetFormValue', {method:'POST',
        body:JSON.stringify({operationName:'ApiSetFormValue',
          query:'mutation ApiSetFormValue { setFormValue { id } }',variables:{value:null}})
      }).catch(()=>{});
      </script></body>''')
    with Browser(store) as b:
        def serve(route):
            if route.request.method=='GET':route.fulfill(status=200,content_type='text/html',body=html)
            elif json.loads(route.request.post_data or '{}').get('operationName')=='ApiJobPosting':
                route.fulfill(status=200,content_type='application/json',body=json.dumps({'data':{'jobPosting':{
                    'id':'11111111-1111-4111-8111-111111111111','applicationForm':{
                        'id':'22222222-2222-4222-8222-222222222222',
                        'sourceFormDefinitionId':'33333333-3333-4333-8333-333333333333','sections':[]}}}}))
            else:b._route(route)
        b.page.route('**/*',serve)
        original_verify=b._verify
        def verify_with_synthetic_upload(answers,documents,fields):
            # This fixture uses native local file selection; S3 routing is tested separately.
            b.uploaded_files.update(d['hash'] for d in documents)
            b.ashby_attached_files.update(d['hash'] for d in documents)
            return original_verify(answers,documents,fields)
        b._verify=verify_with_synthetic_upload
        assert b.apply(job,live=False)=='prepared'
        assert not b.denied_write
    assert store.db.execute("SELECT count(*) FROM events WHERE kind='preparation_write_suppressed'").fetchone()[0]>=1


def test_greenhouse_checkbox_choices_keep_question_and_choose_only_one(store,ats):
    job=local_job(store,ats)
    original=(Path(__file__).parent/'fixtures/application.html').read_text()
    html=original.replace('</form>', '''<div>
    <label><input type="checkbox" name="authorization[]" required id="auth-yes" description="Are you currently authorized to work in the United States?" value="1">Yes</label>
    <label><input type="checkbox" name="authorization[]" required id="auth-no" description="Are you currently authorized to work in the United States?" value="2">No</label>
    </div></form>''')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html) if route.request.method=='GET' else route.fallback())
        assert b.apply(job,live=False)=='prepared'
        assert b.page.locator('#auth-yes').is_checked()
        assert not b.page.locator('#auth-no').is_checked()
        groups=[f for f in b._snapshot() if f['type']=='checkbox-group']
        assert len(groups)==1 and groups[0]['value']=='Yes'


def test_ashby_checkbox_fieldset_retains_question_and_independent_option_names(store,ats):
    store.put_facts({'onsite':'Yes'})
    store.update_settings({'contextual_preferences':True})
    job={**local_job(store,ats),'source':'ash:synthetic'}
    original=(Path(__file__).parent/'fixtures/application.html').read_text()
    fields=''
    for title,options in [('Which office are you applying to? (Select both if appropriate)',['San Francisco HQ - 181 Fremont Street','New York City - 1 World Trade']),('How did you hear about Koah?',['LinkedIn','Indeed','Search engine','Other'])]:
        fields+='<fieldset class="ashby-application-form-input-checkbox-group"><label class="ashby-application-form-question-title _required_test">'+title+'</label>'
        for i,option in enumerate(options):
            ident=str(len(fields))+str(i)
            fields+=f'<label for="{ident}">{option}</label><input type="checkbox" id="{ident}" name="{option}">'
        fields+='</fieldset>'
    html=original.replace('</form>',fields+'</form>')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda r:r.fulfill(status=200,content_type='text/html',body=html) if r.request.method=='GET' else r.fallback())
        assert b.apply(job,live=False)=='prepared'
        groups=[f for f in b._snapshot() if f['type']=='checkbox-group']
        assert [f['value'] for f in groups]==['San Francisco HQ - 181 Fremont Street','Other']
        assert all(f['required'] for f in groups)


def test_batched_ashby_autosave_is_aborted_but_submission_batch_stays_blocked(store,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    b=Browser(store);b.current_host='jobs.ashbyhq.com'
    class Request:
        url='https://jobs.ashbyhq.com/api/non-user-graphql';method='POST'
        post_data=json.dumps([{'operationName':'ApiSetFormValue','query':'mutation ApiSetFormValue { setFormValue { id } }'}, {'operationName':'Read','query':'query Read { id }'}])
    class Route:
        request=Request();action=None
        def abort(self):self.action='abort'
        def continue_(self):self.action='continue'
    route=Route();b._route(route)
    assert route.action=='abort' and not b.denied_write
    route.request.post_data=json.dumps([{'operationName':'Submit','query':'mutation Submit { submit { id } }'}])
    b._route(route)
    assert b.denied_write and b.denied_request['operations']==['Submit']


def test_ashby_upload_handle_requires_a_bound_native_document_field(store,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    b=Browser(store);b.current_host='jobs.ashbyhq.com';b.upload_payloads={'approved':b'pdf-bytes'}
    class Request:
        url='https://jobs.ashbyhq.com/api/non-user-graphql';method='POST'
        post_data=json.dumps({'operationName':'ApiCreateFileUploadHandle','query':'mutation ApiCreateFileUploadHandle { createFileUploadHandle { handle } }','variables':{'filename':'approved.pdf','contentType':'application/pdf','contentLength':9}})
    class Route:
        request=Request();action=None
        def abort(self):self.action='abort'
        def continue_(self):self.action='continue'
    route=Route();b._route(route);assert route.action=='abort' and b.denied_write
    data=json.loads(route.request.post_data);data['variables']['filename']='unknown.pdf';route.request.post_data=json.dumps(data)
    b._route(route);assert route.action=='abort' and b.denied_write


def test_unbound_ashby_s3_upload_cannot_use_approved_bytes_or_filename_as_authority(store,monkeypatch):
    from hireme.browser import ASHBY_UPLOAD_HOST
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    b=Browser(store);b.current_host='jobs.ashbyhq.com';b.upload_payloads={'approved':b'approved-pdf-content'}
    class Request:
        url='https://'+ASHBY_UPLOAD_HOST+'/';method='POST';post_data_buffer=b'form approved-pdf-content ending'
    class Route:
        request=Request();action=None
        def abort(self):self.action='abort'
        def continue_(self):self.action='continue'
    route=Route();b._route(route);assert route.action=='abort'
    # Chromium omits multipart file bytes from the intercepted request body.
    route.request.post_data_buffer=b'filename=approved.pdf; signed form fields'
    b._route(route);assert route.action=='abort'
    route.request.post_data_buffer=b'unapproved';b._route(route);assert route.action=='abort'
    route.request.url='https://'+ASHBY_UPLOAD_HOST+'.attacker.invalid/'
    route.request.post_data_buffer=b'approved-pdf-content';b._route(route);assert route.action=='abort'


def test_ashby_attachment_requires_bound_form_target_and_full_native_ack(store,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    b=Browser(store);b.current_host='jobs.ashbyhq.com'
    b.ashby_file_handles={'known':'approved'}
    class Request:
        url='https://jobs.ashbyhq.com/api/non-user-graphql';method='POST'
        post_data=json.dumps({'operationName':'ApiSetFormValueToFile','query':'mutation ApiSetFormValueToFile { setFormValueToFile { id } }','variables':{'fileHandle':'known'}})
    class Route:
        request=Request();action=None
        def abort(self):self.action='abort'
        def continue_(self):self.action='continue'
    r=Route();b._route(r);assert r.action=='abort'
    b.uploaded_files.add('approved');b.denied_write=False;b._route(r);assert r.action=='abort'
    class Response:
        request=Request();status=200
        def json(self):return {'data':{'setFormValueToFile':{'id':'form'}}}
    b._upload_response(Response());assert 'approved' not in b.ashby_attached_files


def test_ashby_yesno_buttons_preserve_required_question_and_confirmed_answer(store,ats):
    original=(Path(__file__).parent/'fixtures/application.html').read_text()
    html=original.replace('</form>', '''<div class="ashby-application-form-field-entry">
    <label class="ashby-application-form-question-title _required_test">Are you legally authorized to work in the United States?</label>
    <div class="ashby-application-form-input-yesno">
    <input type="checkbox" style="display:none" tabindex="-1">
    <button type="button" class="ashby-application-form-input-yesno-option" aria-pressed="false">Yes</button>
    <button type="button" class="ashby-application-form-input-yesno-option" aria-pressed="false">No</button>
    </div></div><script>document.querySelectorAll('.ashby-application-form-input-yesno-option').forEach(e=>e.onclick=()=>{e.parentElement.querySelectorAll('button').forEach(x=>x.setAttribute('aria-pressed',String(x===e)))})</script></form>''')
    with Browser(store,test_url=ats[0]) as b:
        b.page.route(ats[0]+'/**',lambda r:r.fulfill(status=200,content_type='text/html',body=html) if r.request.method=='GET' else r.fallback())
        assert b.apply(local_job(store,ats),live=False)=='prepared'
        f=next(f for f in b._snapshot() if f['type']=='yesno')
        assert f['required'] and f['value']=='Yes' and f['options']==['Yes','No']


def test_submission_waits_for_delayed_ats_confirmation(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.page.goto(ats[0]);b.current_host='127.0.0.1';b.attempted=True
        b.page.evaluate("setTimeout(()=>{document.body.innerHTML='Thank you for applying. Your application has been received.'},2500)")
        text=b._wait_submission_outcome(local_job(store,ats))
        assert 'received' in text


@pytest.mark.parametrize('ats',['spam'],indirect=True)
def test_explicit_ats_spam_rejection_is_not_uncertain_or_retried(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        job=local_job(store,ats)
        assert b.apply(job)=='not_submitted'
        with pytest.raises(Blocked):b.apply(job)
    app=store.db.execute('SELECT state,confirmation FROM applications').fetchone()
    assert app['state']=='not_submitted' and 'possible spam' in app['confirmation']


def test_greenhouse_filename_alone_does_not_prove_upload(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.current_host='job-boards.greenhouse.io'
        b.page.set_content('<label for="resume">Resume/CV*</label><input id="resume" type="file"><p>approved.pdf</p>')
        fields=b._snapshot();documents=[{'field':fields[0],'hash':'approved','filename':'approved.pdf'}]
        with pytest.raises(Blocked,match='Greenhouse has not acknowledged'):b._verify([],documents,fields)
        b.uploaded_files.add('approved')
        b._verify([],documents,fields)


def test_ashby_radio_question_inherits_required_heading(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('<fieldset class="_fieldEntry_x ashby-application-form-input-radio-group"><label class="ashby-application-form-question-title _required_x">Can you work in our office?</label><label><input type="radio" name="office" value="yes">Yes</label><label><input type="radio" name="office" value="no">No</label></fieldset>')
        f=b._snapshot()[0]
        assert f['required'] and f['type']=='radio' and f['label']=='Can you work in our office?'


def test_outcome_screenshot_failure_does_not_lose_confirmation(store,ats,monkeypatch):
    with Browser(store,test_url=ats[0]) as b:
        screenshot=b.page.screenshot
        def fail_after(**kwargs):
            if str(kwargs['path']).endswith('-after.jpg'):raise TimeoutError('slow screenshot')
            return screenshot(**kwargs)
        monkeypatch.setattr(b.page,'screenshot',fail_after)
        assert b.apply(local_job(store,ats))=='confirmed'
    app=store.db.execute('SELECT state,screenshot FROM applications').fetchone()
    assert app['state']=='confirmed' and app['screenshot']==''

@pytest.mark.parametrize('error,reason', [('net::ERR_CONNECTION_RESET','navigation_failed'),('net::ERR_HTTP_RESPONSE_CODE_FAILURE','posting_navigation_review'),('net::ERR_CERT_DATE_INVALID','posting_navigation_review')])
def test_initial_navigation_retries_only_known_transient_failures(store,ats,monkeypatch,error,reason):
    from patchright.sync_api import Error
    with Browser(store,test_url=ats[0]) as browser:
        def failed(*args,**kwargs):raise Error(error)
        monkeypatch.setattr(browser.page,'goto',failed)
        with pytest.raises(Blocked,match=reason):browser.apply(local_job(store,ats))
    assert not ats[1] and not store.db.execute('SELECT 1 FROM applications').fetchone()


def test_delayed_degree_choices_are_validated_and_selected_without_raw_fact_search(store,ats):
    store.put_facts({'degree':'B.S.'})
    original=(Path(__file__).parent/'fixtures/application.html').read_text()
    html=original.replace('</form>', '''<label for="degree-picker">Degree*</label><div class="select__control">
    <span class="select__single-value"></span><input id="degree-picker" role="combobox" aria-controls="degree-menu" required>
    <input type="hidden" name="education_degree"></div><div id="degree-menu" role="listbox" hidden></div></form>''').replace('</body>', '''<script>
    const picker=document.querySelector('#degree-picker'),menu=document.querySelector('#degree-menu');
    const labels=["Bachelor's Degree","Master's Degree"];
    function options(){menu.innerHTML='';for(const label of labels){const o=document.createElement('div');o.role='option';o.textContent=label;o.setAttribute('aria-selected',document.querySelector('[name=education_degree]').value===label?'true':'false');
      o.onclick=()=>{document.querySelector('[name=education_degree]').value=label;picker.required=false;picker.value='';document.querySelector('.select__single-value').textContent=label;menu.hidden=true};menu.append(o)}menu.hidden=false}
    picker.onclick=()=>setTimeout(options,800);
    picker.oninput=()=>{menu.querySelectorAll('[role=option]').forEach(o=>o.hidden=!o.textContent.toLowerCase().includes(picker.value.toLowerCase()))};
    picker.onkeydown=e=>{if(e.key==='Escape')menu.hidden=true};
    </script></body>''')
    with Browser(store,test_url=ats[0]) as b:
        def form(route):
            if route.request.method=='GET':route.fulfill(status=200,content_type='text/html',body=html)
            else:route.fallback()
        b.page.route(ats[0]+'/**',form)
        assert b.apply(local_job(store,ats))=='confirmed'
    assert b"Bachelor's Degree" in ats[1][0] and b'B.S.' not in ats[1][0]


@pytest.mark.parametrize('initial,entered,step,minimum,valid', [
    ('','2028','', '', True), ('2026','2028','2','',True),
    ('2026','2027','2','',False), ('0.5','2.5','1','',True),
    ('0.5','2','1','',False), ('2026','2027','2','2025',True),
    ('0.5','2','any','',True),
])
def test_controlled_number_value_updates_preserve_only_equivalent_constraints(store,ats,initial,entered,step,minimum,valid):
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content(f'<form><label for="year">End date year</label><input id="year" type="number" value="{initial}"'+
            (f' step="{step}"' if step else '')+(f' min="{minimum}"' if minimum else '')+
            ' oninput="this.setAttribute(\'value\',this.value)"></form>')
        before=b._snapshot()
        b.page.locator('#year').fill(entered)
        if valid:b._verify([],[],before)
        else:
            with pytest.raises(Blocked,match='form_changed'):b._verify([],[],before)
        # Actual employer constraints still stop advancement after hydration.
        b.page.locator('#year').evaluate('(e)=>e.max="1"')
        with pytest.raises(Blocked,match='form_changed'):b._verify([],[],before)
    assert not ats[1] and not store.db.execute('SELECT 1 FROM applications').fetchone()


@pytest.mark.parametrize('initial',['','undefined'])
def test_controlled_decimal_default_accepts_only_the_verified_answer(store,ats,initial):
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content(f'<form><label for="gpa">GPA</label><input id="gpa" type="number" value="{initial}" oninput="this.setAttribute(\'value\',this.value)"></form>')
        before=b._snapshot();f=before[0]
        answer={'field':f,'value':'3.76','provenance':{'fact_key':'gpa'}}
        b.page.locator('#gpa').fill('3.76')
        b._verify([answer],[],before)
        with pytest.raises(Blocked,match='form_changed'):b._verify([],[],before)
        b.page.locator('#gpa').fill('3.75')
        with pytest.raises(Blocked,match='form_changed'):b._verify([answer],[],before)
        b.page.locator('#gpa').fill('3.76')
        b.page.locator('#gpa').evaluate('(e)=>e.max="3.5"')
        with pytest.raises(Blocked,match='form_changed'):b._verify([answer],[],before)
        b.page.locator('#gpa').evaluate('(e)=>{e.removeAttribute("max");e.step="1"}')
        with pytest.raises(Blocked,match='form_changed'):b._verify([answer],[],before)
    assert not ats[1]


def test_controlled_gpa_default_and_conditional_field_submit_on_local_fixture(store,ats):
    store.put_facts({'gpa':'3.76/4.0','city':'Berkeley'})
    job=local_job(store,ats)
    html=conditional_html().replace('<button type="submit">','<label for="gpa">What is your GPA?</label><input id="gpa" name="gpa" type="number" value="undefined" oninput="this.setAttribute(\'value\',this.value)"><button type="submit">')
    with Browser(store,test_url=ats[0]) as b:
        b.context.route(ats[0]+'/**',lambda route:route.fulfill(body=html,content_type='text/html') if route.request.method=='GET' else route.continue_())
        assert b.apply(job)=='confirmed'
    assert len(ats[1])==1 and b'3.76' in ats[1][0] and b'Berkeley' in ats[1][0]


def test_ashby_nested_sms_consent_is_distinct_from_phone(store,ats):
    from hireme.answers import resolve
    store.put_facts({'sms':'No'})
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('''<form><div class="ashby-application-form-field-entry">
          <label class="ashby-application-form-question-title _required_">Phone</label>
          <input type="tel" id="phone" aria-label="Phone">
          <div class="ashby-application-form-texting-consent-description"><div class="_consentRadioGroup_">
            <label><input type="radio" name="communicationConsent" value="yes">Yes - I consent to receiving text messages</label>
            <label><input type="radio" name="communicationConsent" value="no">No - I do not consent to receiving text messages</label>
          </div></div></div></form>''')
        fields=b._snapshot()
        assert [f['label'] for f in fields]==['Phone','Consent to receiving text messages']
        answers=[resolve(store,'jobs.ashbyhq.com',f) for f in fields]
        for a in answers:b._fill(a)
        b._verify(answers,[],fields)
        assert b.page.locator('#phone').input_value()==store.facts()['phone']['value']
        assert b.page.locator('input[value=no]').is_checked()
    assert not ats[1]


@pytest.mark.parametrize('value',['First line\r\nSecond line','First line\rSecond line','First line\nSecond line'])
def test_textarea_verification_normalizes_only_browser_newlines(store,ats,value):
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('<form><label for="answer">Describe your project</label><textarea id="answer"></textarea></form>')
        fields=b._snapshot();answer={'field':fields[0],'value':value,'provenance':{}}
        b._fill(answer);b._verify([answer],[],fields)
        b.page.locator('#answer').fill('First line\nChanged line')
        with pytest.raises(Blocked,match='field_verification_failed'):b._verify([answer],[],fields)
    assert not ats[1]


def test_single_line_verification_does_not_normalize_carriage_returns(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('<form><label for="answer">Project</label><input id="answer"></form>')
        fields=b._snapshot();answer={'field':fields[0],'value':'First\rSecond','provenance':{}}
        b._fill(answer)
        with pytest.raises(Blocked,match='field_verification_failed'):b._verify([answer],[],fields)
    assert not ats[1]


@pytest.mark.parametrize('preparing',[False,True])
def test_textarea_recovery_is_bounded_to_preparation(store,ats,preparing):
    with Browser(store,test_url=ats[0]) as b:
        b.preparing=preparing
        b.page.set_content('<form><label for="answer">Project</label><textarea id="answer"></textarea></form>')
        fields=b._snapshot();answer={'field':fields[0],'value':'Approved answer','provenance':{}}
        if preparing:
            b._verify_with_prepare_recovery([answer],[],fields)
            assert b.page.locator('#answer').input_value()=='Approved answer'
        else:
            with pytest.raises(Blocked,match='field_verification_failed'):
                b._verify_with_prepare_recovery([answer],[],fields)
            assert b.page.locator('#answer').input_value()==''
    assert not ats[1]


def test_textarea_recovery_rechecks_other_fields(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.preparing=True
        b.page.set_content('<form><label for="answer">Project</label><textarea id="answer"></textarea>'
                           '<label for="name">Name</label><input id="name"></form>')
        fields=b._snapshot()
        answers=[{'field':fields[0],'value':'Approved answer','provenance':{}},
                 {'field':fields[1],'value':'Approved name','provenance':{}}]
        with pytest.raises(Blocked,match='field_verification_failed') as exc:
            b._verify_with_prepare_recovery(answers,[],fields)
        assert exc.value.detail=='Name'
        assert b.page.locator('#answer').input_value()=='Approved answer'
        assert b.page.locator('#name').input_value()==''
    assert not ats[1]


def test_textarea_recovery_stops_after_one_failed_refill(store,ats,monkeypatch):
    with Browser(store,test_url=ats[0]) as b:
        b.preparing=True
        b.page.set_content('<form><label for="answer">Project</label><textarea id="answer"></textarea></form>')
        fields=b._snapshot();answer={'field':fields[0],'value':'Approved answer','provenance':{}}
        fills=[]
        monkeypatch.setattr(b,'_fill',lambda a:fills.append(a))
        with pytest.raises(Blocked,match='field_verification_failed'):
            b._verify_with_prepare_recovery([answer],[],fields)
        assert fills==[answer]
    assert not ats[1]


def test_textarea_recovery_does_not_replace_nonempty_value(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.preparing=True
        b.page.set_content('<form><label for="answer">Project</label><textarea id="answer"></textarea></form>')
        fields=b._snapshot();answer={'field':fields[0],'value':'Approved answer','provenance':{}}
        b.page.locator('#answer').fill('Different value')
        with pytest.raises(Blocked,match='field_verification_failed'):
            b._verify_with_prepare_recovery([answer],[],fields)
        assert b.page.locator('#answer').input_value()=='Different value'
    assert not ats[1]


def test_textarea_recovery_rejects_duplicate_labels(store,ats):
    with Browser(store,test_url=ats[0]) as b:
        b.preparing=True
        b.page.set_content('<form><label for="one">Project</label><textarea id="one"></textarea>'
                           '<label for="two">Project</label><textarea id="two"></textarea></form>')
        fields=b._snapshot()
        answers=[{'field':f,'value':'Approved answer','provenance':{}} for f in fields]
        with pytest.raises(Blocked,match='field_verification_failed'):
            b._verify_with_prepare_recovery(answers,[],fields)
        assert b.page.locator('#one').input_value()==''
        assert b.page.locator('#two').input_value()==''
    assert not ats[1]


@pytest.mark.parametrize('duplicate',[False,True])
def test_ashby_rich_school_option_uses_exact_canonical_name(store,ats,duplicate):
    from hireme.answers import resolve
    store.put_facts({'school':'University of California, Berkeley'})
    option='''<div role="option" onclick="document.querySelector('#school').value=this.querySelector('span').textContent">
      <div><span class="_canonicalSchoolResultName_205">University of California, Berkeley</span><span>United States</span></div><span>berkeley.edu</span></div>'''
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('<label for="school">School Name</label><input id="school" role="combobox" aria-controls="schools"><div id="schools">'+option*(2 if duplicate else 1)+'</div>')
        fields=b._snapshot();f=fields[0]
        assert f['options']==['University of California, Berkeley']
        a=resolve(store,'jobs.ashbyhq.com',f)
        if duplicate:
            with pytest.raises(Blocked,match='option_mismatch'):b._fill(a)
        else:
            b._fill(a);b._verify([a],[],fields)
            assert b.page.locator('#school').input_value()==a['value']
    assert not ats[1]


def test_ashby_autocomplete_uses_fieldset_question_instead_of_placeholder(store,ats):
    from hireme.answers import resolve
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('''<fieldset class="_fieldEntry_test"><div class="ashby-application-form-question-title _required_test">How did you hear about Gecko?</div>
          <div><input role="combobox" placeholder="Start typing..." aria-controls="source-menu"></div></fieldset>
          <div id="source-menu"><div role="option" onclick="document.querySelector('input').value=this.textContent">Company Website</div></div>''')
        fields=b._snapshot();f=fields[0]
        assert f['label']=='How did you hear about Gecko?' and f['required']
        answer=resolve(store,'jobs.ashbyhq.com',f,context={'source':'ash:gecko-robotics'})
        assert answer['value']=='Company Website'
        b._fill(answer);b._verify([answer],[],fields)
    assert not ats[1]


def test_ashby_static_autocomplete_opens_adjacent_toggle_before_enumerating(store,ats):
    from hireme.answers import resolve
    with Browser(store,test_url=ats[0]) as b:
        b.page.set_content('''<fieldset><label class="ashby-application-form-question-title _required_test">How did you hear about Gecko?</label>
          <div><input class="ashby-application-form-input-autocomplete" role="combobox" placeholder="Start typing..." aria-controls="sources" aria-expanded="false">
          <button onclick="document.querySelector('#sources').hidden=false;document.querySelector('input').setAttribute('aria-expanded','true')">Open</button></div></fieldset>
          <div id="sources" hidden><div role="option" aria-selected="true" onclick="document.querySelector('input').value=this.textContent;this.parentElement.hidden=true;document.querySelector('input').setAttribute('aria-expanded','false')">Other</div></div>
          <script>document.querySelector('input').onkeydown=e=>{if(e.key==='Escape'){document.querySelector('#sources').hidden=true;e.target.setAttribute('aria-expanded','false')}}</script>''')
        fields=b._snapshot();f=fields[0]
        assert f['options']==['Other'] and f['value']==''
        answer=resolve(store,'jobs.ashbyhq.com',f,context={'source':'ash:gecko-robotics'})
        b._fill(answer);b._verify([answer],[],fields)
        assert b.page.locator('input').input_value()=='Other'
    assert not ats[1]


def test_ashby_texting_draft_save_is_suppressed_without_granting_submission(store,monkeypatch):
    monkeypatch.setattr('hireme.browser.public_host',lambda host:True)
    b=Browser(store);b.current_host='jobs.ashbyhq.com'
    class Request:
        url='https://jobs.ashbyhq.com/api/non-user-graphql';method='POST'
        post_data=json.dumps({'operationName':'ApiSubmitCandidateTextingConsent','query':'mutation ApiSubmitCandidateTextingConsent { submitCandidateTextingConsent { id } }'})
    class Route:
        request=Request();action=None
        def abort(self):self.action='abort'
        def continue_(self):self.action='continue'
    r=Route();b._route(r)
    assert r.action=='abort' and not b.denied_write
    assert not b.attempted and not store.db.execute('SELECT 1 FROM applications').fetchone()
    r.request.post_data=json.dumps({'operationName':'ApiSubmitCandidateTextingConsent','query':'mutation SubmitApplication { submitApplication { id } }'})
    b._route(r)
    assert r.action=='abort' and b.denied_write


def test_initial_render_timeout_gets_bounded_read_retry_without_any_write(store,ats,monkeypatch):
    from patchright.sync_api import TimeoutError
    job=local_job(store,ats)
    def fail_ready(self):raise TimeoutError('Synthetic render timeout')
    monkeypatch.setattr(Browser,'_wait_ready',fail_ready)
    with Browser(store,test_url=ats[0]) as browser:
        with pytest.raises(Blocked,match='posting_fetch_failed'):browser.apply(job)
        assert not browser.attempted and not browser.aid
    assert not ats[1] and not store.db.execute('SELECT 1 FROM applications').fetchone()
    assert not store.db.execute('SELECT 1 FROM model_requests').fetchone()


def conditional_html(label='City',unstable=False,change_existing=False):
    html=(Path(__file__).parent/'fixtures/application.html').read_text()
    script='''<script>let revealed=0;document.getElementById('name').addEventListener('input',()=>{
      if(!UNSTABLE && revealed)return;
      revealed++;let l=document.createElement('label');let c=document.createElement('input');
      c.id='revealed-'+revealed;c.name='revealed-'+revealed;c.required=true;l.htmlFor=c.id;l.textContent=LABEL;
      document.getElementById('application').insertBefore(l,document.querySelector('button[type=submit]'));
      l.after(c);
      CHANGE
    });</script>'''.replace('UNSTABLE',str(unstable).lower()).replace('LABEL',json.dumps(label)).replace('CHANGE',
        "document.querySelector('label[for=email]').textContent='Changed email question';" if change_existing else '')
    return html.replace('</body>',script+'</body>')


@pytest.mark.parametrize('live',[False,True])
def test_conditional_required_fields_resolve_before_preparation_or_submission(store,ats,live):
    store.put_facts({'city':'Berkeley'})
    job=local_job(store,ats);html=conditional_html()
    with Browser(store,test_url=ats[0]) as b:
        b.context.route(ats[0]+'/**',lambda route:route.fulfill(body=html,content_type='text/html') if route.request.method=='GET' else route.continue_())
        assert b.apply(job,live=live)==('confirmed' if live else 'prepared')
    app=store.db.execute('SELECT * FROM applications WHERE job_id=?',(job['id'],)).fetchone()
    package=json.loads(app['package'])
    assert len(package['answers'])==4 and len(package['documents'])==1
    assert next(a['value'] for a in package['answers'] if a['field']['label']=='City')=='Berkeley'
    assert len(ats[1])==int(live)
    if live:assert b'Berkeley' in ats[1][0]
    assert store.db.execute("SELECT count(*) FROM events WHERE kind='conditional_fields_revealed'").fetchone()[0]==1


def test_conditional_unconfirmed_high_school_gpa_remains_held(store,ats):
    store.put_facts({'gpa':'3.76/4.0'})
    job=local_job(store,ats);html=conditional_html('High school GPA')
    with Browser(store,test_url=ats[0]) as b:
        b.context.route(ats[0]+'/**',lambda route:route.fulfill(body=html,content_type='text/html'))
        with pytest.raises(Blocked,match='missing_answers'):b.apply(job)
    assert not ats[1] and not store.db.execute('SELECT 1 FROM applications').fetchone()
    assert store.db.execute('SELECT label FROM questions WHERE resolved=0').fetchone()[0]=='High school GPA'


@pytest.mark.parametrize('unstable,change_existing',[(True,False),(False,True)])
def test_unstable_or_replaced_controls_never_reach_submit(store,ats,unstable,change_existing):
    store.put_facts({'city':'Berkeley'})
    job=local_job(store,ats);html=conditional_html(unstable=unstable,change_existing=change_existing)
    with Browser(store,test_url=ats[0]) as b:
        b.context.route(ats[0]+'/**',lambda route:route.fulfill(body=html,content_type='text/html'))
        with pytest.raises(Blocked,match='form_changed'):b.apply(job)
    assert not ats[1] and not store.db.execute('SELECT 1 FROM applications').fetchone()
    assert store.db.execute("SELECT count(*) FROM events WHERE kind='conditional_fields_revealed'").fetchone()[0]==(3 if unstable else 0)


@pytest.mark.parametrize('capture_fails',[False,True])
def test_post_submit_blocker_retains_reason_without_exception_data_or_retry(store,ats,monkeypatch,capture_fails):
    job=local_job(store,ats)
    observed=[]
    with Browser(store,test_url=ats[0]) as b:
        def blocked(*args,**kwargs):
            observed.append(_wait_fixture_submission(b))
            raise Blocked('captcha_blocked','https://private.invalid/?secret=do-not-log')
        monkeypatch.setattr(b,'_wait_submission_outcome',blocked)
        if capture_fails:
            capture=b.page.screenshot
            def screenshot(**kwargs):
                if str(kwargs.get('path','')).endswith('-after.jpg'):raise RuntimeError('capture failed')
                return capture(**kwargs)
            monkeypatch.setattr(b.page,'screenshot',screenshot)
        with pytest.raises(Blocked,match='submission_unknown'):b.apply(job)
        with pytest.raises(Blocked):b.apply(job)
    app=store.db.execute('SELECT * FROM applications').fetchone()
    event=json.loads(store.db.execute("SELECT detail FROM events WHERE kind='submission_error'").fetchone()[0])
    assert app['state']=='unknown' and 'captcha_blocked' in app['confirmation']
    assert bool(app['screenshot']) is not capture_fails
    if not capture_fails:assert (store.root/'screenshots'/app['screenshot']).is_file()
    assert event=={'stage':'outcome_wait','type':'Blocked','reason':'captcha_blocked'}
    assert 'private.invalid' not in app['confirmation']+json.dumps(event)
    assert len(ats[1])==1
    assert observed==['Thank you for applying. Your application has been received.']


@pytest.mark.parametrize('description',[
    'Write evaluations to prove that deployed software meets its requirements.',
    'Our engineers use tests to improve that experience for users.',
])
def test_ordinary_posting_prose_about_proving_work_does_not_become_an_assessment(store,ats,description):
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('<body>','<body><section>'+description+'</section>')
    with Browser(store,test_url=ats[0]) as browser:
        browser.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html) if route.request.method=='GET' else route.fallback())
        assert browser.apply(local_job(store,ats))=='confirmed'
    assert len(ats[1])==1


@pytest.mark.parametrize('instruction',[
    'Prove that the invariant holds for every integer.',
    'Please prove that the invariant holds.',
    'Can you prove that the invariant holds?',
    'Your task is to prove that the invariant holds.',
    'Using induction, prove that the invariant holds.',
    'Do not use AI for this application.',
])
def test_current_proof_tasks_and_ai_restrictions_still_stop_before_filling(store,ats,instruction):
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('<body>','<body><p>'+instruction+'</p>')
    with Browser(store,test_url=ats[0]) as browser:
        browser.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html))
        with pytest.raises(Blocked,match='human_work_sample'):browser.apply(local_job(store,ats))
    assert not ats[1]
    assert not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


def test_proof_question_remains_held_inside_an_ordinary_application(store,ats):
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</form>',
        '<label>Describe how you would prove that this invariant holds<textarea name="proof" required></textarea></label></form>')
    with Browser(store,test_url=ats[0]) as browser:
        browser.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html))
        with pytest.raises(Blocked,match='human_work_sample'):browser.apply(local_job(store,ats))
    assert not ats[1]
    assert not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


@pytest.mark.parametrize('notice',[
    'We do not use AI to infer your emotions or sensitive traits.',
    'Our company does screening. We do not use artificial intelligence to infer your sensitive traits.',
])
def test_employer_ai_privacy_disclosure_does_not_prohibit_applying(store,ats,notice):
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('</body>','<footer>'+notice+'</footer></body>')
    with Browser(store,test_url=ats[0]) as browser:
        browser.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html) if route.request.method=='GET' else route.fallback())
        assert browser.apply(local_job(store,ats))=='confirmed'
    assert len(ats[1])==1


@pytest.mark.parametrize('restriction',[
    'Please complete the application without AI assistance.',
    'You must not use AI for these answers.',
    'Do not use artificial intelligence to write this application.',
    'Your task is to prove that the invariant holds.',
    'We do not use AI to write your application.',
    'We do not allow AI-generated applications.',
    'AI-assisted responses are prohibited.',
    'Please share your own thoughts and experiences rather than using AI-generated answers. Authenticity matters to us!',
    'Please write your response instead of using artificial intelligence assisted responses.',
    'Avoid submitting AI-generated applications.',
    'Please refrain from using AI-assisted responses.',
])
def test_employer_privacy_notice_cannot_mask_an_application_restriction(store,ats,restriction):
    notice='We do not use AI to infer your emotions or sensitive traits. '
    html=(Path(__file__).parent/'fixtures/application.html').read_text().replace('<body>','<body><p>'+notice+restriction+'</p>')
    with Browser(store,test_url=ats[0]) as browser:
        browser.page.route(ats[0]+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html))
        with pytest.raises(Blocked,match='human_work_sample'):browser.apply(local_job(store,ats))
    assert not ats[1]
    assert not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


@pytest.mark.parametrize('apostrophe',["'",'’'])
def test_contracted_received_receipt_is_fresh_but_not_a_paraphrase_of_old_evidence(apostrophe):
    text=f'Thank you for your interest in Acme! We{apostrophe}ve received your application, and our recruiting team will review it.'
    assert submission_receipt(text,'Name\nEmail\nSubmit application')
    for before in ('We received your application.','We have received your application.',
                   'We have successfully received your application.'):
        assert not submission_receipt(text,before)


@pytest.mark.parametrize('text',[
    "Thank you for applying. We've not received your application.",
    'Thank you for applying. We’ve not yet received your application.',
    "Thank you for applying. We haven't received your application.",
    'Thank you for applying. We have never received your application.',
    'Thank you for applying. We did not receive your application.',
    "When we've received your application, we'll contact you.",
])
def test_unreceived_or_conditional_application_never_counts_as_a_receipt(text):
    assert not submission_receipt(text)


def test_employer_receipt_requires_a_new_acknowledgement_and_follow_up():
    receipt='Thanks for applying to join our team at IMC. We’ll be in touch shortly with next steps.'
    assert submission_receipt('Step one, done!\n'+receipt,'Name\nEmail\nSubmit application')
    assert not submission_receipt(receipt,receipt)
    assert not submission_receipt('Thanks for applying to join our team at IMC.')
    assert not submission_receipt(receipt+' Please complete your application.')


def test_custom_greenhouse_receipt_confirms_completed_application_and_review():
    completed='Now that you’ve taken the first step by submitting your application,'
    review='our team will carefully review your resume and qualifications.'
    receipt=f'Thank you for your interest!\n{completed} {review}'
    assert submission_receipt(receipt,'Name\nEmail\nSubmit application')
    assert not submission_receipt(receipt,receipt)
    assert not submission_receipt(completed)
    assert not submission_receipt(review)
    assert not submission_receipt(receipt+' Your application was not submitted.')


def test_greenhouse_receipt_can_acknowledge_that_the_employer_now_has_the_application():
    receipt='We’re thrilled that you’d like to join us here. We now have your application and will review it.'
    assert submission_receipt(receipt,'Name\nEmail\nSubmit application')
    assert not submission_receipt(receipt,receipt)
    assert not submission_receipt('We now have your application form.')
    assert not submission_receipt(receipt+' Please complete your application.')
