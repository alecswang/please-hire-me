import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from types import SimpleNamespace

import pytest

from hireme.util import atomic_json,now


def health_ready(store,monkeypatch):
    from hireme import health
    # These cases exercise service/ledger health, independently of host disk use.
    monkeypatch.setattr(health,'capacity',lambda root:{'free_bytes':100*1024**3,'total_bytes':200*1024**3,
        'ledger_bytes':(Path(root)/'ledger.sqlite3').stat().st_size,'critical':False,'low':False})
    monkeypatch.setattr('hireme.release_check._integrations',lambda *_:{'ready':True})
    store.update_settings({'live_enabled':False})
    atomic_json(store.root/'operations/backup-ack.json',{'verified_at':now()})
    store.db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?)',('synthetic',now(),now(),'paused',0,'{}'))
    return health.check_health(store.root,services=False,verify_login=False)


def test_health_reads_current_wal_without_changing_applicant_rows(store,monkeypatch):
    before=[tuple(row) for row in store.db.execute('SELECT * FROM facts')]
    result=health_ready(store,monkeypatch)
    assert result['ready'] and result['status']=='ok'
    assert result['latest_run']['status']=='paused'
    assert [tuple(row) for row in store.db.execute('SELECT * FROM facts')]==before
    assert 'Test Person' not in json.dumps(result) and 'candidate.invalid' not in json.dumps(result)


@pytest.mark.parametrize('platform', ['darwin', 'linux'])
@pytest.mark.parametrize('correct_app', [True, False])
def test_local_health_checks_running_dashboard_without_systemd(store, monkeypatch, platform, correct_app):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from hireme import health
    health_ready(store, monkeypatch)
    monkeypatch.setattr('sys.platform', platform)
    monkeypatch.setattr('hireme.release_check._scheduler', lambda _: {
        'ready': True, 'installed_count': 1, 'enabled': True, 'active': True,
        'kind': 'launchd' if platform == 'darwin' else 'cron',
    })
    monkeypatch.setattr(health.subprocess, 'run', lambda *a, **kw: pytest.fail('Local health must not require systemd'))
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            assert self.path == '/' and self.headers.get('X-Hireme-Token') is None
            body=(Path(health.__file__).parent/'static/index.html').read_bytes() if correct_app else b'Another app'
            self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers()
            self.wfile.write(body)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        result=health.check_health(store.root,verify_login=False,dashboard_port=server.server_port)
    finally:
        server.shutdown();server.server_close();thread.join(timeout=5)
    assert result['dashboard_active'] is correct_app and result['ready'] is correct_app
    assert result['failures']==([] if correct_app else ['dashboard_unavailable'])


def test_health_uses_the_port_the_dashboard_last_bound(store, monkeypatch):
    from hireme import health
    from hireme.util import atomic_json,private_dir
    probed=[]
    monkeypatch.setattr(health,'_dashboard_available',lambda port:probed.append(port) or True)
    assert health.recorded_dashboard_port(store.root)==8766
    atomic_json(private_dir(store.root/'config')/'dashboard-port.json',{'port':55110})
    assert health.recorded_dashboard_port(store.root)==55110
    for bad in ({'port':'55110'},{'port':0},{'port':70000},[]):
        atomic_json(store.root/'config'/'dashboard-port.json',bad)
        assert health.recorded_dashboard_port(store.root)==8766
    atomic_json(store.root/'config'/'dashboard-port.json',{'port':55110})
    health_ready(store, monkeypatch)
    monkeypatch.setattr('hireme.release_check._scheduler', lambda _: {
        'ready': True, 'installed_count': 1, 'enabled': True, 'active': True, 'kind': 'launchd'})
    monkeypatch.setattr(health.subprocess, 'run', lambda *a, **kw: pytest.fail('Local health must not require systemd'))
    health.check_health(store.root,verify_login=False)
    health.check_health(store.root,verify_login=False,dashboard_port=9001)
    assert probed==[55110,9001]


def test_systemd_health_checks_the_installed_dashboard_service(store, monkeypatch):
    from hireme import health
    health_ready(store, monkeypatch)
    monkeypatch.setattr('hireme.release_check._scheduler', lambda _: {
        'ready': True, 'installed_count': 1, 'enabled': True, 'active': True, 'kind': 'systemd',
    })
    calls=[]
    def run(args, **kwargs):
        calls.append(args);return SimpleNamespace(returncode=0,stdout='active\n')
    monkeypatch.setattr(health.subprocess,'run',run)
    monkeypatch.setattr(health,'_dashboard_available',lambda _:pytest.fail('Service-managed dashboards use their unit'))
    assert health.check_health(store.root,verify_login=False)['ready']
    assert calls==[['systemctl','--user','is-active','please-hire-me-dashboard.service']]


