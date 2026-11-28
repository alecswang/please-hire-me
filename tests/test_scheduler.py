from types import SimpleNamespace
from pathlib import Path
import os
import plistlib
from hireme.scheduler import install,LABEL
from hireme.scheduler import status, apply_saved_interval
from hireme.scheduler import start_scheduled_worker
from hireme.store import Store, worker_lock
from hireme.util import Blocked
import pytest


@pytest.fixture(autouse=True)
def isolate_scheduler_configuration(monkeypatch):
    # Systemd fixtures use temporary homes unless they explicitly set an XDG path.
    monkeypatch.delenv('XDG_CONFIG_HOME',raising=False)


def systemd_fixture(args, home, *, disabled=False, change=None):
    if 'show' not in args:return SimpleNamespace(returncode=int(disabled),stdout='')
    unit=args[-1]
    values={'LoadState':'loaded','FragmentPath':str(home/'.config/systemd/user'/unit),
            'NeedDaemonReload':'no','DropInPaths':''}
    if unit.endswith('.timer'):values['Unit']='please-hire-me-worker.service'
    if change:values.update(change)
    return SimpleNamespace(returncode=0,stdout=''.join(f'{key}={value}\n' for key,value in values.items()))


def test_mac_schedule_excludes_api_key_from_private_plist(store,tmp_path,monkeypatch):
    monkeypatch.setattr('hireme.scheduler.sys.platform','darwin')
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    monkeypatch.setenv('ANTHROPIC_API_KEY','synthetic-key')
    monkeypatch.setenv('UNRELATED_SECRET','must-not-forward')
    calls=[]
    def run(args,**kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=113 if 'print' in args else 0,stdout='')
    monkeypatch.setattr('hireme.scheduler.subprocess.run',run)
    path=Path(install(store,tmp_path/'repo with spaces'))
    data=plistlib.loads(path.read_bytes())
    assert data['Label']==LABEL
    assert 'ANTHROPIC_API_KEY' not in data['EnvironmentVariables']
    assert 'CLAUDE_CODE_OAUTH_TOKEN' not in data['EnvironmentVariables']
    assert 'UNRELATED_SECRET' not in data['EnvironmentVariables']
    assert 'synthetic-key' not in ' '.join(data['ProgramArguments'])
    assert 'synthetic-key' not in ' '.join(' '.join(c) for c in calls)
    assert path.stat().st_mode & 0o777==0o600


def test_schedule_interval_can_be_applied_without_resuming_or_running(store, tmp_path, monkeypatch):
    monkeypatch.setattr('hireme.scheduler.sys.platform', 'darwin')
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    monkeypatch.setattr('hireme.scheduler.subprocess.run', lambda args, **kw: SimpleNamespace(returncode=113 if 'print' in args else 0,stdout=''))
    monkeypatch.chdir(tmp_path)
    store.root = Path('private')
    store.update_settings({'live_enabled': False, 'schedule_hours': 6})
    apply_saved_interval(store, tmp_path / 'repo')
    assert not store.settings()['live_enabled']
    assert not store.db.execute('SELECT * FROM runs').fetchone()
    assert status(store)['matches_applicant'] and status(store)['interval_hours'] == 6
    saved = plistlib.loads((tmp_path / 'Library/LaunchAgents' / (LABEL + '.plist')).read_bytes())
    assert Path(saved['ProgramArguments'][4]).is_absolute()
    assert saved['StartCalendarInterval'] == [{'Hour': hour, 'Minute': 0} for hour in (0, 6, 12, 18)]
    assert 'StartInterval' not in saved and status(store)['catch_up_on_wake']
    store.update_settings({'schedule_hours': 3})
    assert status(store)['interval_hours'] == 6
    apply_saved_interval(store, tmp_path / 'repo')
    assert status(store)['interval_hours'] == 3
    other = Store(tmp_path / 'different-applicant')
    try:
        assert status(other)['installed'] and not status(other)['matches_applicant']
        with pytest.raises(ValueError, match='another applicant'): apply_saved_interval(other, tmp_path / 'repo')
        with pytest.raises(ValueError, match='another applicant'): install(other, tmp_path / 'repo')
        from hireme.scheduler import uninstall
        with pytest.raises(ValueError, match='another applicant'): uninstall(store=other)
        assert status(store)['matches_applicant'] and status(store)['interval_hours'] == 3
    finally: other.close()


