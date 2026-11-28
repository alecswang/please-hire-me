import hashlib
import os
import shutil
import pytest
import tempfile

# Never let a bare CLI default reach the managed live ledger from a test.
os.environ['HIREME_DATA_DIR']=os.path.join(tempfile.gettempdir(),'hireme-tests-default-root')
from hireme.store import Store
from hireme.util import digest

class OfflineProvider:
    def __init__(self,*args,**kwargs):pass
    def choose_answer(self,*args,**kwargs):return None
    def choose_sentences(self,*args,**kwargs):return []
    def match_field(self,*args,**kwargs):return {'fact_key':None,'template_id':None}
    def map_option(self,*args,**kwargs):return None
    def plan_form(self,*args,**kwargs):return {'answers':[]}


@pytest.fixture(scope='session')
def synthetic_applicant_seed(tmp_path_factory):
    """Build common data once; every test gets its own closed-database copy."""
    root=tmp_path_factory.mktemp('synthetic-applicant')/'private'
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('hireme.provider.ManagedProvider',OfflineProvider)
        s=Store(root)
        try:
            s.put_facts({'full_name':'Test Person','first_name':'Test','last_name':'Person','email':'test@candidate.invalid','phone':'5551234567','location':'Berkeley, CA','graduation':'2028-05','work_authorized_us':'Yes','needs_sponsorship':'No','us_person':'Yes','professional_years':'1','skills':'Python, TypeScript'})
            docs=s.root/'documents';docs.mkdir();data=b'%PDF-1.4\nsynthetic test document';h=hashlib.sha256(data).hexdigest();(docs/(h+'.pdf')).write_bytes(data)
            s.db.execute('INSERT INTO documents VALUES(?,?,?)',('resume',h,h+'.pdf'))
            s.update_settings({'onboarding_complete':True,'live_enabled':True,
                               'browser_channel':os.environ.get('HIREME_TEST_BROWSER_CHANNEL','chromium'),'headless':True,'human_verification_wait_seconds':0})
        finally:
            # Closing checkpoints the WAL before any test copies the seed.
            s.close()
    return root


@pytest.fixture
def store(tmp_path,monkeypatch,synthetic_applicant_seed):
    monkeypatch.setattr('hireme.provider.ManagedProvider',OfflineProvider)
    # Copy bytes, never hard links: facts, settings, documents and SQLite files
    # must remain independent even when tests overwrite or migrate them.
    root=tmp_path/'private'
    shutil.copytree(synthetic_applicant_seed,root)
    s=Store(root)
    try:yield s
    finally:s.close()

@pytest.fixture
def job(store):
    url='https://jobs.lever.co/acme/req-123'
    j={'id':digest(url),'url':url,'host':'jobs.lever.co','company':'Acme','title':'Software Engineer Intern Summer 2027','location':'San Francisco, United States','description':'Build Python and TypeScript software.','source':'test'}
    store.upsert_job(j)
    return j

@pytest.fixture
def package(store,job):
    from hireme.answers import resolve
    f={'index':0,'indices':[0],'label':'Email','type':'email','required':True,'options':[],'maxlength':-1,'value':''}
    doc=dict(store.db.execute('SELECT * FROM documents').fetchone());doc['field']={'index':1,'label':'Resume','type':'file','required':True}
    return {'job_id':job['id'],'url':job['url'],'answers':[resolve(store,job['host'],f)],'documents':[doc],'facts_hash':digest(store.facts()),'steps':[{'fields':[f,doc['field']]}]}


@pytest.fixture(autouse=True)
def no_unmocked_model_processes(monkeypatch):
    """Live inference belongs to the explicit model probe, never the unit suite."""
    import subprocess
    from pathlib import Path
    real_run,real_popen=subprocess.run,subprocess.Popen
    def check(args):
        if isinstance(args,(list,tuple)) and args and Path(str(args[0])).name in {'claude','codex'}:
            raise AssertionError('An unmocked model CLI process is forbidden in automated tests')
    def run(args,*a,**kw):
        check(args);return real_run(args,*a,**kw)
    def popen(args,*a,**kw):
        check(args);return real_popen(args,*a,**kw)
    monkeypatch.setattr(subprocess,'run',run)
    monkeypatch.setattr(subprocess,'Popen',popen)


@pytest.fixture
def fast_form_pacing(monkeypatch):
    """Keep native key events while omitting operator delays in transport tests."""
    monkeypatch.setattr('hireme.form_interaction.randint', lambda minimum, maximum: 0)