def test_health_reports_storage_and_backup_failure_without_initializing_missing_root(tmp_path,monkeypatch):
    from hireme.health import check_health
    missing=tmp_path/'missing'
    result=check_health(missing,services=False,verify_login=False)
    assert not result['ready'] and 'health_check_unavailable' in result['failures']
    assert not missing.exists()


def test_health_detects_stalled_worker_and_stale_backups(store,monkeypatch):
    from hireme import health
    health_ready(store,monkeypatch)
    store.db.execute("UPDATE runs SET started='2020-01-01T00:00:00+00:00',finished=NULL,status='running'")
    (store.root/'operations/backup-ack.json').unlink()
    result=health.check_health(store.root,services=False,verify_login=False)
    assert 'worker_stalled' in result['failures'] and 'off_device_backup_overdue' in result['warnings']


def test_pi_health_cannot_claim_ready_when_kernel_ignores_memory_limits(store,monkeypatch):
    from hireme.health import check_health
    health_ready(store,monkeypatch)
    store.update_settings({'deployment':'pi'})
    monkeypatch.setattr('hireme.pi.power_status',lambda:{'available':True,'current_fault':False,
        'undervoltage_recorded':False,'throttling_recorded':False})
    monkeypatch.setattr('hireme.pi.memory_controller_available',lambda:False)
    result=check_health(store.root,services=False,verify_login=False)
    assert not result['ready'] and result['status']=='critical'
    assert result['failures']==['memory_controller_unavailable']
    monkeypatch.setattr('hireme.pi.memory_controller_available',lambda:True)
    assert check_health(store.root,services=False,verify_login=False)['ready']


@pytest.mark.parametrize('flags,code,level', [('0','',None),('50000','pi_undervoltage_recorded','warnings'),
    ('50005','pi_resource_throttled','failures'),('80000','pi_throttling_recorded','warnings')])
def test_pi_health_distinguishes_active_firmware_fault_from_recorded_history(store,monkeypatch,flags,code,level):
    from hireme.health import check_health
    health_ready(store,monkeypatch)
    store.update_settings({'deployment':'pi'})
    monkeypatch.setattr('hireme.pi.memory_controller_available',lambda:True)
    monkeypatch.setattr('hireme.pi.shutil.which',lambda _:'/synthetic/vcgencmd')
    monkeypatch.setattr('hireme.pi.subprocess.run',lambda *a,**kw:SimpleNamespace(returncode=0,stdout='throttled=0x'+flags+'\n'))
    result=check_health(store.root,services=False,verify_login=False)
    assert result['ready'] is (not bool(code))
    if code:assert result[level]==[code]
    assert result['power']['flags']=='0x'+flags


def test_missing_pi_firmware_evidence_cannot_claim_healthy_power(store,monkeypatch):
    from hireme.health import check_health
    health_ready(store,monkeypatch);store.update_settings({'deployment':'pi'})
    monkeypatch.setattr('hireme.pi.memory_controller_available',lambda:True)
    monkeypatch.setattr('hireme.pi.shutil.which',lambda _:None)
    result=check_health(store.root,services=False,verify_login=False)
    assert not result['ready'] and result['warnings']==['pi_power_status_unavailable']


def test_malformed_backup_status_is_a_health_failure(store,monkeypatch):
    from hireme.health import check_health
    health_ready(store,monkeypatch)
    atomic_json(store.root/'operations/backup-ack.json',[])
    result=check_health(store.root,services=False,verify_login=False)
    assert not result['ready'] and 'health_check_unavailable' in result['failures']


def test_health_requires_recent_discovery_only_while_applications_are_enabled(store,monkeypatch):
    from hireme.health import check_health
    health_ready(store,monkeypatch)
    store.update_settings({'live_enabled':True})
    assert 'discovery_checks_overdue' in check_health(store.root,services=False,verify_login=False)['warnings']
    from hireme.discovery import source_result
    source_result(store,'synthetic',[])
    assert 'discovery_checks_overdue' not in check_health(store.root,services=False,verify_login=False)['warnings']


def test_low_storage_refuses_backup_without_partial_files(store,tmp_path,monkeypatch):
    from hireme.backup import create_backup
    monkeypatch.setattr('hireme.storage.shutil.disk_usage',lambda _:SimpleNamespace(free=1,total=1024**3))
    with pytest.raises(ValueError,match='Insufficient disk space'):create_backup(store,tmp_path/'backup.zip')
    assert not (tmp_path/'backup.zip').exists()
    assert not list(tmp_path.glob('.backup-*'))


def test_remote_key_cannot_execute_shell_or_arbitrary_commands(store):
    from hireme.remote_ops import execute
    for command in ['', 'sh', 'cat ledger.sqlite3','backup; rm -rf /','health --data-dir /other']:
        with pytest.raises(ValueError,match='permits'):execute(store.root,command)


