from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from .store import Store,worker_lock
from .util import Blocked

REPO=Path(__file__).resolve().parent.parent
LEGACY_ROOT=Path.home()/'.local/share/please-hire-me'
# The managed local deployment keeps the live ledger here; prefer it so a bare
# `hireme status` reads the history the scheduled worker writes.
MANAGED_ROOT=Path.home()/'.local/share/please-hire-me-local/applicant'


def default_root():
    configured=os.environ.get('HIREME_DATA_DIR')
    if configured:return Path(configured).expanduser()
    if (MANAGED_ROOT/'ledger.sqlite3').is_file():return MANAGED_ROOT
    return LEGACY_ROOT


DEFAULT_ROOT=default_root()


def dashboard_port(value):
    try: port=int(value)
    except ValueError: raise argparse.ArgumentTypeError('Choose a port between 1 and 65535') from None
    if not 1<=port<=65535: raise argparse.ArgumentTypeError('Choose a port between 1 and 65535')
    return port


def main(argv=None):
    parser=argparse.ArgumentParser(description='Automatic job applications with verified facts')
    parser.add_argument('--data-dir',type=Path,default=DEFAULT_ROOT)
    sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('open-dashboard');p.add_argument('--port',type=dashboard_port,default=8766)
    p=sub.add_parser('demo',help='Explore a disposable, read-only sample workspace');p.add_argument('--port',type=dashboard_port,default=8767);p.add_argument('--open',action='store_true',help='Open the preview in your default browser')
    p=sub.add_parser('export-ledger',help='Save job metadata as a CSV spreadsheet');p.add_argument('path',type=Path)
    p=sub.add_parser('dashboard');p.add_argument('--port',type=dashboard_port,default=8766);p.add_argument('--open',action='store_true',help='Open the workspace in your default browser');p.add_argument('--hide-token',action='store_true',help=argparse.SUPPRESS)
    p=sub.add_parser('doctor',help='Check local setup without sending applications');p.add_argument('--verify-login',action='store_true');p.add_argument('--json',action='store_true')
    p=sub.add_parser('release-check',help='Read a private release snapshot without initializing or changing applicant history')
    p.add_argument('--expected-revision');p.add_argument('--require-paused',action='store_true');p.add_argument('--require-scheduler',action='store_true');p.add_argument('--output',type=Path)
    p.add_argument('--json',action='store_true',help='Output JSON (the default)')
    p=sub.add_parser('health',help='Check operational health without application writes or inference')
    p.add_argument('--record',action='store_true');p.add_argument('--json',action='store_true')
    p.add_argument('--port',type=dashboard_port,default=None,help='Local dashboard port (default: the port the dashboard last bound, else 8766)')
    sub.add_parser('remote-ops',help='Restricted SSH operations for the backup monitor')
    p=sub.add_parser('backup-agent',help='Monitor a Pi and retain verified encrypted backups on this Mac')
    p.add_argument('action',choices=['run','install']);p.add_argument('config',type=Path)
    p.add_argument('--force',action='store_true',help='Take a new backup during this check')
    p=sub.add_parser('workday',help='Inspect or commission an exact reviewed Workday flow')
    actions=p.add_subparsers(dest='action',required=True)
    status=actions.add_parser('status',help='Read capability evidence without changing applicant history')
    status.add_argument('--tenant',choices=['nvidia','salesforce','intel','arrowstreetcapital','gresearch'])
    status.add_argument('--json',action='store_true',help='Output JSON (the default)')
    for action in ('commission','reconcile'):
        command=actions.add_parser(action,help='Commission one eligible job' if action=='commission' else 'Read back one held draft without retrying submission')
        command.add_argument('--job-id',required=True)
        command.add_argument('--json',action='store_true',help='Output JSON (the default)')
    sub.add_parser('model-probe',help='Make one synthetic structured inference request; consumes model allowance')
    p=sub.add_parser('import-material');p.add_argument('path',type=Path);p.add_argument('--kind',choices=['writing_sample','cover_letter','context'],required=True)
    p=sub.add_parser('import-resume');p.add_argument('path',type=Path)
    document=p.add_mutually_exclusive_group()
    document.add_argument('--transcript',action='store_const',const='transcript',dest='document_kind',default='resume')
    document.add_argument('--research',action='store_const',const='research_resume',dest='document_kind',
                          help='Use this résumé as the tailoring reference for research roles')
    p=sub.add_parser('gmail');p.add_argument('action',choices=['import-client','connect','status','check','sync-feedback','scan-applications','receipt-candidates','disconnect']);p.add_argument('path',type=Path,nargs='?')
    p.add_argument('--cursor',default='',help='Continue a read-only receipt-candidate page')
    p.add_argument('--company',help='Limit a past-application scan to one company');p.add_argument('--restart',action='store_true',help='Restart a past-application scan across all matching historical mail')
    p=sub.add_parser('backup');p.add_argument('path',type=Path)
    sub.add_parser('backup-stream',help='Stream a consistent history ZIP to stdout for an encrypted off-device backup')
    p=sub.add_parser('restore');p.add_argument('path',type=Path)
    p=sub.add_parser('account-vault');p.add_argument('action',choices=['export','import']);p.add_argument('path',type=Path)
    p=sub.add_parser('workday-account',help='Configure private credentials for autonomous Workday accounts')
    p.add_argument('action',choices=['set-password','status','disable'])
    p.add_argument('--accept-account-terms',action='store_true',help='Authorize necessary employer account creation and privacy terms')
    p=sub.add_parser('pi');p.add_argument('action',choices=['configure','preflight','units','install']);p.add_argument('--directory',type=Path)
    p=sub.add_parser('resume-style',help='Show, preview or measure the resume and letter style')
    p.add_argument('action',choices=['show','preview','measure']);p.add_argument('--template',choices=['ats','modern','compact'])
    p.add_argument('--reference',type=Path);p.add_argument('--output',type=Path)
    p=sub.add_parser('capabilities',help='Show the evidence-backed ATS capability matrix');p.add_argument('--markdown',action='store_true')
    p=sub.add_parser('reports');p.add_argument('action',choices=['status','flush','preview','requeue']);p.add_argument('--id');p.add_argument('--output',type=Path)
    sub.add_parser('resume-candidates')
    p=sub.add_parser('run');p.add_argument('--no-discovery',action='store_true');p.add_argument('--prepare-only',action='store_true');p.add_argument('--limit',type=int);p.add_argument('--max-attempts',type=int);p.add_argument('--job-id',action='append',default=[])
    p.add_argument('--wait-for-answers',type=int,default=0,metavar='SECONDS',
                   help='Keep one selected Workday session open for dashboard answers (up to 900 seconds)')
    sub.add_parser('daemon')
    p=sub.add_parser('discover');p.add_argument('--source',choices=['all','delta','portal','list'],default='all');p.add_argument('--ats');p.add_argument('--limit',type=int)
    p=sub.add_parser('schedule');p.add_argument('action',choices=['install','uninstall','status'],default='status',nargs='?')
    p=sub.add_parser('duplicate');p.add_argument('company');p.add_argument('req',nargs='?')
    p=sub.add_parser('ashby-fields');p.add_argument('slug');p.add_argument('req')
    p=sub.add_parser('import-tracker');p.add_argument('path',type=Path)
    sub.add_parser('status')
    sub.add_parser('pause');sub.add_parser('resume')
    sub.add_parser('recover',help='Recover interrupted worker records and remain paused')
    p=sub.add_parser('reconcile-attempts',help='Audit retained unknown outcomes without retrying applications')
    p.add_argument('--ats',action='append',choices=['lever','ashby','greenhouse','workday','other'])
    p.add_argument('--scan-mail',action='store_true');p.add_argument('--output',type=Path)
    p=sub.add_parser('revalidate-holds',help='Refresh held postings without submitting or replaying uncertain drafts')
    p.add_argument('--ats',action='append',choices=['lever','ashby','greenhouse','workday']);p.add_argument('--output',type=Path)
    p.add_argument('--prepare',action='store_true',help='Re-extract and verify current forms without final submission')
    p=sub.add_parser('rollout',help='Commission a staged Lever/Ashby/Greenhouse/Workday rollout against this installed code')
    p.add_argument('stage',choices=['dry_run','controlled','restricted'])
    p=sub.add_parser('retry-not-submitted');p.add_argument('application_id');p.add_argument('--note',required=True);p.add_argument('--approved-package',type=Path)
    p=sub.add_parser('renew-retry');p.add_argument('application_id');p.add_argument('--note',required=True);p.add_argument('--approved-package',type=Path,required=True)
    p=sub.add_parser('login');p.add_argument('url')
    p=sub.add_parser('connection',help='Manage an optional job-platform connection on this machine')
    p.add_argument('platform',choices=['handshake','workatastartup'])
    p.add_argument('action',choices=['connect','check','status','disconnect','discover','inspect'])
    p.add_argument('--job-id',help='Saved platform job to inspect for an external ATS application')
    p=sub.add_parser('import-legacy');p.add_argument('path',type=Path,default=REPO,nargs='?')
    args=parser.parse_args(argv)
    if args.command=='connection' and args.action=='inspect' and not args.job_id:
        parser.error('connection inspect requires --job-id')
    os.umask(0o077)
    if args.command=='backup-agent':
        from .backup_agent import run_agent,install_agent
        try:
            result=install_agent(args.config,REPO) if args.action=='install' else run_agent(args.config,force=args.force)
            print(json.dumps({'ready':result.get('ready',True),'failures':result.get('failures',[]),
                              'backup_verified_at':(result.get('last_backup') or {}).get('verified_at'),
                              'installed':result.get('installed',False)}))
            return 0 if result.get('ready',True) else 1
        except (OSError,ValueError,Blocked,subprocess.SubprocessError):
            print('Operations setup failed. Check private configuration, key permissions and SSH access.',file=sys.stderr)
            return 2
    if args.command=='health':
        from .health import check_health,record_health
        result=check_health(args.data_dir,dashboard_port=args.port)
        if args.record:record_health(args.data_dir,result)
        print(json.dumps(result,indent=2,sort_keys=True))
        return 0 if result['ready'] else 1
    if args.command=='remote-ops':
        from .remote_ops import execute
        try:return execute(args.data_dir,os.environ.get('SSH_ORIGINAL_COMMAND',''))
        except Exception:
            print('Remote operation failed. Inspect private worker health; no automatic application retry was requested.',file=sys.stderr)
            return 2
    if args.command=='release-check':
        from .release_check import check_release,write_report
        try:
            result=check_release(args.data_dir,REPO,expected_revision=args.expected_revision,
                                 require_paused=args.require_paused,require_scheduler=args.require_scheduler)
            if args.output is not None:write_report(args.output,result)
        except (OSError,ValueError):
            print('Release evidence could not be saved. Use a complete revision and a new file in an existing private directory.',file=sys.stderr)
            return 2
        print(json.dumps(result,indent=2,sort_keys=True))
        return 0 if result['ready'] else 1
    if args.command=='workday' and args.action=='status':
        from .release_check import ReadOnlyLedger
        from .workday import status as workday_status
        import sqlite3
        view=None
        try:
            view=ReadOnlyLedger(args.data_dir)
            result=workday_status(view)
            if args.tenant:
                from .portals import WORKDAY
                host=next(row[4] for row in WORKDAY if row[1]==args.tenant)
                result={**result,'tenants':[row for row in result['tenants'] if row['host']==host]}
            print(json.dumps(result,indent=2,sort_keys=True))
            return 0
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
            print('Workday evidence could not be read. Applicant history was not initialized or repaired.',file=sys.stderr)
            return 2
        finally:
            if view is not None:view.close()
    if args.command=='demo':
        from .demo import run
        try:run(REPO,args.port,open_browser=args.open);return 0
        except OSError as error:
            print(f'Could not open the sample workspace on port {args.port}: {error.strerror}. Choose another port with --port.',file=sys.stderr);return 2
    if args.command=='restore':
        from .backup import restore_backup
        try:print(json.dumps(restore_backup(args.path,args.data_dir.expanduser().absolute())));return 0
        except ValueError as e:print(str(e),file=sys.stderr);return 2
    store=Store(args.data_dir.expanduser().absolute())
    try:
        if args.command=='model-probe':
            from .provider import ManagedProvider
            schema={'type':'object','additionalProperties':False,'required':['ok'],'properties':{'ok':{'type':'boolean','const':True}}}
            ManagedProvider(store,store.settings()['model_timeout_seconds']).request('Return exactly the synthetic schema response with ok true. Do not use any tools or personal information.',{'synthetic':True},schema)
            print(json.dumps({'structured_inference':True,'provider':store.settings()['provider'],'model':store.settings()['provider_model'],'effort':store.settings()['model_effort']}))
            return 0
        if args.command=='dashboard':
            from .server import serve
            store.close()
            try:serve(args.data_dir.expanduser().absolute(),REPO,args.port,open_browser=args.open,hide_token=args.hide_token)
            except OSError as error:
                print(f'Could not open the dashboard on port {args.port}: {error.strerror}. Choose another port with --port.',file=sys.stderr);return 2
            return 0
        if args.command=='doctor':
            from .doctor import diagnose,format_report
            result=diagnose(store,args.verify_login)
            print(json.dumps(result,indent=2) if args.json else format_report(result))
            return 0 if result['ready'] else 1
        elif args.command=='import-resume':
            from .onboarding import import_resume
            r=import_resume(store,args.path.expanduser(),args.document_kind)
            result={'imported':r['hash'],'candidate_fields':sorted(r['candidates'])}
            if args.document_kind=='research_resume':result['usage']='Tailored research applications'
            else:result['next']='Confirm facts and finish setup in the dashboard'
            print(json.dumps(result))
        elif args.command=='resume-candidates':
            from .onboarding import model_candidates
            from .provider import ManagedProvider
            print(json.dumps(model_candidates(store,ManagedProvider(store,store.settings()['model_timeout_seconds']))))
        elif args.command=='export-ledger':
            from .ledger import export_csv
            path=args.path.expanduser()
            try:
                with path.open('xb') as output:output.write(export_csv(store))
            except FileExistsError:raise ValueError('Choose a new export filename; existing files are not overwritten')
            print('Application ledger exported to '+str(path))
        elif args.command=='backup':
            from .backup import create_backup
            print(json.dumps(create_backup(store,args.path)))
        elif args.command=='backup-stream':
            from .remote_ops import stream_backup
            stream_backup(store,sys.stdout.buffer)
        elif args.command=='workday-account':
            from . import workday_account_policy
            if args.action=='set-password':
                import getpass
                if not sys.stdin.isatty():raise ValueError('Use an interactive terminal to enter the account password privately')
                password=getpass.getpass('Workday account password: ')
                confirmation=getpass.getpass('Confirm password: ')
                result=workday_account_policy.configure(store,password,confirmation,accept_account_terms=args.accept_account_terms)
            elif args.action=='disable':result=workday_account_policy.disable(store)
            else:result=workday_account_policy.status(store)
            print(json.dumps(result))
        elif args.command=='account-vault':
            import getpass
            from .account_transfer import export_accounts,import_accounts
            if not sys.stdin.isatty():raise ValueError('Use an interactive terminal for the transfer passphrase')
            phrase=getpass.getpass('Credential-transfer passphrase: ')
            if args.action=='export':
                if phrase!=getpass.getpass('Confirm passphrase: '):raise ValueError('Passphrases do not match')
                result=export_accounts(store,args.path.expanduser(),phrase)
            else:result=import_accounts(store,args.path.expanduser(),phrase)
            print(json.dumps(result))
        elif args.command=='rollout':
            from .rollout import commission
            with worker_lock(store.root),worker_lock(store.root,'browser'):
                print(json.dumps(commission(store,args.stage)))
        elif args.command=='revalidate-holds':
            from .queue_review import revalidate
            from .util import atomic_json
            with worker_lock(store.root),worker_lock(store.root,'browser'):
                report=revalidate(store,ats=args.ats or ('lever','ashby'))
                if args.output:atomic_json(args.output,report)
            if args.prepare:
                from .queue_review import prepare_review
                try:prepare_review(store,REPO,report)
                finally:
                    if args.output:atomic_json(args.output,report)
            print(json.dumps({'counts':report['counts'],'forms_pending':report['forms_pending'],'forms_prepared':report.get('forms_prepared',0)}))
        elif args.command=='reconcile-attempts':
            from .application_evidence import reconcile_unknowns
            from .util import atomic_json
            with worker_lock(store.root),worker_lock(store.root,'browser'):
                report=reconcile_unknowns(store,ats=args.ats,scan_mail=args.scan_mail)
                if args.output:atomic_json(args.output,report)
            print(json.dumps({'counts':report['counts'],'output':str(args.output) if args.output else None,
                             'attempts':[{'attempt_id':a['attempt_id'],'ats':a['ats'],'status':a['status'],'reason':a['reason']} for a in report['attempts']]}))
        elif args.command=='open-dashboard':
            import webbrowser
            from .server import dashboard_url
            if not webbrowser.open(dashboard_url(store.root,args.port)):raise ValueError('Open the dashboard from a desktop terminal on the computer running this installation')
        elif args.command=='workday':
            from .workday import commission,reconcile
            result=(commission if args.action=='commission' else reconcile)(store,REPO,args.job_id)
            print(json.dumps(result,indent=2,sort_keys=True))
        elif args.command=='pi':
            from . import pi
            if args.action=='configure':result=pi.configure(store)
            elif args.action=='preflight':result=pi.preflight(store)
            elif args.action=='install':
                with worker_lock(store.root):
                    try:
                        result=pi.install(store,REPO,args.directory,enable=True)
                    except (OSError,subprocess.SubprocessError) as error:
                        raise ValueError('Pi service installation failed. Check systemctl --user status and hireme schedule status.') from error
            else:result=pi.install(store,REPO,args.directory)
            print(json.dumps(result,indent=2))
        elif args.command=='resume-style':
            from .resume_styles import style_from_reference,validate_style
            if args.action=='show':print(json.dumps(validate_style(store.settings()['resume_style']),indent=2))
            elif args.action=='measure':
                # Prints measurements only. Save them from the dashboard after previewing.
                if not args.reference or args.reference.is_symlink() or not args.reference.is_file():parser.error('resume-style measure needs --reference FILE.pdf')
                style,notes=style_from_reference(args.reference.read_bytes())
                print(json.dumps({'style':style,'notes':notes},indent=2))
            else:
                from .tailored_resumes import preview
                from .util import write_private_blob
                if not args.output or args.output.exists() or args.output.is_symlink():parser.error('resume-style preview needs a new --output FILE.pdf')
                rendered=preview(store,{'template':args.template} if args.template else None)
                write_private_blob(args.output,rendered['data'])
                print(json.dumps({'output':str(args.output),'sample_text':rendered['sample'],'pages':rendered['pages']}))
        elif args.command=='capabilities':
            from .capabilities import matrix,markdown
            print(markdown() if args.markdown else json.dumps(matrix(store),indent=2))
        elif args.command=='reports':
            from .reports import report_status,flush_reports,preview_report,requeue_report
            if args.action=='preview':
                # Renders the saved report locally. Nothing is sent.
                preview=preview_report(store,args.id)
                if not args.output:parser.error('reports preview needs --output FILE.html')
                if args.output.exists() or args.output.is_symlink():parser.error('Choose a new output file')
                from .util import write_private_blob
                write_private_blob(args.output,(preview['html'] or '<pre>'+__import__('html').escape(preview['text'])+'</pre>').encode())
                print(json.dumps({'id':preview['id'],'subject':preview['subject'],'output':str(args.output),'html':bool(preview['html'])}))
            elif args.action=='requeue':
                if not args.id:parser.error('reports requeue needs --id REPORT_ID')
                print(json.dumps(requeue_report(store,args.id)))
            else:print(json.dumps(report_status(store) if args.action=='status' else flush_reports(store)))
        elif args.command=='gmail':
            from . import gmail
            if args.action=='import-client':
                if not args.path:raise ValueError('Provide the Google Desktop OAuth client JSON path')
                gmail.import_client(store,args.path);print('Google OAuth client stored privately')
            elif args.action=='connect':print(json.dumps(gmail.connect(store)))
            elif args.action=='status':print(json.dumps(gmail.status(store)))
            elif args.action=='check':print(json.dumps(gmail.check_connection(store)))
            elif args.action=='sync-feedback':
                from .recruiting_feedback import sync
                print(json.dumps(sync(store)))
            elif args.action=='scan-applications':
                from .prior_applications import scan
                print(json.dumps(scan(store,company=args.company,restart=args.restart)))
            elif args.action=='receipt-candidates':
                from .receipt_reconciliation import scan_candidates
                print(json.dumps(scan_candidates(store,cursor=args.cursor)))
            else:gmail.disconnect(store);print('Local Gmail credentials removed; revoke access in your Google account if desired')
        elif args.command=='import-material':
            from .materials import import_material
            if args.path.is_symlink() or not args.path.is_file():raise ValueError('Choose a regular source file')
            if args.path.stat().st_size>20*1024*1024:raise ValueError('Source exceeds 20 MiB')
            print(json.dumps(import_material(store,args.path.read_bytes(),args.path.name,args.kind)))
        elif args.command=='run':
            from .worker import cycle
            if args.limit is not None and not 1<=args.limit<=50:raise ValueError('Limit must be 1–50')
            if args.max_attempts is not None and not 1<=args.max_attempts<=50:raise ValueError('Attempts must be 1–50')
            if args.job_id and any(not store.db.execute('SELECT 1 FROM jobs WHERE id=?',(jid,)).fetchone() for jid in args.job_id):raise ValueError('Unknown job ID')
            if args.wait_for_answers:
                if (not 1<=args.wait_for_answers<=900 or len(args.job_id)!=1
                        or not args.no_discovery or args.prepare_only):
                    raise ValueError('Choose 1–900 seconds and one live posting with --no-discovery')
                from .application_evidence import ats_for
                url=store.db.execute('SELECT url FROM jobs WHERE id=?',(args.job_id[0],)).fetchone()[0]
                if ats_for(url)!='workday':raise ValueError('Waiting for answers is available for a selected Workday posting')
                store.workday_answer_wait_seconds=args.wait_for_answers
                store.workday_answer_wait_notice=lambda count:print(
                    f'Workday is waiting for {count} answer(s) in the local dashboard.',file=sys.stderr,flush=True)
            print(json.dumps(cycle(store,REPO,not args.no_discovery,not args.prepare_only,args.limit,max_attempts=args.max_attempts,job_ids=set(args.job_id))))
        elif args.command=='daemon':
            from .worker import daemon
            daemon(store,REPO)
        elif args.command=='discover':
            from .discovery import sweep_boards,sweep_lists,sweep_portals
            with worker_lock(store.root):
                if args.source in ('all','list'):sweep_lists(store)
                if args.source in ('all','portal'):sweep_portals(store)
                if args.source in ('all','delta'):sweep_boards(store,REPO,args.ats.split(',') if args.ats else None,args.limit)
            print(json.dumps({'jobs':store.db.execute('SELECT count(*) FROM jobs').fetchone()[0]}))
        elif args.command=='schedule':
            from . import scheduler
            if args.action=='install':print(scheduler.apply_saved_interval(store,REPO)['location'])
            elif args.action=='uninstall':scheduler.uninstall(store=store);print('Worker schedule removed')
            else:print(json.dumps(scheduler.status(store)))
        elif args.command=='duplicate':
            ck=store.company(args.company)
            rows=[{key:r[key] for key in ('id','state','created','attempted')} for r in store.application_history() if ck in r['company_keys']]
            blocked=ck in {store.company(x) for x in store.settings()['skip_companies']+store.settings()['interview_companies']}
            print(json.dumps({'company':ck,'blocked':blocked,'applications':rows}))
            return 3 if blocked else 1 if rows else 0
        elif args.command=='ashby-fields':
            import re
            from .net import Network
            if not re.fullmatch(r'[A-Za-z0-9._-]{1,100}',args.slug) or not re.fullmatch(r'[A-Za-z0-9-]{1,100}',args.req):raise ValueError('Invalid slug or req')
            query='query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) { jobPosting(organizationHostedJobsPageName: $organizationHostedJobsPageName, jobPostingId: $jobPostingId) { applicationForm { sections { title fieldEntries { field isRequired } } } } }'
            result=Network().json('https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting',{'operationName':'ApiJobPosting','variables':{'organizationHostedJobsPageName':args.slug,'jobPostingId':args.req},'query':query})
            print(json.dumps(result))
        elif args.command=='import-tracker':
            import re
            if args.path.is_symlink() or not args.path.is_file():raise ValueError('Tracker must be a readable regular file')
            companies=[m.group(1).strip() for m in re.finditer(r'\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]',args.path.read_text())]
            if not companies:raise ValueError('No wikilinked companies found; nothing was changed')
            store.update_settings({'interview_companies':sorted(set(store.settings()['interview_companies'])|set(companies))})
            print(json.dumps({'blocked_companies':companies}))
        elif args.command=='status':
            print(json.dumps({'missing_setup':store.missing_setup(),'settings':store.settings(),'runs':store.snapshot(include_packages=False)['runs']},indent=2))
        elif args.command=='recover':
            from .recovery import recover_interrupted
            print(recover_interrupted(store)['message'])
        elif args.command in ('pause','resume'):store.update_settings({'live_enabled':args.command=='resume'});print(args.command)
        elif args.command=='retry-not-submitted':
            package=None
            if args.approved_package:
                path=args.approved_package
                if path.is_symlink() or not path.is_file() or path.stat().st_size>2*1024*1024:raise ValueError('Choose a private reviewed application package JSON up to 2 MiB')
                package=json.loads(path.read_text())
            print(json.dumps({'job_id':store.retry_not_submitted(args.application_id,args.note,package)}))
        elif args.command=='renew-retry':
            path=args.approved_package
            if path.is_symlink() or not path.is_file() or path.stat().st_size>2*1024*1024:raise ValueError('Choose a private reviewed application package JSON up to 2 MiB')
            print(json.dumps({'job_id':store.renew_retry_authorization(args.application_id,args.note,json.loads(path.read_text()))}))
        elif args.command=='login':
            from .discovery import ATS_HOSTS,PORTAL_HOSTS
            from .util import canonical_url,public_host
            from urllib.parse import urlsplit
            url=canonical_url(args.url);host=urlsplit(url).hostname
            from .workday_site import is_workday_url
            if (host not in ATS_HOSTS|PORTAL_HOSTS and not is_workday_url(url)) or not public_host(host):raise ValueError('Unapproved portal')
            from patchright.sync_api import sync_playwright
            with worker_lock(store.root,'browser'),sync_playwright() as p:
                from .util import private_dir
                channel=store.settings()['browser_channel']
                browser_options={'channel':'chrome'} if channel=='chrome' else {}
                if channel=='system-chromium':
                    import shutil
                    executable=shutil.which('chromium') or shutil.which('chromium-browser')
                    if not executable:raise ValueError('Install system Chromium first')
                    browser_options={'executable_path':executable}
                ctx=p.chromium.launch_persistent_context(str(private_dir(store.root/'browser')),headless=False,
                     **browser_options,accept_downloads=False)
                page=ctx.pages[0] if ctx.pages else ctx.new_page();page.goto(url)
                print('Sign in yourself in the dedicated browser. Press Enter here when finished.')
                try:
                    input()
                    from .workday_profiles import NVIDIA
                    if host==NVIDIA:
                        from .workday_sessions import read_profile,capture
                        capture(store,ctx,read_profile(page))
                finally:ctx.close()
            from .browser_login import login_completed
            login_completed(store,host)
        elif args.command=='connection':
            from . import platform_connections as pc
            if args.action=='status':result=pc.status(store,args.platform)
            elif args.action=='inspect':result=pc.inspect_listing(store,args.platform,args.job_id)
            elif args.action=='discover':
                with worker_lock(store.root),worker_lock(store.root,'browser'):
                    result=pc.discover(store,args.platform)
            else:result=getattr(pc,args.action)(store,args.platform)
            print(json.dumps(result,indent=2))
        elif args.command=='import-legacy':
            # Legacy personal profile is a proposal. Historical application records block resubmission.
            from .migration import import_legacy
            print(json.dumps(import_legacy(store,args.path)))
    except (Blocked,ValueError) as e:
        print(str(e),file=sys.stderr)
        # A deliberate pause is a normal scheduled stop, including a pause
        # during a batch. Other holds and setup errors still fail the command.
        if args.command=='run' and isinstance(e,Blocked) and e.reason=='paused':return 0
        return 2
    finally:
        try:store.close()
        except Exception:pass
    return 0