def test_mac_calendar_verifies_every_loaded_trigger(store, tmp_path, monkeypatch):
    from hireme.scheduler import launchd_matches_loaded
    monkeypatch.setattr('hireme.scheduler.sys.platform', 'darwin')
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    monkeypatch.setattr('hireme.scheduler.subprocess.run', lambda args, **kw: SimpleNamespace(
        returncode=113 if 'print' in args else 0, stdout=''))
    store.update_settings({'schedule_hours': 12})
    saved = plistlib.loads(Path(install(store, tmp_path)).read_bytes())
    environment = ''.join(f'\t\t{key} => {value}\n' for key, value in saved['EnvironmentVariables'].items())
    triggers = ''.join(f'\t\t{LABEL}.{hour} => {{\n\t\t\tstream = com.apple.launchd.calendarinterval\n'
                       f'\t\t\tmonitor = com.apple.UserEventAgent-Aqua\n\t\t\tdescriptor = {{\n'
                       f'\t\t\t\t"Minute" => 0\n\t\t\t\t"Hour" => {hour}\n\t\t\t}}\n\t\t}}\n' for hour in (0, 12))
    output = ('\targuments = {\n' + ''.join(f'\t\t{arg}\n' for arg in saved['ProgramArguments']) + '\t}\n'
              f'\tworking directory = {tmp_path.resolve()}\n\tenvironment = {{\n{environment}\t}}\n'
              f'\tevent triggers = {{\n{triggers}\t}}\n')
    assert launchd_matches_loaded(output)
    assert not launchd_matches_loaded(output.replace('"Hour" => 12', '"Hour" => 11'))
    assert not launchd_matches_loaded(output.replace('"Minute" => 0', '"Minute" => 17'))
    assert not launchd_matches_loaded(output + '\trun interval = 43200 seconds\n')


def test_mac_non_calendar_interval_preserves_existing_cadence(store, tmp_path, monkeypatch):
    monkeypatch.setattr('hireme.scheduler.sys.platform', 'darwin')
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    monkeypatch.setattr('hireme.scheduler.subprocess.run', lambda args, **kw: SimpleNamespace(
        returncode=113 if 'print' in args else 0, stdout=''))
    store.update_settings({'schedule_hours': 7})
    saved = plistlib.loads(Path(install(store, tmp_path)).read_bytes())
    assert saved['StartInterval'] == 7 * 3600 and 'StartCalendarInterval' not in saved
    assert status(store)['interval_hours'] == 7 and not status(store)['catch_up_on_wake']


@pytest.mark.parametrize('saved_plist', [True, False])
@pytest.mark.parametrize('loaded', ['other', 'unrelated', 'unreadable', 'query_error'])
def test_mac_schedule_does_not_replace_or_remove_an_unverified_loaded_job(store, tmp_path, monkeypatch, saved_plist, loaded):
    from hireme.scheduler import uninstall
    monkeypatch.setattr('hireme.scheduler.sys.platform','darwin')
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    if saved_plist:
        path=tmp_path/'Library/LaunchAgents'/f'{LABEL}.plist'
        path.parent.mkdir(parents=True)
        path.write_bytes(plistlib.dumps({'Label':LABEL,'ProgramArguments':['python','-m','hireme','--data-dir',str(store.root),'run'],'StartInterval':21600}))
    if loaded in {'other','unrelated'}:
        module='unrelated' if loaded=='unrelated' else 'hireme'
        applicant=store.root if loaded=='unrelated' else tmp_path/'other'
        output='arguments = {\n python\n -m\n '+module+'\n --data-dir\n '+str(applicant)+'\n run\n}\n'
    else:output='unparseable'
    calls=[]
    def run(args,**kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1 if loaded=='query_error' else 0,stdout=output)
    monkeypatch.setattr('hireme.scheduler.subprocess.run',run)
    with pytest.raises(ValueError,match='loaded schedule'):install(store,tmp_path)
    with pytest.raises(ValueError,match='loaded schedule'):uninstall(store=store)
    assert calls and all('print' in args for args in calls)
    assert path.exists() if saved_plist else True