@pytest.mark.parametrize('custom_config', [False, True])
def test_remote_health_uses_worker_path_without_forwarding_other_unit_environment(store,tmp_path,monkeypatch,capsys,custom_config):
    from hireme.remote_ops import execute
    home=tmp_path/'home'
    config=home/'.config'
    if custom_config:
        config=tmp_path/'custom config'
        monkeypatch.setenv('XDG_CONFIG_HOME',str(config))
    else:
        monkeypatch.delenv('XDG_CONFIG_HOME',raising=False)
    unit=config/'systemd/user/please-hire-me-worker.service'
    unit.parent.mkdir(parents=True)
    unit.write_text('Environment="PATH=/synthetic/cli:/usr/bin"\nEnvironment="SENSITIVE_VALUE=not-forwarded"\n')
    monkeypatch.setattr(Path,'home',lambda:home)
    monkeypatch.setenv('PATH','/usr/bin');monkeypatch.delenv('SENSITIVE_VALUE',raising=False)
    def check(_):
        assert os.environ['PATH']=='/synthetic/cli:/usr/bin'
        assert 'SENSITIVE_VALUE' not in os.environ
        return {'ready':True}
    monkeypatch.setattr('hireme.health.check_health',check)
    assert execute(store.root,'health')==0
    assert json.loads(capsys.readouterr().out)['ready']


def test_remote_backup_ack_is_bounded_and_contains_only_verified_metadata(store):
    from hireme.remote_ops import execute
    good={'verified_at':now(),'sha256':'a'*64,'bytes':1234,'applications':119}
    assert execute(store.root,'backup-ack',input_stream=io.StringIO(json.dumps(good)))==0
    assert json.loads((store.root/'operations/backup-ack.json').read_text())==good
    for bad in [{**good,'extra':'private data'},{**good,'verified_at':'2000-01-01T00:00:00+00:00'},[],{**good,'bytes':-1}]:
        with pytest.raises(ValueError):execute(store.root,'backup-ack',input_stream=io.StringIO(json.dumps(bad)))


def test_streamed_backup_restores_uncertainty_and_excludes_credentials(store,job,package,tmp_path):
    from hireme.remote_ops import stream_backup
    from hireme.backup import restore_backup
    aid=store.prepare(job,package);store.begin_submit(aid);store.finish(aid,'unknown','Synthetic uncertain receipt')
    atomic_json(store.root/'integrations/gmail-token.json',{'token':'synthetic-secret'})
    stream=io.BytesIO();stream_backup(store,stream)
    archive=tmp_path/'stream.zip';archive.write_bytes(stream.getvalue())
    root=tmp_path/'restored';restore_backup(archive,root)
    from hireme.store import Store
    restored=Store(root)
    try:
        assert restored.db.execute('SELECT state FROM applications').fetchone()[0]=='unknown'
        assert not restored.settings()['live_enabled']
        assert not (root/'integrations/gmail-token.json').exists()
    finally:restored.close()
    assert not list((store.root/'tmp').iterdir())


def test_agent_failure_does_not_acknowledge_or_prune_prior_backups(tmp_path,monkeypatch):
    from hireme import backup_agent
    config={'state_directory':str(tmp_path/'state'),'destination':str(tmp_path/'backups')}
    monkeypatch.setattr(backup_agent,'load_config',lambda _:config)
    monkeypatch.setattr(backup_agent,'_remote',lambda *a,**kw:(_ for _ in ()).throw(OSError('synthetic outage')))
    monkeypatch.setattr(backup_agent,'_notify',lambda:None)
    monkeypatch.setattr(backup_agent,'prune_verified',lambda _:pytest.fail('Cannot prune after a failed operation'))
    result=backup_agent.run_agent(tmp_path/'config')
    assert not result['ready'] and not result['last_backup'] and not result['last_acknowledged']
    assert result['error_type']=='OSError'


def test_invalid_remote_health_becomes_actionable_failure_instead_of_crashing(tmp_path,monkeypatch):
    from hireme import backup_agent
    monkeypatch.setattr(backup_agent,'load_config',lambda _:{'state_directory':str(tmp_path/'state')})
    monkeypatch.setattr(backup_agent,'_remote',lambda *a,**kw:{'ready':False,'failures':None,'warnings':'invalid'})
    monkeypatch.setattr(backup_agent,'_notify',lambda:None)
    result=backup_agent.run_agent(tmp_path/'config')
    assert not result['ready'] and result['error_type']=='ValueError'


