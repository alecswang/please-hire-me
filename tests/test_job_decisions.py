from tests.dashboard_evidence import open_view
import json
from pathlib import Path
import pytest
from hireme.util import Blocked,digest
from hireme.worker import cycle


@pytest.mark.parametrize('decision',['manually_applied','skipped'])
def test_decisions_survive_discovery_and_remove_job_from_worker(store,job,decision):
    store.decide_job(job['id'],decision)
    store.upsert_job(job)
    store.block(job['id'],'missing_answers')
    assert store.db.execute('SELECT status FROM jobs WHERE id=?',(job['id'],)).fetchone()[0]==decision
    class NeverOpen:
        def __init__(self,*args):raise AssertionError('Excluded jobs must not open browser')
    result=cycle(store,Path('.'),discover=False,browser_factory=NeverOpen)
    assert result['attempts']==0
    store.decide_job(job['id'],'undo')
    assert store.db.execute('SELECT status FROM jobs WHERE id=?',(job['id'],)).fetchone()[0]=='discovered'
    store.check_job_decision(job['id'])


@pytest.mark.parametrize('manual', [False, True])
def test_greenhouse_internal_id_blocks_duplicate_attempt_across_boards(store, job, package, manual):
    def posting(board, post_id, internal_id):
        url = f'https://job-boards.greenhouse.io/{board}/jobs/{post_id}'
        item = {**job, 'id': digest(url), 'url': url, 'host': 'job-boards.greenhouse.io',
                '_greenhouse_internal_job_id': internal_id, 'title': job['title'] + ' Requisition ' + str(internal_id)}
        store.upsert_job(item)
        return item

    original = posting('primary-board', 80001, 1234)
    alias = posting('other-board', 80002, 1234)
    new_role = posting('other-board', 80003, 4321)
    if manual:
        store.decide_job(original['id'], 'manually_applied')
    else:
        attempt = store.prepare(original, {**package, 'job_id': original['id'], 'url': original['url']})
        store.begin_submit(attempt)
        store.finish(attempt, 'confirmed')

    with pytest.raises(Blocked, match='duplicate_or_uncertain'):
        store._check_budget(alias, store.settings())
    store._check_budget(new_role, store.settings())


def test_manual_application_counts_company_limits_and_undo_releases_it(store,job):
    store.update_settings({'max_per_company':1})
    store.decide_job(job['id'],'manually_applied')
    another={**job,'id':digest('another'),'url':job['url']+'-another','title':job['title']+' Platform Team'}
    store.upsert_job(another)
    with pytest.raises(Blocked,match='company_limit'):store._check_budget(another,store.settings())
    store.decide_job(job['id'],'undo')
    store._check_budget(another,store.settings())


@pytest.mark.parametrize('limit', ['company', 'daily'])
def test_manual_application_link_aliases_use_one_budget_slot(store,job,limit):
    store.update_settings({'target_per_day':2,'max_per_day':2 if limit=='daily' else 20,
                           'max_per_company':2 if limit=='company' else 0})
    base='https://jobs.ashbyhq.com/acme/'
    first=base+'6b36ebab-a03b-480b-a1d2-353f21a0d148'
    second=base+'28abed06-dee9-41a3-8ebd-a669ff6ced1e'
    third=base+'27bf496f-eaf9-4f7d-a8ca-a802eb1cb949'

    def posting(url):
        row={**job,'id':digest(url),'url':url,'host':'jobs.ashbyhq.com','title':job['title']+' Requisition '+url[-6:]}
        store.upsert_job(row)
        return row

    for url in (first, first+'/application?embed=true'):
        store.decide_job(posting(url)['id'],'manually_applied')
    with pytest.raises(Blocked,match='duplicate_or_uncertain'):
        store._check_budget(posting(first+'?utm_source=other'),store.settings())

    second_job=posting(second)
    store._check_budget(second_job,store.settings())
    store.decide_job(second_job['id'],'manually_applied')
    with pytest.raises(Blocked,match=f'{limit}_limit'):
        store._check_budget(posting(third),store.settings())


def test_skip_does_not_block_other_jobs_at_same_company(store,job):
    store.decide_job(job['id'],'skipped')
    another={**job,'id':digest('another'),'url':job['url']+'-another','title':job['title']+' Platform Team'}
    store._check_budget(another,store.settings())