def test_mac_schedule_can_reapply_a_verified_loaded_job_for_same_applicant(store,tmp_path,monkeypatch):
    monkeypatch.setattr('hireme.scheduler.sys.platform','darwin')
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    arguments=['/old/python','-m','hireme','--data-dir',str(store.root),'run']
    output='arguments = {\n'+''.join('\t'+arg+'\n' for arg in arguments)+'}\n'
    calls=[]
    def run(args,**kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0,stdout=output if 'print' in args else '')
    monkeypatch.setattr('hireme.scheduler.subprocess.run',run)
    assert Path(install(store,tmp_path)).exists()
    assert any('bootout' in args for args in calls) and any('bootstrap' in args for args in calls)


def test_running_worker_blocks_schedule_changes(store, tmp_path):
    with worker_lock(store.root):
        with pytest.raises(Blocked, match='worker_busy'): apply_saved_interval(store, tmp_path)


def test_immediate_pi_run_uses_scheduled_unit_without_starting_another_dashboard(store,monkeypatch):
    monkeypatch.setattr('hireme.scheduler.check_owner',lambda s:{'kind':'systemd','enabled':True})
    calls=[]
    monkeypatch.setattr('hireme.scheduler.subprocess.run',lambda args,**kwargs:calls.append(args))
    assert start_scheduled_worker(store)
    assert calls==[['systemctl','--user','start','--no-block','please-hire-me-worker.service']]
    monkeypatch.setattr('hireme.scheduler.check_owner',lambda s:{'kind':'systemd','enabled':False})
    with pytest.raises(ValueError,match='Enable the worker timer'):start_scheduled_worker(store)
    assert len(calls)==1


def test_sandboxed_dashboard_uses_only_fixed_cron_utility_through_user_manager(monkeypatch):
    from hireme.scheduler import _crontab
    monkeypatch.setattr('hireme.scheduler.sys.platform','linux')
    original=Path.read_text
    monkeypatch.setattr(Path,'read_text',lambda path,*args,**kwargs:'NoNewPrivs:\t1\n' if str(path)=='/proc/self/status' else original(path,*args,**kwargs))
    monkeypatch.setattr('hireme.scheduler.shutil.which',lambda name:'/usr/bin/'+name)
    calls=[]
    def run(args,**kwargs):
        calls.append((args,kwargs));return SimpleNamespace(returncode=0,stdout='unrelated cron entry\n',stderr='')
    monkeypatch.setattr('hireme.scheduler.subprocess.run',run)
    _crontab(['-l'],capture_output=True,text=True)
    _crontab(['-'],input='preserved unrelated entry\n',text=True,check=True)
    assert calls[0][0]==['/usr/bin/systemd-run','--user','--quiet','--collect','--wait','--pipe','--','/usr/bin/crontab','-l']
    assert calls[1][0][-2:]==['/usr/bin/crontab','-']
    assert calls[1][1]['input']=='preserved unrelated entry\n'
    with pytest.raises(ValueError,match='Unsupported cron operation'):_crontab(['-u','root','-r'])
    assert len(calls)==2


