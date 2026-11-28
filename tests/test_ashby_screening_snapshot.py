from pathlib import Path

import pytest

from hireme.ashby_guard import check, screening_snapshot
from hireme.job_holds import annotate, hold, ready
from hireme.util import Blocked, digest
from tests.test_ashby_alias_guard import marker, posting


def test_snapshot_matches_uncertain_aliases_and_legacy_holds(store,job):
    original=posting(store,job,identifier='abcdef12-1111-4111-8111-111111111111')
    alias=posting(store,job,'RENAMED',identifier='ABCDEF12-1111-4111-8111-111111111111',suffix='/application')
    legacy=posting(store,job,'other',identifier='abcdef12-2222-4222-8222-222222222222')
    legacy_alias=posting(store,job,'new',identifier='abcdef12-2222-4222-8222-222222222222')
    unrelated=posting(store,job,'safe',identifier='abcdef12-3333-4333-8333-333333333333')
    marker(store,original,'ashby:legacy');hold(store,legacy,'ashby_draft_save_failed')
    snapshot=screening_snapshot(store)
    for blocked in [original,alias,legacy,legacy_alias]:
        assert snapshot.blocks(blocked) and not ready(store,blocked,ashby_snapshot=snapshot)
    assert not snapshot.blocks(unrelated) and not snapshot.blocks(job)
    assert ready(store,unrelated,ashby_snapshot=snapshot) and ready(store,job,ashby_snapshot=snapshot)


def test_snapshot_is_immutable_but_fresh_transport_and_next_snapshot_see_new_hold(store,job):
    original=posting(store,job)
    alias=posting(store,job,'renamed')
    previous=screening_snapshot(store)
    assert not previous.blocks(alias)
    marker(store,original)
    assert not previous.blocks(alias)
    with pytest.raises(Blocked,match='ashby_draft_uncertain'):check(store,alias['id'])
    refreshed=screening_snapshot(store)
    assert refreshed.blocks(alias) and not ready(store,alias,ashby_snapshot=refreshed)


def test_snapshot_keeps_malformed_exact_ids_and_ignores_acknowledged_steps(store,job):
    malformed=posting(store,job,identifier='not-a-uuid')
    other=posting(store,job,'other',identifier='not-a-uuid')
    completed=posting(store,job,identifier='abcdef12-4444-4444-8444-444444444444')
    marker(store,malformed);marker(store,completed,state='acknowledged')
    snapshot=screening_snapshot(store)
    assert snapshot.blocks(malformed) and not ready(store,malformed,ashby_snapshot=snapshot)
    assert not snapshot.blocks(other) and not snapshot.blocks(completed)


def test_manual_application_blocks_ashby_aliases_and_preserves_the_original_draft_hold(store, job):
    original = posting(store, job)
    alias = posting(store, job, 'renamed', suffix='/application')
    marker(store, original, state='unknown')
    assert screening_snapshot(store).reason(alias) == 'ashby_draft_uncertain'

    store.decide_job(original['id'], 'manually_applied')
    snapshot = screening_snapshot(store)
    assert snapshot.reason(alias) == 'already_applied_alias'
    assert not ready(store, alias, ashby_snapshot=snapshot)
    displayed_alias = annotate(store, [{**alias, 'status': 'discovered'}], ashby_snapshot=snapshot)[0]
    assert displayed_alias['status_label'] == 'Already applied'
    assert displayed_alias['hold']['reason'] == 'already_applied_alias'
    from hireme.ledger import search_jobs
    assert alias['id'] in {entry['id'] for entry in search_jobs(store, status='confirmed')['jobs']}
    with pytest.raises(Blocked, match='ashby_draft_uncertain'):
        check(store, original['id'])

    store.decide_job(original['id'], 'undo')
    assert screening_snapshot(store).reason(alias) == 'ashby_draft_uncertain'


def test_screening_receipts_do_not_scan_unrelated_jobs(store, job):
    archived_posting = posting(store, job)
    manual_posting = posting(store, job, identifier='22222222-2222-4222-8222-222222222222')
    store.db.execute(
        """INSERT INTO archived_applications
           (id, job_id, company_key, state, package, hash, created, updated, origin)
           VALUES (?, ?, 'acme', 'confirmed', '{}', 'fixture', '2026', '2026', 'fixture')""",
        ('archived-receipt', archived_posting['id']),
    )
    store.decide_job(manual_posting['id'], 'manually_applied')

    def measure():
        ticks = []
        store.db.set_progress_handler(lambda: ticks.append(None) or 0, 100)
        try:
            result = screening_snapshot(store)
        finally:
            store.db.set_progress_handler(None, 0)
        assert result.reason(archived_posting) == result.reason(manual_posting) == 'already_applied_alias'
        return len(ticks)

    initial_work = measure()
    store.db.executemany(
        """INSERT INTO jobs (id, company, company_key, title, url, host, source, payload, first_seen, updated)
           VALUES (?, 'Synthetic', 'synthetic', 'Software Engineer', ?, 'jobs.ashbyhq.com', 'test', '{}', '2026', '2026')""",
        [(f'unrelated-{i}', f'https://jobs.ashbyhq.com/synthetic/unrelated-{i}') for i in range(5_000)],
    )
    assert measure() <= initial_work + 5


def test_dashboard_hold_annotations_bound_alias_scans_and_refresh_per_request(store,job):
    from hireme.job_holds import annotate
    original=posting(store,job);marker(store,original)
    aliases=[posting(store,job,'alias-'+str(i)) for i in range(100)]
    for alias in aliases:hold(store,alias,'missing_answers')
    statements=[];store.db.set_trace_callback(statements.append)
    try:result=annotate(store,[{**alias,'status':'blocked'} for alias in aliases])
    finally:store.db.set_trace_callback(None)
    assert all(row['hold']['reason']=='ashby_draft_uncertain' for row in result)
    broad_scans=[sql for sql in statements if 'JOIN' in sql and 'remote_draft_steps' in sql]
    assert len(broad_scans)<=2
    store.db.execute("UPDATE remote_draft_steps SET state='acknowledged' WHERE job_id=?",(original['id'],))
    refreshed=annotate(store,[{**aliases[0],'status':'blocked'}])
    assert refreshed[0]['hold']['reason']=='missing_answers'


def test_worker_uses_one_screening_snapshot_per_transaction_batch(store,job,monkeypatch):
    import hireme.worker as worker
    for number in range(101):
        url=f'https://jobs.lever.co/synthetic/{number}'
        store.upsert_job({**job,'id':digest(url),'url':url,'company':f'Synthetic {number}'})
    seen=[]
    real_ready=worker.ready
    def observe(selected_store,selected_job,at=None,ashby_snapshot=None,*,selected_live=False):
        assert selected_store.db.in_transaction and ashby_snapshot is not None
        seen.append(ashby_snapshot)
        return real_ready(selected_store,selected_job,at=at,ashby_snapshot=ashby_snapshot,selected_live=selected_live)
    monkeypatch.setattr(worker,'ready',observe)
    monkeypatch.setattr(worker,'eligible',lambda *args:(1,{}))
    worker.cycle(store,Path('.'),discover=False,live=False,limit=0)
    assert len(seen)==102
    # 100 is the upper bound; time-based yielding can create smaller batches.
    assert len({id(snapshot) for snapshot in seen})>=2
    assert len({id(snapshot) for snapshot in seen})<len(seen)
