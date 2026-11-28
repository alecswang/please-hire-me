"""Keyboard entry and bounded operator waits for hosted application forms."""
import contextlib
import json
import random
import re
import sys
import time
from urllib.parse import urlsplit

from patchright.sync_api import TimeoutError as PlaywrightTimeout

from .browser_observation import retry_dom_read
from .util import Blocked

HOSTS = {'jobs.ashbyhq.com', 'jobs.lever.co', 'jobs.eu.lever.co'}
# A completed hCaptcha checkbox may stay mounted. Ignore just that checkbox
# once the SDK marks it answered. A separate challenge frame still wins.
FRAMES = ('iframe[src*="bframe"],iframe[src*="challenges.cloudflare.com"],'
          'iframe[src*="hcaptcha"]:not([src*="frame=checkbox"][data-hcaptcha-response]:not([data-hcaptcha-response=""]))')
CODE_INPUTS = ('input[autocomplete="one-time-code"],input[name="otp" i],input[name*="verificationCode" i],'
               'input[name*="verification_code" i],input[id*="verificationCode" i],input[name="security_code" i]')
CODE_LABEL = re.compile(r'\b(?:verification|security|one.time|email|confirmation)\s+(?:pass)?code\b', re.I)
CODE_PROMPT = re.compile(
    r"^(?:please )?(?:enter|type) (?:the |your |a )?(?:[0-9]+[- ](?:digit|character) )?"
    r"(?:(?:email|verification|security|confirmation|one[- ]time) (?:pass)?code|code (?:we |sent |from your email))\b"
    r"|^(?:we(?:'ve| have)? (?:sent|emailed) (?:you )?(?:an? |the )?(?:verification |security )?code"
    r"|(?:a |your )?(?:verification |security )code (?:was|has been) sent)\b", re.I)
VISIBLE = """nodes => nodes.some(e => e.checkVisibility({opacityProperty:true, visibilityProperty:true})
    && e.getBoundingClientRect().width > 0 && e.getBoundingClientRect().height > 0)"""


def pace(browser):
    if browser.current_host in HOSTS:
        browser.page.wait_for_timeout(random.randint(200, 500))


def enter_text(browser, control, value):
    if browser.current_host not in HOSTS:
        control.fill(value)
        return
    # Replace a parsed or restored value, including when the cursor is mid-field.
    control.press('ControlOrMeta+a')
    if value:
        delay = random.randint(80, 150)
        control.press_sequentially(value, delay=delay, timeout=15000 + len(value) * delay)
    else:
        control.press('Backspace')


class VerificationPrompt(Blocked):
    def __init__(self, reason, control):
        super().__init__(reason)
        self.control = control

    def wait_slice(self, remaining):
        # Return regularly to check cancellation, native dispatch and opacity.
        with contextlib.suppress(PlaywrightTimeout):
            self.control.first.wait_for(state='hidden', timeout=max(1, min(250, int(remaining * 1000))))


def verification_prompt(page, *, email_codes):
    frames = page.locator(FRAMES)
    if frames.evaluate_all(VISIBLE):
        return VerificationPrompt('captcha_blocked', frames.filter(visible=True))
    if email_codes:
        inputs = page.locator(CODE_INPUTS).or_(page.get_by_label(CODE_LABEL).and_(page.locator('input')))
        if inputs.evaluate_all(VISIBLE):
            return VerificationPrompt('email_verification_required', inputs.filter(visible=True))
        instruction = page.get_by_text(CODE_PROMPT)
        if instruction.evaluate_all(VISIBLE):
            return VerificationPrompt('email_verification_required', instruction.filter(visible=True))
    return None


def notify_operator(page, reason, seconds):
    action = 'Enter the email verification code' if reason == 'email_verification_required' else 'Complete the verification challenge'
    print(f'\a{action} in the open application browser within {seconds:g}s. '
          'The worker will resume automatically.', file=sys.stderr, flush=True)
    with contextlib.suppress(Exception):
        page.bring_to_front()


def verification_timeout(reason):
    print('Manual verification timed out.', file=sys.stderr, flush=True)
    return Blocked(reason, 'Manual verification timed out')


def wait_for_operator(browser, prompt, checkpoint, *, deadline=None):
    seconds = browser.human_verification_seconds
    if not seconds or not browser.visible:
        raise prompt
    if deadline is None:
        deadline = time.monotonic() + seconds
    notify_operator(browser.page, prompt.reason, max(0, round(deadline - time.monotonic())))
    while prompt:
        checkpoint()
        if urlsplit(browser.page.url).hostname != browser.current_host:
            raise Blocked('unexpected_redirect')
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise verification_timeout(prompt.reason)
        prompt.wait_slice(remaining)
        prompt = retry_dom_read(browser.page, lambda: verification_prompt(browser.page, email_codes=True),
                                checkpoint=checkpoint, timeout=max(0, deadline - time.monotonic()))
    checkpoint()


def log_failure(browser, job, reason):
    """Best effort even when the browser was closed during the manual wait."""
    detail = {'reason': reason, 'submit_intent_recorded': browser.attempted,
              'url': 'unavailable', 'page_state': 'unavailable'}
    with contextlib.suppress(Exception):
        url = urlsplit(browser.page.url)
        if url.scheme in {'https', 'http'}:
            # Omit credentials, query and fragment. Unknown route segments can
            # also carry an email address or one-use verification secret.
            posting = urlsplit(job['url'])
            base = posting.path.rstrip('/')
            suffix = url.path[len(base):] if url.path.startswith(base) else None
            path = url.path if url.hostname == posting.hostname and suffix in {
                '', '/', '/apply', '/application', '/thanks', '/confirmation'} else '/…'
            detail['url'] = f'{url.scheme}://{url.hostname}{path}'
        detail['page_state'] = 'closed' if browser.page.is_closed() else browser.page.evaluate(
            """() => ({ready:document.readyState, forms:document.forms.length,
                       invalid:document.querySelectorAll('[aria-invalid=true]').length})""")
    print('Application stopped ' + json.dumps(detail, sort_keys=True), file=sys.stderr, flush=True)
    with contextlib.suppress(Exception):
        browser.store.event('application_page_failure', browser.aid or job['id'], detail)
