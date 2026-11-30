"""Plain-language display metadata. This module never changes worker policy or job state."""
from __future__ import annotations

# Ordinary eligibility decisions stay in the ledger, rather than becoming tasks for the applicant.
NOT_MATCH_REASONS = frozenset({
    'seniority_mismatch', 'role_mismatch', 'internship_out_of_scope', 'fulltime_out_of_scope', 'parttime_out_of_scope',
    'location_mismatch', 'experience_mismatch', 'degree_mismatch', 'sponsorship_mismatch', 'citizenship_mismatch',
    'graduation_mismatch', 'start_window_mismatch', 'compensation_mismatch', 'company_blocked', 'low_fit',
    'expired_posting', 'ats_out_of_scope',
})
WAIT_REASONS = frozenset({'company_cooldown', 'company_limit', 'company_same_day', 'daily_limit'})
QUIET_REASONS = NOT_MATCH_REASONS | WAIT_REASONS | {'already_applied_alias'}

QUESTION_HOLD_REASONS = frozenset({
    'missing_answers', 'missing_fact', 'required_answer_missing', 'stale_answer', 'answer_too_long',
    'numeric_answer_needed', 'phone_country_review', 'history_confirmation_required', 'history_changed',
    'writing_unsupported', 'mapping_review', 'option_mismatch', 'model_budget_exhausted',
    'missing_document', 'missing_transcript', 'cover_letter_not_enabled', 'application_agreement_review',
})
QUESTION_RETRY_REASONS = frozenset({
    'provider_timeout', 'provider_error', 'provider_invalid_output', 'provider_unavailable',
    'provider_cli_incompatible', 'provider_rate_limited', 'model_budget_exhausted', 'stale_writing_context',
    'writing_upgrade_needed', 'unsupported_widget', 'unknown_prefilled_value',
})