def test_unreadable_cron_fails_closed_instead_of_claiming_no_schedule(store,monkeypatch):
    from hireme.scheduler import uninstall
    monkeypatch.setattr('hireme.scheduler.sys.platform','linux')
    monkeypatch.setattr('hireme.scheduler.shutil.which',lambda name:'/usr/bin/crontab' if name=='crontab' else None)
    monkeypatch.setattr('hireme.scheduler.subprocess.run',lambda *args,**kwargs:SimpleNamespace(returncode=1,stdout='',stderr='Permission denied'))
    with pytest.raises(ValueError,match='could not be read'):status(store)
    with pytest.raises(ValueError,match='could not be read'):uninstall(cron_only=True,store=store)


def test_cron_retirement_does_not_rewrite_other_schedules_when_app_entry_is_absent(store,monkeypatch):
    from hireme.scheduler import uninstall
    monkeypatch.setattr('hireme.scheduler.sys.platform','linux')
    monkeypatch.setattr('hireme.scheduler.shutil.which',lambda name:'/usr/bin/crontab' if name=='crontab' else None)
    calls=[]
    def run(args,**kwargs):
        calls.append(args);return SimpleNamespace(returncode=0,stdout='0 * * * * foundation-task\n',stderr='')
    monkeypatch.setattr('hireme.scheduler.subprocess.run',run)
    uninstall(cron_only=True,store=store)
    assert calls and all(args==['crontab','-l'] for args in calls)


def test_cron_status_identifies_applicant_with_spaces_and_percent(store, tmp_path, monkeypatch):
    import shlex
    monkeypatch.setattr('hireme.scheduler.sys.platform', 'linux')
    monkeypatch.setattr('hireme.scheduler.shutil.which', lambda binary: '/usr/bin/crontab' if binary == 'crontab' else None)
    command = shlex.join(['python', '-m', 'hireme', '--data-dir', str(store.root), 'run']).replace('%', r'\%')
    line = '0 */4 * * * cd ' + shlex.quote(str(tmp_path / 'repo with % spaces')) + ' && ' + command + ' # ' + LABEL
    monkeypatch.setattr('hireme.scheduler.subprocess.run', lambda *a, **kw: SimpleNamespace(returncode=0, stdout=line))
    result = status(store)
    assert result['installed'] and result['matches_applicant'] and result['interval_hours'] == 4


@pytest.mark.parametrize('other_applicant', [False, True])
def test_duplicate_cron_entries_are_all_checked_before_replacing_a_schedule(store, tmp_path, monkeypatch, other_applicant):
    import shlex
    monkeypatch.setattr('hireme.scheduler.sys.platform', 'linux')
    monkeypatch.setattr('hireme.scheduler.shutil.which', lambda name: '/usr/bin/crontab' if name == 'crontab' else None)
    roots = [store.root, tmp_path / 'another-applicant' if other_applicant else store.root]
    lines = ['0 */6 * * * ' + shlex.join(['python', '-m', 'hireme', '--data-dir', str(root), 'run']) + ' # ' + LABEL for root in roots]
    calls = []
    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stdout='\n'.join(lines) + '\n', stderr='')
    monkeypatch.setattr('hireme.scheduler.subprocess.run', run)
    current = status(store)
    assert current['installed_count'] == 2 and current['error']
    assert current['matches_applicant'] is (not other_applicant)
    if other_applicant:
        from hireme.scheduler import uninstall
        with pytest.raises(ValueError, match='another applicant'): install(store, tmp_path)
        with pytest.raises(ValueError, match='another applicant'): uninstall(store=store)
        assert all(args == ['crontab', '-l'] for args, _ in calls)
    else:
        assert install(store, tmp_path) == 'cron'
        saved = [kwargs['input'] for args, kwargs in calls if args == ['crontab', '-']]
        assert len(saved) == 1 and saved[0].count('# ' + LABEL) == 1


