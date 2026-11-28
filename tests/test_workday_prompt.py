"""Workday prompt markup, including portal menus without combobox roles."""
import pytest

from hireme.browser_agent import AdaptiveBrowser
from hireme.browser_observation import observe
from hireme.util import Blocked


PROMPT='''<h1>My Information</h1>
<div data-automation-id=formField-source>
 <label for=source>How Did You Hear About Us?*</label>
 <div data-automation-id=multiSelectContainer>
  <input id=source placeholder=Search aria-required=true aria-describedby=instruction
    data-uxi-widget-type=selectinput data-uxi-multiselect-id=source-widget>
  <div data-automation-id=promptSelectionLabel></div>
  <div id=instruction data-automation-id=promptAriaInstruction aria-hidden=true>0 items selected</div>
 </div>
</div>
<div data-automation-id=formField-other><label for=other>Other prompt</label>
 <input id=other data-uxi-widget-type=selectinput data-uxi-multiselect-id=other-widget></div>
<div id=menu hidden></div>
<script>
const source=document.getElementById('source'),menu=document.getElementById('menu');
function option(label,group,widget='source-widget') {
 const item=document.createElement('div');item.setAttribute('role','option');
 item.setAttribute('aria-label',label+' not checked');
 item.innerHTML='<div data-uxi-multiselect-id="'+widget+'" data-uxi-multiselectlistitem-hassidecharm="'+group+'"><div data-automation-id=promptOption>'+label+'</div></div>';
 item.onclick=()=>{if(group){menu.replaceChildren(option('Company Website',false));}
 else {const chip=document.createElement('div');chip.setAttribute('data-automation-id','selectedItem');
 chip.setAttribute('role','option');chip.setAttribute('aria-label',label+', press delete to clear value.');
 chip.innerHTML='<p data-automation-id=promptOption>'+label+'</p>';
 document.querySelector('[data-automation-id=multiSelectContainer]').append(chip);
 source.id='source-after-selection';
 document.getElementById('instruction').textContent='1 item selected';source.value='';menu.hidden=true;}};
 return item;
}
source.onclick=()=>{menu.hidden=false;menu.replaceChildren(option('Website',true),option('Employee Referral',true),option('Unrelated value',false,'other-widget'));};
</script>'''