# (Reason label, next useful step). Unknown reasons keep their exact evidence in the ledger.
REASON_GUIDANCE = {
    'already_applied_alias': ('Already applied through another link', 'View the confirmed application for this requisition in Applications.'),
    'posting_question_conflict': ('Posting and required question disagree', 'Review the employer’s dates. The worker can recheck when the application form is corrected.'),
    'application_agreement_review': ('Employer agreement needs your approval', 'Review the exact declaration and policy links under Needs you.'),
    'ats_out_of_scope': ('Automatic applications are off for this ATS', 'No action is needed for this posting. Change the enabled ATS scope only after validating its submission path.'),
    'browser_draft_uncertain': ('An employer save needs review', 'An application step was sent without a verified result. Check the employer’s saved application before continuing; automatic retries are held.'),
    'browser_no_progress': ('The application browser needs help with this screen', 'Review the saved step and unresolved questions. Confirm any missing information, then recheck the job.'),
    'browser_operation_blocked': ('The employer requested an unexpected action', 'Review the application step. The browser blocked a write outside the approved action.'),
    'browser_identity_unverified': ('Verify the applicant sign-in', 'Sign in as the confirmed applicant using Sign in to employer or the platform connection’s dedicated window, then close it and recheck this job.'),
    'browser_identity_mismatch': ('The employer account belongs to another email', 'Choose Sign in to employer and switch to the confirmed applicant’s account in that dedicated browser.'),
    'browser_profile_changed': ('The application browser identity changed', 'Restore the dedicated browser for this applicant before resuming its saved application.'),
    'browser_preparation_incomplete': ('This application needs live step saves', 'Local preparation reached a multi-step form. Enable live applications and remote draft saves to continue through the employer’s UI.'),
    'resume_not_attached': ('The selected resume is not verified in this application', 'Attach the confirmed resume in the employer application. A filename or an existing profile resume alone does not verify its contents.'),
    'prior_application_company_review': ('The employer name needs checking', 'Retry the email scan or add a confirmed company alias. A board slug alone is not an employer name.'),
    'prior_application_email': ('An earlier application was found in email', 'Review Past applications in Settings → Connections. Check the original message before applying again.'),
    'workday_rate_limited': ('Workday is rate limiting this connection', 'Workday reads and applications resume on their own after the backoff. Nothing is retried early.'),
    'prior_application_scan_incomplete': ('Email history still needs checking', 'Continue scanning past applications in Connections. This role stays held until the company scan completes.'),
    'prior_application_mail_unavailable': ('Gmail history could not be checked', 'Check Gmail access in Connections and retry the scan. No application was attempted.'),
    'prior_application_mail_access_denied': ('Gmail denied email-history access', 'Check Gmail permissions and API access in Connections, then retry. Reconnecting may be required. Duplicate holds remain in place.'),
    'prior_application_mail_rate_limited': ('Gmail email checks are temporarily limited', 'Try again later. This batch will not repeat the request; saved scan progress and duplicate holds remain in place.'),
    'prior_application_check_required': ('Check past applications first', 'Enable and complete the company email check in Connections before applying.'),
    'prior_application_check_budget': ('Company email checks reached the batch limit', 'The next cycle can continue from saved scan progress. No application allowance was consumed by these checks.'),
    'seniority_mismatch': ('Outside your experience level', 'Your desk will keep looking for roles at your chosen level.'),
    'role_mismatch': ('Outside your chosen roles', 'Your desk will keep looking for your role keywords.'),
    'internship_out_of_scope': ('Internships are outside your search', 'Change seniority in Preferences if you want to include internships.'),
    'fulltime_out_of_scope': ('Full-time roles are outside your search', 'Change seniority in Preferences if you want to include new-grad roles.'),
    'parttime_out_of_scope': ('Part-time roles are outside your search', 'Add part-time in Preferences if you want to include these roles.'),
    'location_mismatch': ('Outside your chosen locations', 'Review your location preferences if your search has changed.'),
    'current_location_review': ('This role requires applicants who already live nearby', 'Check the employer’s location requirement and confirm your current location in Your facts.'),
    'experience_mismatch': ('Requires more experience', 'Your desk will keep looking within your confirmed experience and search limits.'),
    'degree_mismatch': ('Requires a different degree', 'The posting’s required degree does not match your confirmed education.'),
    'degree_requirement_review': ('A degree requirement needs review', 'Confirm your degree in Your facts and review the official requirement before applying.'),
    'technical_requirement_review': ('A technical prerequisite needs evidence', 'Review the explicit employer requirement. Confirm supported skills or leave this opportunity held.'),
    'sponsorship_mismatch': ('Sponsorship requirement does not match', 'This opportunity is held based on the posting and your confirmed authorization facts.'),
    'citizenship_mismatch': ('Citizenship or export-control requirement does not match', 'This opportunity is held based on your confirmed facts.'),
    'graduation_mismatch': ('Graduation dates do not match', 'The posting’s graduation window does not include your confirmed graduation date.'),
    'start_window_mismatch': ('Start dates do not match', 'This posting falls outside your confirmed availability.'),
    'compensation_mismatch': ('Below your compensation minimum', 'Your desk will keep looking within your compensation preferences.'),
    'company_blocked': ('Excluded by your company preferences', 'No action needed. Your desk respects your exclusions and interview list.'),
    'low_fit': ('Below your minimum fit score', 'Your desk will keep looking for closer matches.'),
    'expired_posting': ('Posting is no longer available', 'No action needed. Your desk will keep looking for open roles.'),
    'company_cooldown': ('Company cooldown is active', 'Wait for your configured cooldown to finish. No immediate action is needed.'),
    'company_limit': ('Company application limit reached', 'Your desk respects your lifetime application ceiling for this company.'),
    'duplicate_role': ('Already applied to this role', 'The same role was already applied to under another location listing, so this one counts as the same application.'),
    'company_same_day': ('Already applied to this company today', 'The company’s daily application limit is active.'),
    'daily_limit': ('Daily application limit reached', 'The worker can continue on the next local calendar day.'),
    'captcha_blocked': ('A CAPTCHA needs you', 'Open the official posting and complete the application manually. Your desk will not bypass a CAPTCHA.'),
    'submission_unknown': ('The submission outcome needs verification', 'Check with the employer before applying again. This attempt will not be retried automatically.'),
    'human_verification_unavailable': ('The application browser needs to be visible', 'Turn off background browsing and run from the worker desktop before enabling a human verification wait. Then choose Recheck.'),
    'ashby_submission_unsupported': ('This employer’s submission protocol needs review', 'No final click was attempted. Complete manually or wait for a compatible adapter update.'),
    'account_blocked': ('Sign-in needs you', 'Sign in through the dedicated employer browser on the worker’s computer.'),
    'account_or_verification_blocked': ('Sign-in or verification needs you', 'Check the employer’s candidate portal and any verification message.'),
    'account_automation_disabled': ('An employer account is required', 'Complete the application manually, or review the optional account setting in Preferences.'),
    'account_result_uncertain': ('An employer account needs verification', 'Check the account, then record your evidence under Employer accounts.'),
    'workday_account_request_not_sent': ('Workday account request did not leave the browser', 'Open the employer’s sign-in page and check whether you can sign in.'),
    'workday_account_rejected_review': ('Workday rejected a previous account operation', 'Verify the existing account in the employer’s sign-in page.'),
    'account_creation_held': ('Account creation is held', 'Verify the account and sign-in manually before recording confirmation.'),
    'account_credentials_unavailable': ('Saved account credentials are unavailable', 'Sign in manually using the dedicated employer browser.'),
    'human_work_sample': ('This answer needs your own work', 'Open the official posting and complete the requested work yourself.'),
    'missing_fact': ('A personal answer is missing', 'Answer the question above or add the confirmed information in Your facts.'),
    'required_answer_missing': ('A required answer is missing', 'Review the unanswered questions or complete this application manually.'),
    'option_mismatch': ('The employer’s choices need review', 'Choose an exact answer in the question queue if one is available.'),
    'discovery_source_choice_review': ('The job source needs your answer', 'Choose the employer’s exact option for where you found this posting.'),
    'ambiguous_experience': ('Experience requirements need review', 'Read the official posting before deciding whether to apply manually.'),
    'citizenship_or_clearance_review': ('Citizenship or clearance needs review', 'Read the official requirement and use your own confirmed status.'),
    'graduation_window_review': ('Graduation requirements need review', 'Check the dates in the official posting before applying manually.'),
    'compensation_unknown': ('Compensation needs review', 'The posted compensation could not be verified against your minimum.'),
    'unsupported_form': ('This application needs manual completion', 'Open the official posting. The worker cannot safely operate this form yet.'),
    'unsupported_widget': ('An application field needs manual completion', 'Open the official posting and complete its unsupported field yourself.'),
    'multi_step_requires_adapter': ('This application flow needs manual completion', 'Open the official posting to complete the remaining steps yourself.'),
    'history_confirmation_required': ('Your education or work history needs confirmation', 'Confirm the exact history entry and dates from your own records. Resume text alone does not approve these fields.'),
    'history_changed': ('A confirmed history entry changed', 'Review the updated education or work entry, then choose Recheck before another unattempted application.'),
    'workday_transport_unverified': ('This Workday application flow needs validation', 'Authenticated saves, uploads and submission must be validated for this employer before automation can run. Complete manually while this flow is unavailable.'),
    'workday_session_unverified': ('Workday sign-in needs verification', 'Sign in as the applicant through the dedicated browser on the worker, then choose Recheck. A saved sign-in setting alone does not verify the session.'),
    'workday_identity_mismatch': ('Workday is signed in to another account', 'Sign out and use the confirmed applicant account in the dedicated worker browser, then choose Recheck.'),
    'workday_acceptance_unverified': ('This Workday flow needs its first confirmed application', 'Use the bounded commissioning command for one eligible job after its native flow has been validated. Scheduled applications stay disabled until a correlated employer receipt is recorded.'),
    'workday_package_incomplete': ('The Workday application review is incomplete', 'All saved steps, required answers and approved documents must be included before continuing. Complete manually or wait for an adapter correction.'),
    'workday_preparation_requires_draft': ('Local preparation needs an existing Workday draft', 'Preparation cannot create employer drafts. Use a reviewed commissioning flow or confirm an existing draft, then choose Recheck.'),
    'workday_unapproved_operation': ('Workday requested an unrecognized operation', 'The request was blocked. Complete manually or wait for this employer flow to be reviewed.'),
    'workday_schema_unreviewed': ('A Workday field or step needs review', 'The employer changed a field, option source or application step outside the reviewed flow. Complete that draft manually or wait for a supported adapter update.'),
    'workday_native_read_failed': ('Workday could not verify its saved state', 'Restore the dedicated employer sign-in, then read the same draft again. A failed read does not authorize repeating a save or submission.'),
    'workday_history_review_required': ('Employer application history needs reconciliation', 'Review the employer and local application records together before another attempt. Existing company limits and cooldowns still apply.'),
    'workday_readback_unavailable': ('Workday did not expose every approved saved field', 'Review the existing draft manually. The employer readback cannot prove every saved value, so the worker will not repeat that save or submit.'),
    'workday_submit_not_reserved': ('Workday submission was not authorized', 'No final request is allowed without the recorded approved application intent. Review this failure before continuing.'),
    'remote_draft_permission_required': ('Remote draft saves need permission', 'Review the remote-draft setting before allowing the employer to save application fields. This permission does not enable final submissions.'),
    'remote_draft_uncertain': ('The employer draft needs reconciliation', 'Read back and verify the existing saved draft before continuing. New answers or changed facts cannot authorize repeating an uncertain save.'),
    'browser_timeout': ('The application browser timed out before submitting', 'No application was sent. The worker retries this later; keep the computer awake and plugged in during scheduled runs.'),
    'browser_error': ('The application browser encountered a problem', 'Review the posting and recorded details. Uncertain submissions stay held.'),
    'document_tampered': ('Your stored PDF needs attention', 'Reimport the matching original PDF in Your facts to restore its private copy, then review the application before starting another batch.'),
    'model_budget_exhausted': ('Model allowance reached', 'A fresh allowance can resume model-only work. Missing personal answers remain held until their supporting information changes.'),
    'confirmation_missing': ('Employer confirmation is missing', 'Review the employer result and saved application history. A browser success value alone does not count as a completed application.'),
    'stale_writing_context': ('A saved written answer is being refreshed', 'The worker rewrites it from your current sources on the next attempt.'),
    'missing_answers': ('Some answers are needed', 'Answer them under Needs you, or once for every employer under Your facts → Add context.'),
    'posting_fetch_failed': ('The posting did not load', 'The worker retries this later.'),
    'posting_details_required': ('Employer posting details are needed', 'The worker must read the official role before judging eligibility or relevance. Metadata-only listings do not count as application attempts.'),
    'navigation_failed': ('The posting did not load', 'The worker retries this later.'),
    'unexpected_redirect': ('The employer moved this application to its own site', 'Open the posting and apply there.'),
    'posting_changed_review': ('The posting changed', 'Review the official posting before applying.'),
    'provider_timeout': ('The model did not answer in time', 'The worker retries this later. Raise the model timeout if it keeps happening.'),
    'provider_error': ('The model request failed', 'The worker retries this later. Check Model connection if it keeps happening.'),
    'ashby_draft_save_failed': ('Ashby draft save needs review', 'No final submission was attempted. A save may have reached the employer without confirmation; review the employer draft before any further write. The app will not retry automatically.'),
    'ashby_draft_uncertain': ('Ashby draft needs review', 'An interrupted draft write may have reached the employer. The app will not retry automatically, and it cannot currently read back and reconcile this guest draft.'),
    'ashby_draft_unsupported': ('This employer form needs adapter review', 'The field-save protocol could not be verified. Complete manually or wait for a compatible adapter update.'),
    'provider_invalid_output': ('The model returned an unusable answer', 'The worker retries this later.'),
    'writing_unsupported': ('A written answer did not pass its source check', 'Add confirmed source material covering the requested details or approve an exact answer. Unchanged sources are held for review.'),
    'unknown_prefilled_value': ('The form had an unexpected prefilled value', 'Review the posting before applying manually.'),
    'provider_unavailable': ('The model connection needs attention', 'Open Model connection and check installation, login, or the saved API key.'),
    'cover_letter_not_enabled': ('A cover letter is required', 'Add reviewed writing sources and enable tailored writing and cover letters in Preferences, or apply manually.'),
    'company_uncertain': ('An earlier company submission is uncertain', 'Verify the earlier outcome before submitting another application to this company.'),
    'company_submission_rejected': ('An earlier company submission was rejected', 'Complete manually or review the earlier rejected submission before another application to this company.'),
    'company_verification_pending': ('An earlier company application needs verification', 'Complete the earlier email verification before another application to this company.'),
}
STATUS_LABELS = {'manually_applied': 'Applied manually', 'skipped': 'Don’t apply', 'confirmed': 'Submitted', 'discovered': 'Ready to evaluate', 'blocked': 'Needs action',
                 'unknown': 'Uncertain', 'awaiting_verification': 'Check email', 'prepared': 'Prepared',
                 'submitting': 'Submitting', 'rejected': 'Not a match', 'routed': 'Employer application found'}