def test_systemd_status_reads_interval_and_applicant_from_generated_units(store, tmp_path, monkeypatch):
    from hireme.pi import service_units
    monkeypatch.setattr('hireme.scheduler.sys.platform', 'linux')
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    monkeypatch.setattr('hireme.scheduler.shutil.which', lambda binary: '/usr/bin/systemctl' if binary == 'systemctl' else None)
    monkeypatch.setattr('hireme.scheduler.subprocess.run', lambda args, **kw: systemd_fixture(args,tmp_path))
    directory = tmp_path / '.config/systemd/user'; directory.mkdir(parents=True)
    for name, content in service_units(store, tmp_path / 'repo with % spaces').items(): (directory / name).write_text(content)
    result = status(store)
    assert result['installed'] and result['matches_applicant']
    assert result['interval_hours'] == store.settings()['schedule_hours']


@pytest.mark.parametrize('change', ['stale_service','stale_timer','other_fragment','dropin','other_target','unreadable'])
def test_systemd_status_rejects_unverified_loaded_units_without_changing_them(store,tmp_path,monkeypatch,change):
    from hireme.pi import service_units
    from hireme.scheduler import check_owner,uninstall
    monkeypatch.setattr('hireme.scheduler.sys.platform','linux')
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    monkeypatch.setattr('hireme.scheduler.shutil.which',lambda name:'/usr/bin/systemctl' if name=='systemctl' else None)
    directory=tmp_path/'.config/systemd/user';directory.mkdir(parents=True)
    for name,content in service_units(store,tmp_path).items():(directory/name).write_text(content)
    calls=[]
    def run(args,**kwargs):
        calls.append(args)
        if 'show' not in args:return systemd_fixture(args,tmp_path)
        unit=args[-1]
        if change=='unreadable':return SimpleNamespace(returncode=1,stdout='')
        values={}
        if change=='stale_service' and unit.endswith('.service'):values['NeedDaemonReload']='yes'
        if change=='stale_timer' and unit.endswith('.timer'):values['NeedDaemonReload']='yes'
        if change=='other_fragment':values['FragmentPath']='/different/worker'
        if change=='dropin':values['DropInPaths']='/different/override.conf'
        if change=='other_target' and unit.endswith('.timer'):values['Unit']='other.service'
        return systemd_fixture(args,tmp_path,change=values)
    monkeypatch.setattr('hireme.scheduler.subprocess.run',run)
    result=status(store)
    assert result['installed'] and not result['matches_applicant'] and result['error']
    with pytest.raises(ValueError,match='cannot be verified'):check_owner(store)
    with pytest.raises(ValueError,match='cannot be verified'):uninstall(store=store)
    assert calls and all('is-enabled' in args or 'show' in args for args in calls)


def test_systemd_loaded_timer_without_saved_unit_is_not_treated_as_no_schedule(store,tmp_path,monkeypatch):
    from hireme.scheduler import check_owner
    monkeypatch.setattr('hireme.scheduler.sys.platform','linux')
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    monkeypatch.setattr('hireme.scheduler.shutil.which',lambda name:'/usr/bin/systemctl' if name=='systemctl' else None)
    def run(args,**kwargs):
        return SimpleNamespace(returncode=0 if 'show' in args else 1,
                               stdout='LoadState=loaded\n' if 'show' in args else '')
    monkeypatch.setattr('hireme.scheduler.subprocess.run',run)
    assert status(store)['error']=='The loaded timer has no verifiable saved schedule.'
    with pytest.raises(ValueError,match='cannot be verified'):check_owner(store)