def test_operations_config_rejects_ssh_option_injection_and_exposed_keys(tmp_path):
    from hireme.backup_agent import load_config
    for name in ['ssh-key','age-key']:
        (tmp_path/name).write_text('synthetic');(tmp_path/name).chmod(0o600)
    ssh_binary=tmp_path/'synthetic-ssh'
    ssh_binary.touch(mode=0o700)
    config={'host':'applicant@pi.local','identity':str(tmp_path/'ssh-key'),'age_identity':str(tmp_path/'age-key'),
            'age_binary':'/usr/bin/true','ssh_binary':str(ssh_binary),'destination':str(tmp_path/'backups'),
            'state_directory':str(tmp_path/'state'),'recipient':'age1'+'a'*58}
    path=tmp_path/'config.json';atomic_json(path,config)
    assert load_config(path)['host']=='applicant@pi.local'
    atomic_json(path,{**config,'host':'-oProxyCommand=unexpected'})
    with pytest.raises(ValueError,match='SSH user and host'):load_config(path)
    atomic_json(path,config);(tmp_path/'ssh-key').chmod(0o644)
    with pytest.raises(ValueError,match='private regular'):load_config(path)
    (tmp_path/'ssh-key').chmod(0o600)
    alias=tmp_path/'ssh-binary';alias.symlink_to(ssh_binary)
    atomic_json(path,{**config,'ssh_binary':str(alias)})
    assert load_config(path)['ssh_binary']==str(ssh_binary.resolve())


def test_agent_acknowledges_only_after_restoration_and_retains_recoverable_status(tmp_path,monkeypatch):
    from hireme import backup_agent
    config={'state_directory':str(tmp_path/'state'),'destination':str(tmp_path/'backups')}
    monkeypatch.setattr(backup_agent,'load_config',lambda _:config)
    order=[]
    def remote(config,command,payload=None):
        order.append(command)
        if command=='backup-ack':return {'recorded':True}
        return {'ready':True,'warnings':[],'failures':[]}
    monkeypatch.setattr(backup_agent,'_remote',remote)
    def backup(_):
        order.append('verified_restore')
        return {'verified_at':now(),'sha256':'a'*64,'bytes':1234,'applications':119}
    monkeypatch.setattr(backup_agent,'create_encrypted_backup',backup)
    monkeypatch.setattr(backup_agent,'prune_verified',lambda _:None)
    first=backup_agent.run_agent(tmp_path/'config')
    assert first['ready'] and order==['health','verified_restore','backup-ack','health']
    order.clear()
    second=backup_agent.run_agent(tmp_path/'config')
    assert second['ready'] and order==['health']


def test_agent_retention_preserves_newest_two_unverified_files_and_other_archives(tmp_path):
    from hireme.backup_agent import prune_verified
    directory=tmp_path/'backups';directory.mkdir()
    for i in range(4):
        name=f'backup-2020010{i+1}T000000Z-aaaaaaaa.zip.age'
        p=directory/name;p.write_bytes(b'synthetic')
        atomic_json(p.with_name(name+'.json'),{'filename':name,'verified':True,'verified_at':f'2020-01-0{i+1}T00:00:00+00:00'})
    unknown=directory/'unverified.age';unknown.write_bytes(b'preserve')
    unrelated=directory/'retired-workspaces.tar.age';unrelated.write_bytes(b'preserve')
    prune_verified({'destination':str(directory)})
    assert len(list(directory.glob('backup-*.zip.age')))==2
    assert unknown.exists() and unrelated.exists()


@pytest.mark.skipif(not shutil.which('age') or not shutil.which('age-keygen'),reason='Optional age CLI is not installed')
def test_real_age_backup_roundtrip_rejects_wrong_key_and_corruption(store,tmp_path):
    from hireme.backup import create_backup
    from hireme.backup_agent import verify_encrypted
    keys=[]
    for name in ['key','wrong-key']:
        p=tmp_path/name
        subprocess.run(['age-keygen','-o',str(p)],check=True,capture_output=True)
        keys.append(p)
    recipient=subprocess.check_output(['age-keygen','-y',str(keys[0])],text=True).strip()
    plain=tmp_path/'history.zip';create_backup(store,plain)
    encrypted=tmp_path/'history.age'
    subprocess.run(['age','-r',recipient,'-o',str(encrypted),str(plain)],check=True)
    config={'age_binary':shutil.which('age'),'age_identity':str(keys[0])}
    assert verify_encrypted(config,encrypted,tmp_path)['restores_paused']
    with pytest.raises(ValueError,match='authentication'):
        verify_encrypted({**config,'age_identity':str(keys[1])},encrypted,tmp_path)
    data=bytearray(encrypted.read_bytes());data[-1]^=1;encrypted.write_bytes(data)
    with pytest.raises(ValueError,match='authentication'):verify_encrypted(config,encrypted,tmp_path)
    assert not list(tmp_path.glob('.verify-*'))
