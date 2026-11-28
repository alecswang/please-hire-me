from __future__ import annotations

import json
import secrets
import re
import shlex
import sys
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from socketserver import TCPServer
from pathlib import Path
from urllib.parse import parse_qs,urlsplit,unquote

from .config import BOOLEANS,FACTS,REQUIRED
from .store import Store
from .util import private_dir,atomic_json,Blocked

MAX_BODY=21*1024*1024
REQUEST_TIMEOUT=30
UPLOAD_PATHS={'/api/resume','/api/transcript','/api/gmail-client','/api/material-upload','/api/resume-style-reference',
              '/api/posting-import-preview','/api/posting-import'}


class LoopbackHTTPServer(ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer resolves even a numeric loopback address. A stalled system
        # resolver must not prevent access to the private local workspace.
        TCPServer.server_bind(self)
        self.server_name,self.server_port=self.server_address[:2]


class HistoryConflict(ValueError):
    pass


def _history_entries(store):
    """Expose the editable record without its duplicate internal JSON payload."""
    return [{key: row[key] for key in ('id','kind','values','source','confirmed','revision','created','updated')}
            for row in store.history_entries(confirmed_only=False)]


def _change_history(store,data,withdraw=False):
    allowed={'id','revision'} if withdraw else {'id','revision','kind','values','source','confirmed'}
    if not isinstance(data,dict) or set(data)-allowed:
        raise ValueError('Provide one education or employment entry')
    revision=data.get('revision')
    if type(revision) is not int or revision<0:
        raise ValueError('Refresh the history entry before saving')
    entry_id=data.get('id')
    if entry_id is not None and (not isinstance(entry_id,str) or not re.fullmatch(r'[a-f0-9]{32}',entry_id)):
        raise ValueError('Invalid history entry identity')
    if withdraw and not entry_id:
        raise ValueError('Choose an existing history entry')
    if not withdraw and (data.get('confirmed') is not True or not isinstance(data.get('kind'),str)):
        raise ValueError('Review and confirm this entry before saving')
    with store.transaction():
        old=store.db.execute('SELECT kind,revision FROM confirmed_history WHERE id=?',(entry_id,)).fetchone() if entry_id else None
        if entry_id and not old:
            raise ValueError('History entry not found; refresh before editing')
        if revision!=(old['revision'] if old else 0):
            raise HistoryConflict('This entry changed in another window. Discard this draft and reopen the saved entry before editing.')
        if withdraw:
            store.withdraw_history_entry(entry_id)
        else:
            store.put_history_entry(data['kind'],data.get('values'),source=data.get('source'),confirmed=True,entry_id=entry_id)
    return {'saved':not withdraw,'withdrawn':withdraw,'history':_history_entries(store)}


def _action_failure(error, discovery_only=False):
    if isinstance(error, Blocked) and error.reason == 'paused': return None
    if isinstance(error, Blocked) and error.reason == 'cycle_timeout':
        return 'Your last batch reached its time budget. Completed progress is saved. You can adjust the time budget in Preferences before starting another batch.'
    reason = error.reason.replace('_', ' ') if isinstance(error, Blocked) else {
        'PermissionError': 'access to a required local file was denied',
        'FileNotFoundError': 'a required local file was not found',
        'OSError': 'a local file could not be opened or closed',
        'RuntimeError': 'the worker could not start normally',
        'ValueError': 'its settings or local records could not be read',
    }.get(type(error).__name__, 'the worker encountered ' + type(error).__name__)
    action = 'opportunity search' if discovery_only else 'application batch'
    return f'Your last {action} stopped because {reason}. Review the recorded batch and setup checks before trying again.'


def dashboard_url(root,port=8766):
    path=private_dir(root/'config')/'dashboard-token.json'
    if path.is_symlink():raise ValueError('Unsafe dashboard token')
    if path.exists():
        token=json.loads(path.read_text()).get('token','')
        if not re.fullmatch(r'[A-Za-z0-9_-]{40,100}',token):raise ValueError('Invalid dashboard token file')
    else:
        token=secrets.token_urlsafe(32);atomic_json(path,{'token':token})
    return f'http://127.0.0.1:{port}/#token={token}'


def dashboard_startup_message(url,hide_token=False,root=None):
    if not hide_token:return f'Dashboard: {url}'
    origin=urlsplit(url)
    command=[sys.executable,'-I','-m','hireme']
    if root is not None:command.extend(['--data-dir',str(Path(root).expanduser().resolve())])
    command.extend(['open-dashboard','--port',str(origin.port or 8766)])
    return f'Dashboard is running at {origin.scheme}://{origin.netloc}/. Run: '+shlex.join(command)


def serve(root,repo,port=8766,token=None,demo=False,open_browser=False,hide_token=False):
    token=token or (secrets.token_urlsafe(32) if demo else dashboard_url(root,port).split('#token=',1)[1]); state={'running':False,'mode':None,'error':None,'lock':threading.Lock()}
    assets=Path(__file__).parent/'static'
    def start_cycle(discovery_only=False,preparation_only=False):
        generation=None
        if discovery_only or preparation_only:
            control=Store(root)
            try:
                with control.transaction():
                    if preparation_only:
                        if control.settings()['live_enabled']:raise ValueError('Pause automatic submissions before preparing drafts.')
                        if not control.settings()['onboarding_complete'] or control.missing_setup():raise ValueError('Finish Setup checklist before preparing drafts.')
                    generation=control.control_generation()
            finally:control.close()
        with state['lock']:
            if state['running']:raise ValueError('A dashboard-triggered run is already active')
            state['running']=True
            state['mode']='discovery' if discovery_only else 'prepare' if preparation_only else 'live'
            state['error']=None
        def run():
            worker=None;failure=None
            try:
                worker=Store(root)
                if discovery_only:
                    from .opportunity_search import find_opportunities
                    find_opportunities(worker,repo,requested_generation=generation)
                else:
                    from .worker import cycle
                    if preparation_only:cycle(worker,repo,live=False,requested_generation=generation)
                    else:cycle(worker,repo)
            except Exception as e:
                failure=_action_failure(e,discovery_only)
                if worker is not None and failure is not None:
                    try:worker.event('dashboard_run_failed','worker',{'type':type(e).__name__,'message':failure})
                    except Exception:pass
            finally:
                try:
                    if worker is not None:worker.close()
                except Exception as e:
                    failure=failure or _action_failure(e,discovery_only)
                finally:
                    with state['lock']:state['running']=False;state['mode']=None;state['error']=failure
        try:threading.Thread(target=run,name='hireme-dashboard-worker',daemon=True).start()
        except Exception as e:
            with state['lock']:state['running']=False;state['mode']=None;state['error']=_action_failure(e,discovery_only)
            raise

    class Handler(BaseHTTPRequestHandler):
        timeout=REQUEST_TIMEOUT  # Bound idle reads without timing out active uploads.
        def log_message(self,*args):pass  # URL capability and personal input must not enter access logs.
        def _valid_host(self):
            return len(self.headers.get_all('Host',[]))==1 and self.headers.get('Host') in (f'127.0.0.1:{port}',f'localhost:{port}')
        def _auth(self):
            origin=self.headers.get('Origin')
            return (self._valid_host() and len(self.headers.get_all('X-Hireme-Token',[]))==1
                    and len(self.headers.get_all('Origin',[]))<=1
                    and secrets.compare_digest(self.headers.get('X-Hireme-Token','').encode('utf-8'),token.encode('utf-8'))
                    and origin in (None,f'http://127.0.0.1:{port}',f'http://localhost:{port}'))
        def _respond_headers(self,code,size,ctype,download=None):
            self.send_response(code)
            self.send_header('Content-Type',ctype)
            self.send_header('Content-Length',str(size))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer')
            if download:self.send_header('Content-Disposition',f'attachment; filename="{download}"')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; frame-src blob:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
            self.end_headers()

        def send(self,code,data,ctype='application/json',download=None):
            body=json.dumps(data).encode() if ctype=='application/json' else data
            self._respond_headers(code,len(body),ctype,download)
            self.wfile.write(body)

        def send_file(self,path,ctype,download):
            import shutil
            with path.open('rb') as source:
                self._respond_headers(200,path.stat().st_size,ctype,download)
                shutil.copyfileobj(source,self.wfile,length=64*1024)

        def do_GET(self):
            path=urlsplit(self.path).path
            if not self._valid_host():return self.send(403,{'error':'Invalid host'})
            if path in ('/','/app.js','/notes.js','/workspace.js','/recruiting.js','/insights.js','/history-import.js','/resume-style.js','/style.css'):
                name={'/':'index.html','/app.js':'app.js','/notes.js':'notes.js','/workspace.js':'workspace.js','/recruiting.js':'recruiting.js','/insights.js':'insights.js','/history-import.js':'history-import.js','/resume-style.js':'resume-style.js','/style.css':'style.css'}[path]
                return self.send(200,(assets/name).read_bytes(),'text/html; charset=utf-8' if path=='/' else 'text/css' if path=='/style.css' else 'text/javascript')
            if not self._auth():return self.send(403,{'error':'Open the dashboard URL printed by .venv/bin/python -m hireme dashboard'})
            store=Store(root)
            try:
                if path=='/api/state':
                    query=parse_qs(urlsplit(self.path).query)
                    try:
                        offset=int(query.get('material_offset',['0'])[0])
                        snapshot=store.snapshot(offset,include_packages=False,question_limit=50,material_search=query.get('material_search',[''])[0],material_status=query.get('material_status',['all'])[0])
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    from .gmail import status as gmail_status
                    from .reports import report_status
                    snapshot['gmail']=gmail_status(store);snapshot['reports']=report_status(store)
                    from .local_commands import command
                    snapshot['local_commands']={'gmail_connect':command(store,'gmail','connect'),
                        'gmail_check':command(store,'gmail','check'),
                        'dashboard':command(store,'dashboard','--port',str(port),'--open')}
                    from .setup_status import readiness
                    if demo:
                        from .demo import DEMO_READINESS
                        snapshot['readiness']={**DEMO_READINESS,'missing':store.missing_setup()}
                    else:snapshot['readiness']=readiness(store)
                    from .ledger import summary
                    snapshot['summary']=summary(store)
                    from .presentation import job_display
                    snapshot['jobs']=[{**job,**job_display(job)} for job in snapshot['jobs']]
                    from .company_controls import annotate_companies
                    snapshot['jobs']=annotate_companies(store,snapshot['jobs'])
                    from .job_holds import annotate
                    snapshot['jobs']=annotate(store,snapshot['jobs'])
                    from .platform_connections import list_connections,annotate_jobs
                    snapshot['platform_connections']=list_connections(store)
                    snapshot['jobs']=annotate_jobs(store,snapshot['jobs'])
                    from .coverage import cycle_funnel,application_outcomes
                    snapshot['cycle_funnel']=cycle_funnel(store)
                    snapshot['application_outcomes']=application_outcomes(store)
                    from .recruiting_feedback import summary as feedback_summary
                    snapshot['recruiting_feedback']=feedback_summary(store)
                    snapshot['history']=_history_entries(store)
                    snapshot['demo']=demo
                    from .recovery import worker_status
                    activity=worker_status(store)
                    with state['lock']:local_running=state['running'];local_mode=state['mode'];local_error=state['error']
                    if local_running:activity={**activity,'running':True,'recovery_needed':False}
                    from .human_verification import current_wait
                    snapshot['human_verification']=current_wait(store) if activity['running'] else None
                    snapshot['worker_recovery']=activity
                    running_mode=local_mode
                    if activity['running'] and not running_mode:
                        row=store.db.execute("SELECT detail FROM runs WHERE status='running' ORDER BY started DESC LIMIT 1").fetchone()
                        try:running_mode=json.loads(row['detail'] or '{}').get('mode') if row else None
                        except (TypeError,ValueError):pass
                    return self.send(200,{**snapshot,'fact_labels':FACTS,'boolean_facts':sorted(BOOLEANS),'required':sorted(REQUIRED),'worker_running':activity['running'],'worker_mode':running_mode,'worker_error':local_error})
                if path=='/api/history':return self.send(200,{'history':_history_entries(store)})
                if path=='/api/history-import':
                    from .history_import import preview
                    if demo:return self.send(200,{'resume_hash':None,'lines':[],'candidates':[],'history':[],'demo':True})
                    try:return self.send(200,preview(store))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                if path=='/api/recruiting-insights':
                    from .recruiting_insights import report
                    query=parse_qs(urlsplit(self.path).query)
                    try:return self.send(200,report(store,group_by=query.get('group_by',['source'])[0],
                        lookback=int(query.get('lookback',['90'])[0]),window=int(query.get('window',['14'])[0]),
                        metric=query.get('metric',['attempts'])[0],group_id=query.get('group_id',[''])[0],
                        offset=int(query.get('offset',['0'])[0]),group_offset=int(query.get('group_offset',['0'])[0])))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                if path=='/api/voice':
                    from .voice import profile
                    return self.send(200,profile(store))
                if path=='/api/resume-style':
                    from .resume_styles import BOUNDS,TEMPLATES,validate_style
                    return self.send(200,{'style':validate_style(store.settings()['resume_style']),'templates':TEMPLATES,'bounds':BOUNDS,
                                          'rewriting_authorized':store.settings()['tailored_writing']})
                if path=='/api/resume-explain':
                    from .tailored_resumes import explain
                    query=parse_qs(urlsplit(self.path).query)
                    try:return self.send(200,explain(store,query.get('id',[''])[0]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                if path=='/api/report-preview':
                    from .reports import preview_report
                    query=parse_qs(urlsplit(self.path).query)
                    try:return self.send(200,preview_report(store,query.get('id',[None])[0]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                if path=='/api/coverage':
                    from .coverage import coverage
                    return self.send(200,coverage(store))
                if path=='/api/connections':
                    from .platform_connections import list_connections
                    return self.send(200,{'connections':list_connections(store)})
                if path=='/api/artifacts':
                    from .application_artifacts import library
                    query=parse_qs(urlsplit(self.path).query)
                    try:return self.send(200,library(store,query.get('job_id',[None])[0],int(query.get('offset',['0'])[0])))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                if path.startswith('/api/artifact-document/'):
                    from .application_artifacts import download
                    parts=path[len('/api/artifact-document/'):].split('/')
                    if len(parts)!=2:return self.send(400,{'error':'Choose a response PDF'})
                    try:content,name=download(store,parts[0],parts[1])
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,content,'application/pdf',download=name)
                if path=='/api/diagnostics':
                    from .doctor import dashboard_diagnostics
                    return self.send(200,dashboard_diagnostics(store,demo=demo))
                if path=='/api/recruiting-feedback':
                    if demo:return self.send(200,{'messages':[],'total':0,'offset':0,'limit':25,'counts':{}})
                    from .recruiting_feedback import listing
                    query=parse_qs(urlsplit(self.path).query)
                    try:return self.send(200,listing(store,state=query.get('state',['pending'])[0],offset=int(query.get('offset',['0'])[0])))
                    except (ValueError,Blocked) as error:return self.send(400,{'error':str(error)})
                if path=='/api/prior-applications':
                    if demo:return self.send(200,{'messages':[],'total':0,'offset':0,'limit':25})
                    from .prior_applications import listing
                    query=parse_qs(urlsplit(self.path).query)
                    try:return self.send(200,listing(store,offset=int(query.get('offset',['0'])[0])))
                    except (ValueError,Blocked) as error:return self.send(400,{'error':str(error)})
                if path.startswith('/api/job-feedback/'):
                    from .recruiting_feedback import for_job
                    return self.send(200,{'messages':for_job(store,unquote(path[len('/api/job-feedback/'):]))})
                if path.startswith('/api/job-note/'):
                    from .job_notes import get_note
                    try:return self.send(200,get_note(store,unquote(path[len('/api/job-note/'):])))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                if path=='/api/jobs':
                    from .ledger import search_jobs
                    query=parse_qs(urlsplit(self.path).query)
                    try:
                        result=search_jobs(store,search=query.get('search',[''])[0],status=query.get('status',['all'])[0],
                            sort=query.get('sort',['recent'])[0],offset=int(query.get('offset',['0'])[0]),include_packages=False,
                            source=query.get('source',['all'])[0],destination=query.get('destination',['all'])[0],min_fit=int(query.get('min_fit',['0'])[0]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,result)
                if path=='/api/accounts':
                    from .account_ledger import search_accounts
                    query=parse_qs(urlsplit(self.path).query)
                    try:result=search_accounts(store,search=query.get('search',[''])[0],status=query.get('status',['uncertain'])[0],offset=int(query.get('offset',['0'])[0]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,result)
                if path=='/api/questions':
                    from .question_ledger import search_questions
                    query=parse_qs(urlsplit(self.path).query)
                    try:result=search_questions(store,search=query.get('search',[''])[0],offset=int(query.get('offset',['0'])[0]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,result)
                if path=='/api/outcomes':
                    from .outcome_ledger import search_outcomes
                    query=parse_qs(urlsplit(self.path).query)
                    try:result=search_outcomes(store,search=query.get('search',[''])[0],status=query.get('status',['pending'])[0],offset=int(query.get('offset',['0'])[0]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,result)
                if path=='/api/runs':
                    from .run_ledger import search_runs
                    query=parse_qs(urlsplit(self.path).query)
                    try:result=search_runs(store,search=query.get('search',[''])[0],status=query.get('status',['all'])[0],offset=int(query.get('offset',['0'])[0]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,result)
                if path=='/api/sources':
                    from .source_ledger import search_sources
                    query=parse_qs(urlsplit(self.path).query)
                    try:result=search_sources(store,search=query.get('search',[''])[0],status=query.get('status',['all'])[0],offset=int(query.get('offset',['0'])[0]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,result)
                if path.startswith('/api/selected-document/'):
                    from .document_downloads import selected_pdf
                    parts=path[len('/api/selected-document/'):].split('/')
                    if len(parts)!=2:return self.send(400,{'error':'Choose a selected PDF'})
                    try:data,name=selected_pdf(store,parts[0],parts[1])
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,data,'application/pdf',download=name)
                if path.startswith('/api/application-document/'):
                    from .document_downloads import recorded_pdf
                    parts=path[len('/api/application-document/'):].split('/')
                    if len(parts)!=3:return self.send(400,{'error':'Choose a recorded PDF'})
                    try:data,name=recorded_pdf(store,unquote(parts[0]),int(parts[1]),parts[2])
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,data,'application/pdf',download=name)
                if path.startswith('/api/application-journey/'):
                    from .application_journey import journey
                    try:record=journey(store,unquote(path[len('/api/application-journey/'):]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    if not record:return self.send(404,{'error':'Application record not found'})
                    return self.send(200,record)
                if path.startswith('/api/application/'):
                    try:record=store.application_record(unquote(path[len('/api/application/'):]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    if not record:return self.send(404,{'error':'Application record not found'})
                    return self.send(200,{'application':record})
                if path.startswith('/api/posting-check/'):
                    from .posting_check import check_saved_posting
                    try:result=check_saved_posting(store,unquote(path[len('/api/posting-check/'):]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,result)
                if path=='/api/schedule':
                    if demo:return self.send(200,{'installed':False,'demo':True})
                    from .scheduler import status
                    try:return self.send(200,status(store))
                    except (OSError,ValueError):return self.send(200,{'installed':False,'error':'The system scheduler is unavailable. Use the terminal scheduler or check your operating-system setup.'})
                if path=='/api/saved-answers':
                    from .saved_answers import list_answers
                    query=parse_qs(urlsplit(self.path).query)
                    try:result=list_answers(store,search=query.get('search',[''])[0],offset=int(query.get('offset',['0'])[0]))
                    except ValueError as error:return self.send(400,{'error':str(error)})
                    return self.send(200,result)
                if path=='/api/export.csv':
                    from .ledger import export_csv
                    return self.send(200,export_csv(store),'text/csv; charset=utf-8',download='application-ledger.csv')
                if path.startswith('/api/screenshot/'):
                    name=path.rsplit('/',1)[-1]
                    if '/' in name or '..' in name:return self.send(400,{'error':'Invalid screenshot'})
                    p=root/'screenshots'/name
                    if p.is_symlink() or not p.is_file():return self.send(404,{'error':'Not found'})
                    return self.send(200,p.read_bytes(),'image/jpeg')
                return self.send(404,{'error':'Not found'})
            finally:store.close()
        def do_POST(self):
            if not self._auth():return self.send(403,{'error':'Unauthorized local request'})
            if demo:return self.send(403,{'error':'This is a read-only sample workspace. Start the regular dashboard to save your own information.'})
            try:
                lengths=self.headers.get_all('Content-Length',[])
                if (self.headers.get_all('Transfer-Encoding',[]) or len(lengths)!=1
                        or not re.fullmatch(r'[0-9]{1,10}',lengths[0])):
                    return self.send(400,{'error':'Provide one valid Content-Length without Transfer-Encoding'})
                size=int(lengths[0])
                path=urlsplit(self.path).path
                if path in ('/api/posting-import-preview','/api/posting-import'):
                    from .posting_import import MAX_BYTES
                    if not 0<size<=MAX_BYTES:return self.send(413,{'error':'Choose a CSV up to 1 MiB with at most 500 postings'})
                if path=='/api/backup-check':
                    from .backup_inspection import inspect_upload,MAX_UPLOAD
                    if not 0<size<=MAX_UPLOAD:return self.send(413,{'error':'Choose a history backup ZIP up to 1 GiB'})
                    return self.send(200,inspect_upload(self.rfile,size,root))
                if not 0<size<=MAX_BODY:return self.send(413,{'error':'Request too large'})
                raw=self.rfile.read(size)
                if len(raw)!=size:return self.send(400,{'error':'Upload interrupted. Choose the file or action and try again.'})
                if path not in UPLOAD_PATHS:
                    data=json.loads(raw)
                    if not isinstance(data,dict):raise ValueError('Provide a JSON action object')
                store=Store(root)
                try:
                    if path in ('/api/resume','/api/transcript'):
                        import tempfile
                        from .onboarding import import_resume
                        with tempfile.NamedTemporaryFile(suffix='.pdf',dir=root) as f:
                            f.write(raw);f.flush();result=import_resume(store,Path(f.name),'transcript' if path=='/api/transcript' else 'resume')
                        return self.send(200,{'hash':result['hash'],'candidates':result['candidates'],'repaired':result['repaired']})
                    if path=='/api/resume-style-reference':
                        # Measurements only: the reference file and its words are not stored.
                        from .resume_styles import style_from_reference
                        style,notes=style_from_reference(raw)
                        return self.send(200,{'style':style,'notes':notes})
                    if path=='/api/gmail-client':
                        import tempfile
                        from .gmail import import_client
                        with tempfile.NamedTemporaryFile(dir=root,suffix='.json') as f:
                            f.write(raw);f.flush();import_client(store,Path(f.name))
                        return self.send(200,{'saved':True})
                    if path=='/api/material-upload':
                        from .materials import import_material
                        result=import_material(store,raw,unquote(self.headers.get('X-Upload-Name','')),self.headers.get('X-Material-Kind',''))
                        return self.send(200,result)
                    if path in ('/api/posting-import-preview','/api/posting-import'):
                        from .posting_import import preview_postings,import_postings
                        result=preview_postings(store,raw) if path.endswith('-preview') else import_postings(store,raw,self.headers.get('X-Import-Hash',''))
                        return self.send(200,result)
                    if path=='/api/employer-login':
                        if not isinstance(data,dict) or set(data)!={'job_id'}:raise ValueError('Choose one saved employer job')
                        from .browser_login import start
                        return self.send(200,start(store,data['job_id']))
                    if path.startswith('/api/connections/'):
                        if not isinstance(data,dict):raise ValueError('Provide a connection action object')
                        from . import platform_connections as pc
                        parts=path[len('/api/connections/'):].split('/')
                        if len(parts)!=2:return self.send(400,{'error':'Choose a connection and action'})
                        connection_id,action=parts;pc.platform(connection_id)
                        if action=='configure':result=pc.configure(store,connection_id,data)
                        elif action=='connect':result=pc.start_connect(store,connection_id)
                        elif action=='check':result=pc.check(store,connection_id)
                        elif action=='inspect':
                            if set(data)!={'job_id'}:raise ValueError('Choose one saved platform job to inspect')
                            result=pc.inspect_listing(store,connection_id,data['job_id'])
                        elif action=='disconnect':result=pc.disconnect(store,connection_id)
                        elif action=='discover':
                            from .store import worker_lock
                            with worker_lock(store.root),worker_lock(store.root,'browser'):result=pc.discover(store,connection_id)
                        elif action=='import':
                            if not isinstance(data,dict) or set(data)-{'url','company','title','location','description'}:raise ValueError('Provide a job link and posting details')
                            if pc.platform_listing(data.get('url',''))[0]!=connection_id:raise ValueError('The job link belongs to another platform')
                            result={'id':pc.import_listing(store,**data)}
                        elif action=='profile-suggestion':
                            from .application_artifacts import generate
                            from .store import worker_lock
                            job={'id':'profile:'+connection_id,'url':pc.platform(connection_id)['login_url'],'host':pc.platform(connection_id)['host'],
                                 'company':pc.platform(connection_id)['name'],'title':'Candidate profile','description':'A concise professional profile using only confirmed applicant sources.'}
                            with worker_lock(store.root):result=generate(store,job,'profile_suggestion','Tell us about yourself: write a concise professional profile using my confirmed experience and approved sources.')
                        else:return self.send(404,{'error':'Unknown connection action'})
                        return self.send(200,result)
                    if path=='/api/human-verification':
                        from .captcha_handoff import request as handoff_request
                        return self.send(200,handoff_request(store,data))
                    if path in ('/api/history-import/suggest','/api/history-import/confirm'):
                        from .history_import import suggest,confirm
                        return self.send(200,(suggest if path.endswith('/suggest') else confirm)(store,data))
                    if path=='/api/artifacts/generate':
                        if not isinstance(data,dict) or set(data)-{'job_id','kind','prompt'}:raise ValueError('Provide a saved job and material purpose')
                        from .application_artifacts import generate
                        from .store import worker_lock
                        if not isinstance(data.get('job_id'),str):raise ValueError('Choose a saved job first')
                        row=store.db.execute('SELECT payload FROM jobs WHERE id=?',(data['job_id'],)).fetchone()
                        if not row:raise ValueError('Choose a saved job first')
                        job=json.loads(row['payload'])
                        if data.get('kind')=='profile_suggestion':raise ValueError('Use the profile suggestion action')
                        with worker_lock(store.root):result=generate(store,job,data.get('kind'),data.get('prompt'))
                        return self.send(200,{**result,'company':job['company'],'title':job['title']})
                    if path=='/api/recruiting-feedback/sync':
                        from .recruiting_feedback import sync
                        return self.send(200,sync(store))
                    if path=='/api/prior-applications/scan':
                        from .prior_applications import scan
                        if not isinstance(data,dict) or set(data)-{'company','restart'}:raise ValueError('Choose a company or scan all application mail')
                        return self.send(200,scan(store,company=data.get('company') or None,restart=data.get('restart',False)))
                    if path=='/api/prior-applications/review':
                        from .prior_applications import review
                        return self.send(200,review(store,data))
                    if path=='/api/recruiting-feedback/review':
                        from .recruiting_feedback import review
                        return self.send(200,review(store,data))
                    if path=='/api/account-credentials':
                        from .accounts import AccountVault
                        if not isinstance(data,dict):raise ValueError('Provide employer-scoped credentials')
                        try:
                            result=AccountVault(store).save_supplied(data.get('origin'),data.get('company'),data.get('email'),data.get('password'),data.get('confirmation'))
                        except Blocked:return self.send(409,{'error':'Wait for active work to finish before saving employer credentials'})
                        except OSError:return self.send(400,{'error':'Credentials could not be saved in private local storage'})
                        return self.send(200,result)
                    if path=='/api/job-note':
                        from .job_notes import save_note,NoteConflict
                        try:return self.send(200,save_note(store,data))
                        except NoteConflict as error:return self.send(409,{'error':str(error)})
                    if path=='/api/saved-view':
                        from .saved_views import change_view
                        return self.send(200,change_view(store,data))
                    if path=='/api/account-vault-export':
                        from .account_transfer_web import export_payload
                        if not isinstance(data,dict):raise ValueError('Provide a transfer passphrase and confirmation')
                        payload=export_payload(store,data.get('passphrase'),data.get('confirmation'))
                        return self.send(200,payload,'application/octet-stream',download='account-credentials.encrypted')
                    if path=='/api/account-vault-import':
                        from .account_transfer_web import import_payload
                        if not isinstance(data,dict):raise ValueError('Provide an encrypted transfer and passphrase')
                        result=import_payload(store,data.get('archive'),data.get('passphrase'))
                    elif path=='/api/provider-key':
                        from .connections import save_key
                        save_key(store,data['provider'],data['key']);result={'saved':True}
                    elif path=='/api/provider-check':
                        from .setup_status import readiness
                        result=readiness(store,verify=True)
                    elif path=='/api/transcript-withdraw':
                        from .document_controls import withdraw_transcript
                        try:result=withdraw_transcript(store)
                        except Blocked:return self.send(409,{'error':'Wait for the active batch to finish before withdrawing your transcript.'})
                    elif path=='/api/remove-provider-key':
                        from .connections import key_path
                        key_path(store).unlink(missing_ok=True);result={'removed':True}
                    elif path=='/api/context/organize':
                        from .context_inbox import organize_with_model
                        result=organize_with_model(store,data.get('text'))
                    elif path=='/api/context/apply':
                        from .context_inbox import apply as apply_context
                        result=apply_context(store,data.get('facts',{}),data.get('notes',''),data.get('revision'),data.get('confirmed'))
                    elif path=='/api/basic-context':
                        from .materials import save_basic_context
                        if data.get('confirmed') is not True:raise ValueError('Confirm your factual context before saving')
                        result=save_basic_context(store,data.get('text'),data.get('revision'))
                    elif path in ('/api/history','/api/history-withdraw'):
                        try:result=_change_history(store,data,withdraw=path.endswith('-withdraw'))
                        except HistoryConflict as error:return self.send(409,{'error':str(error)})
                    elif path=='/api/context-text':
                        from .materials import import_material,review_material
                        text=data['text'];role=data['role']
                        if role not in ('personal','style','reference') or not isinstance(text,str) or not 20<=len(text)<=12000:raise ValueError('Provide 20–12,000 characters and an approved use')
                        material=import_material(store,text.encode(),'Typed context.txt','writing_sample' if role=='style' else 'context')
                        review_material(store,material['id'],text,role,True);result={'saved':True}
                    elif path=='/api/backup':
                        import tempfile
                        from .backup import create_backup
                        with state['lock']:
                            if state['running']:raise ValueError('Wait for the active batch to finish before downloading a backup')
                        with tempfile.TemporaryDirectory(prefix='hireme-backup-') as directory:
                            archive=Path(directory)/'application-history.zip'
                            try:create_backup(store,archive)
                            except Blocked as error:
                                if error.reason=='worker_busy':raise ValueError('Wait for the active batch to finish before downloading a backup') from None
                                raise
                            return self.send_file(archive,'application/zip','application-history.zip')
                    elif path=='/api/facts':store.put_facts(data['facts'],clear_keys=data.get('clear'));result={'saved':True}
                    elif path=='/api/answer':store.answer_question(data['id'],data['value'],data.get('fact_key'));result={'saved':True}
                    elif path=='/api/material-review':
                        from .materials import review_material
                        result={'saved':True,**review_material(store,data['id'],data['text'],data['role'],data['confirmed'])}
                    elif path=='/api/reports/flush':
                        from .reports import flush_reports
                        result=flush_reports(store)
                    elif path=='/api/voice-preferences':
                        from .voice import save_preferences,profile
                        if set(data)!={'preferences','revision'}:raise ValueError('Provide writing preferences and their saved revision')
                        result={**save_preferences(store,data['preferences'],data['revision']),'profile':profile(store)}
                    elif path=='/api/resume-style':
                        from .resume_styles import validate_style
                        if set(data)!={'style'}:raise ValueError('Provide one resume style')
                        validate_style(data['style'])
                        result={'style':validate_style(store.update_settings({'resume_style':data['style']})['resume_style'])}
                    elif path=='/api/resume-preview':
                        import base64
                        from .tailored_resumes import preview
                        if set(data)-{'style'}:raise ValueError('Provide one resume style')
                        rendered=preview(store,data.get('style'))
                        result={'pdf':base64.b64encode(rendered['data']).decode('ascii'),'sample':rendered['sample'],'pages':rendered['pages']}
                    elif path=='/api/reports/requeue':
                        from .reports import requeue_report
                        if not isinstance(data.get('id'),str) or len(data['id'])>200:raise ValueError('Choose a saved report')
                        result=requeue_report(store,data['id'])
                    elif path=='/api/answer-revoke':
                        from .saved_answers import revoke_answer
                        revoke_answer(store,data['id']);result={'revoked':True}
                    elif path=='/api/template':result={'id':store.put_template(data['category'],data['body'])}
                    elif path=='/api/template-edit':result={'id':store.edit_template(data['id'],data['category'],data['body'])}
                    elif path=='/api/template-revoke':store.revoke_template(data['id']);result={'revoked':True}
                    elif path=='/api/recover':
                        with state['lock']:
                            if state['running']:raise ValueError('A batch is still running. Pause it and wait before recovering interrupted work.')
                        from .recovery import recover_interrupted
                        try:result=recover_interrupted(store)
                        except Blocked as error:
                            if error.reason=='worker_busy':raise ValueError('A batch is still running. Pause it and wait before recovering interrupted work.') from None
                            raise
                    elif path=='/api/schedule-apply':
                        with state['lock']:
                            if state['running']:raise ValueError('Wait for the current batch to finish before changing its schedule.')
                        from .scheduler import apply_saved_interval
                        try:result=apply_saved_interval(store,repo)
                        except Blocked as error:
                            if error.reason=='worker_busy':raise ValueError('Wait for the current batch to finish before changing its schedule.') from None
                            raise
                    elif path=='/api/pause':store.update_settings({'live_enabled':False});result={'paused':True}
                    elif path=='/api/resume-worker':store.update_settings({'live_enabled':True});result={'enabled':True}
                    elif path=='/api/settings':result=store.update_settings(data)
                    elif path=='/api/complete-setup':
                        if data.get('start') is True:
                            with state['lock']:
                                if state['running']:raise ValueError('Wait for the current search or batch to finish before starting scheduled applications.')
                            from .recovery import worker_status
                            if worker_status(store)['running']:raise ValueError('Wait for the current search or batch to finish before starting scheduled applications.')
                        if store.missing_setup():raise ValueError('Missing: '+', '.join(store.missing_setup()))
                        from .setup_status import readiness
                        checks=readiness(store,verify=True)
                        if not checks['supported_platform']:raise ValueError('Use macOS or Linux; on Windows use WSL2')
                        if not checks['browser_ready'] or not checks['provider']['ready']:raise ValueError('Complete browser and provider setup first')
                        if data.get('start') is not True:
                            store.update_settings({'onboarding_complete':True,'live_enabled':False})
                            result={'message':'Setup saved. Applications remain paused. Resume when ready.'}
                        else:
                            store.update_settings({'onboarding_complete':True})
                            from .scheduler import apply_saved_interval, start_scheduled_worker
                            try:
                                installed=apply_saved_interval(store,repo)
                                store.update_settings({'live_enabled':True})
                                if not start_scheduled_worker(store):start_cycle()
                                result={'message':'Automatic applications enabled; schedule installed: '+installed['location']+'. First cycle started.'}
                            except Exception as e:
                                if isinstance(e,Blocked) and e.reason=='worker_busy':
                                    raise ValueError('Wait for the current search or batch to finish before starting scheduled applications.') from None
                                store.update_settings({'live_enabled':False})
                                detail=str(e) if isinstance(e,(ValueError,Blocked)) else 'The operating system could not start the worker schedule.'
                                result={'message':'Setup saved; scheduled applications could not start. Submissions paused. '+detail}
                    elif path=='/api/reconcile':
                        if type(data.get('submitted')) is not bool:raise ValueError('Choose submitted or not submitted')
                        store.reconcile(data['id'],data['submitted'],data['note']);result={'saved':True}
                    elif path=='/api/account-confirm':
                        from .accounts import AccountVault
                        try:AccountVault(store).reconcile(data['id'],data['note'])
                        except Blocked as e:return self.send(409,{'error':e.reason})
                        result={'saved':True}
                    elif path=='/api/company-skip':
                        from .company_controls import skip_company
                        result=skip_company(store,data['id'])
                    elif path=='/api/company-allow':
                        from .company_controls import allow_company
                        result=allow_company(store,data['id'])
                    elif path=='/api/recheck':
                        from .job_holds import recheck
                        from .store import worker_lock
                        try:
                            with worker_lock(store.root),store.transaction():result=recheck(store,data['job_id'])
                        except Blocked as error:
                            if error.reason=='worker_busy':return self.send(409,{'error':'Wait for the active batch to finish before rechecking this opportunity.'})
                            raise
                    elif path=='/api/job-decision':
                        store.decide_job(data['id'],data['decision']);result={'saved':True}
                    elif path=='/api/job':
                        from .platform_connections import platform_listing,import_listing
                        try:platform_listing(data['url'])
                        except ValueError:
                            from .discovery import posting
                            job=posting(data['url'],data['company'],data['title'],data['location'],'user',data.get('description',''))
                            result={'id':store.upsert_job(job)}
                        else:result={'id':import_listing(store,data['url'],data['company'],data['title'],data['location'],data.get('description',''))}
                    elif path=='/api/run':
                        start_cycle();result={'started':True}
                    elif path=='/api/prepare':
                        start_cycle(preparation_only=True);result={'started':True,'mode':'prepare'}
                    elif path=='/api/discover':
                        start_cycle(discovery_only=True);result={'started':True,'mode':'discovery'}
                    else:return self.send(404,{'error':'Not found'})
                    return self.send(200,result)
                finally:store.close()
            except TimeoutError:return self.send(408,{'error':'Upload timed out. Choose the file or action and try again.'})
            except (ValueError,KeyError,TypeError) as e:return self.send(400,{'error':str(e)})
            except Blocked as e:return self.send(409,{'error':str(e)})
            except Exception as e:return self.send(500,{'error':type(e).__name__})
    server=LoopbackHTTPServer(('127.0.0.1',port),Handler)
    # Health reads the bound port, so a dashboard on a non-default port (such as
    # a launch agent) is not reported unavailable.
    # Only an initialized workspace records it: a fresh data folder stays untouched.
    if not demo and (Path(root)/'config').is_dir() and not (Path(root)/'config').is_symlink():
        atomic_json(Path(root)/'config'/'dashboard-port.json',{'port':server.server_port})
    url=f'http://127.0.0.1:{port}/#token={token}'
    print(dashboard_startup_message(url,hide_token,root),flush=True)
    if open_browser:
        import webbrowser
        try:
            if not webbrowser.open(url):print('Open the printed URL in your browser.',flush=True)
        except OSError:print('Open the printed URL in your browser.',flush=True)
    try:server.serve_forever()
    finally:server.server_close()
