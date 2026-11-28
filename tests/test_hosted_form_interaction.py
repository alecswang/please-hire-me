import json
import os
import time

import pytest

from hireme.browser import Browser
from hireme.form_interaction import enter_text, log_failure, verification_prompt
from hireme.util import Blocked

HOST = 'jobs.ashbyhq.com'
URL = f'https://{HOST}/example/posting/application'


def open_fixture(browser, html):
    browser.current_host = HOST
    browser.page.route('**/*', lambda route: route.fulfill(content_type='text/html', body=html))
    browser.page.goto(URL)


def test_dedicated_profile_persists_cookie_and_local_storage_across_launches(store):
    if os.environ.get('HIREME_TEST_HUMAN_VISIBLE') == '1':
        store.update_settings({'browser_channel':'chrome', 'headless':False, 'human_verification_wait_seconds':300})
    with Browser(store) as browser:
        open_fixture(browser, '<p>Session fixture</p>')
        browser.page.evaluate("""() => {
            document.cookie='fixtureSession=persisted; Max-Age=600; Secure; SameSite=Strict';
            localStorage.setItem('fixtureState','saved');
        }""")
    with Browser(store) as browser:
        open_fixture(browser, '<p>Session fixture</p>')
        assert browser.page.evaluate('document.cookie') == 'fixtureSession=persisted'
        assert browser.page.evaluate("localStorage.getItem('fixtureState')") == 'saved'


def test_paced_keyboard_replaces_parser_text_and_preserves_multiline_unicode(store):
    with Browser(store) as browser:
        open_fixture(browser, '<textarea>Parser prefill</textarea><script>const keys=[];'
                     'document.onkeydown=e=>{keys.push([e.key,performance.now()]);document.documentElement.dataset.keys=JSON.stringify(keys)}</script>')
        field = browser.page.locator('textarea')
        value = 'Résumé\nBuild 東京'
        enter_text(browser, field, value)
        assert field.input_value() == value
        keys = browser.page.evaluate('JSON.parse(document.documentElement.dataset.keys)')
        assert len(keys) >= 8 and keys[-1][1] - keys[0][1] >= 150


@pytest.mark.parametrize('html', [
    '<iframe src="about:blank#recaptcha/api2/bframe"></iframe>',
    '<iframe src="about:blank#hcaptcha.com"></iframe>',
    '<label>Email verification code<input autocomplete="one-time-code"></label>',
    '<p>Enter the verification code we sent to your email.</p><input>',
    '<p>We emailed you a code. Enter the code below.</p><input maxlength="1" inputmode="numeric">',
])
def test_pre_submit_prompt_waits_for_manual_clearance(store, html, capsys):
    with Browser(store) as browser:
        open_fixture(browser, '<section>'+html+'</section><p>Application form</p>')
        browser.visible = True
        browser.human_verification_seconds = 3
        browser.page.evaluate("setTimeout(()=>document.querySelector('section').remove(),600)")
        assert browser._guard({'id':'fixture'}).strip() == 'Application form'
        assert capsys.readouterr().err.count('\a') == 1
        assert not browser.attempted


def test_timeout_logs_redacted_url_and_state_without_an_intent(store, capsys):
    with Browser(store) as browser:
        open_fixture(browser, '<label>Security code<input value="private-code"></label>')
        browser.page.evaluate("history.replaceState(null,'','?token=private-query#private-fragment')")
        browser.visible = True
        browser.human_verification_seconds = 1
        job = {'id':'fixture', 'host':HOST, 'url':URL}
        started = time.monotonic()
        with pytest.raises(Blocked, match='timed out') as error:
            browser._guard(job)
        assert time.monotonic() - started < 4
        log_failure(browser, job, error.value.reason)
        logs = capsys.readouterr().err
        assert URL in logs and 'email_verification_required' in logs
        assert 'private-' not in logs
        event = store.db.execute("SELECT detail FROM events WHERE kind='application_page_failure'").fetchone()
        assert json.loads(event[0])['page_state']['ready'] == 'complete'
        assert not store.db.execute("SELECT 1 FROM events WHERE kind='submit_intent'").fetchone()


def test_hidden_challenges_and_postal_code_are_not_verification(store):
    with Browser(store) as browser:
        open_fixture(browser, '<div style="opacity:0"><iframe src="about:blank#bframe"></iframe>'
                     '<input autocomplete="one-time-code"></div><label>Enter your ZIP code'
                     '<input name="zip" inputmode="numeric"></label>')
        assert verification_prompt(browser.page, email_codes=True) is None


def test_ashby_location_commits_exact_option_and_verification_keeps_provider_id(store):
    with Browser(store) as browser:
        open_fixture(browser, """<form><label for="city">Location</label>
            <input id="city" class="ashby-application-form-input-autocomplete" aria-controls="cities">
            <ul id="cities" role="listbox"></ul></form><script>
            const city=document.querySelector('#city'), cities=document.querySelector('#cities');
            city.oninput=()=>{
                delete city.dataset.providerId;
                cities.replaceChildren();
                if (!city.value) return;
                for(const [name,id] of [['Berkeley Heights, NJ','wrong'],['Berkeley, CA','right']]){
                    const li=document.createElement('li'); li.setAttribute('role','option');
                    li.textContent=name; li.onclick=()=>{
                        city.value=name; city.dataset.providerId=id; cities.replaceChildren();
                    }; cities.append(li);
                }
            };</script>""")
        fields = browser._snapshot()
        field, = fields
        assert field['type'] == 'combobox'
        answer = {'field':field, 'value':'Berkeley, CA', 'provenance':{'fact_key':'location'}}
        browser._fill(answer)
        browser._verify([answer], [], fields)
        assert browser.page.locator('#city').get_attribute('data-provider-id') == 'right'


def test_operator_verification_can_navigate_to_the_application(store, capsys):
    with Browser(store) as browser:
        browser.current_host = HOST
        def serve(route):
            body = '<p>Application form</p>' if route.request.url == URL else (
                '<p>Enter your verification code.</p><input autocomplete="one-time-code">')
            route.fulfill(content_type='text/html', body=body)
        browser.page.route('**/*', serve)
        browser.page.goto(URL + '/verify')
        browser.visible = True
        browser.human_verification_seconds = 3
        browser.page.evaluate('url=>setTimeout(()=>location.replace(url),500)', URL)
        assert browser._guard({'id':'fixture'}) == 'Application form'
        assert browser.page.url == URL and capsys.readouterr().err.count('\a') == 1


def test_answered_checkbox_can_remain_mounted_while_a_second_challenge_still_pauses(store):
    with Browser(store) as browser:
        open_fixture(browser, '<iframe id="box" src="about:blank#hcaptcha.com&frame=checkbox"></iframe>')
        browser.visible = True
        browser.human_verification_seconds = 3
        browser.page.evaluate("""setTimeout(()=>document.querySelector('#box')
                              .setAttribute('data-hcaptcha-response','fixture-completed'),500)""")
        browser._guard({'id':'fixture'})
        assert browser.page.locator('#box').is_visible()
        browser.page.evaluate("""document.body.insertAdjacentHTML('beforeend',
                              '<iframe src="about:blank#hcaptcha.com&frame=challenge"></iframe>')""")
        assert verification_prompt(browser.page, email_codes=True).reason == 'captcha_blocked'