@pytest.mark.parametrize('case', ['valid','changed','extra_command','world_writable','wrong_owner','symlink','timer','other'])
def test_systemd_allows_only_verified_vendor_timeout_dropin(store,tmp_path,monkeypatch,case):
    from hireme import scheduler
    from hireme.pi import service_units
    monkeypatch.setattr('hireme.scheduler.sys.platform','linux')
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    monkeypatch.setattr('hireme.scheduler.shutil.which',lambda name:'/usr/bin/systemctl' if name=='systemctl' else None)
    directory=tmp_path/'.config/systemd/user';directory.mkdir(parents=True)
    for name,content in service_units(store,tmp_path).items():(directory/name).write_text(content)
    vendor=tmp_path/'10-timeout-abort.conf'
    contents='# vendor comment\n[Service]\nTimeoutStopFailureMode=abort\n'
    if case=='changed':contents=contents.replace('abort','kill')
    if case=='extra_command':contents+='ExecStart=/unrelated/program\n'
    vendor.write_text(contents);vendor.chmod(0o666 if case=='world_writable' else 0o644)
    if case=='symlink':
        target=tmp_path/'real.conf';vendor.rename(target);vendor.symlink_to(target)
    monkeypatch.setattr(scheduler,'SYSTEMD_TIMEOUT_DROPIN',vendor)
    monkeypatch.setattr(scheduler,'_trusted_vendor_parent',lambda _:True)
    real_fstat=scheduler.os.fstat
    inode=vendor.stat().st_ino
    def fstat(fd):
        info=real_fstat(fd)
        if info.st_ino==inode:
            return SimpleNamespace(st_mode=info.st_mode,st_uid=501 if case=='wrong_owner' else 0,st_size=info.st_size)
        return info
    monkeypatch.setattr(scheduler.os,'fstat',fstat)
    def run(args,**kwargs):
        if 'show' not in args:return systemd_fixture(args,tmp_path)
        unit=args[-1]
        dropin=(str(tmp_path/'other.conf') if case=='other' else str(vendor))
        values={'DropInPaths':dropin} if unit.endswith('.timer' if case=='timer' else '.service') else {}
        return systemd_fixture(args,tmp_path,change=values)
    monkeypatch.setattr(scheduler.subprocess,'run',run)
    result=status(store)
    assert result['matches_applicant'] is (case=='valid')
    if case!='valid':assert result['error']


@pytest.mark.parametrize('case', ['valid','world_writable','wrong_owner','symlink'])
def test_vendor_dropin_rejects_untrusted_parent(tmp_path,monkeypatch,case):
    from hireme.scheduler import _trusted_vendor_parent
    parent=tmp_path/'service.d';parent.mkdir()
    if case=='world_writable':parent.chmod(0o777)
    if case=='symlink':
        target=tmp_path/'real';parent.rename(target);parent.symlink_to(target,target_is_directory=True)
    real_lstat=Path.lstat
    def lstat(path):
        info=real_lstat(path)
        mode=info.st_mode if path==parent else info.st_mode & ~0o022
        return SimpleNamespace(st_mode=mode,st_uid=501 if case=='wrong_owner' and path==parent else 0)
    monkeypatch.setattr(Path,'lstat',lstat)
    assert _trusted_vendor_parent(parent/'10-timeout-abort.conf') is (case=='valid')


@pytest.mark.parametrize('unit,line', [('service','ExecStart=/other/program run'),('timer','OnUnitInactiveSec=1h')])
def test_systemd_status_rejects_multiple_commands_or_intervals(store,tmp_path,monkeypatch,unit,line):
    from hireme.pi import service_units
    monkeypatch.setattr('hireme.scheduler.sys.platform','linux')
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    monkeypatch.setattr('hireme.scheduler.shutil.which',lambda name:'/usr/bin/systemctl' if name=='systemctl' else None)
    monkeypatch.setattr('hireme.scheduler.subprocess.run',lambda args,**kw:systemd_fixture(args,tmp_path))
    directory=tmp_path/'.config/systemd/user';directory.mkdir(parents=True)
    for name,content in service_units(store,tmp_path).items():(directory/name).write_text(content)
    path=directory/f'please-hire-me-worker.{unit}'
    contents=path.read_text()
    path.write_text(contents.replace('\n[Install]', '\n'+line+'\n\n[Install]') if unit=='timer' else contents+line+'\n')
    result=status(store)
    assert result['installed'] and not result['matches_applicant'] and result['error']