def reason_code(reason):
    return (reason or '').partition(':')[0].strip()


def job_display(job):
    status = job['status']; code = reason_code(job.get('reason', ''))
    display_status = status
    if status == 'blocked':
        if code in NOT_MATCH_REASONS: display_status = 'not_match'
        elif code in WAIT_REASONS: display_status = 'waiting'
    label = {'not_match': 'Not a match', 'waiting': 'Limit active'}.get(display_status, STATUS_LABELS.get(status, status.replace('_', ' ')))
    reason_label, step = REASON_GUIDANCE.get(code, (code.replace('_', ' ').capitalize(), 'Review the recorded details and the official posting.')) if code else ('', '')
    return {'display_status': display_status, 'status_label': label, 'reason_label': reason_label,
            'next_step': step, 'requires_attention': status in ('unknown', 'awaiting_verification') or status == 'blocked' and code not in QUIET_REASONS}


def attention_sql(alias='j'):
    """The SQL equivalent of requires_attention, with reasons supplied as parameters."""
    code = f"TRIM(SUBSTR({alias}.reason,1,CASE WHEN INSTR({alias}.reason,':')>0 THEN INSTR({alias}.reason,':')-1 ELSE LENGTH({alias}.reason) END))"
    reasons = tuple(sorted(QUIET_REASONS))
    placeholders = ','.join('?' for _ in reasons)
    return (f"({alias}.status IN ('unknown','awaiting_verification') OR ({alias}.status='blocked' AND {code} NOT IN ({placeholders})))", reasons)