def test_workday_date_navigation_help_does_not_change_field_identity(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('''<div data-automation-id=formField-startDate><label for=month>From*</label>
            <input id=month type=number data-automation-id=dateSectionMonth-input aria-describedby=helpText-month value=7>
            <span id=helpText-month>The current value is 07/2024. Use arrow keys.</span></div>''')
        before=observe(browser.page)['fields'][0]
        browser.page.locator('#month').fill('8')
        browser.page.locator('#helpText-month').evaluate('(node)=>node.textContent="The current value is 08/2024. Use arrow keys."')
        after=observe(browser.page)['fields'][0]
        assert before['ui_id']==after['ui_id']
        assert not after.get('help_text') and after['value']=='8'


def test_questionnaire_numeric_month_and_year_use_confirmed_graduation_precision(store,job,package):
    from hireme.answers import resolve,validate_package
    from hireme.util import digest
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('''<div data-automation-id=formField-graduation><label>What is your anticipated graduation date?*</label>
            <input data-automation-id=dateSectionMonth-input maxlength=2>
            <input data-automation-id=dateSectionYear-input maxlength=4></div>''')
        fields=observe(browser.page)['fields']
        answers=[resolve(store,job['host'],f,context=job) for f in fields]
        assert [a['value'] for a in answers]==['05','2028']
        for answer in answers:
            browser._fill_ui(answer)
            assert browser._matches(answer)
        package.update(answers=answers,steps=[{'fields':fields}],facts_hash=digest(store.facts()))
        validate_package(store,job,package)


def test_month_only_graduation_cannot_fill_an_exact_day_component(store,job):
    from hireme.answers import resolve
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('''<div data-automation-id=formField-graduation><label>What is your anticipated graduation date?*</label>
            <input data-automation-id=dateSectionDay-input maxlength=2></div>''')
        field=observe(browser.page)['fields'][0]
        assert field['history_date_part']=='day_number'
        with pytest.raises(Blocked,match='missing_fact'):resolve(store,job['host'],field,context=job)
        assert browser.page.locator('input').input_value()==''


@pytest.mark.parametrize('options,expected',[(['April','May','June'],'May'),(['4','5','6'],'5')])
def test_date_component_choices_keep_their_exact_native_month_encoding(store,job,options,expected):
    from hireme.answers import resolve
    field={'label':'What is your anticipated graduation date?* month','type':'combobox','required':True,
        'options':options,'history_date_part':'month_number','value':''}
    assert resolve(store,job['host'],field,context=job)['value']==expected


def test_incomplete_date_group_waits_for_its_missing_day_before_typing_other_components(store,job,monkeypatch):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.job={**job,'answer_scope':job['host']};browser.preparing=False;browser.provider=None
        browser.opened=set();browser.searched=set();browser.option_cache={};browser.completed_steps=[]
        monkeypatch.setattr(browser,'_check',lambda:None)
        browser.page.set_content('''<h1>My Information</h1><div data-automation-id=formField-graduation>
          <label>What is your anticipated graduation date?*</label>
          <input id=month data-automation-id=dateSectionMonth-input>
          <input id=day data-automation-id=dateSectionDay-input>
          <input id=year data-automation-id=dateSectionYear-input></div><button>Save and continue</button>''')
        view=observe(browser.page);choices,answers,_,pending=browser._choices(view)
        assert not choices and len(pending)==1 and pending[0][0]['history_date_part']=='day_number'
        assert [browser.page.locator('#'+name).input_value() for name in ('month','day','year')]==['','','']
        # This synthetic applicant explicitly supplies the missing day. It is
        # an approval of one exact field, never a day inferred from May 2028.
        field=pending[0][0]
        qid=store.ask(job['id'],job['host'],field['label'],[],'missing_fact',field=field,context=job)
        store.answer_question(qid,'19')
        choices,answers,_,pending=browser._choices(observe(browser.page))
        assert not pending and [c['answer']['value'] for c in choices]==['05','19','2028']


def test_workday_agreement_retains_surrounding_terms_and_links(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('''<section data-fkit-id=termsAndConditions--null>
            <p>Each candidate may maintain one authentic profile.</p>
            <p>I accept <a href="https://employer.invalid/privacy">Applicant Privacy Policy</a> and
            <a href="https://employer.invalid/terms">Terms of Service</a>.</p>
            <div data-automation-id=formField-acceptTermsAndAgreements>
              <label for=agree>By selecting the checkbox, you agree to our Terms and Conditions and Applicant Privacy Policy.*</label>
              <input id=agree type=checkbox required></div></section>
            <footer><a href="https://unrelated.invalid">Unrelated footer</a></footer>''')
        before=observe(browser.page)['fields'][0]
        assert 'one authentic profile' in before['help_text']
        assert [link['url'] for link in before['help_links']]==['https://employer.invalid/privacy','https://employer.invalid/terms']
        browser.page.locator('a[href="https://employer.invalid/terms"]').evaluate('(node)=>node.href="https://employer.invalid/new-terms"')
        after=observe(browser.page)['fields'][0]
        from hireme.field_context import field_context
        assert field_context('synthetic.wd12.myworkdayjobs.com',before)!=field_context('synthetic.wd12.myworkdayjobs.com',after)


@pytest.mark.parametrize('message,automation,live,is_error',[
    ('a'*64+'.pdf successfully uploaded','ariaLiveMessage','polite',False),
    ('a'*64+'.pdf could not be uploaded','ariaLiveMessage','polite',True),
    ('a'*64+'.pdf not successfully uploaded','ariaLiveMessage','polite',True),
    ('a'*64+'.pdf successfully uploaded','validationError','polite',True),
    ('a'*64+'.pdf successfully uploaded','ariaLiveMessage','assertive',True),
])
def test_workday_upload_success_announcement_does_not_block_review(store,message,automation,live,is_error):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('<h1>Review</h1><div role=alert data-automation-id="'+automation+'" aria-live="'+live+'">'+message+'</div>')
        assert observe(browser.page)['errors']==([message] if is_error else [])


def test_nested_workday_prompt_uses_its_own_options_and_verifies_selected_label(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content(PROMPT)
        initial=observe(browser.page)['fields'][0]
        assert initial['type']=='combobox' and initial['workday_prompt']
        assert not initial.get('help_text')
        browser._control_ui(initial).click()
        opened=observe(browser.page)['fields']
        field=opened[0]
        assert field['option_groups']==['Website','Employee Referral']
        assert field['options']==[]
        assert opened[1]['options']==['Unrelated value']
        with pytest.raises(Blocked,match='option_mismatch'):
            browser._prompt_option(field,'Employee Referral')
        browser._prompt_option(field,'Website',group=True).click()
        field=observe(browser.page)['fields'][0]
        assert field['option_groups']==[] and field['options']==['Company Website']
        browser._fill_ui({'field':field,'value':'Company Website'})
        assert browser._read_value(field)=='Company Website'
        final=observe(browser.page)['fields'][0]
        assert final['ui_id']==initial['ui_id']
        assert final['options']==[] and final['value']=='Company Website'


def test_expansion_waits_for_native_child_choices_without_clicking_the_group_again(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content(PROMPT)
        browser.page.locator('#source').click()
        field=observe(browser.page)['fields'][0]
        browser.page.get_by_role('option',name='Website not checked',exact=True).evaluate('''node=>{
          node.onclick=()=>{document.documentElement.dataset.groupClicks=Number(document.documentElement.dataset.groupClicks||0)+1;menu.replaceChildren();
            setTimeout(()=>menu.replaceChildren(option('Company Website',false)),700);};
        }''',isolated_context=False)
        browser._check=lambda:None
        browser.option_cache={};browser.memory=[]
        browser._perform({'kind':'expand','field':field,'value':'Website','label':'Inspect Website'},
            observe(browser.page),[],[])
        assert browser.page.evaluate('Number(document.documentElement.dataset.groupClicks)')==1
        assert observe(browser.page)['fields'][0]['options']==['Company Website']


@pytest.mark.parametrize('source,expected',[('portal:Acme','Website'),('gh:Acme','Website'),('user',None),('simplify:internships',None)])
def test_website_source_category_requires_known_employer_board_provenance(source,expected):
    from hireme.answers import _discovery_answer
    answer=_discovery_answer('How Did You Hear About Us?*',['Website','Employee Referral'],{'source':source,'company':'Acme'})
    assert (answer['value'] if answer else None)==expected


def test_recorded_job_board_source_can_expand_combined_category_without_claiming_a_social_referral():
    from hireme.answers import _discovery_answer
    context={'source':'simplify:internships','company':'Acme'}
    answer=_discovery_answer('How Did You Hear About Us?*',
        ['Company Website','Job Board/ Social Media','Referral'],context)
    assert answer=={'value':'Job Board/ Social Media','provenance':{'job_source':'simplify:internships'}}
    assert _discovery_answer('How Did You Hear About Us?*',['LinkedIn','Indeed'],context) is None
    assert _discovery_answer('How Did You Hear About Us?*',['LinkedIn','Indeed','Other'],context)['value']=='Other'
    assert _discovery_answer('How Did You Hear About Us?*',['Job Board/ Social Media'],{'source':'user'}) is None


def test_visible_menu_is_not_shared_with_unrelated_comboboxes(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('''<div data-automation-id=formField-country>
          <label>Country*</label><button role=combobox aria-label="Country Canada Required">Canada</button></div>
          <label>State<button role=combobox>Select one</button></label>
          <div role=listbox><div role=option>United States</div></div>''')
        browser.page.get_by_role('combobox').first.focus()
        fields=observe(browser.page)['fields']
        assert fields[0]['label']=='Country*'
        assert fields[0]['options']==['United States']
        assert fields[1]['options']==[]


def test_question_label_outside_wrapper_wins_over_current_choice_aria_label(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('''<label for=question>Are you legally authorized to work in this country?*</label>
          <div data-automation-id=formField-question><button id=question type=button aria-haspopup=listbox
          aria-label=" Select One Required">Select One</button></div>''')
        field=observe(browser.page)['fields'][0]
        assert field['label']=='Are you legally authorized to work in this country?*'
        assert field['required']


def test_rich_questionnaire_legend_wins_over_select_one_state(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('''<div data-automation-id=formField-question><fieldset><legend>
          <div data-automation-id=richText><p>Do you require sponsorship?<abbr title=required>*</abbr></p></div>
          </legend><button type=button id=primaryQuestionnaire--question aria-haspopup=listbox
          aria-label=" Select One Required">Select One</button></fieldset></div>''')
        field=observe(browser.page)['fields'][0]
        assert field['label']=='Do you require sponsorship?*' and field['required']


def test_custom_native_radio_and_checkbox_stay_observable_with_transparent_input(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('''<fieldset><legend>Previously employed?*</legend>
          <label>Yes<input type=radio name=prior value=yes style="opacity:0"></label>
          <label>No<input type=radio name=prior value=no style="opacity:0"></label></fieldset>
          <label>I have a preferred name<input type=checkbox style="opacity:0"></label>
          <div hidden><label>Hidden<input type=checkbox></label></div>
          <div style="opacity:0"><label>Hidden conditional consent<input type=checkbox required></label></div>''')
        fields=observe(browser.page)['fields']
        assert [f['type'] for f in fields]==['radio','checkbox']
        assert fields[0]['options']==['Yes','No']
        browser._fill_ui({'field':fields[0],'value':'No'})
        assert browser._read_value(fields[0])=='No'


def test_approved_visible_option_is_filled_before_opening_another_menu(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        fill={'id':'fill:one','kind':'fill','label':'Fill one','field':{'options_visible':True}}
        open_other={'id':'options:two','kind':'options','label':'Inspect two'}
        assert browser._choose({},[open_other,fill])==fill


@pytest.mark.parametrize('fact,options,expected',[
    ('Mobile',['Home','Home Cellular'],'Home Cellular'),
    ('Mobile',['Landline','Mobile'],'Mobile'),
    ('Landline',['Home','Home Cellular'],'Home'),
])
def test_phone_device_type_uses_an_explicit_confirmed_fact(store,job,fact,options,expected):
    from hireme.answers import resolve
    store.put_facts({'phone_type':fact})
    field={'label':'Phone Device Type*','type':'combobox','required':True,'options':options,'value':''}
    answer=resolve(store,job['host'],field,context=job)
    assert answer['value']==expected and answer['provenance']['fact_key']=='phone_type'


def test_calling_code_requires_both_confirmed_number_and_country(store,job):
    from hireme.answers import resolve,validate_package
    store.put_facts({'phone':'+1 555 123 4567','country':'United States'})
    field={'label':'Country Phone Code*','type':'combobox','required':True,'options':[
        'Canada (+1)','United States of America (+1)','United Kingdom (+44)'],'value':''}
    answer=resolve(store,job['host'],field,context=job)
    assert answer['value']=='United States of America (+1)'
    evidence=answer['provenance']['phone_country']
    assert evidence=={'phone_revision':store.facts()['phone']['revision'],'country_revision':store.facts()['country']['revision']}
    # The number alone does not establish a country for this shared code.
    store.put_facts({'country':'Canada'})
    with pytest.raises(Blocked):resolve(store,job['host'],field,context=job)


def test_split_workday_phone_number_keeps_its_confirmed_national_component(store,job):
    from hireme.answers import resolve
    store.put_facts({'phone':'+1 555 123 4567'})
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('''<label>Country Phone Code<input id=phoneNumber--countryPhoneCode></label>
          <label>Phone Number*<input id=phoneNumber--phoneNumber required></label>''')
        field=observe(browser.page)['fields'][1]
        assert field['phone_component']=='national'
        assert resolve(store,job['host'],field,context=job)['value']=='5551234567'


def test_virtualized_school_prompt_searches_confirmed_institution_before_other(store,job,monkeypatch):
    store.put_facts({'school':'University of Testville'})
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.job={**job,'answer_scope':job['host']}
        browser.preparing=False;browser.provider=None;browser.opened=set();browser.searched=set();browser.option_cache={}
        monkeypatch.setattr(browser,'_check',lambda:None)
        browser.page.set_content('''<h1>My Experience</h1>
          <div data-automation-id=formField-school><label for=school>School or University*</label>
          <div data-automation-id=multiSelectContainer><input id=school data-uxi-widget-type=selectinput
            data-uxi-multiselect-id=school-widget aria-required=true></div></div>
          <div role=option><div data-uxi-multiselect-id=school-widget><p data-automation-id=promptOption>Alpha University</p></div></div>
          <div role=option><div data-uxi-multiselect-id=school-widget><p data-automation-id=promptOption>Other</p></div></div>''')
        choices,answers,documents,pending=browser._choices(observe(browser.page))
        assert len(choices)==1 and choices[0]['kind']=='search'
        assert choices[0]['answer']['value']=='University of Testville'
        assert choices[0]['answer']['provenance']['fact_key']=='school'
        assert not answers and not pending


def test_virtualized_referral_search_keeps_recorded_source_and_selects_only_a_returned_other_choice(store,job,monkeypatch):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.job={**job,'answer_scope':job['host'],'source':'simplify:internships'}
        browser.preparing=False;browser.provider=None;browser.opened=set();browser.searched=set();browser.option_cache={}
        monkeypatch.setattr(browser,'_check',lambda:None)
        html='''<h1>My Information</h1><div data-automation-id=formField-source>
          <label for=source>How Did You Hear About Us?*</label><div data-automation-id=multiSelectContainer>
          <input id=source data-uxi-widget-type=selectinput data-uxi-multiselect-id=source-widget aria-required=true></div></div>
          <div role=option><div data-uxi-multiselect-id=source-widget><p data-automation-id=promptOption>LinkedIn</p></div></div>'''
        browser.page.set_content(html)
        choices,answers,_,pending=browser._choices(observe(browser.page))
        assert not answers and not pending
        assert len(choices)==1 and choices[0]['kind']=='search' and choices[0]['query_text']=='Simplify'
        field=choices[0]['field'];browser.searched.add(field['ui_id'])
        browser.search_queries={field['ui_id']:{'Simplify'}}
        choices,answers,_,pending=browser._choices(observe(browser.page))
        assert not answers and not pending and choices[0]['query_text']=='Other'
        browser.search_queries[field['ui_id']].add('Other')
        browser.page.set_content(html.replace('LinkedIn','Other'))
        choices,answers,_,pending=browser._choices(observe(browser.page))
        assert not pending and len(answers)==1 and answers[0]['value']=='Other'
        assert answers[0]['provenance']=={'job_source':'simplify:internships'}
        assert choices[0]['kind']=='fill'


def test_virtualized_referral_scroll_reads_only_its_current_category_before_selecting_other(store,job,monkeypatch):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.job={**job,'answer_scope':job['host'],'source':'simplify:internships'}
        browser.preparing=False;browser.provider=None;browser.opened=set();browser.searched=set();browser.option_cache={};browser.memory=[]
        monkeypatch.setattr(browser,'_check',lambda:None)
        browser.page.set_content('''<h1>My Information</h1><div data-automation-id=formField-source>
          <label for=source>How Did You Hear About Us?*</label><div data-automation-id=multiSelectContainer>
          <input id=source data-uxi-widget-type=selectinput data-uxi-multiselect-id=source-widget aria-required=true></div></div>
          <div id=menu role=listbox style="height:100px;overflow-y:auto"><div id=options></div><div style="height:500px"></div></div>
          <div id=unrelated role=listbox style="height:100px;overflow-y:auto"><div style="height:500px">Another prompt</div></div>
          <script>function render(label){options.innerHTML='<div role=option><div data-uxi-multiselect-id=source-widget><p data-automation-id=promptOption>'+label+'</p></div></div>';}
          render('LinkedIn');menu.onscroll=()=>render('Other');</script>''')
        view=observe(browser.page);choices,answers,_,pending=browser._choices(view)
        assert not answers and not pending and choices[0]['kind']=='scroll_options'
        assert browser._choose(view,[{'kind':'fill','field':{},'id':'fill-other'},*choices])==choices[0]
        browser._perform(choices[0],view,[],[])
        assert browser.page.locator('#menu').evaluate('e=>e.scrollTop')>0
        assert browser.page.locator('#unrelated').evaluate('e=>e.scrollTop')==0
        assert browser.page.locator('#source').input_value()==''
        choices,answers,_,pending=browser._choices(observe(browser.page))
        assert not pending and len(answers)==1 and answers[0]['value']=='Other'
        assert answers[0]['provenance']=={'job_source':'simplify:internships'}
        assert choices[0]['kind']=='fill'
        assert not store.db.execute('SELECT 1 FROM draft_operations').fetchone()


def test_prefilled_workday_chip_is_validated_without_opening_virtualized_choices(store,job,monkeypatch):
    store.put_facts({'phone':'+1 555 123 4567','country':'United States'})
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.job={**job,'answer_scope':job['host']}
        browser.preparing=False;browser.provider=None;browser.opened=set();browser.searched=set();browser.option_cache={}
        monkeypatch.setattr(browser,'_check',lambda:None)
        browser.page.set_content('''<h1>My Information</h1>
          <div data-automation-id=formField-phone><label for=code>Country Phone Code*</label>
          <div data-automation-id=multiSelectContainer><input id=code data-uxi-widget-type=selectinput
            data-uxi-multiselect-id=code-widget aria-required=true>
          <div data-automation-id=selectedItem role=option><p data-automation-id=promptOption>United States of America (+1)</p></div></div></div>''')
        choices,answers,documents,pending=browser._choices(observe(browser.page))
        assert not choices and not pending
        assert len(answers)==1 and answers[0]['value']=='United States of America (+1)'


def test_workday_fkit_rows_and_empty_history_actions_have_scoped_identity(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content('''<div data-automation-id=applyFlowMyExpPage>
          <section><h2>Work Experience</h2><button>Add</button>
          <div data-fkit-id=workExperience-8--null><label>Job Title<input id=workExperience-8--jobTitle></label></div>
          <div data-fkit-id=workExperience-13--null><label>Job Title<input id=workExperience-13--jobTitle></label></div></section>
          <section><h2>Education</h2><div data-fkit-id=education-6--null>
          <label>School or University*<input id=education-6--schoolName></label></div></section>
          <section><h2>Resume/CV</h2><div data-automation-id=formField- data-fkit-id=resumeAttachments--attachments>
          <label>Upload a file (5MB max)<input type=file></label></div></section>
          <section><h2>Social Network URLs</h2><label>LinkedIn<input></label></section></div>''')
        view=observe(browser.page);fields=view['fields']
        assert [(f.get('section'),f.get('section_entry')) for f in fields[:3]]==[('employment',0),('employment',1),('education',0)]
        assert view['actions'][0]['section']=='employment'
        assert fields[3]['label']=='Resume/CV' and not fields[3].get('section')
        from hireme.browser import _document_kind
        assert _document_kind(fields[3])=='resume'
        assert not fields[4].get('section')


@pytest.mark.parametrize('clears_query,returns_choices',[(False,True),(True,True),(True,False)])
def test_workday_prompt_search_executes_enter_without_saving_an_answer(store,job,monkeypatch,clears_query,returns_choices):
    from hireme.draft_journal import DraftJournal
    from hireme.browser_agent_protocol import origin
    store.put_facts({'school':'Testville University'})
    html='''<h1>My Experience</h1><div data-automation-id=formField-school>
      <label for=school>School*</label><div data-automation-id=multiSelectContainer>
      <input id=school data-uxi-widget-type=selectinput data-uxi-multiselect-id=school-widget enterkeyhint=search>
      </div></div><div id=menu></div><script>
      school.onkeydown=e=>{if(e.key==='Enter'){document.documentElement.dataset.searchExecuted=true;if(document.documentElement.dataset.clearSearch==='true')school.value='';if(document.documentElement.dataset.returnChoices!=='true')return;menu.innerHTML=
      '<div role=option><div data-uxi-multiselect-id=school-widget><p data-automation-id=promptOption>Testville University</p></div></div>';}};
      </script>'''
    with AdaptiveBrowser(store,test_url=job['url']) as browser:
        browser.page.route(job['url'],lambda route:route.fulfill(status=200,content_type='text/html',body=html))
        browser.page.goto(job['url'])
        browser.job={**job,'answer_scope':job['host']};browser.preparing=False;browser.provider=None;browser.questions=[]
        browser.binding='a'*64;browser.allowed_origin=origin(job['url']);browser.searched=set();browser.operation_timeout=4
        browser.staged_documents={};browser.journal=DraftJournal(store,job);browser.memory=[]
        browser.resume={**dict(store.db.execute('SELECT * FROM documents').fetchone()),
            'field':{'label':'Selected resume','type':'file','required':False,'options':[]}}
        monkeypatch.setattr(browser,'_check',lambda:None)
        view=observe(browser.page);field=view['fields'][0]
        choice=browser._lookup_choice(field,[])
        assert field['search_on_enter'] and choice['answer']['value']=='Testville University'
        browser.page.evaluate('flags=>{document.documentElement.dataset.clearSearch=flags[0];document.documentElement.dataset.returnChoices=flags[1]}',[clears_query,returns_choices])
        if returns_choices:browser._perform(choice,view,[],[])
        else:
            with pytest.raises(Blocked,match='browser_no_progress'):browser._perform(choice,view,[],[])
        assert browser.page.evaluate('!!document.documentElement.dataset.searchExecuted')
        assert observe(browser.page)['fields'][0]['options']==(['Testville University'] if returns_choices else [])
        assert not store.db.execute('SELECT 1 FROM draft_operations').fetchone()


def test_workday_month_padding_is_verified_as_the_same_confirmed_month(store,job):
    from hireme.workday_history import put
    put(store,'employment',{'organization':'Fixture Co','title':'Engineer','start':'2025-07'},source='fixture',confirmed=True)
    with AdaptiveBrowser(store,test_url=job['url']) as browser:
        browser.page.set_content('''<div data-fkit-id=workExperience-8--null>
          <label>From*<input id=month data-automation-id=dateSectionMonth-input
            oninput="this.value=String(Number(this.value))"></label></div>''')
        field=observe(browser.page)['fields'][0]
        answer=browser._resolve(field,[])
        assert answer['value']=='07'
        browser._fill_ui(answer)
        assert browser.page.locator('#month').input_value()=='7'
        assert browser._matches(answer)
        browser.page.locator('#month').fill('8')
        assert not browser._matches(answer)


@pytest.mark.parametrize('count,needs_add',[(2,True),(4,False)])
def test_add_another_inserts_only_missing_confirmed_history_rows(store,job,monkeypatch,count,needs_add):
    from hireme.workday_history import put
    for i in range(4):put(store,'employment',{'organization':'Fixture Co','title':'Engineer '+str(i)},source='fixture',confirmed=True)
    with AdaptiveBrowser(store,test_url=job['url']) as browser:
        browser.job={**job,'answer_scope':job['host']};browser.provider=None;browser.preparing=False
        browser.opened=set();browser.searched=set();browser.option_cache={}
        monkeypatch.setattr(browser,'_check',lambda:None)
        rows=''.join('<div data-fkit-id=workExperience-'+str(i+8)+'--null><label>Job Title*<input value="Engineer '+str(i)+'"></label></div>' for i in range(count))
        browser.page.set_content('<h1>My Experience</h1><div data-automation-id=applyFlowMyExpPage><section><h2>Work Experience</h2>'+rows+'<button>Add Another</button></section></div>')
        choices,*_=browser._choices(observe(browser.page))
        assert bool([c for c in choices if c['kind']=='add']) is needs_add


def test_recorded_simplify_listing_uses_exact_platform_or_career_website_group():
    from hireme.answers import _discovery_answer
    question='How Did You Hear About Us?*';context={'source':'simplify:internships'}
    groups=['Arrowstreet Contacted Me','Campus Recruiting','Career/Networking Website',
            'Career Event','Direct Applicant','Employee Referral']
    assert _discovery_answer(question,groups,context)=={
        'value':'Career/Networking Website','provenance':{'job_source':'simplify:internships'}}
    assert _discovery_answer(question,['LinkedIn','Simplify','Other'],context)['value']=='Simplify'
    assert _discovery_answer(question,['LinkedIn','SimplifyJobs','Other'],context)['value']=='SimplifyJobs'
    assert _discovery_answer(question,groups,{'source':'user'}) is None
    assert _discovery_answer(question,groups,{'source':'gh:fixture'}) is None


def test_group_expansion_clicks_its_visible_native_chevron_once(store):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content(PROMPT)
        browser.page.locator('#source').click()
        field=observe(browser.page)['fields'][0]
        browser.page.get_by_role('option',name='Website not checked',exact=True).evaluate('''node=>{
          node.onclick=null;
          const arrow=document.createElementNS('http://www.w3.org/2000/svg','svg');
          arrow.classList.add('wd-icon-chevron-right-small');
          arrow.setAttribute('width','24');arrow.setAttribute('height','24');
          arrow.style.background='black';
          arrow.addEventListener('click',()=>{document.documentElement.dataset.groupClicks=Number(document.documentElement.dataset.groupClicks||0)+1;
            menu.replaceChildren(option('Company Website',false));});
          node.querySelector('[data-uxi-multiselect-id]').append(arrow);
        }''',isolated_context=False)
        browser._check=lambda:None;browser.option_cache={};browser.memory=[]
        browser._perform({'kind':'expand','field':field,'value':'Website','label':'Inspect Website'},
            observe(browser.page),[],[])
        assert browser.page.evaluate('Number(document.documentElement.dataset.groupClicks)')==1
        assert observe(browser.page)['fields'][0]['options']==['Company Website']


@pytest.mark.parametrize('hover_opens',[False,True])
def test_group_focus_settles_before_one_click_and_hover_opening_is_not_clicked_again(store,hover_opens):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content(PROMPT)
        browser.page.locator('#source').click()
        field=observe(browser.page)['fields'][0]
        browser.page.get_by_role('option',name='Website not checked',exact=True).evaluate('''(node,hoverOpens)=>{
          document.documentElement.dataset.groupClicks=0;window.armed=false;
          node.onmouseenter=()=>setTimeout(()=>{window.armed=true;
            if(hoverOpens)menu.replaceChildren(option('Company Website',false));},200);
          node.onclick=()=>{document.documentElement.dataset.groupClicks++;
            if(window.armed)menu.replaceChildren(option('Company Website',false));};
        }''',hover_opens,isolated_context=False)
        browser._check=lambda:None;browser.option_cache={};browser.memory=[]
        browser._perform({'kind':'expand','field':field,'value':'Website','label':'Inspect Website'},
            observe(browser.page),[],[])
        assert browser.page.evaluate('Number(document.documentElement.dataset.groupClicks)')==(0 if hover_opens else 1)
        assert observe(browser.page)['fields'][0]['options']==['Company Website']


def test_source_search_returning_parent_does_not_expand_the_same_exhausted_group_again(store,job):
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content(PROMPT.replace("option('Website',true)","option('Career/Networking Website',true)"))
        browser.page.locator('#source').click()
        field=observe(browser.page)['fields'][0]
        browser.job={**job,'answer_scope':job['host'],'source':'simplify:internships'}
        browser.provider=None;browser._check=lambda:None
        browser.opened={field['ui_id']};browser.searched={field['ui_id']}
        browser.search_queries={field['ui_id']:{'Simplify','Other'}}
        browser.expanded_groups={(field['ui_id'],'Career/Networking Website',tuple(field['option_groups']))}
        browser.option_cache={field['ui_id']:{'options':['Glassdoor','LinkedIn'],'option_values':['Glassdoor','LinkedIn']}}
        choices,answers,_,pending=browser._choices(observe(browser.page))
        assert not any(choice['kind']=='expand' for choice in choices)
        assert not any(answer['field']['ui_id']==field['ui_id'] for answer in answers)
        missing=[(f,reason) for f,reason in pending if f['ui_id']==field['ui_id']]
        assert missing[0][0]['options']==['Glassdoor','LinkedIn']
        assert missing[0][1]=='required_answer_missing'


def test_closed_source_menu_retains_observed_leaf_choices_for_review(store,job):
    from hireme.field_context import protected_from_model
    with AdaptiveBrowser(store,test_url='http://127.0.0.1') as browser:
        browser.page.set_content(PROMPT)
        browser.page.locator('#source').click()
        browser.page.evaluate("menu.replaceChildren(option('Glassdoor',false),option('LinkedIn',false))",isolated_context=False)
        field=observe(browser.page)['fields'][0]
        browser.job={**job,'answer_scope':job['host'],'source':'simplify:internships'}
        browser.provider=None;browser._check=lambda:None
        browser.opened={field['ui_id']};browser.searched={field['ui_id']}
        browser.search_queries={field['ui_id']:{'Simplify','Other'}}
        browser.option_cache={}
        browser._choices(observe(browser.page))
        browser.page.evaluate("menu.replaceChildren()",isolated_context=False)
        choices,answers,_,pending=browser._choices(observe(browser.page))
        observed=[(f,reason) for f,reason in pending if f['ui_id']==field['ui_id']]
        assert len(observed)==1 and observed[0][1]=='discovery_source_choice_review'
        assert observed[0][0]['options']==['Glassdoor','LinkedIn']
        assert protected_from_model(observed[0][0])
        assert not any(item.get('field',{}).get('ui_id')==field['ui_id'] for item in choices+answers)


def test_source_choice_reuses_only_the_exact_leaf_in_the_same_job_and_group(store,job):
    from hireme.answers import resolve
    host='example.wd5.myworkdayjobs.com'
    workday={**job,'host':host,'source':'simplify:internships'}
    question={'label':'How Did You Hear About Us?*','type':'combobox','required':True,
              'options':['LinkedIn','Another Website'],'workday_source_group':'Career/Networking Website'}
    approval=store.ask(job['id'],host,question['label'],question['options'],field=question,context=workday)
    store.answer_question(approval,'Another Website')
    visible={**question,'options':['Indeed','Another Website']}
    assert resolve(store,host,visible,context=workday)['value']=='Another Website'
    assert store.saved_answer(host,visible['label'],visible['options'],
        field={**visible,'option_values':['Indeed','changed-id']},context=workday) is None
    assert store.saved_answer(host,visible['label'],visible['options'],
        field={**visible,'workday_source_group':'Referral'},context=workday) is None
    assert store.saved_answer(host,visible['label'],visible['options'],
        field=visible,context={**workday,'id':'another-posting'}) is None

def test_country_territory_phone_code_uses_both_confirmed_phone_and_country(store,job):
    from hireme.answers import resolve
    store.put_facts({'phone':'+1 555 123 4567','country':'United States'})
    field={'label':'Country / Territory Phone Code*','type':'combobox','required':True,
           'options':['United States of America (+1)'],'value':''}
    answer=resolve(store,job['host'],field,context=job)
    assert answer['value']=='United States of America (+1)'
    assert 'phone_country' in answer['provenance']


def test_simplify_can_use_an_observed_other_career_site_without_claiming_another_named_source():
    from hireme.answers import _discovery_answer
    options=['Other Career Site','Other Recruitment Marketing']
    answer=_discovery_answer('How Did You Hear About Us?*',options,{'source':'simplify:internships'})
    assert answer=={'value':'Other Career Site','provenance':{'job_source':'simplify:internships'}}
    assert _discovery_answer('How Did You Hear About Us?*',['Simply Hired','Other Recruitment Marketing'],{'source':'simplify:internships'}) is None


def test_adult_satisfies_age_or_minor_permit_question_without_inventing_permit_status(store,job):
    from hireme.answers import resolve
    field={'label':'Are you at least 18 years of age? Or, if you are under age 18, can you provide necessary work permits?*',
           'type':'select','required':True,'options':['Yes','No']}
    store.put_facts({'over_18':'Yes'})
    answer=resolve(store,job['host'],field,context=job)
    assert answer['value']=='Yes' and 'adult_disjunction_revision' in answer['provenance']
    store.put_facts({'over_18':'No'})
    with pytest.raises(Blocked,match='missing_fact'):resolve(store,job['host'],field,context=job)


def test_primary_mobile_contact_uses_personal_cell_without_selecting_business_or_alternate_number(store,job):
    from hireme.answers import resolve
    store.put_facts({'phone_type':'Mobile'})
    field={'label':'Phone Device Type*','type':'combobox','required':True,'options':[
        'Alternate Business','Alternate Busn Fax','Alternate Busn Home','Alternate Cell - Personal',
        'Business','Business Fax','Cell - Business','Cell - Personal','Home']}
    answer=resolve(store,job['host'],field,context=job)
    assert answer['value']=='Cell - Personal'
    assert answer['provenance']['fact_key']=='phone_type'