def test_pi_schedule_update_activates_worker_timer_without_starting_dashboard(store, tmp_path, monkeypatch):
    monkeypatch.setattr('hireme.scheduler.sys.platform', 'linux')
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    monkeypatch.setattr('hireme.scheduler.shutil.which', lambda binary: '/usr/bin/systemctl' if binary == 'systemctl' else None)
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1 if 'is-enabled' in args else 0,stdout='LoadState=not-found\n' if 'show' in args else '')
    monkeypatch.setattr('hireme.scheduler.subprocess.run', run)
    store.update_settings({'deployment': 'pi', 'live_enabled': False})
    apply_saved_interval(store, tmp_path / 'repo')
    assert ['systemctl', '--user', 'enable', '--now', 'please-hire-me-worker.timer'] in calls
    assert not any('please-hire-me-dashboard.service' in call for call in calls)
    assert not store.settings()['live_enabled']


def test_cli_pi_schedule_uses_systemd_and_preserves_model_config_paths(store,tmp_path,monkeypatch):
    import shlex
    from hireme.cli import main
    from hireme.pi import unit_directory
    monkeypatch.setattr('hireme.scheduler.sys.platform','linux')
    monkeypatch.setenv('XDG_CONFIG_HOME',str(tmp_path/'custom config'))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR',str(tmp_path/'Claude 100%'))
    monkeypatch.setenv('CODEX_HOME',str(tmp_path/'Codex ${USER}'))
    monkeypatch.setenv('ANTHROPIC_API_KEY','synthetic-private-key')
    monkeypatch.setattr('hireme.scheduler.shutil.which',lambda name:'/usr/bin/systemctl' if name=='systemctl' else None)
    calls=[]
    def run(args,**kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1 if 'is-enabled' in args else 0,
                               stdout='LoadState=not-found\n' if 'show' in args else '')
    monkeypatch.setattr('hireme.scheduler.subprocess.run',run)
    store.update_settings({'deployment':'pi','live_enabled':False,'schedule_hours':7})
    assert main(['--data-dir',str(store.root),'schedule','install']) == 0
    assert ['systemctl','--user','enable','--now','please-hire-me-worker.timer'] in calls
    assert not (unit_directory()/'please-hire-me-dashboard.service').exists()
    timer=(unit_directory()/'please-hire-me-worker.timer').read_text()
    assert 'OnActiveSec=7h\nOnUnitInactiveSec=7h\n' in timer
    worker=(unit_directory()/'please-hire-me-worker.service').read_text()
    props=dict(line.split('=',1) for line in worker.splitlines() if '=' in line)
    environment=dict(value.split('=',1) for value in shlex.split(props['Environment']))
    assert environment['CLAUDE_CONFIG_DIR'].endswith('Claude 100%%')
    assert environment['CODEX_HOME'].endswith('Codex ${USER}')
    assert environment['XDG_CONFIG_HOME']==str(tmp_path/'custom config')
    assert 'synthetic-private-key' not in worker
    assert props['ExecStart'].startswith(':')
    assert not store.settings()['live_enabled']


def test_disabled_systemd_schedule_still_protects_its_applicant(store, tmp_path, monkeypatch):
    from hireme.pi import service_units
    monkeypatch.setattr('hireme.scheduler.sys.platform', 'linux')
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    monkeypatch.setattr('hireme.scheduler.shutil.which', lambda binary: '/usr/bin/systemctl' if binary == 'systemctl' else None)
    monkeypatch.setattr('hireme.scheduler.subprocess.run', lambda args, **kw: systemd_fixture(args,tmp_path,disabled=True))
    directory = tmp_path / '.config/systemd/user'; directory.mkdir(parents=True)
    for name, content in service_units(store, tmp_path).items(): (directory / name).write_text(content)
    other = Store(tmp_path / 'other')
    try:
        assert status(store)['installed'] and not status(store)['enabled']
        with pytest.raises(ValueError, match='another applicant'): install(other, tmp_path)
    finally: other.close()