def actionable_question_sql(alias='q', allowed_ats=()):
    """Applicant questions for jobs that can still reach their saved form."""
    code="TRIM(SUBSTR(excluded.reason,1,CASE WHEN INSTR(excluded.reason,':')>0 THEN INSTR(excluded.reason,':')-1 ELSE LENGTH(excluded.reason) END))"
    retry=tuple(sorted(QUESTION_RETRY_REASONS)); held=tuple(sorted(QUESTION_HOLD_REASONS))
    placeholders=lambda values: ','.join('?' for _ in values)
    hosts={
        'ashby':"excluded.host='jobs.ashbyhq.com'",
        'greenhouse':"excluded.host LIKE '%.greenhouse.io'",
        'lever':"excluded.host IN ('jobs.lever.co','jobs.eu.lever.co')",
        'workday':"excluded.host LIKE '%.myworkdayjobs.com'",
        'icims':"(excluded.host LIKE '%.icims.com' OR excluded.host='careers.amd.com')",
    }
    if 'other' in allowed_ats:
        hosts['other']='NOT ('+' OR '.join(hosts.values())+')'
    scope=[hosts[name] for name in allowed_ats if name in hosts]
    outside=' OR NOT ('+' OR '.join(scope)+')' if scope else ''
    return (f"""{alias}.resolved=0 AND {alias}.reason NOT IN ({placeholders(retry)})
        AND {alias}.job_id NOT IN (SELECT job_id FROM job_decisions)
        AND NOT EXISTS(SELECT 1 FROM jobs excluded WHERE excluded.id={alias}.job_id AND (
            excluded.status NOT IN ('discovered','blocked') OR
            (excluded.status='blocked' AND {code} NOT IN ({placeholders(held)})){outside}))""",(*retry,*held))