def test_decision_during_preparation_prevents_final_submit(store,job,package):
    aid=store.prepare(job,package)
    store.decide_job(job['id'],'skipped')
    with pytest.raises(Blocked,match='skipped'):store.begin_submit(aid)
    assert store.db.execute('SELECT state FROM applications WHERE id=?',(aid,)).fetchone()[0]=='prepared'


@pytest.mark.parametrize('outcome',['submitting','unknown','awaiting_verification','confirmed'])
def test_decision_cannot_overwrite_submission_or_uncertainty(store,job,package,outcome):
    aid=store.prepare(job,package);store.begin_submit(aid)
    if outcome!='submitting':store.finish(aid,outcome)
    with pytest.raises(ValueError):store.decide_job(job['id'],'manually_applied')
    with pytest.raises(ValueError):store.decide_job(job['id'],'skipped')
    assert not store.db.execute('SELECT 1 FROM job_decisions').fetchone()


def test_dashboard_manual_actions_and_filters(store,job,tmp_path):
    import multiprocessing,socket,time,urllib.request
    from hireme.server import serve
    from patchright.sync_api import sync_playwright
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
    base=f'http://127.0.0.1:{port}'
    process=multiprocessing.Process(target=serve,args=(store.root,Path.cwd(),port),kwargs={'token':'fixture-capability'})
    process.start()
    try:
        for _ in range(50):
            try:urllib.request.urlopen(base).close();break
            except OSError:time.sleep(.1)
        with sync_playwright() as p:
            browser=p.chromium.launch();page=browser.new_page(viewport={'width':1280,'height':900})
            page.goto(base+'/#token=fixture-capability');open_view(page,'opportunities')
            page.get_by_role('button',name='Applied manually: Acme',exact=False).click()
            page.locator('#jobs .state').filter(has_text='Applied manually').wait_for()
            page.locator('#status-filter').select_option('manually_applied')
            page.screenshot(path=str(tmp_path/'jobs-desktop.png'),full_page=True)
            page.get_by_role('button',name='Undo: Acme',exact=False).click()
            page.locator('#status-filter').select_option('all')
            page.get_by_role('button',name='Don’t apply: Acme',exact=False).click()
            page.locator('#jobs .state').filter(has_text='Don’t apply').wait_for()
            page.set_viewport_size({'width':390,'height':844})
            page.screenshot(path=str(tmp_path/'jobs-mobile.png'),full_page=True)
            assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
            page.reload();open_view(page,'opportunities');page.locator('#jobs .state').filter(has_text='Don’t apply').wait_for()
            browser.close()
    finally:process.terminate();process.join(5)


def test_excluded_job_questions_are_hidden_until_undo(store,job):
    store.ask(job['id'],job['host'],'A missing answer',[])
    assert store.snapshot()['questions']
    store.decide_job(job['id'],'skipped')
    assert not store.snapshot()['questions']
    store.decide_job(job['id'],'undo')
    assert store.snapshot()['questions']


def test_manual_decisions_integrate_with_complete_queues_filters_and_saved_views(store, job):
    from hireme.ledger import summary, search_jobs
    from hireme.question_ledger import search_questions
    from hireme.saved_views import change_view
    store.ask(job['id'],job['host'],'A missing personal answer',[])
    assert search_questions(store)['total']==1 and summary(store)['attention_count']==1
    store.decide_job(job['id'],'manually_applied')
    assert search_questions(store)['total']==0 and summary(store)['question_count']==0
    assert summary(store)['attention_count']==0
    result=search_jobs(store,status='manually_applied')
    assert result['total']==1 and result['jobs'][0]['status_label']=='Applied manually'
    view=change_view(store,{'action':'save','name':'Handled elsewhere','status':'manually_applied'})['views'][0]
    assert view['status']=='manually_applied'
    store.decide_job(job['id'],'undo')
    assert search_questions(store)['total']==1 and summary(store)['attention_count']==1
    store.decide_job(job['id'],'skipped')
    result=search_jobs(store,status='skipped')
    assert result['total']==1 and result['jobs'][0]['status_label']=='Don’t apply'
    assert summary(store)['attention_count']==0