def test_unresponsive_scheduler_is_reported_without_changing_settings(store, monkeypatch):
    import subprocess
    monkeypatch.setattr('hireme.scheduler.sys.platform', 'linux')
    monkeypatch.setattr('hireme.scheduler.shutil.which', lambda binary: '/usr/bin/systemctl' if binary == 'systemctl' else None)
    def stalled(args, **kwargs):
        assert kwargs['timeout'] == 5
        raise subprocess.TimeoutExpired(args, 5)
    monkeypatch.setattr('hireme.scheduler.subprocess.run', stalled)
    previous = store.settings()
    with pytest.raises(ValueError, match='could not be checked'): apply_saved_interval(store, store.root)
    assert store.settings() == previous


def test_cron_worker_finds_user_cli_from_minimal_environment_without_forwarding_secrets(store,tmp_path,monkeypatch):
    import subprocess
    tools=tmp_path/'CLI % with spaces';tools.mkdir()
    cli=tools/'claude';cli.write_text('#!/bin/sh\nexit 0\n');cli.chmod(0o700)
    launcher=tmp_path/'worker-python';launcher.write_text('#!/bin/sh\ncommand -v claude\n');launcher.chmod(0o700)
    repo=tmp_path/'repo with spaces';repo.mkdir()
    monkeypatch.setattr('hireme.scheduler.sys.platform','freebsd')
    monkeypatch.setattr('hireme.scheduler.sys.executable',str(launcher))
    monkeypatch.setattr('hireme.scheduler.shutil.which',lambda name:'/usr/bin/crontab' if name=='crontab' else None)
    monkeypatch.setenv('PATH',str(tools)+':/usr/bin:/bin')
    monkeypatch.setenv('ANTHROPIC_API_KEY','synthetic-key-must-not-forward')
    monkeypatch.setenv('CLAUDE_CODE_OAUTH_TOKEN','synthetic-token-must-not-forward')
    lines=[];real_run=subprocess.run
    def capture(args,**kwargs):
        if args==['crontab','-']:lines.append(kwargs['input'])
        return SimpleNamespace(returncode=0,stdout='')
    monkeypatch.setattr('hireme.scheduler.subprocess.run',capture)
    assert install(store,repo)=='cron'
    line=lines[0].strip()
    assert line.startswith('0 */6 * * * ') and 'synthetic-' not in line
    command=line.split(' * * * ',1)[1].replace(r'\%','%')
    result=real_run(command,shell=True,env={'PATH':'/usr/bin:/bin','HOME':str(tmp_path),'USER':'fixture'},capture_output=True,text=True,check=True)
    assert result.stdout.strip()==str(cli)


def test_stable_runtime_prefers_the_deployment_link(tmp_path):
    from hireme.scheduler import stable_runtime
    snapshot = tmp_path / 'runtimes' / 'build-20261127'
    (snapshot / 'bin').mkdir(parents=True)
    site = snapshot / 'lib' / 'python3.14' / 'site-packages'
    site.mkdir(parents=True)
    python = snapshot / 'bin' / 'python'
    python.write_text('')
    (tmp_path / 'runtime').symlink_to(snapshot)
    executable, repo = stable_runtime(python, site)
    assert executable == str(tmp_path / 'runtime' / 'bin' / 'python')
    assert repo == tmp_path / 'runtime' / 'lib' / 'python3.14' / 'site-packages'
    # A snapshot the link does not select keeps its own resolved path.
    other = tmp_path / 'runtimes' / 'other' / 'bin'
    other.mkdir(parents=True)
    assert stable_runtime(other / 'python', site) == (str(other / 'python'), site)
    # Development checkouts are unaffected.
    assert stable_runtime(tmp_path / '.venv' / 'bin' / 'python', tmp_path)[0] == str(tmp_path / '.venv' / 'bin' / 'python')
